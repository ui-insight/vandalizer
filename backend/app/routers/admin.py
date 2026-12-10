"""Admin API routes  - usage stats, leaderboards, system config management."""

import datetime
import logging
import math
import re
import uuid
from typing import TYPE_CHECKING, Literal, Optional, TypedDict, TypeVar

from beanie import Document

from bson import ObjectId as BsonObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from fastapi.responses import FileResponse

from app.schemas.admin_config import validate_extraction_config, validate_quality_config, validate_retention_config, validate_compliance_config, validate_compliance_patch

from app.config import Settings
from app.dependencies import get_current_user, get_settings
from app.models.activity import ActivityEvent
from app.models.audit_log import AdminAuditLog
from app.models.system_config import SystemConfig, ensure_stable_ids
from app.services import audit_service, ocr_client
from app.services.llm_service import clear_agent_caches, get_agent_model
from app.services.name_conflicts import (
    DuplicateNameError,
    ensure_model_identity_available,
)
from app.services.version_service import get_update_status
from app.services.certification_versions.support_access import AccessChangeRequest
from app.utils.encryption import decrypt_value, encrypt_value
from app.utils import url_validation
from app.models.team import Team, TeamMembership
from app.models.user import User
from app.models.document import SmartDocument

if TYPE_CHECKING:
    from app.models.certification import CertificationProgress

logger = logging.getLogger(__name__)

router = APIRouter()

DocumentT = TypeVar("DocumentT", bound=Document)

# Maximum lookback window for analytics endpoints. ~2 years covers any
# realistic ad-hoc reporting need without letting callers ask for wildly
# unbounded scans.
MAX_ANALYTICS_DAYS = 730

# Ceiling for the `limit` query param on the admin list endpoints (user/team
# leaderboards, all-teams, isolated-users, certification progress). These
# build a Python list in memory after scoping, so an unbounded response is
# both a large JSON payload and thousands of re-sorted DOM rows client-side.
# 2000 is generous relative to any current deployment's row counts while
# still bounding the worst case.
MAX_LIST_LIMIT = 2000


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _require_admin(user: User) -> User:
    """Raise 403 if the user is not an admin or staff member."""
    if not (user.is_admin or user.is_staff):
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


async def _require_superadmin(user: User) -> User:
    """Raise 403 if the user is not a full admin (staff cannot access)."""
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return user


def _sanitize_providers(providers: list[dict]) -> list[dict]:
    """Replace client_secret values with '***' in OAuth provider dicts."""
    sanitized = []
    for p in providers:
        p_copy = dict(p)
        secret = p_copy.get("client_secret", "")
        if secret:
            # Decrypt to check if a real value exists, then mask it
            p_copy["client_secret"] = "***" if decrypt_value(secret) else ""
        sanitized.append(p_copy)
    return sanitized


async def _ensure_config_ids(cfg: SystemConfig) -> None:
    """Backfill stable `id`s for models/providers and persist if any changed.

    Existing deployments have `available_models`/`oauth_providers` entries
    with no `id` (they used to be addressed by array index). This assigns one
    lazily the first time the config is touched after upgrading, and never
    regenerates an `id` once assigned. Call this before addressing any entry
    by id, and on the GET path too, so the client always has ids to send back.
    """
    changed = ensure_stable_ids(cfg.available_models)
    changed = ensure_stable_ids(cfg.oauth_providers) or changed
    if changed:
        await cfg.save()


def _find_by_id(entries: list[dict], entry_id: str) -> int:
    """Return the index of the dict in `entries` whose `id` matches, or -1."""
    for i, entry in enumerate(entries):
        if isinstance(entry, dict) and entry.get("id") == entry_id:
            return i
    return -1


def context_window_status(model: dict) -> str:
    """Whether a model's context window is known, for the Config page.

    "detected": the serving endpoint reported it. "entered": an admin typed
    it (or accepted a preset). "unconfirmed": a value with no record of where
    it came from, which is what the model form's old 128,000 placeholder
    saved for every model nobody probed. "missing": no value at all, so the
    context budget guesses from the model name or assumes 65,536 tokens.
    """
    window = model.get("context_window")
    if not isinstance(window, int) or window <= 0:
        return "missing"
    source = model.get("context_window_source")
    return source if source in ("detected", "entered") else "unconfirmed"


def _sanitize_models(models: list[dict]) -> list[dict]:
    """Replace api_key values with '***' in model config dicts."""
    sanitized = []
    for m in models:
        m_copy = dict(m)
        key = m_copy.get("api_key", "")
        if key:
            # Decrypt to check if a real value exists, then mask it
            m_copy["api_key"] = "***" if decrypt_value(key) else ""
        m_copy["context_window_status"] = context_window_status(m_copy)
        sanitized.append(m_copy)
    return sanitized


async def _audit(user: User, action: str, detail: str, payload: dict | None = None) -> None:
    """Fire-and-forget audit log entry for state-changing admin actions."""
    entry = AdminAuditLog(user_id=user.user_id, action=action, detail=detail, payload=payload)
    await entry.insert()


async def _require_admin_or_team_admin(user: User) -> tuple[User, str | None]:
    """Allow global admins (no scope) or team admins/owners (scoped to current team).

    Returns (user, team_id) where team_id is None for global admins or the
    stringified team ObjectId for team admins.
    """
    if user.is_admin or user.is_staff:
        return user, None

    if not user.current_team:
        raise HTTPException(status_code=403, detail="Admin access required")

    membership = await TeamMembership.find_one(
        TeamMembership.team == user.current_team,
        TeamMembership.user_id == user.user_id,
    )
    if not membership or membership.role not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Admin access required")

    return user, str(user.current_team)


async def _get_team_by_identifier(team_id: str) -> Team | None:
    """Resolve a team from either its Mongo ObjectId string or UUID."""
    if len(team_id) == 24:
        try:
            team = await Team.find_one({"_id": BsonObjectId(team_id)})
            if team:
                return team
        except Exception:
            pass
    return await Team.find_one({"uuid": team_id})


def _team_scope_identifiers(team: Team | None, *, fallback: str | None = None) -> list[str]:
    """Return all known identifiers that may appear on team-scoped resources."""
    identifiers: set[str] = set()
    if fallback:
        identifiers.add(fallback)
    if team:
        if getattr(team, "uuid", None):
            identifiers.add(team.uuid)
        if getattr(team, "id", None):
            identifiers.add(str(team.id))
    return sorted(identifiers)


async def _resolve_team_scope(team_id: str | None) -> tuple[Team | None, list[str]]:
    """Resolve a team plus every identifier that may be stored on scoped records."""
    if not team_id:
        return None, []
    team = await _get_team_by_identifier(team_id)
    return team, _team_scope_identifiers(team, fallback=team_id)


def _can_view_platform_role_flags(team_scope: str | None) -> bool:
    """Only global admins should see installation-wide role flags in analytics views."""
    return team_scope is None


def _email_unverified(target: User) -> bool:
    """Whether AI features are held back until this account confirms its address.

    Only trial accounts are gated (see trial_budget); everyone else's flag is
    not consulted, so it isn't reported as a problem.
    """
    return bool(
        getattr(target, "is_demo_user", False)
        and not getattr(target, "email_verified", False)
    )


# ---------------------------------------------------------------------------
# Pydantic request / response schemas
# ---------------------------------------------------------------------------

class UsageStatsResponse(BaseModel):
    period_start: Optional[datetime.datetime] = None
    period_end: Optional[datetime.datetime] = None
    conversations: int = 0
    search_runs: int = 0
    workflows_started: int = 0
    workflows_completed: int = 0
    workflows_failed: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    active_users: int = 0
    active_teams: int = 0


class UserLeaderboardItem(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None
    is_admin: bool = False
    is_staff: bool = False
    is_examiner: bool = False
    tokens_total: int = 0
    workflows_run: int = 0
    conversations: int = 0
    last_active: Optional[datetime.datetime] = None


class UserLeaderboardResponse(BaseModel):
    items: list[UserLeaderboardItem]
    total: int
    capped: bool


class TeamLeaderboardItem(BaseModel):
    team_id: str
    name: str
    uuid: str
    tokens_total: int = 0
    workflows_completed: int = 0
    active_users: int = 0
    member_count: int = 0
    avg_latency_ms: Optional[float] = None


class TeamLeaderboardResponse(BaseModel):
    items: list[TeamLeaderboardItem]
    total: int
    capped: bool


class WorkflowEventItem(BaseModel):
    id: str
    status: str
    title: Optional[str] = None
    user_id: str
    user_name: Optional[str] = None
    user_email: Optional[str] = None
    team_id: Optional[str] = None
    team_name: Optional[str] = None
    started_at: Optional[datetime.datetime] = None
    finished_at: Optional[datetime.datetime] = None
    duration_ms: Optional[int] = None
    tokens_in: int = 0
    tokens_out: int = 0
    steps_completed: int = 0
    steps_total: int = 0
    error: Optional[str] = None


class WorkflowSummaryStats(BaseModel):
    total: int = 0
    completed: int = 0
    failed: int = 0
    running: int = 0
    success_rate: float = 0.0
    avg_duration_ms: Optional[float] = None
    total_tokens: int = 0


class PaginatedWorkflowResponse(BaseModel):
    items: list[WorkflowEventItem]
    total: int
    page: int
    pages: int
    summary: Optional[WorkflowSummaryStats] = None


class ConfigUpdateRequest(BaseModel):
    extraction_config: Optional[dict] = None
    quality_config: Optional[dict] = None
    compliance_config: Optional[dict] = None
    retention_config: Optional[dict] = None
    ocr_endpoint: Optional[str] = None
    ocr_api_key: Optional[str] = None
    web_search_endpoint: Optional[str] = None
    web_search_api_key: Optional[str] = None
    web_search_provider: Optional[str] = None
    ocr_provider: Optional[str] = None
    ocr_options: Optional[dict] = None
    ocr_async: Optional[bool] = None
    ocr_timeout_seconds: Optional[int] = None
    llm_endpoint: Optional[str] = None
    default_team_id: Optional[str] = None
    support_contacts: Optional[list[dict]] = None
    outbound_url_allowed_hosts: Optional[list[str]] = None
    browser_allowed_domains: Optional[list[str]] = None
    evaluation_link_hosts: Optional[list[str]] = None
    external_evaluations_off: Optional[bool] = None

    _validate_compliance = field_validator("compliance_config")(validate_compliance_patch)
    _validate_retention = field_validator("retention_config")(validate_retention_config)
    _validate_quality = field_validator("quality_config")(validate_quality_config)
    _validate_extraction = field_validator("extraction_config")(validate_extraction_config)


class AdminTeamItem(BaseModel):
    team_id: str
    uuid: str
    name: str
    owner_user_id: str
    member_count: int
    is_default: bool


class AdminTeamListResponse(BaseModel):
    items: list[AdminTeamItem]
    total: int
    capped: bool


class AdminCreateTeamRequest(BaseModel):
    name: str


class AdminAddUserRequest(BaseModel):
    user_id: str
    role: str = "member"


class IsolatedUserItem(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None


class IsolatedUsersResponse(BaseModel):
    items: list[IsolatedUserItem]
    total: int
    capped: bool


class ModelAddRequest(BaseModel):
    name: str
    tag: str
    external: bool = False
    thinking: bool = False
    endpoint: Optional[str] = ""
    api_protocol: Optional[str] = ""
    api_key: Optional[str] = ""
    speed: Optional[str] = ""
    tier: Optional[str] = ""
    privacy: Optional[str] = ""
    supports_structured: bool = True
    multimodal: bool = False
    supports_pdf: bool = False
    # The serving window, in tokens. No default: the form used to send
    # 128,000 for every model nobody probed, and every budget and memory
    # warning was then wrong for a model serving 32K or 1M.
    context_window: Optional[int] = None
    # Where it came from: "detected" (the endpoint reported it) or "entered".
    context_window_source: Optional[Literal["detected", "entered"]] = None
    # Optional per-model overrides (None = use system default / computed value).
    # request_timeout_seconds replaces the shared LLM read timeout for this model;
    # response_reserve_tokens sets the output cap (tokens reserved for the answer).
    request_timeout_seconds: Optional[int] = None
    response_reserve_tokens: Optional[int] = None
    # Sampling temperature. None = send nothing and let the provider default
    # apply (previous behaviour). 0 is a meaningful value, not "unset": it is
    # what makes extraction and page citations reproducible.
    temperature: Optional[float] = None
    # Cost rates in USD per 1M tokens. Populated for external paid providers
    # so KB Autovalidate can show dollar cost estimates in its budget modal.
    # None = not declared; UI falls back to tokens-only display.
    cost_per_1m_input: Optional[float] = None
    cost_per_1m_output: Optional[float] = None


class OAuthProviderRequest(BaseModel):
    provider: str
    display_name: str
    # OAuth/OIDC providers use client_id/client_secret; SAML providers use the
    # idp_* fields below instead, so these are optional (validated per-provider
    # in the add/update handlers).
    client_id: str = ""
    client_secret: str = ""
    redirect_uri: Optional[str] = None
    enabled: bool = True
    # When False, SSO logins for identities with no existing account are
    # denied instead of auto-created (JIT provisioning off). Plain bool with
    # a default on purpose: model_dump(exclude_none=True) then always stores
    # it, so the full-replace update handler can't drop it.
    jit_provisioning: bool = True
    tenant_id: Optional[str] = None
    metadata_url: Optional[str] = None
    entity_id: Optional[str] = None
    authorization_endpoint: Optional[str] = None
    token_endpoint: Optional[str] = None
    userinfo_endpoint: Optional[str] = None
    # SAML 2.0 (SP) — read from the IdP's metadata and consumed by saml_service.
    idp_entity_id: Optional[str] = None
    idp_sso_url: Optional[str] = None
    idp_x509_cert: Optional[str] = None
    # Optional SP overrides; default to /api/auth/saml/{metadata,acs} when unset.
    sp_entity_id: Optional[str] = None
    acs_url: Optional[str] = None


class AuthMethodsRequest(BaseModel):
    # Constrained to known auth methods so an unrecognized value can't slip
    # into storage. Emptiness is *not* enforced here (an empty list is
    # vacuously valid against this element constraint) — it is rejected
    # explicitly in the route below, which is the real security boundary:
    # it must run after `_require_superadmin`, not as a body-parsing error
    # that would short-circuit before the auth check.
    methods: list[Literal["password", "oauth"]]


class TimeseriesDayItem(BaseModel):
    date: str  # YYYY-MM-DD
    conversations: int = 0
    search_runs: int = 0
    workflows_started: int = 0
    workflows_completed: int = 0
    workflows_failed: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    active_users: int = 0


class TimeseriesResponse(BaseModel):
    days: list[TimeseriesDayItem]
    previous_period: UsageStatsResponse


class TeamDetailMember(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None
    role: str = "member"
    tokens_total: int = 0
    workflows_run: int = 0
    conversations: int = 0
    last_active: Optional[datetime.datetime] = None


class TeamDetailResponse(BaseModel):
    team_id: str
    name: str
    uuid: str
    tokens_in: int = 0
    tokens_out: int = 0
    workflows_started: int = 0
    workflows_completed: int = 0
    workflows_failed: int = 0
    conversations: int = 0
    active_users: int = 0
    document_count: int = 0
    timeseries: list[TimeseriesDayItem] = []
    previous_period: UsageStatsResponse = Field(default_factory=UsageStatsResponse)
    members: list[TeamDetailMember] = []
    recent_workflows: list[WorkflowEventItem] = []


class UserDetailResponse(BaseModel):
    user_id: str
    name: Optional[str] = None
    email: Optional[str] = None
    is_admin: bool = False
    is_staff: bool = False
    is_examiner: bool = False
    # True only for a trial account that hasn't confirmed its address — the
    # one case where AI features are held back until it does. Shown to global
    # admins and staff, who can confirm it for the user.
    email_unverified: bool = False
    tokens_in: int = 0
    tokens_out: int = 0
    workflows_started: int = 0
    workflows_completed: int = 0
    workflows_failed: int = 0
    conversations: int = 0
    document_count: int = 0
    timeseries: list[TimeseriesDayItem] = []
    previous_period: UsageStatsResponse = Field(default_factory=UsageStatsResponse)
    recent_workflows: list[WorkflowEventItem] = []


# ---------------------------------------------------------------------------
# 1. GET /usage  - Usage stats dashboard
# ---------------------------------------------------------------------------

@router.get("/usage", response_model=UsageStatsResponse)
async def usage_stats(
    days: int = Query(default=30, ge=1, le=MAX_ANALYTICS_DAYS),
    user: User = Depends(get_current_user),
) -> UsageStatsResponse:
    _, team_scope = await _require_admin_or_team_admin(user)

    period_end = datetime.datetime.now(datetime.timezone.utc)
    cutoff = period_end - datetime.timedelta(days=days)
    query_filter: dict = {"started_at": {"$gte": cutoff, "$lt": period_end}}
    if team_scope:
        _, team_scope_ids = await _resolve_team_scope(team_scope)
        query_filter["team_id"] = {"$in": team_scope_ids}
    events = await ActivityEvent.find(query_filter).to_list()

    conversations = 0
    search_runs = 0
    workflows_started = 0
    workflows_completed = 0
    workflows_failed = 0
    tokens_in = 0
    tokens_out = 0
    user_ids: set[str] = set()
    team_ids: set[str] = set()

    for ev in events:
        if ev.type == "conversation":
            conversations += 1
        elif ev.type == "search_set_run":
            search_runs += 1
        elif ev.type == "workflow_run":
            workflows_started += 1
            if ev.status == "completed":
                workflows_completed += 1
            elif ev.status == "failed":
                workflows_failed += 1

        tokens_in += ev.tokens_input or 0
        tokens_out += ev.tokens_output or 0
        user_ids.add(ev.user_id)
        if ev.team_id:
            team_ids.add(ev.team_id)

    return UsageStatsResponse(
        period_start=cutoff,
        period_end=period_end,
        conversations=conversations,
        search_runs=search_runs,
        workflows_started=workflows_started,
        workflows_completed=workflows_completed,
        workflows_failed=workflows_failed,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        active_users=len(user_ids),
        active_teams=len(team_ids),
    )


# ---------------------------------------------------------------------------
# 1b. GET /usage/timeseries  - Daily breakdown for charts + previous period
# ---------------------------------------------------------------------------

class _DailyUsage(TypedDict):
    conversations: int
    search_runs: int
    workflows_started: int
    workflows_completed: int
    workflows_failed: int
    tokens_in: int
    tokens_out: int
    user_ids: set[str]


class _PreviousUsage(_DailyUsage):
    team_ids: set[str]


@router.get("/usage/timeseries", response_model=TimeseriesResponse)
async def usage_timeseries(
    days: int = Query(default=30, ge=1, le=MAX_ANALYTICS_DAYS),
    user: User = Depends(get_current_user),
) -> TimeseriesResponse:
    _, team_scope = await _require_admin_or_team_admin(user)

    now = datetime.datetime.utcnow()
    cutoff = now - datetime.timedelta(days=days)
    prev_cutoff = cutoff - datetime.timedelta(days=days)

    query_filter: dict = {"started_at": {"$gte": prev_cutoff}}
    if team_scope:
        _, team_scope_ids = await _resolve_team_scope(team_scope)
        query_filter["team_id"] = {"$in": team_scope_ids}
    events = await ActivityEvent.find(query_filter).to_list()

    # Build daily buckets for current period
    daily: dict[str, _DailyUsage] = {}
    for i in range(days):
        d = (cutoff + datetime.timedelta(days=i + 1)).strftime("%Y-%m-%d")
        daily[d] = {
            "conversations": 0, "search_runs": 0,
            "workflows_started": 0, "workflows_completed": 0, "workflows_failed": 0,
            "tokens_in": 0, "tokens_out": 0, "user_ids": set(),
        }

    # Previous period aggregates
    prev: _PreviousUsage = {
        "conversations": 0, "search_runs": 0,
        "workflows_started": 0, "workflows_completed": 0, "workflows_failed": 0,
        "tokens_in": 0, "tokens_out": 0, "user_ids": set(), "team_ids": set(),
    }

    for ev in events:
        ts = ev.started_at
        if not ts:
            continue
        day_str = ts.strftime("%Y-%m-%d")

        if ts >= cutoff:
            bucket = daily.get(day_str)
            if bucket:
                if ev.type == "conversation":
                    bucket["conversations"] += 1
                elif ev.type == "search_set_run":
                    bucket["search_runs"] += 1
                elif ev.type == "workflow_run":
                    bucket["workflows_started"] += 1
                    if ev.status == "completed":
                        bucket["workflows_completed"] += 1
                    elif ev.status == "failed":
                        bucket["workflows_failed"] += 1
                bucket["tokens_in"] += ev.tokens_input or 0
                bucket["tokens_out"] += ev.tokens_output or 0
                bucket["user_ids"].add(ev.user_id)
        else:
            # Previous period
            if ev.type == "conversation":
                prev["conversations"] += 1
            elif ev.type == "search_set_run":
                prev["search_runs"] += 1
            elif ev.type == "workflow_run":
                prev["workflows_started"] += 1
                if ev.status == "completed":
                    prev["workflows_completed"] += 1
                elif ev.status == "failed":
                    prev["workflows_failed"] += 1
            prev["tokens_in"] += ev.tokens_input or 0
            prev["tokens_out"] += ev.tokens_output or 0
            prev["user_ids"].add(ev.user_id)
            if ev.team_id:
                prev["team_ids"].add(ev.team_id)

    day_items = []
    for d_str in sorted(daily.keys()):
        b = daily[d_str]
        day_items.append(TimeseriesDayItem(
            date=d_str,
            conversations=b["conversations"],
            search_runs=b["search_runs"],
            workflows_started=b["workflows_started"],
            workflows_completed=b["workflows_completed"],
            workflows_failed=b["workflows_failed"],
            tokens_in=b["tokens_in"],
            tokens_out=b["tokens_out"],
            active_users=len(b["user_ids"]),
        ))

    previous_period = UsageStatsResponse(
        conversations=prev["conversations"],
        search_runs=prev["search_runs"],
        workflows_started=prev["workflows_started"],
        workflows_completed=prev["workflows_completed"],
        workflows_failed=prev["workflows_failed"],
        tokens_in=prev["tokens_in"],
        tokens_out=prev["tokens_out"],
        active_users=len(prev["user_ids"]),
        active_teams=len(prev["team_ids"]),
    )

    return TimeseriesResponse(days=day_items, previous_period=previous_period)


# ---------------------------------------------------------------------------
# 2. GET /users  - User leaderboard
# ---------------------------------------------------------------------------

@router.get("/users", response_model=UserLeaderboardResponse)
async def user_leaderboard(
    days: int | None = Query(default=None, ge=1, le=MAX_ANALYTICS_DAYS),
    limit: int = Query(default=500, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
) -> UserLeaderboardResponse:
    _, team_scope = await _require_admin_or_team_admin(user)
    show_platform_role_flags = _can_view_platform_role_flags(team_scope)

    query_filter: dict = {}
    if days is not None:
        cutoff = datetime.datetime.utcnow() - datetime.timedelta(days=days)
        query_filter["started_at"] = {"$gte": cutoff}
    scoped_team: Team | None = None
    if team_scope:
        scoped_team, team_scope_ids = await _resolve_team_scope(team_scope)
        query_filter["team_id"] = {"$in": team_scope_ids}
    events = await ActivityEvent.find(query_filter).to_list()

    # Aggregate per user
    user_agg: dict[str, dict] = {}
    for ev in events:
        uid = ev.user_id
        if uid not in user_agg:
            user_agg[uid] = {"tokens_total": 0, "workflows_run": 0, "conversations": 0, "last_active": None}
        agg = user_agg[uid]
        agg["tokens_total"] += (ev.tokens_input or 0) + (ev.tokens_output or 0)
        if ev.type == "workflow_run":
            agg["workflows_run"] += 1
        elif ev.type == "conversation":
            agg["conversations"] += 1
        ts = ev.started_at
        if ts and (agg["last_active"] is None or ts > agg["last_active"]):
            agg["last_active"] = ts

    # Fetch user records — scope to team members when team-scoped
    if team_scope:
        if not scoped_team:
            return UserLeaderboardResponse(items=[], total=0, capped=False)
        team_memberships = await TeamMembership.find(
            TeamMembership.team == scoped_team.id
        ).to_list()
        team_user_ids = [m.user_id for m in team_memberships]
        all_users = await User.find({"user_id": {"$in": team_user_ids}}).to_list()
    else:
        all_users = await User.find().to_list()
    user_map = {u.user_id: u for u in all_users}

    # Build result list — include ALL users, not just those with activity
    result: list[UserLeaderboardItem] = []
    seen_uids: set[str] = set()
    for uid, agg in user_agg.items():
        seen_uids.add(uid)
        u = user_map.get(uid)
        result.append(
            UserLeaderboardItem(
                user_id=uid,
                name=u.name if u else None,
                email=u.email if u else None,
                is_admin=(u.is_admin if u and show_platform_role_flags else False),
                is_staff=(
                    getattr(u, "is_staff", False)
                    if u and show_platform_role_flags
                    else False
                ),
                is_examiner=(
                    getattr(u, "is_examiner", False)
                    if u and show_platform_role_flags
                    else False
                ),
                tokens_total=agg["tokens_total"],
                workflows_run=agg["workflows_run"],
                conversations=agg["conversations"],
                last_active=agg["last_active"],
            )
        )

    # Include users with no activity events (e.g. new demo users)
    for u in all_users:
        if u.user_id not in seen_uids:
            result.append(
                UserLeaderboardItem(
                    user_id=u.user_id,
                    name=u.name,
                    email=u.email,
                    is_admin=(u.is_admin if show_platform_role_flags else False),
                    is_staff=(
                        getattr(u, "is_staff", False)
                        if show_platform_role_flags
                        else False
                    ),
                    is_examiner=(
                        getattr(u, "is_examiner", False)
                        if show_platform_role_flags
                        else False
                    ),
                )
            )

    # Sort by tokens desc
    result.sort(key=lambda x: (-x.tokens_total, x.user_id))
    total = len(result)
    capped = offset + limit < total
    return UserLeaderboardResponse(items=result[offset:offset + limit], total=total, capped=capped)


# ---------------------------------------------------------------------------
# 3. GET /teams  - Team leaderboard
# ---------------------------------------------------------------------------

@router.get("/teams", response_model=TeamLeaderboardResponse)
async def team_leaderboard(
    days: int | None = Query(default=None, ge=1, le=MAX_ANALYTICS_DAYS),
    limit: int = Query(default=500, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
) -> TeamLeaderboardResponse:
    _, team_scope = await _require_admin_or_team_admin(user)

    query_filter: dict = {}
    if days is not None:
        cutoff = datetime.datetime.utcnow() - datetime.timedelta(days=days)
        query_filter["started_at"] = {"$gte": cutoff}
    if team_scope:
        _, team_scope_ids = await _resolve_team_scope(team_scope)
        query_filter["team_id"] = {"$in": team_scope_ids}
    events = await ActivityEvent.find(query_filter).to_list()

    all_teams = await Team.find().to_list()
    team_lookup: dict[str, Team] = {}
    for team in all_teams:
        team_lookup[str(team.id)] = team
        if getattr(team, "uuid", None):
            team_lookup[team.uuid] = team

    # Aggregate per canonical team id so mixed UUID/ObjectId activity history rolls up together.
    team_agg: dict[str, dict] = {}
    for ev in events:
        raw_tid = ev.team_id
        if not raw_tid:
            continue
        matched_team = team_lookup.get(raw_tid)
        tid = str(matched_team.id) if matched_team else raw_tid
        if tid not in team_agg:
            team_agg[tid] = {
                "tokens_total": 0,
                "workflows_completed": 0,
                "user_ids": set(),
                "latencies": [],
                "team": matched_team,
            }
        agg = team_agg[tid]
        if team and not agg.get("team"):
            agg["team"] = team
        agg["tokens_total"] += (ev.tokens_input or 0) + (ev.tokens_output or 0)
        agg["user_ids"].add(ev.user_id)
        if ev.type == "workflow_run" and ev.status == "completed":
            agg["workflows_completed"] += 1
            if ev.started_at and ev.finished_at:
                delta_ms = int((ev.finished_at - ev.started_at).total_seconds() * 1000)
                agg["latencies"].append(delta_ms)

    # Fetch member counts per team
    all_memberships = await TeamMembership.find().to_list()
    member_counts: dict[str, int] = {}
    for m in all_memberships:
        tid_str = str(m.team) if m.team else ""
        member_counts[tid_str] = member_counts.get(tid_str, 0) + 1

    result: list[TeamLeaderboardItem] = []
    for tid, agg in team_agg.items():
        t = agg.get("team") or team_lookup.get(tid)
        avg_lat = None
        if agg["latencies"]:
            avg_lat = sum(agg["latencies"]) / len(agg["latencies"])
        result.append(
            TeamLeaderboardItem(
                team_id=tid,
                name=t.name if t else "Unknown",
                uuid=t.uuid if t else tid,
                tokens_total=agg["tokens_total"],
                workflows_completed=agg["workflows_completed"],
                active_users=len(agg["user_ids"]),
                member_count=member_counts.get(tid, 0),
                avg_latency_ms=avg_lat,
            )
        )

    result.sort(key=lambda x: (-x.tokens_total, x.team_id))
    total = len(result)
    capped = offset + limit < total
    return TeamLeaderboardResponse(items=result[offset:offset + limit], total=total, capped=capped)


# ---------------------------------------------------------------------------
# 3b. GET /teams/{team_id}/detail  - Team drill-down
# ---------------------------------------------------------------------------

@router.get("/teams/{team_id}/detail", response_model=TeamDetailResponse)
async def team_detail(
    team_id: str,
    days: int = Query(default=30, ge=1, le=MAX_ANALYTICS_DAYS),
    user: User = Depends(get_current_user),
) -> TeamDetailResponse:
    _, team_scope = await _require_admin_or_team_admin(user)

    # Fetch team record
    team = await _get_team_by_identifier(team_id)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")
    team_scope_ids = _team_scope_identifiers(team, fallback=team_id)

    # Team admins can only see their own team, regardless of whether the route
    # uses the team's UUID or ObjectId-style identifier.
    if team_scope:
        _, caller_scope_ids = await _resolve_team_scope(team_scope)
        if not set(team_scope_ids) & set(caller_scope_ids):
            raise HTTPException(status_code=403, detail="Access denied")

    now = datetime.datetime.utcnow()
    cutoff = now - datetime.timedelta(days=days)
    prev_cutoff = cutoff - datetime.timedelta(days=days)

    events = await ActivityEvent.find(
        {"team_id": {"$in": team_scope_ids}, "started_at": {"$gte": prev_cutoff}}
    ).to_list()

    # Split current vs previous period
    cur_events = [e for e in events if e.started_at and e.started_at >= cutoff]
    prev_events = [e for e in events if e.started_at and e.started_at < cutoff]

    # KPIs
    conversations = sum(1 for e in cur_events if e.type == "conversation")
    workflows_started = sum(1 for e in cur_events if e.type == "workflow_run")
    workflows_completed = sum(1 for e in cur_events if e.type == "workflow_run" and e.status == "completed")
    workflows_failed = sum(1 for e in cur_events if e.type == "workflow_run" and e.status == "failed")
    tokens_in = sum(e.tokens_input or 0 for e in cur_events)
    tokens_out = sum(e.tokens_output or 0 for e in cur_events)
    user_ids = {e.user_id for e in cur_events}

    # Previous period KPIs
    prev_convos = sum(1 for e in prev_events if e.type == "conversation")
    prev_wf_started = sum(1 for e in prev_events if e.type == "workflow_run")
    prev_wf_completed = sum(1 for e in prev_events if e.type == "workflow_run" and e.status == "completed")
    prev_wf_failed = sum(1 for e in prev_events if e.type == "workflow_run" and e.status == "failed")
    prev_tokens_in = sum(e.tokens_input or 0 for e in prev_events)
    prev_tokens_out = sum(e.tokens_output or 0 for e in prev_events)
    prev_users = {e.user_id for e in prev_events}

    previous_period = UsageStatsResponse(
        conversations=prev_convos,
        workflows_started=prev_wf_started,
        workflows_completed=prev_wf_completed,
        workflows_failed=prev_wf_failed,
        tokens_in=prev_tokens_in,
        tokens_out=prev_tokens_out,
        active_users=len(prev_users),
    )

    # Timeseries
    daily: dict[str, _DailyUsage] = {}
    for i in range(days):
        d = (cutoff + datetime.timedelta(days=i + 1)).strftime("%Y-%m-%d")
        daily[d] = {
            "conversations": 0, "search_runs": 0,
            "workflows_started": 0, "workflows_completed": 0, "workflows_failed": 0,
            "tokens_in": 0, "tokens_out": 0, "user_ids": set(),
        }
    for ev in cur_events:
        ts = ev.started_at
        if not ts:
            continue
        day_str = ts.strftime("%Y-%m-%d")
        bucket = daily.get(day_str)
        if bucket:
            if ev.type == "conversation":
                bucket["conversations"] += 1
            elif ev.type == "search_set_run":
                bucket["search_runs"] += 1
            elif ev.type == "workflow_run":
                bucket["workflows_started"] += 1
                if ev.status == "completed":
                    bucket["workflows_completed"] += 1
                elif ev.status == "failed":
                    bucket["workflows_failed"] += 1
            bucket["tokens_in"] += ev.tokens_input or 0
            bucket["tokens_out"] += ev.tokens_output or 0
            bucket["user_ids"].add(ev.user_id)

    timeseries = [
        TimeseriesDayItem(
            date=d, conversations=b["conversations"], search_runs=b["search_runs"],
            workflows_started=b["workflows_started"], workflows_completed=b["workflows_completed"],
            workflows_failed=b["workflows_failed"], tokens_in=b["tokens_in"],
            tokens_out=b["tokens_out"], active_users=len(b["user_ids"]),
        )
        for d, b in sorted(daily.items())
    ]

    # Members
    memberships = await TeamMembership.find(
        TeamMembership.team == team.id
    ).to_list()
    member_user_ids = [m.user_id for m in memberships]
    member_role_map = {m.user_id: m.role for m in memberships}

    all_users = await User.find({"user_id": {"$in": member_user_ids}}).to_list() if member_user_ids else []
    user_map = {u.user_id: u for u in all_users}

    # Per-member stats from current events
    member_agg: dict[str, dict] = {uid: {"tokens_total": 0, "workflows_run": 0, "conversations": 0, "last_active": None} for uid in member_user_ids}
    for ev in cur_events:
        agg = member_agg.get(ev.user_id)
        if not agg:
            continue
        agg["tokens_total"] += (ev.tokens_input or 0) + (ev.tokens_output or 0)
        if ev.type == "workflow_run":
            agg["workflows_run"] += 1
        elif ev.type == "conversation":
            agg["conversations"] += 1
        ts = ev.started_at
        if ts and (agg["last_active"] is None or ts > agg["last_active"]):
            agg["last_active"] = ts

    members = []
    for uid in member_user_ids:
        u = user_map.get(uid)
        agg = member_agg[uid]
        members.append(TeamDetailMember(
            user_id=uid,
            name=u.name if u else None,
            email=u.email if u else None,
            role=member_role_map.get(uid, "member"),
            tokens_total=agg["tokens_total"],
            workflows_run=agg["workflows_run"],
            conversations=agg["conversations"],
            last_active=agg["last_active"],
        ))
    members.sort(key=lambda m: m.tokens_total, reverse=True)

    # Document count
    doc_count = await SmartDocument.find(
        {"team_id": {"$in": team_scope_ids}}
    ).count()

    # Recent workflows
    recent_wf_events = await ActivityEvent.find(
        {"team_id": {"$in": team_scope_ids}, "type": "workflow_run"}
    ).sort("-started_at").limit(20).to_list()

    recent_workflows = []
    for ev in recent_wf_events:
        duration = None
        if ev.started_at and ev.finished_at:
            duration = int((ev.finished_at - ev.started_at).total_seconds() * 1000)
        u = user_map.get(ev.user_id)
        recent_workflows.append(WorkflowEventItem(
            id=str(ev.id), status=ev.status, title=ev.title,
            user_id=ev.user_id, user_name=u.name if u else None,
            user_email=u.email if u else None,
            team_id=ev.team_id, team_name=team.name,
            started_at=ev.started_at, finished_at=ev.finished_at,
            duration_ms=duration, tokens_in=ev.tokens_input or 0,
            tokens_out=ev.tokens_output or 0,
            steps_completed=ev.steps_completed or 0,
            steps_total=ev.steps_total or 0, error=ev.error,
        ))

    return TeamDetailResponse(
        team_id=team_id, name=team.name, uuid=team.uuid,
        tokens_in=tokens_in, tokens_out=tokens_out,
        workflows_started=workflows_started,
        workflows_completed=workflows_completed,
        workflows_failed=workflows_failed,
        conversations=conversations,
        active_users=len(user_ids),
        document_count=doc_count,
        timeseries=timeseries,
        previous_period=previous_period,
        members=members,
        recent_workflows=recent_workflows,
    )


# ---------------------------------------------------------------------------
# 3c. GET /users/{user_id}/detail  - User drill-down
# ---------------------------------------------------------------------------

@router.get("/users/{user_id}/detail", response_model=UserDetailResponse)
async def user_detail(
    user_id: str,
    days: int = Query(default=30, ge=1, le=MAX_ANALYTICS_DAYS),
    user: User = Depends(get_current_user),
) -> UserDetailResponse:
    _, team_scope = await _require_admin_or_team_admin(user)
    show_platform_role_flags = _can_view_platform_role_flags(team_scope)
    scoped_team: Team | None = None
    team_scope_ids: list[str] = []

    # Team admins: verify the target user is a member of their team
    if team_scope:
        scoped_team, team_scope_ids = await _resolve_team_scope(team_scope)
        if not scoped_team:
            raise HTTPException(status_code=403, detail="Admin access required")
        membership = await TeamMembership.find_one(
            TeamMembership.team == scoped_team.id,
            TeamMembership.user_id == user_id,
        )
        if not membership:
            raise HTTPException(status_code=403, detail="User not in your team")

    # Fetch user record
    target_user = await User.find_one(User.user_id == user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    now = datetime.datetime.utcnow()
    cutoff = now - datetime.timedelta(days=days)
    prev_cutoff = cutoff - datetime.timedelta(days=days)

    query_filter: dict = {"user_id": user_id, "started_at": {"$gte": prev_cutoff}}
    if team_scope:
        query_filter["team_id"] = {"$in": team_scope_ids}
    events = await ActivityEvent.find(query_filter).to_list()

    cur_events = [e for e in events if e.started_at and e.started_at >= cutoff]
    prev_events = [e for e in events if e.started_at and e.started_at < cutoff]

    # KPIs
    conversations = sum(1 for e in cur_events if e.type == "conversation")
    workflows_started = sum(1 for e in cur_events if e.type == "workflow_run")
    workflows_completed = sum(1 for e in cur_events if e.type == "workflow_run" and e.status == "completed")
    workflows_failed = sum(1 for e in cur_events if e.type == "workflow_run" and e.status == "failed")
    tokens_in = sum(e.tokens_input or 0 for e in cur_events)
    tokens_out = sum(e.tokens_output or 0 for e in cur_events)

    # Previous period
    prev_convos = sum(1 for e in prev_events if e.type == "conversation")
    prev_wf_started = sum(1 for e in prev_events if e.type == "workflow_run")
    prev_wf_completed = sum(1 for e in prev_events if e.type == "workflow_run" and e.status == "completed")
    prev_wf_failed = sum(1 for e in prev_events if e.type == "workflow_run" and e.status == "failed")
    prev_tokens_in = sum(e.tokens_input or 0 for e in prev_events)
    prev_tokens_out = sum(e.tokens_output or 0 for e in prev_events)

    previous_period = UsageStatsResponse(
        conversations=prev_convos,
        workflows_started=prev_wf_started,
        workflows_completed=prev_wf_completed,
        workflows_failed=prev_wf_failed,
        tokens_in=prev_tokens_in,
        tokens_out=prev_tokens_out,
    )

    # Timeseries
    daily: dict[str, _DailyUsage] = {}
    for i in range(days):
        d = (cutoff + datetime.timedelta(days=i + 1)).strftime("%Y-%m-%d")
        daily[d] = {
            "conversations": 0, "search_runs": 0,
            "workflows_started": 0, "workflows_completed": 0, "workflows_failed": 0,
            "tokens_in": 0, "tokens_out": 0, "user_ids": set(),
        }
    for ev in cur_events:
        ts = ev.started_at
        if not ts:
            continue
        day_str = ts.strftime("%Y-%m-%d")
        bucket = daily.get(day_str)
        if bucket:
            if ev.type == "conversation":
                bucket["conversations"] += 1
            elif ev.type == "search_set_run":
                bucket["search_runs"] += 1
            elif ev.type == "workflow_run":
                bucket["workflows_started"] += 1
                if ev.status == "completed":
                    bucket["workflows_completed"] += 1
                elif ev.status == "failed":
                    bucket["workflows_failed"] += 1
            bucket["tokens_in"] += ev.tokens_input or 0
            bucket["tokens_out"] += ev.tokens_output or 0

    timeseries = [
        TimeseriesDayItem(
            date=d, conversations=b["conversations"], search_runs=b["search_runs"],
            workflows_started=b["workflows_started"], workflows_completed=b["workflows_completed"],
            workflows_failed=b["workflows_failed"], tokens_in=b["tokens_in"],
            tokens_out=b["tokens_out"], active_users=0,
        )
        for d, b in sorted(daily.items())
    ]

    # Document count
    doc_query: dict = {"user_id": user_id}
    if team_scope:
        doc_query["team_id"] = {"$in": team_scope_ids}
    doc_count = await SmartDocument.find(doc_query).count()

    # Recent workflows
    wf_filter: dict = {"user_id": user_id, "type": "workflow_run"}
    if team_scope:
        wf_filter["team_id"] = {"$in": team_scope_ids}
    recent_wf_events = await ActivityEvent.find(wf_filter).sort(
        "-started_at"
    ).limit(20).to_list()

    recent_workflows = []
    for ev in recent_wf_events:
        duration = None
        if ev.started_at and ev.finished_at:
            duration = int((ev.finished_at - ev.started_at).total_seconds() * 1000)
        recent_workflows.append(WorkflowEventItem(
            id=str(ev.id), status=ev.status, title=ev.title,
            user_id=ev.user_id, user_name=target_user.name,
            user_email=target_user.email,
            team_id=ev.team_id, started_at=ev.started_at,
            finished_at=ev.finished_at, duration_ms=duration,
            tokens_in=ev.tokens_input or 0, tokens_out=ev.tokens_output or 0,
            steps_completed=ev.steps_completed or 0,
            steps_total=ev.steps_total or 0, error=ev.error,
        ))

    return UserDetailResponse(
        user_id=user_id, name=target_user.name, email=target_user.email,
        is_admin=target_user.is_admin if show_platform_role_flags else False,
        is_staff=(
            getattr(target_user, "is_staff", False)
            if show_platform_role_flags
            else False
        ),
        is_examiner=(
            getattr(target_user, "is_examiner", False)
            if show_platform_role_flags
            else False
        ),
        email_unverified=(
            show_platform_role_flags and _email_unverified(target_user)
        ),
        tokens_in=tokens_in, tokens_out=tokens_out,
        workflows_started=workflows_started,
        workflows_completed=workflows_completed,
        workflows_failed=workflows_failed,
        conversations=conversations,
        document_count=doc_count,
        timeseries=timeseries,
        previous_period=previous_period,
        recent_workflows=recent_workflows,
    )


# ---------------------------------------------------------------------------
# 3d. GET /users/{user_id}/history  - Full per-user activity timeline
# ---------------------------------------------------------------------------

# Max rows pulled from each store before merging. A single user's audit +
# activity rows within any reasonable window stay well under this; if either
# store hits the cap we flag `capped` so the UI can prompt a narrower range
# rather than silently dropping older events.
HISTORY_FETCH_CAP = 1000


class UserHistoryItem(BaseModel):
    timestamp: Optional[datetime.datetime] = None
    source: str  # "audit" | "activity"
    action: str  # audit: e.g. "user.login"; activity: e.g. "workflow_run"
    title: Optional[str] = None
    resource_type: Optional[str] = None
    resource_id: Optional[str] = None
    status: Optional[str] = None  # activity status; None for audit rows
    ip_address: Optional[str] = None
    detail: dict = {}


class UserHistoryResponse(BaseModel):
    items: list[UserHistoryItem]
    total: int
    capped: bool


@router.get("/users/{user_id}/history", response_model=UserHistoryResponse)
async def user_history(
    user_id: str,
    days: int = Query(default=90, ge=1, le=MAX_ANALYTICS_DAYS),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> UserHistoryResponse:
    """Full chronological activity history for a single user.

    Merges the immutable audit trail (``AuditLog``, who-did-what) with feature
    telemetry (``ActivityEvent``, conversations/searches/workflow runs) into one
    reverse-chronological feed. Super-admin only, for leadership auditing.
    """
    await _require_superadmin(user)

    target_user = await User.find_one(User.user_id == user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    cutoff = datetime.datetime.utcnow() - datetime.timedelta(days=days)

    # Immutable audit trail (who-did-what), filtered to this actor.
    audit_entries, _ = await audit_service.query_audit_log(
        actor_user_id=user_id,
        start_time=cutoff,
        skip=0,
        limit=HISTORY_FETCH_CAP,
    )

    # Feature telemetry for this user.
    activity_events = (
        await ActivityEvent.find(
            {"user_id": user_id, "started_at": {"$gte": cutoff}}
        )
        .sort("-started_at")
        .limit(HISTORY_FETCH_CAP)
        .to_list()
    )

    capped = (
        len(audit_entries) >= HISTORY_FETCH_CAP
        or len(activity_events) >= HISTORY_FETCH_CAP
    )
    if capped:
        logger.warning(
            "user_history hit fetch cap for user_id=%s (audit=%d activity=%d, days=%d)",
            user_id,
            len(audit_entries),
            len(activity_events),
            days,
        )

    items: list[UserHistoryItem] = []
    for e in audit_entries:
        items.append(
            UserHistoryItem(
                timestamp=e.timestamp,
                source="audit",
                action=e.action,
                title=e.resource_name,
                resource_type=e.resource_type,
                resource_id=e.resource_id,
                status=None,
                ip_address=e.ip_address,
                detail=e.detail or {},
            )
        )
    for ev in activity_events:
        items.append(
            UserHistoryItem(
                timestamp=ev.started_at,
                source="activity",
                action=ev.type,
                title=ev.title,
                resource_type=ev.type,
                resource_id=str(ev.id),
                status=ev.status,
                ip_address=None,
                detail={
                    "tokens_input": ev.tokens_input or 0,
                    "tokens_output": ev.tokens_output or 0,
                    "steps_completed": ev.steps_completed or 0,
                    "steps_total": ev.steps_total or 0,
                    "error": ev.error,
                },
            )
        )

    # Newest first; rows with no timestamp sort to the end.
    items.sort(
        key=lambda r: r.timestamp or datetime.datetime.min,
        reverse=True,
    )
    total = len(items)
    page = items[skip : skip + limit]

    return UserHistoryResponse(items=page, total=total, capped=capped)


# ---------------------------------------------------------------------------
# 3c. PUT /users/{user_id}/roles  - Update platform roles
# ---------------------------------------------------------------------------


class UpdateRolesRequest(BaseModel):
    is_admin: Optional[bool] = None
    is_staff: Optional[bool] = None
    is_examiner: Optional[bool] = None


@router.put("/users/{user_id}/roles", response_model=None)
async def update_user_roles(
    user_id: str,
    body: UpdateRolesRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    target = await User.find_one(User.user_id == user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    if body.is_admin is not None:
        target.is_admin = body.is_admin
    if body.is_staff is not None:
        target.is_staff = body.is_staff
    if body.is_examiner is not None:
        target.is_examiner = body.is_examiner
    await target.save()

    await _audit(
        user, "update_user_roles",
        f"Updated roles for {user_id}: admin={target.is_admin}, staff={target.is_staff}, examiner={target.is_examiner}",
    )

    return {"ok": True}


@router.post("/users/{user_id}/verify-email", response_model=None)
async def mark_user_email_verified(
    user_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Confirm a trial user's address on their behalf.

    The confirmation email is the only thing that switches AI features on for
    a self-registered account, so when it never arrives the user has no way
    forward. An admin (or staff, who run the trial programme) who knows the
    person can vouch for the address here instead. It is a vouch: the account
    is then treated as owning that address everywhere, not only for AI.
    """
    await _require_admin(user)

    target = await User.find_one(User.user_id == user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Only where it unblocks something: a trial account waiting on its
    # confirmation. ``email_verified`` is also what proves an account owns its
    # address (links shared with named people rely on it), so it is not handed
    # out to accounts that aren't held back by it.
    if not target.is_demo_user:
        raise HTTPException(
            status_code=400,
            detail="Only a trial account waiting on its confirmation email can be marked as verified here.",
        )

    if not target.email_verified:
        target.email_verified = True
        await target.save()
        await _audit(
            user, "verify_user_email",
            f"Marked the email address for {user_id} as verified",
        )

    return {"ok": True, "email_unverified": False}


# ---------------------------------------------------------------------------
# 4. GET /workflows  - Paginated workflow events
# ---------------------------------------------------------------------------

@router.get("/workflows", response_model=PaginatedWorkflowResponse)
async def workflow_events(
    status: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    started_after: Optional[datetime.datetime] = None,
    started_before: Optional[datetime.datetime] = None,
) -> PaginatedWorkflowResponse:
    _, team_scope = await _require_admin_or_team_admin(user)

    def utc(value: datetime.datetime) -> datetime.datetime:
        return value.replace(tzinfo=datetime.timezone.utc) if value.tzinfo is None else value.astimezone(datetime.timezone.utc)
    if started_after is not None:
        started_after = utc(started_after)
    if started_before is not None:
        started_before = utc(started_before)
    if started_after and started_before and started_after >= started_before:
        raise HTTPException(status_code=422, detail="Start must be before end of the workflow window.")
    period = {}
    if started_after:
        period["$gte"] = started_after
    if started_before:
        period["$lt"] = started_before
    query_filter: dict = {"type": "workflow_run"}
    if period:
        query_filter["started_at"] = period
    if team_scope:
        _, team_scope_ids = await _resolve_team_scope(team_scope)
        query_filter["team_id"] = {"$in": team_scope_ids}
    if status:
        query_filter["status"] = status
    if search:
        query_filter["title"] = {"$regex": re.escape(search), "$options": "i"}

    total = await ActivityEvent.find(query_filter).count()
    pages = max(1, math.ceil(total / per_page))
    skip = (page - 1) * per_page

    events = await ActivityEvent.find(query_filter).sort(
        "-started_at", "_id"
    ).skip(skip).limit(per_page).to_list()

    # Resolve user and team names
    user_ids = list({ev.user_id for ev in events})
    team_ids = list({ev.team_id for ev in events if ev.team_id})
    all_users = await User.find({"user_id": {"$in": user_ids}}).to_list() if user_ids else []
    user_map = {u.user_id: u for u in all_users}
    object_id_team_ids = [BsonObjectId(t) for t in team_ids if len(t) == 24]
    uuid_team_ids = [t for t in team_ids if len(t) != 24]
    team_map: dict[str, Team] = {}
    if object_id_team_ids or uuid_team_ids:
        team_query: dict[str, list[dict]] = {"$or": []}
        if object_id_team_ids:
            team_query["$or"].append({"_id": {"$in": object_id_team_ids}})
        if uuid_team_ids:
            team_query["$or"].append({"uuid": {"$in": uuid_team_ids}})
        all_teams = await Team.find(team_query).to_list()
        for team in all_teams:
            team_map[str(team.id)] = team
            if getattr(team, "uuid", None):
                team_map[team.uuid] = team

    items: list[WorkflowEventItem] = []
    for ev in events:
        duration = None
        if ev.started_at and ev.finished_at:
            duration = int((ev.finished_at - ev.started_at).total_seconds() * 1000)
        u = user_map.get(ev.user_id)
        t = team_map.get(ev.team_id) if ev.team_id else None
        items.append(
            WorkflowEventItem(
                id=str(ev.id),
                status=ev.status,
                title=ev.title,
                user_id=ev.user_id,
                user_name=u.name if u else None,
                user_email=u.email if u else None,
                team_id=ev.team_id,
                team_name=t.name if t else None,
                started_at=ev.started_at,
                finished_at=ev.finished_at,
                duration_ms=duration,
                tokens_in=ev.tokens_input or 0,
                tokens_out=ev.tokens_output or 0,
                steps_completed=ev.steps_completed or 0,
                steps_total=ev.steps_total or 0,
                error=ev.error,
            )
        )

    # Compute summary stats across all matching workflows (not just this page)
    summary_filter: dict = {"type": "workflow_run"}
    if period:
        summary_filter["started_at"] = period
    if team_scope:
        _, team_scope_ids = await _resolve_team_scope(team_scope)
        summary_filter["team_id"] = {"$in": team_scope_ids}
    if search:
        summary_filter["title"] = {"$regex": re.escape(search), "$options": "i"}
    all_wf_events = await ActivityEvent.find(summary_filter).to_list()
    completed_count = sum(1 for e in all_wf_events if e.status == "completed")
    failed_count = sum(1 for e in all_wf_events if e.status == "failed")
    running_count = sum(1 for e in all_wf_events if e.status in ("running", "queued"))
    total_wf = len(all_wf_events)
    durations = []
    total_tokens = 0
    for e in all_wf_events:
        total_tokens += (e.tokens_input or 0) + (e.tokens_output or 0)
        if e.started_at and e.finished_at:
            durations.append(int((e.finished_at - e.started_at).total_seconds() * 1000))
    avg_dur = sum(durations) / len(durations) if durations else None
    success_rate = (completed_count / total_wf * 100) if total_wf > 0 else 0.0

    summary = WorkflowSummaryStats(
        total=total_wf,
        completed=completed_count,
        failed=failed_count,
        running=running_count,
        success_rate=round(success_rate, 1),
        avg_duration_ms=avg_dur,
        total_tokens=total_tokens,
    )

    return PaginatedWorkflowResponse(
        items=items,
        total=total,
        page=page,
        pages=pages,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# 5. GET /config  - Full system config
# ---------------------------------------------------------------------------

@router.get("/config", response_model=None)
async def get_config(
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    return {
        "extraction_config": cfg.get_extraction_config(),
        "quality_config": cfg.get_quality_config(),
        "auth_methods": cfg.auth_methods,
        "oauth_providers": _sanitize_providers(cfg.oauth_providers),
        "available_models": _sanitize_models(cfg.available_models),
        "default_model": cfg.default_model or "",
        "long_document_model": getattr(cfg, "long_document_model", "") or "",
        "validation_judge_model": getattr(cfg, "validation_judge_model", "") or "",
        "ocr_endpoint": cfg.ocr_endpoint,
        "ocr_api_key": "***" if decrypt_value(cfg.ocr_api_key) else "",
        "web_search_endpoint": cfg.web_search_endpoint,
        "web_search_api_key": "***" if decrypt_value(cfg.web_search_api_key) else "",
        "web_search_provider": cfg.web_search_provider,
        "ocr_provider": cfg.ocr_provider or "raw",
        "ocr_options": cfg.ocr_options or {},
        "ocr_async": bool(cfg.ocr_async),
        "ocr_timeout_seconds": cfg.ocr_timeout_seconds or 120,
        "llm_endpoint": cfg.llm_endpoint,
        "highlight_color": cfg.highlight_color,
        "ui_radius": cfg.ui_radius,
        "default_team_id": cfg.default_team_id or "",
        "support_contacts": cfg.support_contacts,
        "compliance_config": cfg.get_compliance_config(),
        "retention_config": cfg.get_retention_config(),
        "outbound_url_allowed_hosts": list(getattr(cfg, "outbound_url_allowed_hosts", None) or []),
        # Read-only: what the operator allowed via env, shown beside the
        # editable list so an admin can see the whole effective policy.
        "outbound_url_env_allowed_hosts": sorted(url_validation.env_allowed_hosts()),
        "browser_allowed_domains": list(getattr(cfg, "browser_allowed_domains", None) or []),
        "evaluation_link_hosts": list(getattr(cfg, "evaluation_link_hosts", None) or []),
        "external_evaluations_off": bool(getattr(cfg, "external_evaluations_off", False)),
    }


# ---------------------------------------------------------------------------
# 6. PUT /config  - Update system config
# ---------------------------------------------------------------------------

@router.put("/config", response_model=None)
async def update_config(
    body: ConfigUpdateRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()

    if body.extraction_config is not None:
        cfg.extraction_config = body.extraction_config
    if body.quality_config is not None:
        cfg.quality_config = body.quality_config
    if body.compliance_config is not None:
        cfg.compliance_config = body.compliance_config
    if body.retention_config is not None:
        cfg.retention_config = body.retention_config
    if body.ocr_endpoint is not None:
        cfg.ocr_endpoint = body.ocr_endpoint
    if body.ocr_api_key is not None and body.ocr_api_key != "***":
        cfg.ocr_api_key = encrypt_value(body.ocr_api_key)
    if body.web_search_endpoint is not None:
        cfg.web_search_endpoint = body.web_search_endpoint
    if body.web_search_api_key is not None and body.web_search_api_key != "***":
        cfg.web_search_api_key = encrypt_value(body.web_search_api_key)
    if body.web_search_provider is not None:
        from app.services.web_search_service import PROVIDERS as WEB_SEARCH_PROVIDERS

        provider = body.web_search_provider.strip().lower()
        # Saved unchecked, a provider the service can't call (the README once
        # listed "serper") broke every search with "Unknown web search provider".
        if provider and provider not in WEB_SEARCH_PROVIDERS:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown web search provider {body.web_search_provider!r}. "
                f"Use one of: {', '.join(WEB_SEARCH_PROVIDERS)}.",
            )
        cfg.web_search_provider = provider
    if body.ocr_provider is not None:
        if body.ocr_provider not in ocr_client.OCR_PROVIDERS:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown OCR provider '{body.ocr_provider}'. "
                       f"Supported: {', '.join(ocr_client.OCR_PROVIDERS)}",
            )
        cfg.ocr_provider = body.ocr_provider
    if body.ocr_options is not None:
        # Reject unencodable options here rather than letting them surface as a
        # 422 on every upload, hours after the config change that caused them.
        try:
            cfg.ocr_options = ocr_client.validate_docling_options(body.ocr_options)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    if body.ocr_async is not None:
        cfg.ocr_async = body.ocr_async
    if body.ocr_timeout_seconds is not None:
        if not 10 <= body.ocr_timeout_seconds <= 3600:
            raise HTTPException(
                status_code=400,
                detail="OCR timeout must be between 10 and 3600 seconds",
            )
        cfg.ocr_timeout_seconds = body.ocr_timeout_seconds
    if body.llm_endpoint is not None:
        cfg.llm_endpoint = body.llm_endpoint
    if body.default_team_id is not None:
        cfg.default_team_id = body.default_team_id or None
    if body.support_contacts is not None:
        cfg.support_contacts = body.support_contacts
    hosts_audit: dict | None = None
    if body.outbound_url_allowed_hosts is not None:
        # Each entry is one deliberate exemption from the SSRF block, so a
        # malformed one is a 400 naming it, not a silent trim: an exemption
        # that never matches would leave the admin as blocked as before,
        # with no clue why.
        try:
            hosts = _normalize_allowed_hosts(body.outbound_url_allowed_hosts)
        except url_validation.InvalidAllowedHost as e:
            raise HTTPException(status_code=400, detail=f"Allowed private hosts: {e}")
        if hosts != list(cfg.outbound_url_allowed_hosts or []):
            hosts_audit = {"before": list(cfg.outbound_url_allowed_hosts or []), "after": hosts}
        cfg.outbound_url_allowed_hosts = hosts
    browser_audit: dict | None = None
    if body.browser_allowed_domains is not None:
        from app.services import browser_policy

        # A line that is not a bare domain would never match, leaving the
        # admin with a list that blocks the site they meant to allow.
        try:
            domains = browser_policy.normalize_domains(body.browser_allowed_domains)
        except url_validation.InvalidAllowedHost as e:
            raise HTTPException(status_code=400, detail=f"Browser allowed sites: {e}")
        if domains != list(getattr(cfg, "browser_allowed_domains", None) or []):
            browser_audit = {"before": list(getattr(cfg, "browser_allowed_domains", None) or []), "after": domains}
        cfg.browser_allowed_domains = domains
    evaluations_audit: dict | None = None
    if body.evaluation_link_hosts is not None:
        from app.services import browser_policy

        try:
            link_hosts = browser_policy.normalize_domains(body.evaluation_link_hosts)
        except url_validation.InvalidAllowedHost as e:
            raise HTTPException(status_code=400, detail=f"Evaluation sites: {e}")
        if link_hosts != list(getattr(cfg, "evaluation_link_hosts", None) or []):
            evaluations_audit = {"before": list(getattr(cfg, "evaluation_link_hosts", None) or []), "after": link_hosts}
        cfg.evaluation_link_hosts = link_hosts
    if body.external_evaluations_off is not None:
        cfg.external_evaluations_off = body.external_evaluations_off

    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    clear_agent_caches()
    await _audit(user, "update_config", "Updated system configuration")
    if hosts_audit is not None:
        # Its own entry: this widens what the server will fetch on a
        # workflow author's behalf, so it must be findable in the audit log
        # by name rather than buried in a generic config update.
        await _audit(
            user, "update_outbound_allowed_hosts",
            "Changed the private-address hosts outbound requests may reach: "
            f"{', '.join(hosts_audit['after']) or '(none)'}",
            hosts_audit,
        )
    if evaluations_audit is not None:
        # Its own entry: these are the sites whose links people are shown as
        # somewhere to read how a workflow was evaluated.
        await _audit(
            user, "update_evaluation_link_hosts",
            "Changed the sites whose evaluation links are shown: "
            f"{', '.join(evaluations_audit['after']) or '(none)'}",
            evaluations_audit,
        )
    if browser_audit is not None:
        await _audit(
            user, "update_browser_allowed_domains",
            "Changed the sites chat's browser tools may use: "
            f"{', '.join(browser_audit['after']) or '(any site the person allows)'}",
            browser_audit,
        )

    return {"status": "ok"}


def _normalize_allowed_hosts(entries: list[str]) -> list[str]:
    """Canonicalise and de-duplicate, preserving the admin's order."""
    out: list[str] = []
    for entry in entries:
        if not (entry or "").strip():
            continue  # a blank line in the textarea is not an error
        host = url_validation.normalize_allowed_host(entry)
        if host not in out:
            out.append(host)
    return out


# ---------------------------------------------------------------------------
# Anonymous telemetry opt-in (installation-wide; global admin only)
# ---------------------------------------------------------------------------


class TelemetryOptInRequest(BaseModel):
    enabled: bool
    organization: Optional[str] = None
    contact_email: Optional[str] = None


def _telemetry_status(cfg: SystemConfig, settings: Settings) -> dict:
    """Resolve the effective opt-in state for the admin UI.

    Mirrors telemetry_service.resolve_runtime_config: a DB decision is
    authoritative once made, else the env default governs. The banner shows only
    when telemetry is off, no in-app decision exists, AND the installer never
    already asked (settings.telemetry_prompted)."""
    tele = cfg.get_telemetry_config()
    decided = bool(tele.get("decided"))
    effective = bool(tele.get("enabled")) if decided else settings.telemetry_enabled
    return {
        "effective_enabled": effective,
        "decided": decided,
        "organization": tele.get("organization", ""),
        "show_banner": (not effective) and (not decided) and (not settings.telemetry_prompted),
    }


@router.get("/telemetry/optin", response_model=None)
async def get_telemetry_optin(
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    await _require_superadmin(user)
    cfg = await SystemConfig.get_config()
    return _telemetry_status(cfg, settings)


@router.post("/telemetry/optin", response_model=None)
async def set_telemetry_optin(
    body: TelemetryOptInRequest,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    await _require_superadmin(user)
    cfg = await SystemConfig.get_config()
    tele = cfg.get_telemetry_config()
    tele["decided"] = True
    tele["enabled"] = bool(body.enabled)
    if body.organization is not None:
        tele["organization"] = body.organization.strip()
    if body.contact_email is not None:
        tele["contact_email"] = body.contact_email.strip()
    cfg.telemetry_config = tele
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(
        user,
        "update_telemetry_optin",
        f"Anonymous telemetry {'enabled' if body.enabled else 'disabled'}",
    )
    return _telemetry_status(cfg, settings)


# ---------------------------------------------------------------------------
# 7. POST /config/models  - Add a model
# ---------------------------------------------------------------------------

@router.post("/config/models", response_model=None)
async def add_model(
    body: ModelAddRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    try:
        ensure_model_identity_available(
            name=body.name, tag=body.tag, models=cfg.available_models,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))

    was_empty = len(cfg.available_models) == 0
    cfg.available_models.append(
        {
            "id": str(uuid.uuid4()),
            "name": body.name,
            "tag": body.tag,
            "external": body.external,
            "thinking": body.thinking,
            "endpoint": body.endpoint or "",
            "api_protocol": body.api_protocol or "",
            "api_key": encrypt_value(body.api_key or ""),
            "speed": body.speed or "",
            "tier": body.tier or "",
            "privacy": body.privacy or "",
            "supports_structured": body.supports_structured,
            "multimodal": body.multimodal,
            "supports_pdf": body.supports_pdf,
            "context_window": body.context_window if body.context_window and body.context_window > 0 else None,
            "context_window_source": (
                (body.context_window_source or "entered")
                if body.context_window and body.context_window > 0 else None
            ),
            "request_timeout_seconds": body.request_timeout_seconds,
            "response_reserve_tokens": body.response_reserve_tokens,
            "temperature": body.temperature,
            "cost_per_1m_input": body.cost_per_1m_input,
            "cost_per_1m_output": body.cost_per_1m_output,
        }
    )
    # First-run convenience: the very first model an admin connects becomes the
    # system default, so a fresh install goes straight to "ready" instead of
    # immediately raising a second "no default model is set" setup blocker.
    if was_empty and not cfg.default_model:
        cfg.default_model = body.name
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    clear_agent_caches()
    await _audit(user, "add_model", f"Added model: {body.name} ({body.tag})")

    return {"status": "ok", "models": _sanitize_models(cfg.available_models), "default_model": cfg.default_model or ""}


# ---------------------------------------------------------------------------
# 7b. PUT /config/models/default  - Set (or clear) the system default model
# ---------------------------------------------------------------------------
# Defined before PUT /config/models/{model_id} so this literal path wins over
# the parameterized route (FastAPI matches by registration order).

class DefaultModelRequest(BaseModel):
    name: str = ""


@router.put("/config/models/long-document", response_model=None)
async def set_long_document_model(
    body: DefaultModelRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Nominate the model to use when a request won't fit the chosen one.

    Explicit rather than "pick the biggest window": this is the only place the
    product chooses a model on the user's behalf, and an unattended choice
    could route a confidential document to an external provider.
    """
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    name = (body.name or "").strip()

    if name:
        match = next(
            (m for m in cfg.available_models if isinstance(m, dict) and m.get("name") == name),
            None,
        )
        if not match:
            raise HTTPException(status_code=404, detail=f"Model '{name}' is not configured")

    cfg.long_document_model = name
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    clear_agent_caches()
    await _audit(user, "set_long_document_model",
                 f"Long-document model: {name or '(cleared)'}")

    return {"status": "ok", "long_document_model": cfg.long_document_model or ""}


@router.put("/config/models/validation-judge", response_model=None)
async def set_validation_judge_model(
    body: DefaultModelRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Choose the model that grades every validation run. Empty = the default.

    One grader for everyone, so a score is comparable with the last one; it
    used to follow the chat model of whoever pressed Run.
    """
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    name = (body.name or "").strip()

    if name:
        match = next(
            (m for m in cfg.available_models if isinstance(m, dict) and m.get("name") == name),
            None,
        )
        if not match:
            raise HTTPException(status_code=404, detail=f"Model '{name}' is not configured")

    cfg.validation_judge_model = name
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(user, "set_validation_judge_model",
                 f"Validation grader: {name or '(system default)'}")

    return {"status": "ok", "validation_judge_model": cfg.validation_judge_model or ""}


@router.put("/config/models/default", response_model=None)
async def set_default_model(
    body: DefaultModelRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    name = (body.name or "").strip()

    if name:
        match = next(
            (m for m in cfg.available_models if isinstance(m, dict) and m.get("name") == name),
            None,
        )
        if not match:
            raise HTTPException(status_code=404, detail=f"Model '{name}' is not configured")

    cfg.default_model = name
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    clear_agent_caches()
    await _audit(user, "set_default_model", f"Default model: {name or '(cleared)'}")

    return {"status": "ok", "default_model": cfg.default_model or ""}


# ---------------------------------------------------------------------------
# 7c. PUT /config/models/{model_id}  - Update an existing model
# ---------------------------------------------------------------------------

@router.put("/config/models/{model_id}", response_model=None)
async def update_model(
    model_id: str,
    body: ModelAddRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    index = _find_by_id(cfg.available_models, model_id)
    if index == -1:
        raise HTTPException(status_code=404, detail="Model not found")

    try:
        ensure_model_identity_available(
            name=body.name, tag=body.tag, models=cfg.available_models,
            exclude_index=index,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))

    # If the client sends '***', preserve the existing (encrypted) key
    new_api_key = body.api_key or ""
    if new_api_key == "***":
        new_api_key = cfg.available_models[index].get("api_key", "")
    else:
        new_api_key = encrypt_value(new_api_key)

    prev_name = cfg.available_models[index].get("name", "")
    # MERGE onto the stored entry, and only for fields the client actually
    # sent. A whole-dict assignment destroyed every key this form does not
    # manage — including the three the context budget reads (tokenizer_path,
    # tokenizer_cache_root, token_safety_margin), so editing a model's
    # display tier silently reset how its tokens are counted back to the
    # guessed 1.5× margin (#817).
    #
    # `model_fields_set` is what makes this total rather than a fixed
    # allowlist: a field the form omits keeps its stored value instead of
    # being overwritten with the schema default. That matters today for
    # cost_per_1m_input/cost_per_1m_output — declared on the request but
    # never sent by ModelEditor, so writing them unconditionally reset
    # out-of-band cost rates to None and silently dropped KB Autovalidate's
    # dollar estimates back to tokens-only. Sending a field explicitly as
    # null still clears it, which is the behaviour a form control needs.
    sent = body.model_fields_set
    merged = dict(cfg.available_models[index])
    merged.update({
        "id": model_id,
        "name": body.name,
        "tag": body.tag,
        "api_key": new_api_key,
    })
    _blank_to_empty = {"endpoint", "api_protocol", "speed", "tier", "privacy"}
    for field in (
        "external", "thinking", "endpoint", "api_protocol", "speed", "tier",
        "privacy", "supports_structured", "multimodal", "supports_pdf",
        "context_window", "context_window_source", "request_timeout_seconds", "response_reserve_tokens",
        "temperature", "cost_per_1m_input", "cost_per_1m_output",
    ):
        if field not in sent:
            continue
        value = getattr(body, field)
        merged[field] = (value or "") if field in _blank_to_empty else value
    # A window sent without saying where it came from was typed by an admin.
    if "context_window" in sent:
        if not (isinstance(merged.get("context_window"), int) and merged["context_window"] > 0):
            merged["context_window"] = None
            merged["context_window_source"] = None
        elif "context_window_source" not in sent or not merged.get("context_window_source"):
            merged["context_window_source"] = "entered"
    cfg.available_models[index] = merged
    # Keep default_model pointer stable when the default is renamed.
    if cfg.default_model and cfg.default_model == prev_name and body.name != prev_name:
        cfg.default_model = body.name
    # Same for the grader: a rename must not silently change who grades.
    if getattr(cfg, "validation_judge_model", "") == prev_name and prev_name and body.name != prev_name:
        cfg.validation_judge_model = body.name
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    clear_agent_caches()
    await _audit(user, "update_model", f"Updated model {model_id}: {body.tag}")

    return {"status": "ok", "models": _sanitize_models(cfg.available_models), "default_model": cfg.default_model or ""}


# ---------------------------------------------------------------------------
# 8. DELETE /config/models/{model_id}  - Remove a model by id
# ---------------------------------------------------------------------------

@router.delete("/config/models/{model_id}", response_model=None)
async def delete_model(
    model_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    index = _find_by_id(cfg.available_models, model_id)
    if index == -1:
        raise HTTPException(status_code=404, detail="Model not found")

    removed = cfg.available_models.pop(index)
    # Clear default_model if we just deleted it.
    if cfg.default_model and cfg.default_model == removed.get("name", ""):
        cfg.default_model = ""
    # A deleted grader hands grading back to the default model.
    if getattr(cfg, "validation_judge_model", "") and cfg.validation_judge_model == removed.get("name", ""):
        cfg.validation_judge_model = ""
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    clear_agent_caches()
    await _audit(user, "delete_model", f"Deleted model {model_id}: {removed.get('tag', '?')}")

    return {"status": "ok", "removed": removed, "models": cfg.available_models, "default_model": cfg.default_model or ""}


# ---------------------------------------------------------------------------
# 9. POST /config/auth/providers  - Add OAuth provider
# ---------------------------------------------------------------------------

def _validate_provider_request(body: OAuthProviderRequest) -> None:
    """Enforce the fields each provider type needs before persisting."""
    if body.provider == "saml":
        missing = [
            f for f in ("idp_entity_id", "idp_sso_url", "idp_x509_cert")
            if not (getattr(body, f) or "").strip()
        ]
        if missing:
            raise HTTPException(
                status_code=400,
                detail=f"SAML provider requires: {', '.join(missing)}",
            )
    elif not body.client_id.strip():
        raise HTTPException(status_code=400, detail="client_id is required")


@router.post("/config/auth/providers", response_model=None)
async def add_oauth_provider(
    body: OAuthProviderRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)
    _validate_provider_request(body)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    provider_dict = body.model_dump(exclude_none=True)
    provider_dict["id"] = str(uuid.uuid4())
    provider_dict["enabled"] = True
    if provider_dict.get("client_secret"):
        provider_dict["client_secret"] = encrypt_value(provider_dict["client_secret"])
    cfg.oauth_providers.append(provider_dict)
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(user, "add_oauth_provider", f"Added OAuth provider: {body.provider}")

    return {"status": "ok", "providers": _sanitize_providers(cfg.oauth_providers)}


class SamlMetadataRequest(BaseModel):
    metadata_url: Optional[str] = None
    metadata_xml: Optional[str] = None


@router.post("/config/auth/saml/parse-metadata", response_model=None)
async def parse_saml_metadata(
    body: SamlMetadataRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Extract idp_entity_id / idp_sso_url / idp_x509_cert from an IdP's SAML
    metadata (fetched from a URL or pasted XML) so the admin can auto-fill the
    SAML provider form instead of copying each field by hand.

    Superadmin-only. The URL is fetched server-side; keep it restricted to
    trusted admins (the same people who can already configure SSO).
    """
    await _require_superadmin(user)
    from onelogin.saml2.idp_metadata_parser import OneLogin_Saml2_IdPMetadataParser

    try:
        if body.metadata_url:
            data = OneLogin_Saml2_IdPMetadataParser.parse_remote(
                body.metadata_url, validate_cert=False, timeout=10
            )
        elif body.metadata_xml:
            data = OneLogin_Saml2_IdPMetadataParser.parse(body.metadata_xml)
        else:
            raise HTTPException(
                status_code=400, detail="Provide a metadata URL or XML."
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not read IdP metadata: {e}")

    idp = data.get("idp", {}) if isinstance(data, dict) else {}

    # The parser flattens to "x509cert" only when one cert serves both
    # signing and encryption. IdPs that publish distinct certs (standard for
    # Shibboleth) come back as x509certMulti instead — take the signing certs
    # from there. Multiple signing certs mean a key rollover is in progress;
    # the first is used and the rest are surfaced so the admin can swap if
    # logins fail against the newer key.
    signing_certs = [c for c in [idp.get("x509cert", "")] if c]
    if not signing_certs:
        signing_certs = (idp.get("x509certMulti") or {}).get("signing") or []

    result = {
        "idp_entity_id": idp.get("entityId", ""),
        "idp_sso_url": (idp.get("singleSignOnService") or {}).get("url", ""),
        "idp_x509_cert": signing_certs[0] if signing_certs else "",
    }
    if not all(result.values()):
        missing = [
            label
            for key, label in [
                ("idp_entity_id", "entityID"),
                ("idp_sso_url", "HTTP-Redirect SSO URL"),
                ("idp_x509_cert", "signing certificate"),
            ]
            if not result[key]
        ]
        raise HTTPException(
            status_code=422,
            detail=f"Metadata is missing: {', '.join(missing)}.",
        )
    if len(signing_certs) > 1:
        result["idp_x509_cert_alternates"] = signing_certs[1:]
    return result


# ---------------------------------------------------------------------------
# 10. PUT /config/auth/providers/{provider_id}  - Update OAuth provider
# ---------------------------------------------------------------------------

@router.put("/config/auth/providers/{provider_id}", response_model=None)
async def update_oauth_provider(
    provider_id: str,
    body: OAuthProviderRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)
    _validate_provider_request(body)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    index = _find_by_id(cfg.oauth_providers, provider_id)
    if index == -1:
        raise HTTPException(status_code=404, detail="Provider not found")

    provider_dict = body.model_dump(exclude_none=True)
    provider_dict["id"] = provider_id
    # If the client sends '***', preserve the existing (encrypted) secret
    if provider_dict.get("client_secret") == "***":
        provider_dict["client_secret"] = cfg.oauth_providers[index].get("client_secret", "")
    elif provider_dict.get("client_secret"):
        provider_dict["client_secret"] = encrypt_value(provider_dict["client_secret"])
    cfg.oauth_providers[index] = provider_dict
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(user, "update_oauth_provider", f"Updated OAuth provider {provider_id}: {body.provider}")

    return {"status": "ok", "providers": _sanitize_providers(cfg.oauth_providers)}


# ---------------------------------------------------------------------------
# 11. DELETE /config/auth/providers/{provider_id}  - Remove OAuth provider
# ---------------------------------------------------------------------------

@router.delete("/config/auth/providers/{provider_id}", response_model=None)
async def delete_oauth_provider(
    provider_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    index = _find_by_id(cfg.oauth_providers, provider_id)
    if index == -1:
        raise HTTPException(status_code=404, detail="Provider not found")

    removed = cfg.oauth_providers.pop(index)
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(user, "delete_oauth_provider", f"Deleted OAuth provider {provider_id}: {removed.get('provider', '?')}")

    return {"status": "ok", "removed": removed, "providers": cfg.oauth_providers}


# ---------------------------------------------------------------------------
# 12. PUT /config/auth/methods  - Update auth methods
# ---------------------------------------------------------------------------

@router.put("/config/auth/methods", response_model=None)
async def update_auth_methods(
    body: AuthMethodsRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)

    if not body.methods:
        raise HTTPException(
            status_code=400,
            detail="At least one auth method must remain enabled.",
        )

    cfg = await SystemConfig.get_config()
    cfg.auth_methods = list(body.methods)
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(user, "update_auth_methods", f"Updated auth methods: {body.methods}")

    return {"status": "ok", "auth_methods": cfg.auth_methods}


# ---------------------------------------------------------------------------
# 12b. GET/PUT /config/compliance  - Document compliance check config
# ---------------------------------------------------------------------------


@router.get("/config/compliance", response_model=None)
async def get_compliance_config(
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)
    cfg = await SystemConfig.get_config()
    return cfg.get_compliance_config()


@router.put("/config/compliance", response_model=None)
async def update_compliance_config(
    body: dict,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_superadmin(user)
    cfg = await SystemConfig.get_config()
    current = cfg.get_compliance_config()

    if "enabled" in body:
        current["enabled"] = bool(body["enabled"])
    if "check_on_upload" in body:
        current["check_on_upload"] = bool(body["check_on_upload"])
    if "rules" in body:
        current["rules"] = str(body["rules"] or "")
    proposed = {**current, **{key: body[key] for key in ("chunk_size", "chunk_overlap") if key in body}}
    try:
        validate_compliance_config(proposed)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    current = proposed

    cfg.compliance_config = current
    cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
    cfg.updated_by = user.user_id
    await cfg.save()
    await _audit(
        user,
        "update_compliance_config",
        f"Updated compliance configuration (enabled={current.get('enabled')})",
    )

    return cfg.get_compliance_config()


# ---------------------------------------------------------------------------
# 13. GET /quality/summary  - Quality dashboard summary
# ---------------------------------------------------------------------------

@router.get("/quality/summary", response_model=None)
async def quality_summary(user: User = Depends(get_current_user)) -> dict[str, object]:
    await _require_admin(user)
    from app.services.quality_service import get_quality_summary
    return await get_quality_summary()


# ---------------------------------------------------------------------------
# 14. GET /quality/timeline  - Quality timeline for charts
# ---------------------------------------------------------------------------

@router.get("/quality/timeline", response_model=None)
async def quality_timeline(
    days: int = Query(default=90, ge=1, le=MAX_ANALYTICS_DAYS),
    item_kind: str | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.services.quality_service import get_quality_timeline
    return {"timeline": await get_quality_timeline(days, item_kind)}


# ---------------------------------------------------------------------------
# 15. POST /quality/regression-suite  - Run regression on all verified items
# ---------------------------------------------------------------------------

@router.get("/quality/by-model", response_model=None)
async def quality_by_model(
    days: int = Query(default=90, ge=1, le=MAX_ANALYTICS_DAYS),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Validation quality grouped by the model that executed each run."""
    await _require_admin(user)
    from app.services.quality_service import get_quality_by_model
    return {"models": await get_quality_by_model(days)}


@router.post("/quality/regression-suite", response_model=None)
async def regression_suite(
    model: str | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Start a regression sweep over all verified items as a background job.

    A catalog-wide sweep makes one or more LLM calls per test case per item —
    far beyond any request timeout — so this dispatches a Celery task and
    returns the run's uuid; poll GET /quality/regression-suite/runs/{uuid}.
    """
    await _require_admin(user)
    await _audit(user, "run_regression_suite", f"Ran regression suite (model={model})")

    from app.models.regression_suite_run import RegressionSuiteRun
    from app.tasks.quality_tasks import regression_suite_task

    suite = RegressionSuiteRun(model=model or None, user_id=user.user_id)
    await suite.insert()
    regression_suite_task.delay(suite.uuid)
    return {"run_uuid": suite.uuid, "status": suite.status}


@router.get("/quality/regression-suite/runs", response_model=None)
async def list_regression_suite_runs(
    limit: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.models.regression_suite_run import RegressionSuiteRun

    runs = await RegressionSuiteRun.find().sort("-started_at").limit(limit).to_list()
    return {"runs": [r.summary_dict() for r in runs]}


@router.get("/quality/regression-suite/runs/{run_uuid}", response_model=None)
async def get_regression_suite_run(
    run_uuid: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.models.regression_suite_run import RegressionSuiteRun

    run = await RegressionSuiteRun.find_one(RegressionSuiteRun.uuid == run_uuid)
    if not run:
        raise HTTPException(status_code=404, detail="Regression suite run not found")
    return {**run.summary_dict(), "results": run.results}


# ---------------------------------------------------------------------------
# 16. Quality Alerts (Phase 3)
# ---------------------------------------------------------------------------

@router.get("/quality/alerts", response_model=None)
async def get_quality_alerts(
    limit: int = Query(default=50, ge=1, le=200),
    acknowledged: bool = Query(default=False),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.models.quality_alert import QualityAlert

    query = QualityAlert.find(QualityAlert.acknowledged == acknowledged)
    alerts = await query.sort("-created_at").limit(limit).to_list()
    return {
        "alerts": [
            {
                "uuid": a.uuid,
                "alert_type": a.alert_type,
                "item_kind": a.item_kind,
                "item_id": a.item_id,
                "item_name": a.item_name,
                "severity": a.severity,
                "message": a.message,
                "previous_score": a.previous_score,
                "current_score": a.current_score,
                "previous_tier": a.previous_tier,
                "current_tier": a.current_tier,
                "acknowledged": a.acknowledged,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in alerts
        ]
    }


@router.get("/quality/judge-calibration", response_model=None)
async def get_judge_calibration(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Per-surface judge agreement, honest about what this deployment measured.

    The published κ floors were established against the model the project's
    weekly tier-3 job runs on. A deployment judging with a local 8B has no
    claim on that number, and inheriting it is how a quality figure becomes
    fiction. So each of this deployment's available models is reported as
    calibrated or not *for that model*, and an uncalibrated one carries no κ
    at all rather than borrowing one.

    ``drift_detectable`` says whether the regression check can fire, counted
    per model rather than over the ledger as a whole: the check never compares
    one model's κ against another's, so a ledger holding a single run each for
    three models has no baseline for any of them.
    """
    await _require_admin(user)
    from app.services import judge_contract, judge_drift

    sys_cfg = await SystemConfig.get_config()
    available = [
        name for m in ((sys_cfg.available_models if sys_cfg else None) or [])
        if isinstance(m, dict) and isinstance(name := m.get("name"), str) and name
    ]

    surfaces = []
    for surface in judge_contract.all_surfaces():
        gate = surface.calibration
        status = judge_drift.calibration_status(
            surface.name,
            available,
            published_floor=gate.min_kappa if gate else None,
        )
        status["min_accuracy"] = gate.min_accuracy if gate else None
        status["fixture_path"] = gate.fixture_path if gate else None
        surfaces.append(status)

    return {"surfaces": surfaces, "available_models": available}


@router.post("/quality/alerts/{uuid}/acknowledge", response_model=None)
async def acknowledge_alert(
    uuid: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.models.quality_alert import QualityAlert

    alert = await QualityAlert.find_one(QualityAlert.uuid == uuid)
    if not alert:
        raise HTTPException(status_code=404, detail="Alert not found")
    alert.acknowledged = True
    alert.acknowledged_by = user.user_id
    alert.acknowledged_at = datetime.datetime.now(datetime.timezone.utc)
    await alert.save()

    # Acknowledging a regression IS the review the item was waiting on, so the
    # "regression pending review" state must lift with it — otherwise the badge
    # stays flagged forever and the signal stops meaning anything.
    if alert.alert_type == "regression":
        # Regression alerts have no unacknowledged-dedup (unlike stale and
        # config_changed), so an item can carry several. Clearing the flag on
        # any one of them un-flags an item that a newer, worse, still-open
        # alert covers — and takes the recovery baseline with it.
        still_open = await QualityAlert.find_one(
            QualityAlert.alert_type == "regression",
            QualityAlert.item_kind == alert.item_kind,
            QualityAlert.item_id == alert.item_id,
            QualityAlert.acknowledged == False,  # noqa: E712
        )
        if still_open is None:
            from app.services.quality_service import clear_regression_review
            await clear_regression_review(alert.item_kind, alert.item_id)
        else:
            logger.info(
                "Not clearing regression review for %s %s — alert %s is still open",
                alert.item_kind, alert.item_id, still_open.uuid,
            )

    await _audit(user, "acknowledge_alert", f"Acknowledged quality alert: {uuid}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 17. Per-Item Quality (Phase 4)
# ---------------------------------------------------------------------------

@router.get("/quality/items", response_model=None)
async def quality_items(
    sort: str = Query(default="score"),
    order: str = Query(default="asc"),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.services.quality_service import get_quality_items
    return {"items": await get_quality_items(sort, order, limit)}


@router.get("/quality/items/{item_kind}/{item_id}", response_model=None)
async def quality_item_detail(
    item_kind: str,
    item_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.services.quality_service import get_quality_item_detail
    return await get_quality_item_detail(item_kind, item_id)


# ---------------------------------------------------------------------------
# 18. Quality Contract (Phase 6)
# ---------------------------------------------------------------------------

@router.get("/quality/contract/{item_kind}/{item_id}", response_model=None)
async def quality_contract(
    item_kind: str,
    item_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)
    from app.services.quality_service import get_quality_contract_status
    return await get_quality_contract_status(item_kind, item_id)


# ---------------------------------------------------------------------------
# 18b. GET /optimizer/activity  - Fleet-wide optimizer runs (read-only)
#
# The per-item optimizer panels only ever show one item's runs, and the user
# inbox is access-scoped to what its caller owns. Neither answers "is the
# optimizer healthy?" — which is how a ten-day run of failures stayed invisible.
# This endpoint is the operator view: every run across all three surfaces, with
# failure reasons rolled up. Read-only by construction — no apply/dismiss here,
# because acting on someone else's item is theirs to do from their inbox.
# ---------------------------------------------------------------------------

OPTIMIZER_SURFACES = ("kb", "extraction", "workflow")


def _failure_reason(run: object) -> str:
    """Group key for the failure rollup.

    Prefers the structured ``error_code`` (KB runs set one); otherwise uses a
    truncated message, since raw exception strings carry ids that would make
    every failure look unique.
    """
    code = getattr(run, "error_code", None)
    if code:
        return str(code)
    message = (getattr(run, "error_message", None) or "").strip()
    if not message:
        return "unknown"
    return message[:120]


@router.get("/optimizer/activity", response_model=None)
async def optimizer_activity(
    days: int = Query(default=14, ge=1, le=MAX_ANALYTICS_DAYS),
    surface: Optional[str] = Query(default=None, description="kb | extraction | workflow"),
    status: Optional[str] = Query(
        default=None, description="queued | running | completed | failed | cancelled",
    ),
    trigger: Optional[str] = Query(
        default=None, description="'auto' (signal/alert-triggered) or 'user'",
    ),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Every optimizer run in the window, newest first, with a health summary."""
    await _require_admin(user)

    from app.models.extraction_optimization_run import ExtractionOptimizationRun
    from app.models.kb_optimization_run import KBOptimizationRun
    from app.models.knowledge import KnowledgeBase
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    from app.routers.optimizer_inbox import (
        extraction_run_is_live,
        kb_run_is_live,
        workflow_run_is_live,
    )

    if surface and surface not in OPTIMIZER_SURFACES:
        raise HTTPException(
            status_code=400,
            detail=f"surface must be one of {', '.join(OPTIMIZER_SURFACES)}",
        )

    cutoff = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    query: dict = {"started_at": {"$gte": cutoff}}
    if status:
        query["status"] = status
    if trigger == "auto":
        query["options.shadow_trigger"] = {"$exists": True}
    elif trigger == "user":
        query["options.shadow_trigger"] = {"$exists": False}

    async def _fetch(model: type[DocumentT]) -> list[DocumentT]:
        return await model.find(query).sort("-started_at").limit(limit).to_list()

    kb_runs = [] if surface not in (None, "kb") else await _fetch(KBOptimizationRun)
    ex_runs = [] if surface not in (None, "extraction") else await _fetch(ExtractionOptimizationRun)
    wf_runs = [] if surface not in (None, "workflow") else await _fetch(WorkflowOptimizationRun)

    # Bulk-resolve parent items (for display names and live-config checks) and
    # owners (for "who launched this"), so the row loop stays query-free.
    kb_by_uuid = {}
    if kb_runs:
        kbs = await KnowledgeBase.find(
            {"uuid": {"$in": list({r.kb_uuid for r in kb_runs if r.kb_uuid})}},
        ).to_list()
        kb_by_uuid = {k.uuid: k for k in kbs}

    ss_by_uuid = {}
    if ex_runs:
        sets = await SearchSet.find(
            {"uuid": {"$in": list({r.search_set_uuid for r in ex_runs if r.search_set_uuid})}},
        ).to_list()
        ss_by_uuid = {s.uuid: s for s in sets}

    wf_by_id: dict = {}
    if wf_runs:
        object_ids = []
        for r in wf_runs:
            try:
                object_ids.append(BsonObjectId(r.workflow_id))
            except Exception:
                continue
        if object_ids:
            workflows = await Workflow.find({"_id": {"$in": object_ids}}).to_list()
            wf_by_id = {str(w.id): w for w in workflows}

    all_runs: list[tuple[str, KBOptimizationRun | ExtractionOptimizationRun | WorkflowOptimizationRun, str, KnowledgeBase | SearchSet | Workflow | None, bool]] = [
        ("kb", r, r.kb_uuid, kb_by_uuid.get(r.kb_uuid), kb_run_is_live(r))
        for r in kb_runs
    ] + [
        ("extraction", r, r.search_set_uuid, ss_by_uuid.get(r.search_set_uuid),
         extraction_run_is_live(r, ss_by_uuid.get(r.search_set_uuid)))
        for r in ex_runs
    ] + [
        ("workflow", r, r.workflow_id, wf_by_id.get(r.workflow_id),
         workflow_run_is_live(r, wf_by_id.get(r.workflow_id)))
        for r in wf_runs
    ]

    user_ids = {getattr(r, "user_id", None) for _, r, _, _, _ in all_runs}
    user_ids.discard(None)
    owners = await User.find({"user_id": {"$in": list(user_ids)}}).to_list() if user_ids else []
    email_by_user = {u.user_id: u.email for u in owners}

    rows = []
    by_status: dict[str, int] = {}
    by_surface: dict[str, int] = {}
    failure_counts: dict[str, int] = {}
    auto_triggered = pending_review = applied_count = dismissed_count = 0
    tokens_used_total = 0

    for kind, run, item_id, item_doc, is_live in all_runs:
        options = run.options or {}
        shadow_trigger = options.get("shadow_trigger")
        dismissed_at = getattr(run, "dismissed_at", None)
        tied = bool(getattr(run, "tied_with_baseline", False))
        item_name = (
            (getattr(item_doc, "name", None) or getattr(item_doc, "title", None))
            if item_doc is not None else None
        )

        by_status[run.status] = by_status.get(run.status, 0) + 1
        by_surface[kind] = by_surface.get(kind, 0) + 1
        if shadow_trigger:
            auto_triggered += 1
        if is_live:
            applied_count += 1
        if dismissed_at is not None:
            dismissed_count += 1
        if run.status == "failed":
            reason = _failure_reason(run)
            failure_counts[reason] = failure_counts.get(reason, 0) + 1
        if (
            run.status == "completed" and not is_live and not tied
            and dismissed_at is None and getattr(run, "best_config", None)
        ):
            pending_review += 1
        tokens_used_total += int(getattr(run, "tokens_used", 0) or 0)

        rows.append({
            "surface": kind,
            "run_uuid": run.uuid,
            "item_id": item_id,
            # Null name = the tuned item has since been deleted.
            "item_name": item_name,
            "item_deleted": item_doc is None,
            "user_id": getattr(run, "user_id", None),
            "user_email": email_by_user.get(getattr(run, "user_id", None) or ""),
            "status": run.status,
            "trigger": shadow_trigger,
            "trigger_detail": options.get("shadow_trigger_detail") or {},
            "started_at": run.started_at.isoformat() if run.started_at else None,
            "completed_at": run.completed_at.isoformat() if run.completed_at else None,
            "baseline_score": getattr(run, "baseline_default_score", None),
            "optimized_score": getattr(run, "optimized_score", None),
            "tied_with_baseline": tied,
            "tokens_used": getattr(run, "tokens_used", 0),
            "token_budget": getattr(run, "token_budget", 0),
            "actual_cost_usd": getattr(run, "actual_cost_usd", None),
            "stopped_reason": getattr(run, "stopped_reason", None),
            "error_message": getattr(run, "error_message", None),
            "error_code": getattr(run, "error_code", None),
            "phase": getattr(run, "phase", None),
            "progress_message": getattr(run, "progress_message", None),
            "is_live": is_live,
            "dismissed_at": dismissed_at.isoformat() if dismissed_at else None,
        })

    rows.sort(key=lambda r: str(r.get("started_at") or ""), reverse=True)

    return {
        "runs": rows[:limit],
        "summary": {
            "window_days": days,
            "total": len(rows),
            "by_status": by_status,
            "by_surface": by_surface,
            "auto_triggered": auto_triggered,
            "user_launched": len(rows) - auto_triggered,
            "failed": by_status.get("failed", 0),
            "applied": applied_count,
            "dismissed": dismissed_count,
            # Completed candidates nobody has acted on — the backlog the
            # support ticket was about.
            "pending_review": pending_review,
            "tokens_used": tokens_used_total,
            "failure_reasons": [
                {"reason": reason, "count": count}
                for reason, count in sorted(
                    failure_counts.items(), key=lambda kv: kv[1], reverse=True,
                )
            ],
            # True when a per-surface fetch hit the cap, so the UI can say the
            # summary is a floor rather than an exact fleet total.
            "truncated": any(
                len(runs) >= limit for runs in (kb_runs, ex_runs, wf_runs)
            ),
        },
    }


# ---------------------------------------------------------------------------
# 19. GET /admin/teams/all  - All teams (admin management view)
# ---------------------------------------------------------------------------

@router.get("/teams/all", response_model=AdminTeamListResponse)
async def admin_list_all_teams(
    limit: int = Query(default=500, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default="", max_length=200),
    user: User = Depends(get_current_user),
) -> AdminTeamListResponse:
    await _require_admin(user)

    cfg = await SystemConfig.get_config()
    import re
    query = {"name": {"$regex": re.escape(q.strip()), "$options": "i"}} if q.strip() else {}
    total = await Team.find(query).count()
    all_teams = await Team.find(query).sort("name", "_id").skip(offset).limit(limit).to_list()
    counts = await TeamMembership.aggregate([
        {"$match": {"team": {"$in": [t.id for t in all_teams]}}},
        {"$group": {"_id": "$team", "count": {"$sum": 1}}},
    ]).to_list()

    member_counts = {str(row["_id"]): row["count"] for row in counts}

    items = [
        AdminTeamItem(
            team_id=str(t.id),
            uuid=t.uuid,
            name=t.name,
            owner_user_id=t.owner_user_id,
            member_count=member_counts.get(str(t.id), 0),
            is_default=(cfg.default_team_id == t.uuid),
        )
        for t in all_teams
    ]
    capped = offset + len(items) < total
    return AdminTeamListResponse(items=items[:limit], total=total, capped=capped)


# ---------------------------------------------------------------------------
# 20. POST /admin/teams/create  - Create a team (admin)
# ---------------------------------------------------------------------------

@router.post("/teams/create", response_model=AdminTeamItem)
async def admin_create_team(
    body: AdminCreateTeamRequest,
    user: User = Depends(get_current_user),
) -> AdminTeamItem:
    await _require_admin(user)

    from app.services import team_service

    team = await team_service.create_team(body.name, user.user_id)
    await _audit(user, "admin_create_team", f"Created team: {body.name}")

    return AdminTeamItem(
        team_id=str(team.id),
        uuid=team.uuid,
        name=team.name,
        owner_user_id=team.owner_user_id,
        member_count=1,
        is_default=False,
    )


# ---------------------------------------------------------------------------
# 21. POST /admin/teams/{team_uuid}/members  - Add user to team (no invite)
# ---------------------------------------------------------------------------

@router.post("/teams/{team_uuid}/members", response_model=None)
async def admin_add_user_to_team(
    team_uuid: str,
    body: AdminAddUserRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)

    team = await Team.find_one(Team.uuid == team_uuid)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    target = await User.find_one(User.user_id == body.user_id)
    if not target:
        target = await User.find_one(User.email == body.user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    existing = await TeamMembership.find_one(
        TeamMembership.team == team.id,
        TeamMembership.user_id == target.user_id,
    )
    if existing:
        existing.role = body.role
        await existing.save()
    else:
        await TeamMembership(team=team.id, user_id=target.user_id, role=body.role).insert()

    await _audit(user, "admin_add_team_member", f"Added {target.user_id} to team {team.name} as {body.role}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 22. DELETE /admin/teams/{team_uuid}/members/{user_id}  - Remove user
# ---------------------------------------------------------------------------

@router.delete("/teams/{team_uuid}/members/{user_id}", response_model=None)
async def admin_remove_user_from_team(
    team_uuid: str,
    user_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)

    team = await Team.find_one(Team.uuid == team_uuid)
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    membership = await TeamMembership.find_one(
        TeamMembership.team == team.id,
        TeamMembership.user_id == user_id,
    )
    if not membership:
        raise HTTPException(status_code=404, detail="User not in team")

    await membership.delete()

    # If this was their current_team, clear it
    target = await User.find_one(User.user_id == user_id)
    if target and target.current_team == team.id:
        target.current_team = None
        await target.save()

    await _audit(user, "admin_remove_team_member", f"Removed {user_id} from team {team.name}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# 23. GET /admin/users/isolated  - Users with no shared team
# ---------------------------------------------------------------------------

@router.get("/users/isolated", response_model=IsolatedUsersResponse)
async def isolated_users(
    limit: int = Query(default=500, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
) -> IsolatedUsersResponse:
    await _require_admin(user)

    all_memberships = await TeamMembership.find().to_list()

    # Count memberships per user and members per team
    user_team_ids: dict[str, set] = {}
    team_member_counts: dict[str, int] = {}
    for m in all_memberships:
        tid = str(m.team)
        user_team_ids.setdefault(m.user_id, set()).add(tid)
        team_member_counts[tid] = team_member_counts.get(tid, 0) + 1

    # Isolated = all their teams have exactly 1 member (just themselves)
    isolated_ids = [
        uid for uid, team_ids in user_team_ids.items()
        if all(team_member_counts.get(tid, 1) == 1 for tid in team_ids)
    ]

    if not isolated_ids:
        return IsolatedUsersResponse(items=[], total=0, capped=False)

    users = await User.find({"user_id": {"$in": isolated_ids}}).to_list()
    items = [
        IsolatedUserItem(user_id=u.user_id, name=u.name, email=u.email)
        for u in users
    ]
    items.sort(key=lambda item: item.user_id)
    total = len(items)
    capped = offset + limit < total
    return IsolatedUsersResponse(items=items[offset:offset + limit], total=total, capped=capped)


# ---------------------------------------------------------------------------
# 24. Retention Dashboard
# ---------------------------------------------------------------------------

@router.get("/retention/dashboard", response_model=None)
async def retention_dashboard(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Get retention policy status and document counts by classification."""
    await _require_admin(user)

    config = await SystemConfig.get_config()
    retention_config = config.get_retention_config()
    classification_config = config.get_classification_config()

    # Count documents by classification
    pipeline = [
        {"$match": {"soft_deleted": {"$ne": True}}},
        {"$group": {"_id": "$classification", "count": {"$sum": 1}}},
    ]
    counts_raw = await SmartDocument.aggregate(pipeline).to_list()
    counts = {item["_id"] or "unclassified": item["count"] for item in counts_raw}

    # Count pending deletions
    pending = await SmartDocument.find(
        SmartDocument.scheduled_deletion_at != None,  # noqa: E711
        SmartDocument.soft_deleted != True,  # noqa: E712
    ).count()

    # Count soft-deleted
    soft_deleted = await SmartDocument.find(SmartDocument.soft_deleted == True).count()  # noqa: E712

    # Count holds
    holds = await SmartDocument.find(SmartDocument.retention_hold == True).count()  # noqa: E712

    return {
        "retention_config": retention_config,
        "classification_config": classification_config,
        "document_counts": counts,
        "pending_deletions": pending,
        "soft_deleted": soft_deleted,
        "retention_holds": holds,
    }


@router.put("/retention/config", response_model=None)
async def update_retention_config(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Update retention configuration."""
    await _require_admin(user)
    # This endpoint is defined but config updates go through the existing config endpoints
    return {"detail": "Use PUT /api/config to update retention_config"}


# ---------------------------------------------------------------------------
# 25. Classification Dashboard
# ---------------------------------------------------------------------------

@router.get("/classification/dashboard", response_model=None)
async def classification_dashboard(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Get classification status overview."""
    await _require_admin(user)

    config = await SystemConfig.get_config()
    classification_config = config.get_classification_config()

    pipeline = [
        {"$match": {"soft_deleted": {"$ne": True}}},
        {"$group": {"_id": "$classification", "count": {"$sum": 1}}},
    ]
    counts_raw = await SmartDocument.aggregate(pipeline).to_list()
    counts = {item["_id"] or "unclassified": item["count"] for item in counts_raw}

    # Recent classifications
    recent = await SmartDocument.find(
        SmartDocument.classified_at != None,  # noqa: E711
    ).sort("-classified_at").limit(10).to_list()

    recent_list = [
        {
            "uuid": doc.uuid,
            "title": doc.title,
            "classification": doc.classification,
            "confidence": doc.classification_confidence,
            "classified_at": doc.classified_at.isoformat() if doc.classified_at else None,
            "classified_by": doc.classified_by,
        }
        for doc in recent
    ]

    return {
        "config": classification_config,
        "counts": counts,
        "recent_classifications": recent_list,
    }


# ---------------------------------------------------------------------------
# Test connectivity endpoints
# ---------------------------------------------------------------------------


class TestOcrRequest(BaseModel):
    ocr_endpoint: Optional[str] = None
    ocr_api_key: Optional[str] = None
    ocr_provider: Optional[str] = None


@router.post("/config/test-ocr", response_model=None)
async def test_ocr(body: Optional[TestOcrRequest] = None, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Convert a generated one-page PDF through the OCR service and report it
    step by step — the same structured diagnostic shape as the model Test button.

    Accepts the admin form's current values so unsaved edits can be tested;
    an ``"***"`` api key means "use the saved key", the same sentinel the
    config update path uses. Omitted fields fall back to the saved config.

    This used to GET the endpoint and call any response "ok". Both of UIdaho's
    OCR services answer a GET with 405, so the panel read "OCR endpoint
    responded with 405" — green — while one returned HTTP 500 to every real
    conversion and the other returned an empty body. A month of scanned uploads
    failed behind that badge. A test that cannot fail when the thing it tests is
    broken is not a test, so this one does the actual conversion.

    Returns HTTP 200 with ``ok`` true/false in-band (like the model diagnostic)
    so the UI can render the breakdown rather than a bare error toast.
    """
    await _require_superadmin(user)

    from app.services.system_diagnostics import diagnose_ocr

    cfg = await SystemConfig.get_config()
    api_key: Optional[str] = None
    if body and body.ocr_api_key is not None and body.ocr_api_key != "***":
        api_key = body.ocr_api_key

    return await diagnose_ocr(
        cfg,
        endpoint=body.ocr_endpoint if body else None,
        api_key=api_key,
        provider=body.ocr_provider if body else None,
    )


class TestWebSearchRequest(BaseModel):
    web_search_provider: Optional[str] = None
    web_search_endpoint: Optional[str] = None
    web_search_api_key: Optional[str] = None


@router.post("/config/test-web-search", response_model=None)
async def test_web_search(body: Optional[TestWebSearchRequest] = None, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Test web search by running a real sample query.

    Accepts the admin form's current values so unsaved edits are what gets
    tested (an ``"***"`` key means the saved key, as on save); omitted fields
    fall back to the saved config. This used to test only the saved config,
    so testing before saving checked the old setup.

    A search that returns no results fails: a provider answering an empty
    list for a common query is misconfigured (wrong index, wrong path), and
    reporting it "ok" would hide that every chat search finds nothing.
    """
    await _require_superadmin(user)

    from app.services import web_search_service
    from app.services.metering import metered_async

    cfg = await SystemConfig.get_config()
    sys_config_doc = cfg.model_dump()
    if body:
        if body.web_search_provider is not None:
            sys_config_doc["web_search_provider"] = body.web_search_provider
        if body.web_search_endpoint is not None:
            sys_config_doc["web_search_endpoint"] = body.web_search_endpoint
        if body.web_search_api_key is not None and body.web_search_api_key != "***":
            sys_config_doc["web_search_api_key"] = body.web_search_api_key
    if not web_search_service.is_configured(sys_config_doc):
        raise HTTPException(status_code=400, detail="Web search is not configured")

    async with metered_async("web_search_test", user_id=user.user_id):
        result = await web_search_service.web_search(
            query="university research administration",
            sys_config_doc=sys_config_doc,
            max_results=3,
        )
    if result.get("error"):
        raise HTTPException(status_code=502, detail=result["error"])

    count = len(result.get("results", []))
    if count == 0:
        raise HTTPException(
            status_code=502,
            detail="The provider answered but returned no results for a common query. "
            "Check the endpoint path and that the provider's index is enabled.",
        )
    return {
        "status": "ok",
        "result_count": count,
        "message": f"Web search returned {count} result(s).",
    }


@router.post("/config/test-model/{model_id}", response_model=None)
async def test_model(model_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Run a real round-trip against a model and return full diagnostics.

    Returns HTTP 200 with ``ok`` true/false (in-band, like the Prompt
    Playground) so the UI can render a step-by-step breakdown — on success why
    the model is healthy, on failure a classified error with a suggested fix —
    instead of a bare error toast. A genuinely missing model still 404s.

    Addressed by stable id, not array index — see PUT/DELETE
    /config/models/{model_id} for the position-shift bug this avoids: without
    it, another admin's edit between page load and this request could make
    the badge for model X actually reflect a live test of model Y's
    credentials.
    """
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    index = _find_by_id(cfg.available_models, model_id)
    if index == -1:
        raise HTTPException(status_code=404, detail="Model not found")

    from app.services.system_diagnostics import diagnose_model

    return await diagnose_model(cfg, index)


@router.get("/readiness")
async def get_readiness(
    viewed_from: str | None = None, user: User = Depends(get_current_user),
) -> dict:
    """Report whether this install is set up: a graded setup checklist.

    Drives the admin setup surface. ``ready`` is false while any blocker
    (e.g. no language model) is unresolved. ``viewed_from`` is the origin the
    admin has the page open at, checked against the address links use.
    """
    await _require_admin(user)

    from app.services.system_diagnostics import build_readiness

    cfg = await SystemConfig.get_config()
    return build_readiness(cfg, site_url=Settings().frontend_url, viewed_from=(viewed_from or "")[:300])


@router.get("/readiness/ocr")
async def get_readiness_ocr(user: User = Depends(get_current_user)) -> dict:
    """Live-probe the saved OCR service and return the checklist's OCR item.

    Split from ``/readiness`` rather than folded into it because a real
    conversion takes seconds and the checklist must render on page load. The
    admin UI fetches this after the checklist paints and upgrades the OCR row
    in place, so a dead OCR service turns red on its own — which is what was
    missing when both campus services broke and the only symptom anyone saw
    was a support ticket about uploads six weeks later.

    Admin, not superadmin: reading a health verdict is not editing config, and
    the row is already on a page admins can open. So only the verdict row is
    returned — the probe itself carries the endpoint URL (credentials can
    live in it) and the service's raw reply, which are for the superadmin's
    Test button.
    """
    await _require_admin(user)

    from app.services.system_diagnostics import build_readiness, diagnose_ocr

    cfg = await SystemConfig.get_config()
    probe = await diagnose_ocr(cfg)
    item = next(
        (it for it in build_readiness(cfg, ocr_probe=probe)["items"] if it["key"] == "ocr"),
        None,
    )
    return {"item": item}


class TestPromptRequest(BaseModel):
    model_name: str = ""
    system_prompt: str = ""
    user_prompt: str


@router.post("/config/test-prompt", response_model=None)
async def test_prompt(body: TestPromptRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Send an ad-hoc prompt to a configured model and return the raw round-trip.

    Powers the admin "Prompt Playground" — admins paste a system/user prompt,
    pick a model, and see exactly what came back. Errors are returned in-band
    (HTTP 200 with ok=false) so the UI can render the failure alongside the
    request that produced it.
    """
    await _require_superadmin(user)

    cfg = await SystemConfig.get_config()
    requested = (body.model_name or "").strip()
    model_name = requested or (cfg.default_model or "").strip()
    if not model_name:
        raise HTTPException(status_code=400, detail="No model specified and no default model configured")

    if not body.user_prompt.strip():
        raise HTTPException(status_code=400, detail="user_prompt cannot be empty")

    model_entry = next((m for m in cfg.available_models if m.get("name") == model_name), None)
    if not model_entry:
        raise HTTPException(status_code=404, detail=f"Model '{model_name}' is not in available_models")

    import time as _time
    from pydantic_ai import Agent

    started = _time.perf_counter()
    request_echo = {
        "model": model_name,
        "system_prompt": body.system_prompt,
        "user_prompt": body.user_prompt,
    }
    try:
        model = get_agent_model(model_name, system_config_doc=cfg.model_dump())
        system = body.system_prompt.strip()
        agent = Agent(model, system_prompt=system) if system else Agent(model)
        from app.services.metering import metered_async
        async with metered_async("diagnostics"):
            result = await agent.run(body.user_prompt)
        elapsed_ms = int((_time.perf_counter() - started) * 1000)
        usage = result.usage()
        return {
            "ok": True,
            "request": request_echo,
            "response_text": result.output or "",
            "latency_ms": elapsed_ms,
            "tokens": {
                "request": getattr(usage, "request_tokens", None),
                "response": getattr(usage, "response_tokens", None),
                "total": getattr(usage, "total_tokens", None),
            },
        }
    except Exception as e:
        elapsed_ms = int((_time.perf_counter() - started) * 1000)
        return {
            "ok": False,
            "request": request_echo,
            "response_text": "",
            "latency_ms": elapsed_ms,
            "error": str(e),
        }


class ModelProbeRequest(BaseModel):
    name: str
    endpoint: Optional[str] = ""
    api_protocol: Optional[str] = ""
    api_key: Optional[str] = ""
    # When editing an existing model, the form sends api_key="***" to
    # preserve the stored credential. Pass that model's stable id so we can
    # decrypt and use it — addressed by id, not array index, for the same
    # reason PUT/DELETE /config/models/{model_id} are: an index resolved
    # against a list that has since shifted would decrypt and use a
    # different model's credential against this endpoint.
    existing_model_id: Optional[str] = None


@router.post("/config/probe-model", response_model=None)
async def probe_model(
    body: ModelProbeRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Ask the endpoint what context window it actually serves.

    Used by the admin model form to pre-fill `context_window` from the
    truth instead of the substring fallback table. Result is advisory —
    the admin still chooses whether to accept it.
    """
    await _require_superadmin(user)

    from app.services.model_probe import probe_context_window

    api_key = (body.api_key or "").strip()
    if (api_key == "***" or not api_key) and body.existing_model_id:
        cfg = await SystemConfig.get_config()
        await _ensure_config_ids(cfg)
        idx = _find_by_id(cfg.available_models, body.existing_model_id)
        if idx != -1:
            stored = cfg.available_models[idx].get("api_key", "")
            if stored:
                api_key = decrypt_value(stored) or ""

    result = await probe_context_window(
        endpoint=(body.endpoint or "").strip(),
        api_protocol=(body.api_protocol or "").strip(),
        api_key=api_key,
        model_name=(body.name or "").strip(),
    )
    return result.to_dict()


class SavedModelProbeRequest(BaseModel):
    # Replace a window an admin entered with the detected one. Without it, an
    # entered value that differs is reported, not overwritten.
    force: bool = False


@router.post("/config/models/{model_id}/context-window/probe", response_model=None)
async def probe_saved_model_context_window(
    model_id: str,
    body: SavedModelProbeRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Ask a saved model's endpoint for its context window and record it.

    The one-click fix for models the Config page flags as unconfirmed or
    missing. Saves the detected window unless an admin entered a different
    one and ``force`` is false.
    """
    await _require_superadmin(user)

    from app.services.model_probe import probe_context_window

    cfg = await SystemConfig.get_config()
    await _ensure_config_ids(cfg)
    index = _find_by_id(cfg.available_models, model_id)
    if index == -1:
        raise HTTPException(status_code=404, detail="Model not found")
    model = cfg.available_models[index]
    result = await probe_context_window(
        endpoint=(model.get("endpoint") or "").strip(),
        api_protocol=(model.get("api_protocol") or "").strip(),
        api_key=decrypt_value(model.get("api_key") or "") or "",
        model_name=(model.get("name") or "").strip(),
    )
    detected = result.context_window if result.context_window and result.context_window > 0 else None
    applied = False
    entered_differs = (
        detected is not None
        and context_window_status(model) == "entered"
        and model.get("context_window") != detected
    )
    if detected is not None and (not entered_differs or body.force):
        cfg.available_models[index] = {
            **model, "context_window": detected, "context_window_source": "detected",
        }
        cfg.updated_at = datetime.datetime.now(datetime.timezone.utc)
        cfg.updated_by = user.user_id
        await cfg.save()
        clear_agent_caches()
        await _audit(user, "probe_model_context_window", f"{model.get('name')}: context window {detected} detected")
        applied = True
    return {
        "probe": result.to_dict(),
        "applied": applied,
        "entered_differs": entered_differs and not applied,
        "models": _sanitize_models(cfg.available_models),
    }


# ---------------------------------------------------------------------------
# Version / update check
# ---------------------------------------------------------------------------


@router.get("/system/version")
async def get_system_version(user: User = Depends(get_current_user)) -> dict:
    """Report the running version and whether an upstream release is newer."""
    await _require_admin(user)
    return await get_update_status(Settings())


# ---------------------------------------------------------------------------
# Verified-catalog upgrade (in-app, admin-triggered)
# ---------------------------------------------------------------------------


class CatalogUpgradeRequest(BaseModel):
    # Whether to also retire (soft-archive) items dropped from the catalog.
    prune: bool = True


@router.get("/catalog/status")
async def get_catalog_status(user: User = Depends(get_current_user)) -> dict:
    """Cheap version + job-state check for the banner: applied vs. bundled
    catalog version, whether an upgrade is available, and any in-flight job."""
    await _require_admin(user)
    from scripts.seed_catalog import _read_seed_version, _version_newer

    cfg = await SystemConfig.get_config()
    bundled = _read_seed_version()
    return {
        "applied_version": cfg.catalog_version,
        "bundled_version": bundled,
        "update_available": _version_newer(bundled, cfg.catalog_version),
        "job": cfg.catalog_upgrade,
    }


@router.get("/catalog/preview")
async def preview_catalog_upgrade(user: User = Depends(get_current_user)) -> dict:
    """Full diff for the Catalog tab: which items would be added, refreshed, and
    retired by applying the bundled catalog. Read-only — mutates nothing."""
    await _require_admin(user)
    from scripts.seed_catalog import compute_catalog_diff

    diff = await compute_catalog_diff()
    cfg = await SystemConfig.get_config()
    diff["job"] = cfg.catalog_upgrade
    return diff


@router.post("/catalog/upgrade")
async def start_catalog_upgrade(
    body: CatalogUpgradeRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Kick off a background catalog upgrade to the bundled version. Refuses if a
    job is already running or the catalog is already current."""
    await _require_admin(user)
    from app.celery_app import celery_app
    from scripts.seed_catalog import _read_seed_version, _version_newer

    cfg = await SystemConfig.get_config()
    if cfg.catalog_upgrade and cfg.catalog_upgrade.get("state") == "running":
        raise HTTPException(status_code=409, detail="A catalog upgrade is already running.")

    bundled = _read_seed_version()
    if not _version_newer(bundled, cfg.catalog_version):
        raise HTTPException(
            status_code=400,
            detail=f"Catalog is already at {cfg.catalog_version or bundled}; nothing to upgrade.",
        )

    now = datetime.datetime.now(datetime.timezone.utc)
    cfg.catalog_upgrade = {
        "state": "running",
        "target_version": bundled,
        "started_at": now.isoformat(),
        "by": user.user_id,
        "prune": body.prune,
    }
    await cfg.save()

    celery_app.send_task(
        "tasks.catalog.upgrade",
        args=[bundled, body.prune, user.user_id],
        queue="default",
    )
    await _audit(
        user,
        "upgrade_catalog",
        f"Started catalog upgrade to {bundled} (prune={body.prune})",
        {"target_version": bundled, "prune": body.prune},
    )
    return {"status": "started", "target_version": bundled, "prune": body.prune}


# ---------------------------------------------------------------------------
# Email analytics — deliverability monitoring
# ---------------------------------------------------------------------------


class EmailDailyPoint(BaseModel):
    date: str  # YYYY-MM-DD (UTC)
    sent: int
    failed: int


class EmailTypeRow(BaseModel):
    email_type: str
    sent: int
    failed: int
    success_rate: float  # 0..1, or 1.0 when no attempts (vacuously healthy)


class EmailFailureRow(BaseModel):
    created_at: datetime.datetime
    recipient: str
    email_type: str
    provider: str
    subject: str
    error: Optional[str] = None


class EmailAnalyticsResponse(BaseModel):
    window_days: int
    total_sent: int
    total_failed: int
    success_rate: float
    by_day: list[EmailDailyPoint]
    by_type: list[EmailTypeRow]
    recent_failures: list[EmailFailureRow]
    providers: list[str]


@router.get("/email-analytics", response_model=EmailAnalyticsResponse)
async def email_analytics(
    days: int = Query(default=30, ge=1, le=MAX_ANALYTICS_DAYS),
    user: User = Depends(get_current_user),
) -> EmailAnalyticsResponse:
    """Deliverability stats over the last `days` days.

    Returns totals, a daily time series, per-email-type breakdown with success
    rate, and the most recent failures so admins can spot configuration issues.
    """
    await _require_admin(user)

    from app.models.email_log import EmailLog

    now = datetime.datetime.now(datetime.timezone.utc)
    cutoff = now - datetime.timedelta(days=days)

    logs = await EmailLog.find(EmailLog.created_at >= cutoff).to_list()

    total_sent = 0
    total_failed = 0
    day_buckets: dict[str, dict[str, int]] = {}
    type_buckets: dict[str, dict[str, int]] = {}
    providers: set[str] = set()

    for i in range(days):
        d = (now - datetime.timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        day_buckets[d] = {"sent": 0, "failed": 0}

    for log in logs:
        key = log.created_at.strftime("%Y-%m-%d")
        bucket = day_buckets.setdefault(key, {"sent": 0, "failed": 0})
        t_bucket = type_buckets.setdefault(log.email_type, {"sent": 0, "failed": 0})
        providers.add(log.provider)

        if log.status == "sent":
            total_sent += 1
            bucket["sent"] += 1
            t_bucket["sent"] += 1
        else:
            total_failed += 1
            bucket["failed"] += 1
            t_bucket["failed"] += 1

    by_day = [
        EmailDailyPoint(date=d, sent=v["sent"], failed=v["failed"])
        for d, v in sorted(day_buckets.items())
    ]

    by_type: list[EmailTypeRow] = []
    for et, v in sorted(type_buckets.items()):
        attempts = v["sent"] + v["failed"]
        rate = (v["sent"] / attempts) if attempts else 1.0
        by_type.append(
            EmailTypeRow(
                email_type=et,
                sent=v["sent"],
                failed=v["failed"],
                success_rate=round(rate, 4),
            )
        )
    by_type.sort(key=lambda r: r.sent + r.failed, reverse=True)

    failures = await EmailLog.find(
        EmailLog.created_at >= cutoff,
        EmailLog.status == "failed",
    ).sort("-created_at").limit(25).to_list()

    recent_failures = [
        EmailFailureRow(
            created_at=f.created_at,
            recipient=f.recipient,
            email_type=f.email_type,
            provider=f.provider,
            subject=f.subject,
            error=f.error,
        )
        for f in failures
    ]

    total_attempts = total_sent + total_failed
    overall_rate = (total_sent / total_attempts) if total_attempts else 1.0

    return EmailAnalyticsResponse(
        window_days=days,
        total_sent=total_sent,
        total_failed=total_failed,
        success_rate=round(overall_rate, 4),
        by_day=by_day,
        by_type=by_type,
        recent_failures=recent_failures,
        providers=sorted(providers),
    )


# ---------------------------------------------------------------------------
# v5.0 launch announcement — one-time blast trigger
# ---------------------------------------------------------------------------


class V5AnnouncementTriggerRequest(BaseModel):
    """Payload for manually triggering the v5.0 announcement blast."""

    batch_size: int = Field(default=200, ge=1, le=5000)
    dry_run: bool = False  # if True, counts eligible users but doesn't send


class V5AnnouncementTriggerResponse(BaseModel):
    sent: int
    eligible: int
    dry_run: bool


@router.post("/announcements/v5-launch", response_model=V5AnnouncementTriggerResponse)
async def trigger_v5_launch_announcement(
    body: V5AnnouncementTriggerRequest,
    user: User = Depends(get_current_user),
) -> V5AnnouncementTriggerResponse:
    """Admin-only: blast the v5.0 announcement to eligible users.

    Idempotent — only users without `v5_announcement_sent_at` receive it.
    Run in batches; re-invoke until `sent == 0` to flush the queue.
    """
    await _require_admin(user)

    eligible = await User.find(
        User.v5_announcement_sent_at == None,  # noqa: E711
        User.is_demo_user != True,  # noqa: E712
    ).count()

    if body.dry_run:
        return V5AnnouncementTriggerResponse(
            sent=0, eligible=eligible, dry_run=True,
        )

    from app.services.engagement_service import process_v5_launch_announcement
    sent = await process_v5_launch_announcement(batch_size=body.batch_size)
    return V5AnnouncementTriggerResponse(
        sent=sent, eligible=eligible, dry_run=False,
    )


class AgenticDripBackfillRequest(BaseModel):
    """Payload for backfilling existing users into the agentic-chat drip."""

    batch_size: int = Field(default=500, ge=1, le=5000)
    dry_run: bool = False


class AgenticDripBackfillResponse(BaseModel):
    enrolled: int
    eligible: int
    dry_run: bool


@router.post("/announcements/backfill-agentic-drip", response_model=AgenticDripBackfillResponse)
async def backfill_agentic_drip(
    body: AgenticDripBackfillRequest,
    user: User = Depends(get_current_user),
) -> AgenticDripBackfillResponse:
    """Admin-only: enroll existing users into the agentic-chat tutorial drip.

    New-user drip enrollment happens automatically at registration; this
    backfill is the one-shot for users who signed up before v5.0.
    """
    await _require_admin(user)

    eligible = await User.find(
        User.agentic_drip_next_at == None,  # noqa: E711
        User.agentic_drip_step == 0,
        User.is_demo_user != True,  # noqa: E712
    ).count()

    if body.dry_run:
        return AgenticDripBackfillResponse(enrolled=0, eligible=eligible, dry_run=True)

    from app.services.engagement_service import backfill_agentic_chat_drip
    enrolled = await backfill_agentic_chat_drip(batch_size=body.batch_size)
    return AgenticDripBackfillResponse(enrolled=enrolled, eligible=eligible, dry_run=False)


# ---------------------------------------------------------------------------
# Certifications — admin view of learner progress
# ---------------------------------------------------------------------------


class CertificationProgressItem(BaseModel):
    user_id: str
    progress_id: Optional[str] = None
    enrollment_id: Optional[str] = None
    course_version: Optional[str] = None
    course_title: Optional[str] = None
    enrollment_state: Optional[str] = None
    is_active: Optional[bool] = None
    optional_update_available: Optional[bool] = None
    can_unlock: bool = True
    progression_policy_id: Optional[str] = None
    learning_order: Optional[str] = None
    unlock_unavailable_reason: Optional[str] = None
    reconciliation_error: Optional[str] = None
    name: Optional[str] = None
    email: Optional[str] = None
    level: str
    total_xp: int
    modules_completed: int
    modules_total: int
    certified: bool
    certified_at: Optional[datetime.datetime] = None
    earned_certificates: list[str] = Field(default_factory=list)
    last_activity_date: Optional[str] = None
    unlocked: bool = False
    updated_at: Optional[datetime.datetime] = None


def _certification_summary_fields(progress: "CertificationProgress", metadata: dict) -> dict:
    return {'level': progress.level, 'total_xp': progress.total_xp,
            'certified': progress.certified, 'certified_at': progress.certified_at, **metadata}


class CertificationProgressDetail(CertificationProgressItem):
    modules: dict
    support_summary: Optional[dict] = None


class CertificationProgressListResponse(BaseModel):
    items: list[CertificationProgressItem]
    total: int
    capped: bool


@router.get("/certifications", response_model=CertificationProgressListResponse)
async def list_certification_progress(
    limit: int = Query(default=500, ge=1, le=MAX_LIST_LIMIT),
    offset: int = Query(default=0, ge=0),
    q: str = Query(default="", max_length=200),
    user: User = Depends(get_current_user),
) -> CertificationProgressListResponse:
    """List all users who have started the certification program with progress summary."""
    await _require_admin(user)

    from app.models.certification import CertificationProgress
    from app.services.certification_versions.readers import support_metadata_many

    progresses = await CertificationProgress.find().to_list()
    if not progresses:
        return CertificationProgressListResponse(items=[], total=0, capped=False)

    user_ids = [p.user_id for p in progresses]
    users = await User.find({"user_id": {"$in": user_ids}}).to_list()
    user_map = {u.user_id: u for u in users}

    metadata_by_progress = await support_metadata_many(progresses)
    items: list[CertificationProgressItem] = []
    for p in progresses:
        u = user_map.get(p.user_id)
        metadata = metadata_by_progress[str(p.id)]
        module_ids = metadata.pop('module_ids')
        completed = sum(1 for mid in module_ids if isinstance(p.modules.get(mid), dict) and p.modules[mid].get('completed'))
        items.append(
            CertificationProgressItem(
                **_certification_summary_fields(p, metadata),
                user_id=p.user_id,
                name=u.name if u else None,
                email=u.email if u else None,
                modules_completed=completed,
                modules_total=len(module_ids),
                last_activity_date=p.last_activity_date,
                unlocked=p.unlocked,
                updated_at=p.updated_at,
            )
        )

    if q.strip():
        needle = q.strip().casefold()
        items = [item for item in items if any(needle in (text or "").casefold()
                 for text in (item.name, item.email, item.user_id, item.course_title, item.course_version, *item.earned_certificates))]
    items.sort(key=lambda i: (-i.modules_completed, -i.total_xp, i.user_id, i.progress_id or "", i.enrollment_id or ""))
    total = len(items)
    capped = offset + limit < total
    return CertificationProgressListResponse(items=items[offset:offset + limit], total=total, capped=capped)


@router.get("/certifications/health", response_model=None)
async def get_certification_health(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Global admin metadata census; no course or assessment writes."""
    await _require_admin(user)
    from app.services.certification_versions.course_health import course_health, HealthUnavailable
    from pymongo.errors import PyMongoError
    try:
        return await course_health()
    except (HealthUnavailable, PyMongoError):
        # A failed/partial read must never look like zero failures or no learners.
        raise HTTPException(status_code=503, detail="Course health is unavailable. Retry the report.") from None


@router.get("/certifications/{user_id}", response_model=CertificationProgressDetail)
async def get_certification_progress_detail(
    user_id: str,
    enrollment_id: Optional[str] = None,
    user: User = Depends(get_current_user),
) -> CertificationProgressDetail:
    """Get a single user's full certification progress including per-module state."""
    await _require_admin(user)

    from app.services.certification_versions.readers import course_incident, support_metadata, existing_active_progress
    from app.services.certification_versions.enrollments import EnrollmentRepository, EnrollmentConflict
    from app.services.certification_versions.catalog import CourseCatalogError
    try:
        p = await EnrollmentRepository().read_progress(user_id, enrollment_id) if enrollment_id else await existing_active_progress(user_id)
    except (EnrollmentConflict, CourseCatalogError) as exc:
        raise HTTPException(status_code=409, detail=await course_incident(user_id, enrollment_id, exc)) from exc
    if not p:
        raise HTTPException(status_code=404, detail="No certification progress for this user")

    target = await User.find_one(User.user_id == user_id)
    metadata = await support_metadata(p)
    module_ids = metadata.pop('module_ids')
    completed = sum(1 for mid in module_ids if isinstance(p.modules.get(mid), dict) and p.modules[mid].get('completed'))
    from app.services.certification_versions.support_snapshot import support_snapshot, progress_modules
    try:
        support = await support_snapshot(p, metadata, repository=EnrollmentRepository())
    except (EnrollmentConflict, CourseCatalogError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return CertificationProgressDetail(
        **_certification_summary_fields(p, metadata),
        user_id=p.user_id,
        name=target.name if target else None,
        email=target.email if target else None,
        modules_completed=completed,
        modules_total=len(module_ids),
        last_activity_date=p.last_activity_date,
        unlocked=p.unlocked,
        updated_at=p.updated_at,
        modules=progress_modules(p, module_ids),
        support_summary=support,
    )


class CertificationRecoveryRequest(BaseModel):
    request_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    review_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    reason: str = Field(min_length=5, max_length=1000)


@router.get("/certifications/{user_id}/recovery", response_model=None)
async def review_certification_recovery(user_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Read-only review of one explicitly selected enrollment; never enroll."""
    await _require_admin(user)
    from app.services.certification_versions.recovery_workflow import RecoveryWorkflow
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.catalog import CourseCatalogError
    workflow = RecoveryWorkflow()
    try:
        return {'review': await workflow.inspect(user_id, enrollment_id),
                'history': [{**item, 'can_resume': item['actor_user_id'] == user.user_id and item['state'] == 'started'}
                            for item in await workflow.history(user_id, enrollment_id)], 'can_apply': bool(user.is_admin)}
    except (EnrollmentConflict, CourseCatalogError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/certifications/{user_id}/recovery", response_model=None)
async def recover_certification_completion(user_id: str, enrollment_id: str, payload: CertificationRecoveryRequest,
                                         user: User = Depends(get_current_user)) -> dict[str, object]:
    """Full admins only; persist the reviewed intent before revoking a worker."""
    await _require_superadmin(user)
    from app.services.certification_versions.recovery_workflow import RecoveryWorkflow
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.catalog import CourseCatalogError
    try:
        return await RecoveryWorkflow().submit(user.user_id, user_id, enrollment_id,
            request_id=payload.request_id, review_sha256=payload.review_sha256, reason=payload.reason)
    except (EnrollmentConflict, CourseCatalogError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


class CertificationGradingCorrectionRequest(BaseModel):
    request_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    parent_attempt_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    parent_result_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    reason: str = Field(min_length=20, max_length=1000)
    reference: str = Field(min_length=3, max_length=200)


@router.get("/certifications/{user_id}/grading-corrections", response_model=None)
async def review_certification_grading_correction(user_id: str, enrollment_id: str, attempt_id: str,
                                                  user: User = Depends(get_current_user)) -> dict[str, object]:
    """Read-only: the exact graded result a correction would re-examine."""
    await _require_admin(user)
    from app.services.certification_versions.grading_corrections import GradingCorrections
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.catalog import CourseCatalogError
    try:
        return {**await GradingCorrections().review(user_id, enrollment_id, attempt_id), 'can_apply': bool(user.is_admin)}
    except (EnrollmentConflict, CourseCatalogError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/certifications/{user_id}/grading-corrections", response_model=None)
async def apply_certification_grading_correction(user_id: str, enrollment_id: str, payload: CertificationGradingCorrectionRequest,
                                                 user: User = Depends(get_current_user)) -> dict[str, object]:
    """Full admins only: rerun the automatic review as a linked, recorded regrade."""
    await _require_superadmin(user)
    from app.services.certification_versions import practical_preparation
    from app.services.certification_versions.grading_corrections import GradingCorrections
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.catalog import CourseCatalogError
    try:
        result = await GradingCorrections().submit(user.user_id, user_id, enrollment_id, payload.model_dump(),
                                                   await practical_preparation.configured_runtime())
    except (EnrollmentConflict, CourseCatalogError, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # References only: the evidence and verdicts stay in the immutable attempt records.
    await _audit(user, "certification.grading_correction", f"Regraded a certification assessment for user {user_id}",
                 {"user_id": user_id, "enrollment_id": enrollment_id, "parent_attempt_id": payload.parent_attempt_id,
                  "parent_result_sha256": payload.parent_result_sha256, "correction_attempt_id": result['attempt_id'],
                  "reason": payload.reason, "reference": payload.reference, "credit_effect": "none"})
    return result


class CertificationUnlockRequest(AccessChangeRequest):
    pass


@router.put("/certifications/{user_id}/unlock", response_model=None)
async def set_certification_unlock(
    user_id: str,
    payload: CertificationUnlockRequest,
    enrollment_id: Optional[str] = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Legacy prerequisite access control; assessed outcome requirements remain enforced."""
    await _require_admin(user)

    from app.services.certification_versions.readers import set_support_unlock
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.catalog import CourseCatalogError
    try:
        prog = await set_support_unlock(user_id, payload.unlocked, enrollment_id,
            actor_user_id=user.user_id, reason=payload.reason, request_id=payload.request_id)
    except (EnrollmentConflict, CourseCatalogError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await _audit(
        user,
        "certification.unlock" if payload.unlocked else "certification.lock",
        f"{'Unlocked' if payload.unlocked else 'Locked'} certification for user {user_id}",
        {"user_id": user_id, "unlocked": payload.unlocked, "enrollment_id": prog.enrollment_id, "course_version": prog.course_version,
         "reason": payload.reason, "request_id": payload.request_id, "credit_effect": "none"},
    )

    return {"user_id": user_id, "unlocked": prog.unlocked, "enrollment_id": prog.enrollment_id, "course_version": prog.course_version}


# ---------------------------------------------------------------------------
# Management API keys (/api/mgmt/v1)
# ---------------------------------------------------------------------------

class CreateApiKeyRequest(BaseModel):
    name: str
    scopes: list[str]
    description: Optional[str] = None
    expires_at: Optional[datetime.datetime] = None


class CreateApiKeyResponse(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    expires_at: Optional[datetime.datetime] = None
    created_at: datetime.datetime
    token: str = Field(..., description="Full token — shown once, never recoverable.")


class ApiKeyListItem(BaseModel):
    id: str
    name: str
    prefix: str
    scopes: list[str]
    description: Optional[str] = None
    created_by: str
    created_at: datetime.datetime
    expires_at: Optional[datetime.datetime] = None
    revoked_at: Optional[datetime.datetime] = None
    last_used_at: Optional[datetime.datetime] = None
    last_used_ip: Optional[str] = None


@router.post("/api-keys", response_model=CreateApiKeyResponse)
async def create_api_key(
    body: CreateApiKeyRequest,
    user: User = Depends(get_current_user),
) -> CreateApiKeyResponse:
    """Issue a new management API key. Returns the full token once."""
    await _require_admin(user)

    from app.dependencies import MGMT_SCOPES
    from app.models.api_key import ApiKey
    from app.utils.security import generate_mgmt_api_key

    unknown = [s for s in body.scopes if s not in MGMT_SCOPES and s != "*"]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown scopes: {unknown}")
    if not body.scopes:
        raise HTTPException(status_code=400, detail="At least one scope is required")

    full_token, prefix, key_hash = generate_mgmt_api_key()
    key = ApiKey(
        key_hash=key_hash,
        prefix=prefix,
        name=body.name,
        description=body.description,
        created_by=user.user_id,
        scopes=body.scopes,
        expires_at=body.expires_at,
    )
    await key.insert()

    await _audit(
        user,
        "api_key.create",
        f"Created mgmt API key '{body.name}' with scopes {body.scopes}",
        {"key_id": str(key.id), "name": body.name, "scopes": body.scopes},
    )

    return CreateApiKeyResponse(
        id=str(key.id),
        name=key.name,
        prefix=key.prefix,
        scopes=key.scopes,
        expires_at=key.expires_at,
        created_at=key.created_at,
        token=full_token,
    )


@router.get("/api-keys", response_model=list[ApiKeyListItem])
async def list_api_keys(
    include_revoked: bool = False,
    user: User = Depends(get_current_user),
) -> list[ApiKeyListItem]:
    await _require_admin(user)

    from app.models.api_key import ApiKey

    query = ApiKey.find_all()
    keys = await query.sort("-created_at").to_list()
    if not include_revoked:
        keys = [k for k in keys if k.revoked_at is None]
    return [
        ApiKeyListItem(
            id=str(k.id),
            name=k.name,
            prefix=k.prefix,
            scopes=k.scopes,
            description=k.description,
            created_by=k.created_by,
            created_at=k.created_at,
            expires_at=k.expires_at,
            revoked_at=k.revoked_at,
            last_used_at=k.last_used_at,
            last_used_ip=k.last_used_ip,
        )
        for k in keys
    ]


@router.delete("/api-keys/{key_id}", response_model=None)
async def revoke_api_key(
    key_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    await _require_admin(user)

    from app.models.api_key import ApiKey

    try:
        oid = BsonObjectId(key_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid key id")

    key = await ApiKey.get(oid)
    if not key:
        raise HTTPException(status_code=404, detail="API key not found")
    if key.revoked_at is not None:
        return {"id": key_id, "revoked": True}

    key.revoked_at = datetime.datetime.now(tz=datetime.timezone.utc)
    await key.save()

    await _audit(
        user,
        "api_key.revoke",
        f"Revoked mgmt API key '{key.name}'",
        {"key_id": key_id, "name": key.name},
    )
    return {"id": key_id, "revoked": True}


@router.get("/api-keys/docs", response_model=None)
async def get_api_key_docs(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Return the management-API documentation as markdown."""
    await _require_admin(user)

    from pathlib import Path

    docs_path = Path(__file__).resolve().parent.parent / "docs" / "mgmt-api.md"
    if not docs_path.is_file():
        raise HTTPException(status_code=404, detail="Documentation not found")
    return {"markdown": docs_path.read_text(encoding="utf-8")}


@router.get("/api-keys/skill", response_model=None)
async def get_api_key_skill(user: User = Depends(get_current_user)) -> FileResponse:
    """Download the Claude Code skill file for the Management API."""
    from pathlib import Path

    from fastapi.responses import FileResponse

    await _require_admin(user)

    skill_path = Path(__file__).resolve().parent.parent / "docs" / "vandalizer-api-skill.md"
    if not skill_path.is_file():
        raise HTTPException(status_code=404, detail="Skill file not found")
    return FileResponse(
        path=skill_path,
        media_type="text/markdown; charset=utf-8",
        filename="SKILL.md",
    )


# ---------------------------------------------------------------------------
# Knowledge base inventory (admin review — e.g. auditing names for versioning)
# ---------------------------------------------------------------------------

class AdminKBSummary(BaseModel):
    uuid: str
    title: str
    status: str
    verified: bool
    tags: list[str]
    total_sources: int
    total_chunks: int
    owner_id: str
    owner_email: Optional[str] = None
    team_id: Optional[str] = None
    team_name: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class AdminKBListResponse(BaseModel):
    total: int
    knowledge_bases: list[AdminKBSummary]


@router.get("/knowledge-bases", response_model=AdminKBListResponse)
async def admin_list_knowledge_bases(
    search: Optional[str] = Query(None, max_length=300, description="Case-insensitive title, owner email, team name or tag substring"),
    status: Optional[Literal["empty", "building", "ready", "error"]] = Query(None),
    sort: Literal["title", "updated", "created"] = Query("created"),
    limit: int = Query(1000, ge=1, le=5000),
    offset: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
) -> AdminKBListResponse:
    """List every knowledge base across all users and teams (admin-only).

    Read-only inventory for reviewing KB names/versions org-wide. Owner email
    and team name are batch-resolved for display.
    """
    await _require_admin(user)

    from app.services import knowledge_service

    kbs, total = await knowledge_service.admin_search_knowledge_bases(search=search, status=status, sort=sort, limit=limit, offset=offset)

    # Batch-resolve owner emails and team names so the table is readable
    # without an N+1 per row.
    owner_ids = {kb.user_id for kb in kbs if kb.user_id}
    team_ids = {kb.team_id for kb in kbs if kb.team_id}
    owner_email: dict[str, str] = {}
    team_name: dict[str, str] = {}
    if owner_ids:
        for u in await User.find({"user_id": {"$in": list(owner_ids)}}).to_list():
            if u.email:
                owner_email[u.user_id] = u.email
    if team_ids:
        for t in await Team.find({"uuid": {"$in": list(team_ids)}}).to_list():
            if getattr(t, "name", None):
                team_name[t.uuid] = t.name

    summaries = [
        AdminKBSummary(
            uuid=kb.uuid,
            title=kb.title,
            status=kb.status,
            verified=kb.verified,
            tags=kb.tags,
            total_sources=kb.total_sources,
            total_chunks=kb.total_chunks,
            owner_id=kb.user_id,
            owner_email=owner_email.get(kb.user_id),
            team_id=kb.team_id,
            team_name=team_name.get(kb.team_id) if kb.team_id else None,
            created_at=kb.created_at.isoformat() if kb.created_at else None,
            updated_at=kb.updated_at.isoformat() if kb.updated_at else None,
        )
        for kb in kbs
    ]
    return AdminKBListResponse(total=total, knowledge_bases=summaries)
