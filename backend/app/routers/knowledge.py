"""Knowledge Base API routes."""

import asyncio
import datetime
import logging
import re

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from app.dependencies import get_current_user
from app.rate_limit import limiter
from app.models.user import User
from app.models.document import SmartDocument
from app.models.knowledge import KnowledgeBase, KnowledgeBaseSource, KnowledgeBaseSourceVersion, KBUrlPreview
from app.models.kb_suggestion import KBSuggestion
from app.models.kb_test_query import KBTestQuery
from app.services.kb_source_versions import VersionSummary
from app.models.validation_run import SMOKE_TEST_SOURCE, ValidationRun
from app.models.kb_optimization_run import KBOptimizationRun
from app.models.library import LibraryItemKind
from app.models.verification import VerifiedItemMetadata
from app.services import organization_service
from app.schemas.knowledge import (
    KBSourceCurrency,
    AddDocumentsRequest,
    AddFolderRequest,
    AddUrlsRequest,
    AdoptKBRequest,
    CommitUrlPreviewRequest,
    ConvertDocumentsRequest,
    CreateKBRequest,
    ImportKBRequest,
    ImportKBResponse,
    KBDetailResponse,
    KBListResponse,
    KBReferenceResponse,
    KBOptimizationStatusResponse,
    KBResponse,
    KBSourceDetailResponse,
    KBSourceResponse,
    KBSourceReviewFinding,
    KBSourceVersionCompareResponse,
    KBSourceVersionDetailResponse,
    KBSourceVersionListResponse,
    KBSourceVersionResponse,
    KBStatusResponse,
    ReadSitemapRequest,
    ShareKBRequest,
    SuggestSourcesRequest,
    UpdateKBRequest,
    UpdateSourceRequest,
)
from app.utils.kb_source_currency import derive_source_currency
from app.services import access_control
from app.services import kb_url_refresh
from app.services import knowledge_service as svc
from app.services.name_conflicts import DuplicateNameError
from app.services.kb_optimization_status import OptimizationStatus, optimization_status_by_kb
from app.utils.content_disposition import content_disposition

logger = logging.getLogger(__name__)

router = APIRouter()


async def _get_kb_or_404(uuid: str, user: User, *, manage: bool = False) -> KnowledgeBase:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    if manage:
        # Manage actions get the richer gate: a viewable-but-unmanageable KB
        # returns a logged 403 instead of a misleading bare 404.
        return await _require_manageable_kb(uuid, user, user_org_ancestry)
    kb = await svc.get_knowledge_base(
        uuid,
        user,
        manage=False,
        user_org_ancestry=user_org_ancestry,
        allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return kb


async def _get_kb_suggestion_or_404(kb_uuid: str, suggestion_uuid: str) -> KBSuggestion:
    from app.models.kb_suggestion import KBSuggestion

    suggestion = await KBSuggestion.find_one(
        {"uuid": suggestion_uuid, "knowledge_base_uuid": kb_uuid},
    )
    if not suggestion:
        raise HTTPException(status_code=404, detail="Suggestion not found")
    return suggestion


class _TrustSummary:
    """Most recent AI-trust signal for a KB, unified across run sources."""

    __slots__ = ("score", "baseline", "lift", "at", "metric", "config_state")

    def __init__(
        self,
        *,
        score: float | None,
        baseline: float | None,
        lift: float | None,
        at: datetime.datetime | None,
        metric: Literal["answer_accuracy", "composite_quality"] = "answer_accuracy",
        config_state: Literal["proposed", "applied", "reverted", "default", "no_improvement"] | None = None,
    ) -> None:
        self.score = score
        self.baseline = baseline
        self.lift = lift
        self.at = at
        self.metric = metric
        self.config_state = config_state


def _kb_response(
    kb: KnowledgeBase,
    *,
    scope: str | None = None,
    trust: "_TrustSummary | None" = None,
    last_used_at: datetime.datetime | None = None,
    can_manage: bool = True,
    optimization: "OptimizationStatus | None" = None,
) -> KBResponse:
    import datetime as _dt
    override = getattr(kb, "rag_config_override", None)
    # Only consider this a real applied override if the value is dict-shaped.
    # Mocks/legacy KBs without the field shouldn't masquerade as optimized.
    has_override = isinstance(override, dict) and bool(override)
    override_at = getattr(kb, "rag_config_override_set_at", None)
    override_at_str = (
        override_at.isoformat() if isinstance(override_at, _dt.datetime) else None
    )

    last_score = trust.score if trust else None
    last_baseline = trust.baseline if trust else None
    last_lift = trust.lift if trust else None
    last_validated_at_str = (
        trust.at.isoformat() if trust and isinstance(trust.at, _dt.datetime) else None
    )

    return KBResponse(
        uuid=kb.uuid,
        title=kb.title,
        description=kb.description or "",
        status=kb.status,
        shared_with_team=kb.shared_with_team,
        team_owned=kb.team_owned,
        team_id=kb.team_id,
        verified=kb.verified,
        organization_ids=kb.organization_ids,
        tags=list(getattr(kb, "tags", None) or []),
        total_sources=kb.total_sources,
        sources_ready=kb.sources_ready,
        sources_failed=kb.sources_failed,
        total_chunks=kb.total_chunks,
        created_at=kb.created_at.isoformat() if kb.created_at else None,
        updated_at=kb.updated_at.isoformat() if kb.updated_at else None,
        user_id=kb.user_id,
        scope=scope,
        has_optimized_config=has_override,
        optimized_config_set_at=override_at_str,
        optimization=_optimization_response(optimization),
        last_validation_score=last_score,
        last_validation_baseline_score=last_baseline,
        last_validation_lift=last_lift,
        last_validation_metric=trust.metric if trust else None,
        last_validation_config_state=trust.config_state if trust else None,
        last_validated_at=last_validated_at_str,
        last_used_at=(
            last_used_at.isoformat() if isinstance(last_used_at, _dt.datetime) else None
        ),
        can_manage=can_manage,
        url_refresh_interval=(
            kb.url_refresh_interval
            if isinstance(getattr(kb, "url_refresh_interval", None), str) else None
        ),
    )


def _optimization_response(
    status: "OptimizationStatus | None",
) -> KBOptimizationStatusResponse | None:
    if status is None:
        return None
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return KBOptimizationStatusResponse(
        state=status.state,
        applied_at=iso(status.applied_at),
        applied_run_uuid=status.applied_run_uuid,
        last_run_at=iso(status.last_run_at),
        last_run_uuid=status.last_run_uuid,
        tuned_keys=list(status.tuned_keys),
        stale=status.stale,
        stale_reasons=list(status.stale_reasons),
        sources_at_run=status.sources_at_run,
        sources_added=status.sources_added,
        sources_removed=status.sources_removed,
        queries_at_run=status.queries_at_run,
        queries_added=status.queries_added,
        queries_removed=status.queries_removed,
        queries_edited=status.queries_edited,
    )


async def _manage_flags_by_kb(
    kbs: list, user: User, user_org_ancestry: list[str] | None,
) -> dict[str, bool]:
    """Per-KB manage rights for the requesting user, keyed by KB uuid.

    Mirrors the gate ``_require_manageable_kb`` applies on write endpoints, so
    the UI can disable manage affordances (add sources, rename, share, delete)
    up front rather than surfacing a 403 at the end of the flow. One team-access
    lookup covers the whole batch.
    """
    if not kbs:
        return {}
    team_access = await access_control.get_team_access_context(user)
    return {
        kb.uuid: access_control.can_manage_knowledge_base(
            kb,
            user,
            team_access,
            user_org_ancestry=user_org_ancestry,
            allow_admin=True,
        )
        for kb in kbs
    }


async def _latest_runs_by_kb(kb_uuids: list[str]) -> dict[str, _TrustSummary]:
    """Return the most recent AI-trust signal per KB uuid, keyed by uuid.

    Sources are merged across two collections:

    * ``ValidationRun`` — written by the manual "Run Validation" button. Stores
      avg_judge_score / avg_baseline_score / avg_lift inside ``result_snapshot``.
    * ``KBOptimizationRun`` — written by KB Autovalidate, which doesn't go through
      persist_validation_run. Stores optimized_score / baseline_no_kb_score
      directly on the document.

    Whichever has the most recent timestamp per KB wins, so an "Optimized" KB
    never shows "Not yet validated" just because the user never clicked the
    manual button.
    """
    if not kb_uuids:
        return {}

    out: dict[str, _TrustSummary] = {}

    # Manual validation runs. A smoke test over a few chosen queries is not
    # the KB's trust signal.
    vruns = await ValidationRun.find({
        "item_kind": "knowledge_base",
        "item_id": {"$in": kb_uuids},
        "source": {"$ne": SMOKE_TEST_SOURCE},
    }).sort("-created_at").to_list()
    for r in vruns:
        if r.item_id in out:
            continue
        rp = (r.result_snapshot or {}).get("retrieval_precision", {}) or {}
        out[r.item_id] = _TrustSummary(
            score=rp.get("avg_judge_score"),
            baseline=rp.get("avg_baseline_score"),
            lift=rp.get("avg_lift"),
            at=r.created_at,
        )

    # KB Autovalidate runs. Only completed runs have populated scores.
    opt_runs = await KBOptimizationRun.find({
        "kb_uuid": {"$in": kb_uuids},
        "status": "completed",
    }).sort("-completed_at").to_list()
    for r in opt_runs:
        ts = r.completed_at or r.started_at
        existing = out.get(r.kb_uuid)
        if existing is not None and existing.at is not None and ts is not None and existing.at >= ts:
            continue
        # Optimization stores composite quality; the no-KB score is raw answer
        # accuracy. Subtracting them would invent a comparison between unlike
        # metrics. Also distinguish tested proposals from settings actually applied.
        score = r.optimized_score if r.optimized_score is not None else r.baseline_default_score
        # A run tied with the current settings has nothing to propose: apply
        # was suppressed, so "review and apply" would point at a no-op.
        config_state: Literal["proposed", "applied", "reverted", "default", "no_improvement"] = (
            "default" if r.optimized_score is None else
            "reverted" if getattr(r, "reverted_at", None) else
            "applied" if getattr(r, "applied_at", None) else
            "no_improvement" if getattr(r, "tied_with_baseline", False) else "proposed"
        )
        out[r.kb_uuid] = _TrustSummary(
            score=score, baseline=None, lift=None, at=ts,
            metric="composite_quality", config_state=config_state,
        )

    return out


def _source_response(
    s: KnowledgeBaseSource, *, document_title: str | None = None, document_exists: bool | None = None,
    ingestion_warnings: list[str] | None = None,
) -> KBSourceResponse:
    from app.services.document_service import INGESTION_WARNING_LABELS

    warnings = [c for c in (ingestion_warnings or []) if c in INGESTION_WARNING_LABELS]
    return KBSourceResponse(
        uuid=s.uuid,
        source_type=s.source_type,
        document_uuid=s.document_uuid,
        # Falls back to the title ingest recorded, so a source whose document
        # was deleted from Files keeps its filename instead of showing a UUID.
        document_title=document_title or getattr(s, "document_title", None),
        document_exists=document_exists,
        url=s.url,
        url_title=s.url_title or "",
        custom_name=s.custom_name,
        source_reference=getattr(s, "source_reference", None),
        amends_source_uuids=list(getattr(s, "amends_source_uuids", None) or []),
        status=s.status,
        error_message=s.error_message or "",
        chunk_count=s.chunk_count,
        truncated=bool(getattr(s, "truncated", False)),
        warnings=list(getattr(s, "warnings", None) or []),
        ingestion_warnings=warnings,
        ingestion_warning_text=(
            "; ".join(INGESTION_WARNING_LABELS[c] for c in warnings) or None
        ),
        stalled=(
            s.source_type == "url"
            and kb_url_refresh.is_stalled(s, datetime.datetime.now(tz=datetime.timezone.utc))
        ),
        review_findings=[
            KBSourceReviewFinding(
                kind=f.get("kind", ""), reason=f.get("reason", ""), excerpt=f.get("excerpt", ""),
            )
            for f in (getattr(s, "review_findings", None) or [])
            if isinstance(f, dict)
        ],
        created_at=s.created_at.isoformat() if s.created_at else None,
        processed_at=_iso_or_none(getattr(s, "processed_at", None)),
        currency=KBSourceCurrency(**derive_source_currency(s)),
    )


def _iso_or_none(value: object) -> str | None:
    """ISO-format a datetime, tolerating None and non-datetime stand-ins."""
    return value.isoformat() if isinstance(value, datetime.datetime) else None


async def _resolve_document_titles(sources: list[KnowledgeBaseSource]) -> dict[str, str]:
    """Batch-load SmartDocument titles for the given KB sources."""
    from app.services.knowledge_service import resolve_document_titles
    return await resolve_document_titles(sources)


async def _document_exists_map(sources: list[KnowledgeBaseSource]) -> dict[str, bool]:
    """Per-source ``document_exists`` flags, keyed by source uuid.

    ``None`` for URL sources and for document sources with no document_uuid —
    "deleted" is only meaningful for a source that points at a document.
    """
    from app.services.knowledge_service import resolve_existing_documents

    existing = await resolve_existing_documents(sources)
    return {
        s.uuid: (s.document_uuid in existing)
        for s in sources
        if s.source_type == "document" and s.document_uuid
    }


async def _document_warnings_map(sources: list[KnowledgeBaseSource]) -> dict[str, list[str]]:
    """Per-source ingestion-warning codes for document sources, keyed by
    source uuid. Absent for URL sources and for documents with none."""
    from app.services.knowledge_service import resolve_document_ingestion_warnings
    return await resolve_document_ingestion_warnings(sources)


async def _document_file_status(
    doc: SmartDocument, user: User,
) -> Literal["available", "no_access", "missing"]:
    """Whether ``user`` can open the stored file behind ``doc`` — see
    ``KBSourceDetailResponse.document_file``. Access is decided the way the
    download route decides it; a file the storage backend cannot find is
    ``missing`` (a lookup error counts as missing: offering a File view that
    then fails is the outcome this exists to prevent)."""
    from app.dependencies import get_settings
    from app.services import access_control
    from app.services.storage import get_storage

    if not await access_control.get_authorized_document(doc.uuid, user):
        return "no_access"
    relative_path = doc.downloadpath or doc.path
    if not relative_path:
        return "missing"
    try:
        present = await get_storage(get_settings()).exists(relative_path)
    except Exception:
        present = False
    return "available" if present else "missing"


@router.get("/list", response_model=list[KBResponse])
async def list_knowledge_bases_legacy(user: User = Depends(get_current_user)) -> list[KBResponse]:
    """Legacy flat list — returns all visible KBs without scope/pagination."""
    team_id = str(user.current_team) if user.current_team else None
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kbs = await svc.list_knowledge_bases_flat(
        user.user_id, team_id=team_id, user_org_ancestry=user_org_ancestry,
    )
    manage_flags = await _manage_flags_by_kb(kbs, user, user_org_ancestry)
    return [
        _kb_response(kb, can_manage=manage_flags.get(kb.uuid, False))
        for kb in kbs
    ]


def _classify_scope(kb: KnowledgeBase, user_id: str, team_id: str | None) -> str:
    """Determine the display scope for a KB relative to the requesting user."""
    if kb.shared_with_team and kb.team_id == team_id and kb.team_owned:
        return "team"
    if kb.user_id == user_id:
        return "mine"
    if kb.verified:
        return "verified"
    if kb.shared_with_team and kb.team_id == team_id:
        return "team"
    return "mine"


@router.get("/list/v2", response_model=KBListResponse)
async def list_knowledge_bases_v2(
    scope: str | None = Query(None, pattern="^(mine|team|verified)$"),
    search: str | None = Query(None, max_length=200),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    user: User = Depends(get_current_user),
) -> KBListResponse:
    """Scoped knowledge base listing with search and pagination."""
    team_id = str(user.current_team) if user.current_team else None
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)

    kbs, total = await svc.list_knowledge_bases(
        user.user_id,
        team_id=team_id,
        user_org_ancestry=user_org_ancestry,
        scope=scope,
        search=search,
        skip=skip,
        limit=limit,
    )

    # Pre-load latest ValidationRun for every KB we'll render (including those
    # reached via references), so the AI-trust chip renders in one pass.
    # A reference whose source KB no longer resolves (deleted, un-verified,
    # retired from the catalog, or org-scoped away) is kept as a "broken"
    # bookmark and rendered as an unavailable stub rather than silently
    # dropped — otherwise the KB vanishes from My KBs with no explanation and
    # the orphaned bookmark can never be cleaned up from the UI.
    ref_kbs: list = []
    broken_refs: list = []
    if scope in (None, "mine"):
        for ref in await svc.list_references(user.user_id, team_id=team_id):
            source_kb = await svc.resolve_reference(
                ref.uuid, user, user_org_ancestry=user_org_ancestry,
            )
            if source_kb:
                ref_kbs.append((ref, source_kb))
            else:
                broken_refs.append(ref)

    # The Explore tab renders the catalog's curated display name
    # (VerifiedItemMetadata.display_name) over the KB's own title, so adopted
    # references must show the same name or a KB appears to rename itself
    # between Explore and My KBs.
    catalog_names: dict[str, str] = {}
    if ref_kbs:
        metas = await VerifiedItemMetadata.find({
            "item_kind": LibraryItemKind.KNOWLEDGE_BASE.value,
            "item_id": {"$in": [str(src.id) for _, src in ref_kbs]},
        }).to_list()
        catalog_names = {m.item_id: m.display_name for m in metas if m.display_name}

    # Native rows occupy the first `total` positions; bookmarks follow. Apply
    # search to their displayed title, then slice only the remaining page slots.
    # Appending every bookmark to every page duplicated rows and skipped native
    # KBs when the client advanced its offset by the returned item count.
    if search:
        term = search.casefold()
        ref_kbs = [
            (ref, src) for ref, src in ref_kbs
            if term in catalog_names.get(str(src.id), src.title).casefold()
            or term in (src.description or "").casefold()
        ]
        if term not in "knowledge base no longer available":
            broken_refs = []
    reference_total = len(ref_kbs) + len(broken_refs)
    reference_start = max(0, skip - total)
    reference_slots = max(0, limit - len(kbs))
    combined_refs = [(ref, src) for ref, src in ref_kbs] + [(ref, None) for ref in broken_refs]
    page_refs = combined_refs[reference_start:reference_start + reference_slots]
    ref_kbs = [(ref, src) for ref, src in page_refs if src is not None]
    broken_refs = [ref for ref, src in page_refs if src is None]

    all_uuids = [kb.uuid for kb in kbs] + [src.uuid for _, src in ref_kbs]
    all_kbs = list(kbs) + [src for _, src in ref_kbs]
    latest_runs = await _latest_runs_by_kb(all_uuids)
    usage_map = await svc.get_kb_usage_map(user.user_id, all_uuids)
    manage_flags = await _manage_flags_by_kb(all_kbs, user, user_org_ancestry)
    optimization = await optimization_status_by_kb(all_kbs)

    items: list[KBResponse] = []
    for kb in kbs:
        kb_scope = scope or _classify_scope(kb, user.user_id, team_id)
        items.append(_kb_response(
            kb,
            scope=kb_scope,
            trust=latest_runs.get(kb.uuid),
            last_used_at=usage_map.get(kb.uuid),
            can_manage=manage_flags.get(kb.uuid, False),
            optimization=optimization.get(kb.uuid),
        ))

    for ref, source_kb in ref_kbs:
        resp = _kb_response(
            source_kb,
            scope="reference",
            trust=latest_runs.get(source_kb.uuid),
            last_used_at=usage_map.get(source_kb.uuid),
            can_manage=manage_flags.get(source_kb.uuid, False),
            optimization=optimization.get(source_kb.uuid),
        )
        resp.title = catalog_names.get(str(source_kb.id), resp.title)
        resp.is_reference = True
        resp.source_kb_uuid = ref.source_kb_uuid
        resp.reference_uuid = ref.uuid
        items.append(resp)

    for ref in broken_refs:
        # Deliberately no title lookup on the source KB: the user may have
        # lost view access, and echoing the title would leak it.
        items.append(KBResponse(
            uuid=ref.source_kb_uuid,
            title="Knowledge base no longer available",
            description=(
                "This bookmark points to a knowledge base that was removed "
                "from the catalog or is no longer shared with you."
            ),
            status="unavailable",
            scope="reference",
            is_reference=True,
            source_kb_uuid=ref.source_kb_uuid,
            reference_uuid=ref.uuid,
            can_manage=False,
            created_at=ref.created_at.isoformat() if ref.created_at else None,
        ))

    return KBListResponse(items=items, total=total + reference_total)


@router.delete("/reference/{ref_uuid}", response_model=None)
async def remove_reference(ref_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Remove a KB bookmark."""
    ok = await svc.remove_reference(ref_uuid, user)
    if not ok:
        raise HTTPException(status_code=404, detail="Reference not found")
    return {"ok": True}


@router.post("/create", response_model=KBResponse)
async def create_knowledge_base(req: CreateKBRequest, user: User = Depends(get_current_user)) -> KBResponse:
    # Title is validated (required, length, normalized) by CreateKBRequest's EntityName field.
    team_id = str(user.current_team) if user.current_team else None
    try:
        kb = await svc.create_knowledge_base(
            title=req.title, user_id=user.user_id,
            team_id=team_id, description=req.description,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return _kb_response(kb)


@router.post("/convert_documents", response_model=KBResponse)
async def convert_documents_to_kb(
    req: ConvertDocumentsRequest, user: User = Depends(get_current_user),
) -> KBResponse:
    """One-click "Convert to Knowledge Base" for oversized documents.

    Creates a new KB with a sensible default title, then attaches the given
    SmartDocuments via the standard add_documents pipeline. The frontend uses
    this to recover from a context-over-budget error without making the user
    navigate to the KB UI.
    """
    if not req.document_uuids:
        raise HTTPException(status_code=400, detail="No documents provided")

    # Pick a default title from the first doc when the client didn't supply one.
    title = (req.title or "").strip()
    if not title:
        from app.models.document import SmartDocument

        first = await SmartDocument.find_one(SmartDocument.uuid == req.document_uuids[0])
        if first and first.title:
            title = first.title if len(req.document_uuids) == 1 else f"{first.title} (and {len(req.document_uuids) - 1} more)"
        else:
            title = "Reference documents"

    team_id = str(user.current_team) if user.current_team else None
    # This is a one-click recovery flow with an auto-picked title — suffix on
    # collision instead of failing like the explicit create path does.
    from app.services import name_conflicts
    title = await name_conflicts.next_available_name(
        title,
        lambda t: name_conflicts.kb_title_taken(t, user.user_id, team_id),
        max_length=300,
    )
    kb = await svc.create_knowledge_base(
        title=title, user_id=user.user_id, team_id=team_id, description=None,
    )
    kb.status = "building"
    await kb.save()
    try:
        await svc.add_documents(kb, req.document_uuids, user)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _kb_response(kb)


@router.post("/import", response_model=ImportKBResponse)
async def import_knowledge_base(req: ImportKBRequest, user: User = Depends(get_current_user)) -> ImportKBResponse:
    """Import a knowledge base from a previously exported payload.

    Creates a new KB owned by the importing user and re-ingests all sources
    (regenerating embeddings). The importer's team becomes the KB's team.
    """
    try:
        kb = await svc.import_knowledge_base(
            req.payload.model_dump(),
            user,
            title_override=req.title,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return ImportKBResponse(
        uuid=kb.uuid,
        title=kb.title,
        imported_sources=kb.total_sources,
    )


@router.get("/{uuid}/export", response_model=None)
async def export_knowledge_base(uuid: str, user: User = Depends(get_current_user)) -> Response:
    """Download a JSON export of a knowledge base (metadata + source content).

    Embeddings are not included — they are regenerated when the file is imported.
    """
    kb = await _get_kb_or_404(uuid, user)
    try:
        payload = await svc.export_knowledge_base(kb)
    except ValueError as e:
        # Empty KB: a file with "sources": [] is nothing anyone can share.
        raise HTTPException(status_code=400, detail=str(e))
    safe_title = re.sub(r"[^A-Za-z0-9_.-]+", "_", kb.title or "knowledge_base").strip("_")
    filename = f"{safe_title or 'knowledge_base'}.kb.json"
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": content_disposition(filename)},
    )


@router.get("/{uuid}", response_model=KBDetailResponse)
async def get_knowledge_base(uuid: str, user: User = Depends(get_current_user)) -> KBDetailResponse:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid,
        user,
        user_org_ancestry=user_org_ancestry,
        allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    sources = await svc.get_kb_sources(kb.uuid)
    titles = await _resolve_document_titles(sources)
    exists = await _document_exists_map(sources)
    warnings = await _document_warnings_map(sources)
    latest_runs = await _latest_runs_by_kb([kb.uuid])
    manage_flags = await _manage_flags_by_kb([kb], user, user_org_ancestry)
    optimization = await optimization_status_by_kb([kb])
    return KBDetailResponse(
        **_kb_response(
            kb,
            trust=latest_runs.get(kb.uuid),
            can_manage=manage_flags.get(kb.uuid, False),
            optimization=optimization.get(kb.uuid),
        ).model_dump(),
        sources=[
            _source_response(
                s,
                document_title=titles.get(s.document_uuid or ""),
                document_exists=exists.get(s.uuid),
                ingestion_warnings=warnings.get(s.uuid),
            )
            for s in sources
        ],
    )


@router.post("/{uuid}/update", response_model=None)
async def update_knowledge_base(uuid: str, req: UpdateKBRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    # Gate first so a viewable-but-unmanageable KB (e.g. a bookmarked verified
    # KB) returns a logged 403, not the bare 404 the service emits for both
    # "not found" and "not authorized".
    await _require_manageable_kb(uuid, user, user_org_ancestry)
    try:
        kb = await svc.update_knowledge_base(
            uuid,
            user,
            title=req.title,
            description=req.description,
            shared_with_team=req.shared_with_team,
            organization_ids=req.organization_ids,
            tags=req.tags,
            user_org_ancestry=user_org_ancestry,
            url_refresh_interval=req.url_refresh_interval,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return {"ok": True}


@router.post("/{uuid}/share", response_model=None)
async def share_knowledge_base(
    uuid: str,
    req: ShareKBRequest | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    comment = req.comment if req else None
    try:
        kb = await svc.share_with_team(
            uuid,
            user,
            user_org_ancestry=user_org_ancestry,
            comment=comment,
            shared_with_team=req.shared_with_team if req else None,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return {"ok": True, "shared_with_team": kb.shared_with_team}


@router.delete("/{uuid}", response_model=None)
async def delete_knowledge_base(
    uuid: str,
    mode: str | None = Query(None, pattern="^unshare_and_delete$"),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Delete a knowledge base.

    For KBs that are currently shared with a team, the caller must pass
    ``mode=unshare_and_delete`` to acknowledge that the KB will disappear
    from the Team Library as well. Otherwise the request fails with 409 and
    the client should prompt the user to choose between transferring
    ownership (via POST /{uuid}/transfer-to-team) or force-deleting.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    try:
        ok = await svc.delete_knowledge_base(
            uuid,
            user,
            user_org_ancestry=user_org_ancestry,
            force_shared=(mode == "unshare_and_delete"),
        )
    except svc.SharedKBDeleteRequiresMode:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "shared_kb_delete_requires_mode",
                "message": "This knowledge base is shared with your team. Choose to move it to the Team Library only, or to unshare and delete everywhere.",
            },
        )
    if not ok:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return {"ok": True}


@router.post("/{uuid}/transfer-to-team", response_model=None)
async def transfer_to_team(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Mark a shared KB as team-owned: removes it from My KBs but keeps Team Library access."""
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    try:
        kb = await svc.transfer_kb_to_team(
            uuid, user, user_org_ancestry=user_org_ancestry,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return {"ok": True, "team_owned": kb.team_owned}


def _dispatch_kb_ingest(source_uuids: list[str]) -> None:
    """Queue the chunk+embed pass for freshly registered document sources.

    Embedding a large document takes minutes and would blow past the proxy read
    timeout if awaited inline, so it runs on a worker — the same shape add_urls
    uses. Each source carries its own status, so the UI polls per source.
    """
    if not source_uuids:
        return
    from app.celery_app import celery_app

    for source_uuid in source_uuids:
        celery_app.send_task(
            "tasks.documents.kb_ingest_document",
            args=[source_uuid],
            queue="documents",
        )


@router.post("/{uuid}/add_documents", response_model=None)
async def add_documents(uuid: str, req: AddDocumentsRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    document_uuids = list(req.document_uuids)
    if req.folder_uuids:
        from app.services import folder_service

        try:
            folder_docs = await folder_service.expand_folders_to_document_uuids(
                req.folder_uuids, user
            )
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
        seen = set(document_uuids)
        for doc_uuid in folder_docs:
            if doc_uuid not in seen:
                document_uuids.append(doc_uuid)
                seen.add(doc_uuid)
    if not document_uuids:
        raise HTTPException(status_code=400, detail="No documents provided")
    try:
        source_uuids = await svc.register_documents(kb, document_uuids, user)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    _dispatch_kb_ingest(source_uuids)
    return {"ok": True, "added": len(source_uuids), "queued": len(source_uuids)}


@router.post("/{uuid}/add_folder", response_model=None)
async def add_folder(uuid: str, req: AddFolderRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Add every document in a folder (and, by default, its subfolders) to a KB."""
    from app.services import document_service

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    doc_uuids = await document_service.collect_folder_document_uuids(
        folder_uuid=req.folder_uuid,
        user=user,
        include_subfolders=req.include_subfolders,
    )
    if doc_uuids is None:
        raise HTTPException(status_code=404, detail="Folder not found")
    if not doc_uuids:
        return {"ok": True, "added": 0}

    try:
        source_uuids = await svc.register_documents(kb, doc_uuids, user)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    _dispatch_kb_ingest(source_uuids)
    return {"ok": True, "added": len(source_uuids), "queued": len(source_uuids)}


# One add request. A crawl turns each URL into up to max_crawl_pages pages,
# so crawling requests take fewer. Mirrored in AddUrlsModal.
MAX_URLS_PER_ADD = 500
MAX_CRAWL_URLS_PER_ADD = 25
URL_INGEST_BATCH = 10
# A preview fetches (and crawls) every URL in one worker task with add_urls'
# old 30-minute limit, so it checks a handful of links, not a sitemap's worth;
# a large add takes the batched add_urls path. Mirrored in AddUrlsModal.
MAX_URLS_PER_PREVIEW = 50
MAX_CRAWL_URLS_PER_PREVIEW = 5
URL_INGEST_STAGGER_SECONDS = 5


@router.post("/{uuid}/add_urls", response_model=None)
@limiter.limit("10/minute")
async def add_urls(request: Request, uuid: str, req: AddUrlsRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    if not req.urls:
        raise HTTPException(status_code=400, detail="No URLs provided")
    limit = MAX_CRAWL_URLS_PER_ADD if req.crawl_enabled else MAX_URLS_PER_ADD
    if len(req.urls) > limit:
        raise HTTPException(
            status_code=400,
            detail=f"Add at most {limit} URLs at a time{' with crawling on' if req.crawl_enabled else ''}",
        )
    # The worker skips URLs the KB already holds, so decide here what will
    # actually be fetched and report it honestly: "Added 2" on a request that
    # re-submitted two existing pages sent one support ticket author on a
    # fruitless "refresh". Skipped URLs are returned so the UI can point at
    # the per-source refresh action instead.
    new_urls, skipped_urls = await svc.partition_new_urls(kb, req.urls)
    if not new_urls:
        return {
            "ok": True, "added": 0,
            "skipped": len(skipped_urls), "skipped_urls": skipped_urls,
        }
    # Ingestion (fetch + optional crawl + embed) can run for minutes and would
    # blow past the proxy read timeout if awaited inline — dispatch it to a
    # worker and let the frontend poll source status. One task used to take
    # every URL in turn, so a sitemap's few hundred pages outran its time
    # limit and the rest were silently never added. The rows are created now
    # and fetched in batches a task can finish.
    from app.tasks.kb_validation_tasks import ingest_url_sources_task

    source_uuids = await svc.register_url_sources(
        kb, new_urls,
        crawl_enabled=req.crawl_enabled,
        max_crawl_pages=req.max_crawl_pages,
    )
    if source_uuids:
        kb.status = "building"
        await kb.save()
    batch = 1 if req.crawl_enabled else URL_INGEST_BATCH
    for i, start in enumerate(range(0, len(source_uuids), batch)):
        ingest_url_sources_task.apply_async(
            args=(kb.uuid, source_uuids[start:start + batch]),
            kwargs={
                "crawl_enabled": req.crawl_enabled,
                "max_crawl_pages": req.max_crawl_pages,
                "allowed_domains": req.allowed_domains,
            },
            # A bulk add is usually one site's pages; don't open them all at once.
            countdown=i * URL_INGEST_STAGGER_SECONDS,
        )
    return {
        "ok": True, "added": len(source_uuids),
        "skipped": len(skipped_urls), "skipped_urls": skipped_urls,
    }


@router.post("/{uuid}/sitemap", response_model=None)
@limiter.limit("10/minute")
async def read_sitemap(request: Request, uuid: str, req: ReadSitemapRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    """The pages a site's sitemap lists, for the user to pick which to add.
    Nothing is added here; picked pages go through ``add_urls``. Each page
    says whether the KB already holds it."""
    from app.services import sitemap_reader

    if not req.url.strip():
        raise HTTPException(status_code=400, detail="Enter a sitemap or site address")
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    try:
        result = await sitemap_reader.read_sitemap(req.url)
    except sitemap_reader.SitemapError as e:
        raise HTTPException(status_code=422, detail=str(e))
    _, held = await svc.partition_new_urls(kb, [p.url for p in result.pages])
    held_set = set(held)
    return {
        "sitemap_url": result.sitemap_url,
        "pages": [
            {"url": p.url, "lastmod": p.lastmod, "in_kb": p.url in held_set}
            for p in result.pages
        ],
        "sitemaps_read": result.sitemaps_read,
        "truncated": result.truncated,
        "errors": result.errors[:5],
    }


@router.post("/{uuid}/add_urls/preview", response_model=None)
@limiter.limit("10/minute")
async def preview_urls(request: Request, uuid: str, req: AddUrlsRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Fetch URLs (and crawl, if asked) for review without adding anything.

    Runs in a worker for the same reason add_urls does; poll the GET below.
    """
    from app.services import kb_url_preview
    from app.tasks.kb_validation_tasks import preview_urls_task

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    limit = MAX_CRAWL_URLS_PER_PREVIEW if req.crawl_enabled else MAX_URLS_PER_PREVIEW
    if len(req.urls) > limit:
        raise HTTPException(
            status_code=400,
            detail=f"Check at most {limit} URLs at a time{' with crawling on' if req.crawl_enabled else ''}",
        )
    try:
        preview = await kb_url_preview.start_preview(
            kb, user.user_id, req.urls,
            crawl_enabled=req.crawl_enabled,
            max_crawl_pages=req.max_crawl_pages,
            allowed_domains=req.allowed_domains,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    preview_urls_task.delay(preview.uuid)
    return {"preview_uuid": preview.uuid, "status": preview.status}


async def _require_own_preview(uuid: str, preview_uuid: str, user: User) -> tuple[KnowledgeBase, KBUrlPreview]:
    from app.services import kb_url_preview

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    preview = await kb_url_preview.get_preview(kb.uuid, preview_uuid, user.user_id)
    if not preview:
        raise HTTPException(status_code=404, detail="Preview not found or expired")
    return kb, preview


@router.get("/{uuid}/add_urls/preview/{preview_uuid}", response_model=None)
async def get_url_preview(uuid: str, preview_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """The pages fetched so far, each with what adding it would contribute."""
    from app.services import kb_url_preview

    _, preview = await _require_own_preview(uuid, preview_uuid, user)
    # Before the pages: a preview found dead is settled as failed here.
    stall_message = await kb_url_preview.check_progress(preview)
    pages = await kb_url_preview.list_pages(preview)
    return {
        "preview_uuid": preview.uuid,
        "status": preview.status,
        "error_message": preview.error_message,
        "crawl_enabled": preview.crawl_enabled,
        "stalled": stall_message is not None,
        "stall_message": stall_message,
        # Retry can't help: nothing is consuming the preview's queue.
        "workers_down": stall_message == kb_url_preview.NO_WORKERS_MESSAGE,
        "pages": [kb_url_preview.page_summary(p) for p in pages],
    }


@router.post("/{uuid}/add_urls/preview/{preview_uuid}/cancel", response_model=None)
async def cancel_url_preview(uuid: str, preview_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Stop a preview that is still fetching. Nothing it fetched is added."""
    from app.services import kb_url_preview

    _, preview = await _require_own_preview(uuid, preview_uuid, user)
    canceled = await kb_url_preview.cancel_preview(preview)
    return {"ok": True, "canceled": canceled}


@router.get("/{uuid}/add_urls/preview/{preview_uuid}/pages/{page_id}", response_model=None)
async def get_url_preview_page_text(
    uuid: str, preview_uuid: str, page_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """One previewed page's full extracted text."""
    from app.models.knowledge import KBUrlPreviewPage

    _, preview = await _require_own_preview(uuid, preview_uuid, user)
    page = await KBUrlPreviewPage.find_one(
        KBUrlPreviewPage.preview_uuid == preview.uuid,
        KBUrlPreviewPage.page_id == page_id,
    )
    if not page:
        raise HTTPException(status_code=404, detail="Page not found")
    return {"page_id": page.page_id, "text": page.text}


@router.post("/{uuid}/add_urls/preview/{preview_uuid}/commit", response_model=None)
@limiter.limit("10/minute")
async def commit_url_preview(
    request: Request, uuid: str, preview_uuid: str, req: CommitUrlPreviewRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Add the kept pages of a finished preview, from the text that was shown."""
    from app.services import kb_url_preview
    from app.tasks.kb_validation_tasks import commit_url_preview_task

    kb, preview = await _require_own_preview(uuid, preview_uuid, user)
    if not req.page_ids:
        raise HTTPException(status_code=400, detail="No pages selected")
    if preview.status == "running":
        raise HTTPException(status_code=409, detail="The preview is still fetching pages")
    if not await kb_url_preview.claim_for_commit(preview):
        raise HTTPException(status_code=409, detail="This preview was already added or has failed")
    kb.status = "building"
    await kb.save()
    commit_url_preview_task.delay(preview.uuid, req.page_ids)
    return {"ok": True, "queued": len(req.page_ids)}


@router.post("/{uuid}/source/{source_uuid}/refresh", response_model=None)
@limiter.limit("10/minute")
async def refresh_source(
    request: Request, uuid: str, source_uuid: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Re-fetch a URL source from its page and rebuild its chunks in place.

    Re-adding an existing URL is a no-op and ``/reingest`` re-embeds the stored
    snapshot, so before this the only way to pick up a revised page was to
    remove and re-add the source. Runs on a worker (a fetch + embed can take
    minutes for a large PDF); the KB reports ``building`` and the source
    ``processing`` until it lands. A failed fetch keeps the previous text.
    """
    from app.models.knowledge import KnowledgeBaseSource

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    source = await KnowledgeBaseSource.find_one(
        {"uuid": source_uuid, "knowledge_base_uuid": kb.uuid},
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    if source.source_type != "url" or not source.url:
        raise HTTPException(
            status_code=400,
            detail="Only URL sources can be refreshed — re-upload the document to update a document source",
        )
    from app.services import kb_url_refresh

    # Queued counts as in progress too — a second click used to queue a
    # second fetch of the same page.
    if kb_url_refresh.is_in_flight(source, datetime.datetime.now(tz=datetime.timezone.utc)):
        raise HTTPException(status_code=409, detail="This source is already being refreshed")

    from app.tasks.kb_validation_tasks import refresh_url_source_task

    source.status = "pending"
    queued_at = datetime.datetime.now(tz=datetime.timezone.utc)
    source.refresh_queued_at = queued_at
    await source.save()
    # From the local value: save() merges back what Mongo returns, which is
    # naive, so reading the stamp off the source here dropped its timezone.
    queued_stamp = queued_at.isoformat()
    kb.status = "building"
    await kb.save()
    refresh_url_source_task.delay(kb.uuid, source.uuid, queued_stamp)
    return {"ok": True, "status": "queued", "source_uuid": source.uuid}


@router.post("/{uuid}/source/{source_uuid}/accept_review", response_model=None)
@limiter.limit("10/minute")
async def accept_source_review(
    request: Request, uuid: str, source_uuid: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Add a held web page anyway, after the user has read what was found.

    The findings shown are recorded as accepted and the page is fetched again
    through the normal refresh, so what gets indexed is the page as it is now,
    held again only for hidden or AI-addressed text the user has not seen.
    """
    from app.models.knowledge import KnowledgeBaseSource
    from app.services import kb_url_refresh

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    source = await KnowledgeBaseSource.find_one(
        {"uuid": source_uuid, "knowledge_base_uuid": kb.uuid},
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    if not source.review_findings:
        raise HTTPException(status_code=409, detail="This source has nothing waiting for review")
    if kb_url_refresh.is_in_flight(source, datetime.datetime.now(tz=datetime.timezone.utc)):
        raise HTTPException(status_code=409, detail="This source is already being refreshed")

    accepted = list(source.accepted_finding_fingerprints or [])
    accepted += [
        f["fingerprint"] for f in source.review_findings
        if isinstance(f, dict) and f.get("fingerprint") and f["fingerprint"] not in accepted
    ]
    source.accepted_finding_fingerprints = accepted
    source.review_findings = []
    await source.save()
    await kb_url_refresh.queue_refresh(kb, [source])
    kb.status = "building"
    await kb.save()
    return {"ok": True, "status": "queued", "source_uuid": source.uuid}


@router.post("/{uuid}/source/{source_uuid}/reprocess", response_model=None)
@limiter.limit("10/minute")
async def reprocess_source(
    request: Request, uuid: str, source_uuid: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Run one source through extraction, chunking and embedding again, in place.

    Web sources re-fetch (the same work as ``/refresh``). Document sources
    re-index the document's text, re-reading the document first only when it
    has no usable text. The response's ``mode`` says which: ``refetch``,
    ``reindex``, ``reextract``, or ``waiting`` (an extraction already running
    will index it). The source reports ``pending``/``processing`` until it
    lands, then ``ready`` with its new chunk count and dates, or ``error``
    with the reason. 409 while already in progress.
    """
    from app.models.knowledge import KnowledgeBaseSource
    from app.services.kb_source_reprocess import ReprocessRefused, reprocess_source as _reprocess

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    source = await KnowledgeBaseSource.find_one(
        {"uuid": source_uuid, "knowledge_base_uuid": kb.uuid},
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    try:
        return await _reprocess(kb, source, user)
    except ReprocessRefused as e:
        raise HTTPException(status_code=e.status_code, detail=e.detail)


@router.post("/{uuid}/refresh-web-sources", response_model=None)
@limiter.limit("5/minute")
async def refresh_web_sources(request: Request, uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Re-fetch every web source in the KB, each exactly as its own Refresh
    would. Sources already being refreshed are left alone and counted in
    ``in_progress``. A failed fetch keeps that source's previous text."""
    from app.services import kb_url_refresh

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    result = await kb_url_refresh.refresh_all(kb)
    return {"ok": True, **result}


@router.get("/{uuid}/suggest-sources", response_model=None)
async def source_suggestions_available(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Whether topic search can run here: it needs web search configured.
    Add URLs hides the finder rather than offer one that cannot answer."""
    from app.services import kb_source_suggestions

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    await _require_manageable_kb(uuid, user, user_org_ancestry)
    return {"available": await kb_source_suggestions.is_available()}


@router.post("/{uuid}/suggest-sources", response_model=None)
@limiter.limit("10/minute")
async def suggest_sources(
    request: Request, uuid: str, req: SuggestSourcesRequest, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Web pages to add for a described topic, for the user to approve.
    Nothing is added here; approved pages go through ``add_urls``."""
    from app.exceptions import TrialSpendBlockedError
    from app.services import kb_source_suggestions

    topic = " ".join(req.topic.split())
    if len(topic) < 3:
        raise HTTPException(status_code=400, detail="Describe the topic in a few words")
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    try:
        result = await kb_source_suggestions.suggest_sources(kb, topic, user_id=user.user_id)
    except TrialSpendBlockedError:
        raise  # the AppError handler answers with the gate's own status
    except Exception as exc:
        logger.exception("Source suggestions failed for KB %s", uuid)
        raise HTTPException(status_code=502, detail=f"Could not search for pages: {exc}")
    if not result["available"]:
        raise HTTPException(status_code=409, detail="Web search is not configured on this deployment")
    if result["error"] and not result["suggestions"]:
        raise HTTPException(status_code=502, detail=f"Web search failed: {result['error']}")
    return result


@router.get("/{uuid}/source/{source_uuid}", response_model=KBSourceDetailResponse)
async def get_source_detail(uuid: str, source_uuid: str, user: User = Depends(get_current_user)) -> KBSourceDetailResponse:
    """Return full detail for a single source (for the inspector modal).

    Access is read-only: any user who can view the KB can inspect its sources.
    For URL sources, returns the cached extracted text. For document sources,
    returns the resolved SmartDocument title — the frontend renders the document
    itself via ``DocumentViewer`` against the document UUID.
    """
    from app.models.knowledge import KnowledgeBaseSource
    from app.models.document import SmartDocument

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid,
        user,
        user_org_ancestry=user_org_ancestry,
        allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    source = await KnowledgeBaseSource.find_one(
        {"uuid": source_uuid, "knowledge_base_uuid": kb.uuid},
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")

    document_title: str | None = None
    document_file = None
    # The inspector shows the full ingested text. URL sources cache it on
    # ``source.content``; document sources don't, so fall back to the
    # SmartDocument's extracted ``raw_text`` (the same text that was chunked
    # into the KB) — mirroring what export_knowledge_base does. The text is
    # shown to anyone who can view the KB; the *file* only to someone who
    # can open the document, and only if it is still there.
    content = source.content
    if source.source_type == "document" and source.document_uuid:
        doc = await SmartDocument.find_one(SmartDocument.uuid == source.document_uuid)
        if doc:
            document_title = doc.title
            if not content:
                content = doc.raw_text or None
            document_file = await _document_file_status(doc, user)

    # Crawled children (only meaningful when this source is itself a crawl parent)
    children = await KnowledgeBaseSource.find(
        {"knowledge_base_uuid": kb.uuid, "parent_source_uuid": source.uuid},
    ).to_list()
    child_titles = await _resolve_document_titles(children)
    child_exists = await _document_exists_map(children)
    child_warnings = await _document_warnings_map(children)

    return KBSourceDetailResponse(
        **_source_response(
            source,
            document_title=document_title,
            document_exists=(await _document_exists_map([source])).get(source.uuid),
            ingestion_warnings=(await _document_warnings_map([source])).get(source.uuid),
        ).model_dump(),
        content=content,
        document_file=document_file,
        crawl_enabled=bool(source.crawl_enabled),
        max_crawl_pages=int(source.max_crawl_pages or 5),
        parent_source_uuid=source.parent_source_uuid,
        crawled_urls=source.crawled_urls,
        skipped_urls=source.skipped_urls,
        child_sources=[
            _source_response(
                c,
                document_title=child_titles.get(c.document_uuid or ""),
                document_exists=child_exists.get(c.uuid),
                ingestion_warnings=child_warnings.get(c.uuid),
            )
            for c in children
        ],
    )


def _version_response(version: KnowledgeBaseSourceVersion | VersionSummary, *, is_current: bool) -> dict:
    from app.services.kb_source_versions import as_utc

    def iso(value: datetime.datetime | None) -> str | None:
        value = as_utc(value)
        return value.isoformat() if value else None

    return {
        "uuid": version.uuid,
        "number": version.number,
        "is_current": is_current,
        "origin": version.origin,
        "url": version.url,
        "url_title": version.url_title,
        "content_hash": version.content_hash,
        "char_count": version.char_count,
        "truncated": version.truncated,
        "captured_at": iso(version.captured_at),
        "in_effect_from": iso(version.in_effect_from),
        "superseded_at": iso(version.superseded_at),
        "last_confirmed_at": iso(version.last_confirmed_at),
    }


async def _viewable_source(uuid: str, source_uuid: str, user: User) -> KnowledgeBaseSource:
    """The source, for anyone who can view its KB — the same read access as
    the source inspector."""
    from app.models.knowledge import KnowledgeBaseSource

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    source = await KnowledgeBaseSource.find_one(
        {"uuid": source_uuid, "knowledge_base_uuid": kb.uuid},
    )
    if not source:
        raise HTTPException(status_code=404, detail="Source not found")
    return source


@router.get("/{uuid}/source/{source_uuid}/versions", response_model=KBSourceVersionListResponse)
async def list_source_versions(
    uuid: str,
    source_uuid: str,
    at: datetime.datetime | None = Query(None, description="Also report which version was in effect at this time (ISO 8601; no offset means UTC)"),
    user: User = Depends(get_current_user),
) -> KBSourceVersionListResponse:
    """The dated version history of a URL source, newest first.

    A refresh that finds new page text keeps the old text here instead of
    discarding it, so what the source said on any date it was used can be
    shown and proved after the page has changed.
    """
    from app.services import kb_source_versions

    source = await _viewable_source(uuid, source_uuid, user)
    # Summaries: the listing never needs the text, and one version can be
    # megabytes.
    versions = await kb_source_versions.list_version_summaries(source.uuid)
    in_effect = kb_source_versions.version_in_effect_at(versions, at) if at else None
    return KBSourceVersionListResponse(
        versions=[
            KBSourceVersionResponse(**_version_response(v, is_current=v.superseded_at is None))
            for v in versions
        ],
        at=kb_source_versions.as_utc(at).isoformat() if at else None,
        in_effect_version_uuid=in_effect.uuid if in_effect else None,
    )


@router.get("/{uuid}/source/{source_uuid}/versions/compare", response_model=KBSourceVersionCompareResponse)
async def compare_source_versions(
    uuid: str,
    source_uuid: str,
    base: str = Query(..., description="uuid of the older version"),
    target: str = Query(..., description="uuid of the newer version"),
    user: User = Depends(get_current_user),
) -> KBSourceVersionCompareResponse:
    """A line diff between two versions of a source's text."""
    from app.services import kb_source_versions

    source = await _viewable_source(uuid, source_uuid, user)
    base_v = await kb_source_versions.get_version(source.uuid, base)
    target_v = await kb_source_versions.get_version(source.uuid, target)
    if not base_v or not target_v:
        raise HTTPException(status_code=404, detail="Version not found")
    diff = await kb_source_versions.compare_versions(base_v, target_v)
    return KBSourceVersionCompareResponse(
        base=KBSourceVersionResponse(**_version_response(base_v, is_current=base_v.superseded_at is None)),
        target=KBSourceVersionResponse(**_version_response(target_v, is_current=target_v.superseded_at is None)),
        identical=base_v.content_hash == target_v.content_hash,
        **diff,
    )


@router.get("/{uuid}/source/{source_uuid}/versions/{version_uuid}", response_model=KBSourceVersionDetailResponse)
async def get_source_version(
    uuid: str, source_uuid: str, version_uuid: str, user: User = Depends(get_current_user),
) -> KBSourceVersionDetailResponse:
    """One version of a source, with the full text it held."""
    from app.services import kb_source_versions

    source = await _viewable_source(uuid, source_uuid, user)
    version = await kb_source_versions.get_version(source.uuid, version_uuid)
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")
    return KBSourceVersionDetailResponse(
        **_version_response(version, is_current=version.superseded_at is None),
        content=version.content,
    )


@router.patch("/{uuid}/source/{source_uuid}", response_model=KBSourceResponse)
async def update_source(
    uuid: str,
    source_uuid: str,
    req: UpdateSourceRequest,
    user: User = Depends(get_current_user),
) -> KBSourceResponse:
    """Update a single source within a KB.

    Send ``custom_name`` to set a user-facing label, ``source_reference`` to
    set the verifiable provenance shown as "Source: …", or
    ``amends_source_uuids`` to say which sources in this KB this one revises.
    Only fields explicitly present in the request are applied; an empty string
    (or list) clears that field.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    # Only touch fields the client actually sent — a PATCH that sets just
    # source_reference must not clear an existing custom_name (and vice versa).
    fields_set = req.model_fields_set
    source = None
    if "custom_name" in fields_set:
        source = await svc.update_source_name(kb, source_uuid, req.custom_name)
    if "source_reference" in fields_set:
        source = await svc.set_source_reference(kb, source_uuid, req.source_reference)
    if "amends_source_uuids" in fields_set:
        try:
            source = await svc.set_source_amends(kb, source_uuid, req.amends_source_uuids or [])
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    titles = await _resolve_document_titles([source])
    return _source_response(
        source,
        document_title=titles.get(source.document_uuid or ""),
        document_exists=(await _document_exists_map([source])).get(source.uuid),
        ingestion_warnings=(await _document_warnings_map([source])).get(source.uuid),
    )


@router.delete("/{uuid}/source/{source_uuid}", response_model=None)
async def remove_source(uuid: str, source_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    ok = await svc.remove_source(kb, source_uuid)
    if not ok:
        raise HTTPException(status_code=404, detail="Source not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@router.post("/{uuid}/validate", response_model=None)
async def validate_knowledge_base(
    uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Run validation on a KB.

    Optional JSON body:
      - mode: "judge" (default) or "judge+baseline" (analysis mode with lift).
      - skip_judge: bool — skip the LLM judge entirely (cheap re-run).
      - async: bool — enqueue a Celery task and return {task_id} instead of running inline.
      - request_id: UUID — reuse this ID and options to recover a lost start response.
      - query_uuids: list[str] — run only these test queries (a smoke test).
        The run lands in history and exports like any other but is tagged
        so it never becomes the KB's quality score. 400 when empty, when more
        than ``_VALIDATE_SELECTED_MAX`` are given, or when any of them is not
        a test query of this KB (a stale selection must not shrink silently).
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    body: dict = {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    mode = (body.get("mode") or "judge").strip()
    if mode not in ("judge", "judge+baseline"):
        mode = "judge"
    skip_judge = bool(body.get("skip_judge", False))
    async_run = bool(body.get("async", False))

    query_uuids: list[str] | None = None
    if "query_uuids" in body:
        raw = body.get("query_uuids")
        if not isinstance(raw, list) or not raw or not all(isinstance(u, str) and u for u in raw):
            raise HTTPException(status_code=400, detail="query_uuids must be a non-empty list of test query uuids")
        query_uuids = list(dict.fromkeys(raw))
        if len(query_uuids) > _VALIDATE_SELECTED_MAX:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot run more than {_VALIDATE_SELECTED_MAX} selected test queries at once "
                    f"({len(query_uuids)} requested) — narrow the selection or run a full validation"
                ),
            )
    options = {"mode": mode, "skip_judge": skip_judge, "query_uuids": query_uuids}
    if async_run:
        from app.services.kb_validation_lifecycle import existing_validation
        existing = await existing_validation(kb.uuid, user.user_id, options, body.get("request_id"))
        if existing:
            return existing

    if query_uuids is not None:
        from app.models.kb_test_query import KBTestQuery
        owned = await KBTestQuery.find(
            {"knowledge_base_uuid": kb.uuid, "uuid": {"$in": query_uuids}},
        ).count()
        if owned == 0:
            raise HTTPException(status_code=400, detail="None of the selected test queries belong to this knowledge base")
        # A stale selection (queries deleted or regenerated since the list was
        # loaded) must not quietly shrink into a smaller run: the service would
        # drop the unknown uuids and the row would say "selected 2/150" when the
        # user picked 5. Refuse and say how many are gone.
        if owned != len(query_uuids):
            missing = len(query_uuids) - owned
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{missing} of the {len(query_uuids)} selected test queries no longer exist on this "
                    "knowledge base — refresh the list and select again"
                ),
            )

    if async_run:
        from app.services.kb_validation_lifecycle import start_validation
        return await start_validation(kb.uuid, user.user_id, options, body.get("request_id"))

    from app.services import kb_validation_service
    result = await kb_validation_service.run_kb_validation(
        kb.uuid, user.user_id, mode=mode, skip_judge=skip_judge, query_uuids=query_uuids,
    )
    return result


@router.get("/{uuid}/validation-tasks/active", response_model=None)
async def get_active_validation_task(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(uuid, user, user_org_ancestry=ancestry, allow_admin=True)
    if not kb:
        raise HTTPException(404, "Knowledge base not found")
    from app.services.kb_validation_lifecycle import active_validation
    return await active_validation(kb.uuid, user.user_id)


@router.get("/{uuid}/validation-tasks/{task_id}", response_model=None)
async def get_validation_task(uuid: str, task_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(uuid, user, user_org_ancestry=ancestry, allow_admin=True)
    if not kb:
        raise HTTPException(404, "Knowledge base not found")
    from app.services.kb_validation_lifecycle import validation_status
    return await validation_status(kb.uuid, user.user_id, task_id)


@router.get("/{uuid}/validation-grader", response_model=None)
async def get_validation_grader(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """The model that will grade this KB's next validation run.

    One system-wide setting (Admin → System Config), shown on the Run tab
    before a run starts so nobody has to infer it from History afterwards.
    ``configured`` is False when it is the system default by omission;
    ``fallback`` is set when the configured grader is no longer available.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.models.system_config import SystemConfig
    from app.services.config_service import get_validation_judge_model

    model, fallback = await get_validation_judge_model()
    cfg = await SystemConfig.get_config()
    configured = bool((getattr(cfg, "validation_judge_model", "") or "").strip())
    return {"model": model or None, "configured": configured, "fallback": fallback}


@router.get("/{uuid}/source-health", response_model=None)
async def get_source_health(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.services import kb_validation_service
    return await kb_validation_service.check_source_health(kb.uuid)


@router.get("/{uuid}/quality", response_model=None)
async def get_kb_quality(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.services import quality_service
    history = await quality_service.get_quality_history("knowledge_base", kb.uuid)
    contract = await quality_service.get_quality_contract_status("knowledge_base", kb.uuid)
    # The tier the panel and chat show, from the same function.
    badge = await quality_service.kb_quality_status(kb.uuid)
    return {"history": history, "contract": contract, "badge": badge}


@router.get("/{uuid}/validation-runs/{run_uuid}/export", response_model=None)
async def export_kb_validation_run(
    uuid: str,
    run_uuid: str,
    format: str = Query("csv", pattern="^(csv|xlsx|json)$"),
    user: User = Depends(get_current_user),
) -> Response:
    """Download the per-query results of a KB validation run so evaluators can
    analyze, document, and compare runs outside Vandalizer.

    One row per test query: question, expected answer (recorded on the run, so
    it survives the live test query being deleted; older runs fall back to
    re-joining the current set), actual and baseline answers, judge
    score/verdict/reasoning, retrieved sources, and run-level metadata (judge
    model, mode, catalog version, run date).

    ``run_uuid`` may be ``latest`` to export the most recent full validation
    run. ``format`` is ``csv`` (default), ``xlsx``, or ``json``. Uses the same
    view gate as the quality history — evaluators don't need manage rights.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    def _has_details(run: ValidationRun) -> bool:
        return bool((run.result_snapshot or {}).get("retrieval_precision"))

    def _is_full_run(run: ValidationRun) -> bool:
        # "latest" means the latest full run; a smoke test over chosen
        # queries exports only by its own uuid.
        return _has_details(run) and getattr(run, "source", None) != SMOKE_TEST_SOURCE

    if run_uuid == "latest":
        recent = await (
            ValidationRun.find(
                ValidationRun.item_kind == "knowledge_base",
                ValidationRun.item_id == kb.uuid,
                ValidationRun.run_type == "kb_validation",
            )
            .sort("-created_at")
            .limit(30)
            .to_list()
        )
        vr = next((r for r in recent if _is_full_run(r)), None)
        if not vr:
            raise HTTPException(
                status_code=404,
                detail="No validation results found. Run a validation first.",
            )
    else:
        vr = await ValidationRun.find_one(
            ValidationRun.uuid == run_uuid,
            ValidationRun.item_kind == "knowledge_base",
            ValidationRun.item_id == kb.uuid,
        )
        if not vr:
            raise HTTPException(status_code=404, detail="Validation run not found")
        if not _has_details(vr):
            raise HTTPException(
                status_code=400,
                detail=(
                    "This timeline entry has no per-query results to export "
                    "(it records an optimizer apply, not a validation run)."
                ),
            )

    from app.models.kb_test_query import KBTestQuery
    from app.models.system_config import SystemConfig
    from app.services.kb_validation_export import (
        build_kb_validation_results_export,
        render_results_csv,
        render_results_xlsx,
    )

    test_queries = await KBTestQuery.find(
        {"knowledge_base_uuid": kb.uuid},
    ).to_list()
    sys_cfg = await SystemConfig.get_config()

    payload, run_meta, rows = build_kb_validation_results_export(
        kb=kb,
        vr=vr,
        test_queries=test_queries,
        catalog_version=getattr(sys_cfg, "catalog_version", None),
        exported_by_user_id=user.user_id,
        exported_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    safe_title = re.sub(r"[^A-Za-z0-9_.-]+", "_", kb.title or "knowledge_base").strip("_")
    stamp = vr.created_at.strftime("%Y%m%d-%H%M%S") if vr.created_at else "run"
    base_name = f"{safe_title or 'knowledge_base'}-validation-{stamp}-{vr.uuid[:8]}"

    if format == "json":
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": content_disposition(f"{base_name}.json")},
        )
    if format == "xlsx":
        from fastapi.responses import Response

        return Response(
            content=render_results_xlsx(run_meta, rows, payload.get("kb_sources")),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": content_disposition(f"{base_name}.xlsx")},
        )
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(
        content=render_results_csv(run_meta, rows),
        media_type="text/csv",
        headers={"Content-Disposition": content_disposition(f"{base_name}.csv")},
    )


@router.get("/{uuid}/feedback-impact", response_model=None)
async def get_kb_feedback_impact(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Thumbs-up rate on chat answers grounded in this KB, before vs after the
    most recent applied optimization. Drives the Idle hero "tuned KBs are X%
    more helpful" callout — only renders client-side once ``n_after >= 10``.

    Returns ``thumbs_up_rate_*`` as 0..1 ratios (``null`` when the window has
    no feedback) and ``applied_at`` so the UI can phrase the time delta. When
    no optimization has been applied yet (``applied_at`` null), only an
    overall thumbs-up rate is returned so the caller can still show "current
    helpfulness" if it wants to.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")

    from app.models.feedback import ChatFeedback
    from app.models.kb_optimization_run import KBOptimizationRun

    applied_run = None
    if kb.rag_config_override_run_uuid:
        applied_run = await KBOptimizationRun.find_one(
            {"uuid": kb.rag_config_override_run_uuid},
        )
    applied_at = applied_run.applied_at if applied_run else None

    async def _count(rating: str, after: bool | None) -> int:
        """Count thumbs of ``rating`` for this KB. ``after``: True for
        ``created_at > applied_at``, False for ``< applied_at``, None for all."""
        q: dict = {"kb_uuid": kb.uuid, "rating": rating}
        if after is True and applied_at is not None:
            q["created_at"] = {"$gt": applied_at}
        elif after is False and applied_at is not None:
            q["created_at"] = {"$lt": applied_at}
        return await ChatFeedback.find(q).count()

    if applied_at is None:
        up = await _count("up", None)
        down = await _count("down", None)
        total = up + down
        return {
            "applied_at": None,
            "thumbs_up_rate_before": None,
            "thumbs_up_rate_after": None,
            "n_before": 0,
            "n_after": 0,
            "thumbs_up_rate_overall": (up / total) if total > 0 else None,
            "n_overall": total,
        }

    up_after = await _count("up", True)
    down_after = await _count("down", True)
    up_before = await _count("up", False)
    down_before = await _count("down", False)
    n_after = up_after + down_after
    n_before = up_before + down_before

    return {
        "applied_at": applied_at.isoformat() if applied_at else None,
        "thumbs_up_rate_before": (up_before / n_before) if n_before > 0 else None,
        "thumbs_up_rate_after": (up_after / n_after) if n_after > 0 else None,
        "n_before": n_before,
        "n_after": n_after,
        "thumbs_up_rate_overall": (
            (up_before + up_after) / (n_before + n_after)
            if (n_before + n_after) > 0 else None
        ),
        "n_overall": n_before + n_after,
    }


# ---------------------------------------------------------------------------
# Test Queries
# ---------------------------------------------------------------------------


def _serialize_test_query(q: KBTestQuery) -> dict:
    return {
        "uuid": q.uuid,
        "query": q.query,
        "expected_source_labels": q.expected_source_labels,
        "expected_answer_contains": q.expected_answer_contains,
        "expected_answer": q.expected_answer,
        "category": q.category,
        "notes": getattr(q, "notes", None),
        "external_id": getattr(q, "external_id", None),
        "import_batch_id": getattr(q, "import_batch_id", None),
        "import_batch_label": getattr(q, "import_batch_label", None),
        "import_batch_at": (
            _iso_or_none(getattr(q, "import_batch_at", None))
        ),
        "auto_generated": q.auto_generated,
        "source_chunk_ids": q.source_chunk_ids,
        "last_judged_score": q.last_judged_score,
        "last_judged_at": q.last_judged_at.isoformat() if q.last_judged_at else None,
        "created_at": q.created_at.isoformat() if q.created_at else None,
        "updated_at": _iso_or_none(getattr(q, "updated_at", None)),
    }


@router.get("/{uuid}/test-queries", response_model=None)
async def list_test_queries(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.models.kb_test_query import KBTestQuery
    # Read-only: a member who can only view the KB lands here, so nothing is
    # written. Auto-generated queries from before IDs existed get theirs on
    # the next generation or import (kb_test_query_ids.backfill_auto_query_ids).
    queries = await KBTestQuery.find(
        KBTestQuery.knowledge_base_uuid == kb.uuid,
    ).sort("-created_at").to_list()
    return {"test_queries": [_serialize_test_query(q) for q in queries]}


@router.post("/{uuid}/test-queries", response_model=None)
async def create_test_query(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    body = await request.json()
    query = body.get("query", "").strip()
    if not query:
        raise HTTPException(status_code=400, detail="Query is required")
    from app.models.kb_test_query import KBTestQuery
    tq = KBTestQuery(
        knowledge_base_uuid=kb.uuid,
        query=query,
        expected_source_labels=body.get("expected_source_labels", []),
        expected_answer_contains=body.get("expected_answer_contains"),
        expected_answer=body.get("expected_answer"),
        category=body.get("category"),
        notes=body.get("notes"),
        external_id=body.get("external_id"),
        user_id=user.user_id,
    )
    await tq.insert()
    return _serialize_test_query(tq)


# Uploads are sent base64-encoded in a JSON body (the codebase's file-upload
# convention — see files.py). 5 MB of encoded spreadsheet is far beyond any
# real 500-row test set, so treat larger payloads as a mistake.
_TEST_QUERY_IMPORT_MAX_BYTES = 5 * 1024 * 1024


@router.post("/{uuid}/test-queries/import", response_model=None)
async def import_test_queries(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Bulk-import test queries from an uploaded CSV/XLSX file.

    Body: ``{"filename": str, "content_base64": str}``.

    Rows with an ID matching an existing query's ``external_id`` update that
    query in place, so evaluators can re-import the same spreadsheet across KB
    versions without duplicating the set. Rows without an ID that exactly match
    an existing question are skipped for the same reason. Row-level problems
    (e.g. a missing question) are reported per-row without failing the import;
    file-level problems (wrong format, no question column) return 400.
    """
    import base64
    import datetime as _datetime
    import uuid as _uuid

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    body = await request.json()
    filename = (body.get("filename") or "").strip()
    content_b64 = body.get("content_base64") or ""
    if not filename or not content_b64:
        raise HTTPException(status_code=400, detail="filename and content_base64 are required")
    try:
        data = base64.b64decode(content_b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="content_base64 is not valid base64")
    if len(data) > _TEST_QUERY_IMPORT_MAX_BYTES:
        raise HTTPException(status_code=413, detail="File is too large (5 MB limit)")

    from app.services.kb_test_query_import import (
        TestQueryImportError,
        parse_test_query_import,
    )
    # The parser needs these to tell "one source whose name has a comma in it"
    # from "two sources". Resolving them is best-effort: a lookup failure should
    # degrade to comma-splitting, not fail the upload.
    try:
        known_names = await kb_source_names(kb.uuid)
    except Exception:
        known_names = []
    try:
        rows, row_errors = parse_test_query_import(
            filename, data, known_source_names=known_names,
        )
    except TestQueryImportError as e:
        raise HTTPException(status_code=400, detail=str(e))

    from app.models.kb_test_query import KBTestQuery
    from app.services.kb_test_query_ids import backfill_auto_query_ids
    # A write path, so auto-generated queries from before IDs existed get
    # theirs now (listing never writes). The import must still go through if
    # the backfill cannot.
    try:
        await backfill_auto_query_ids(kb)
    except Exception:
        logger.exception("Could not backfill auto-query IDs for KB %s", kb.uuid)
    existing = await KBTestQuery.find(
        KBTestQuery.knowledge_base_uuid == kb.uuid,
    ).to_list()
    by_external_id = {
        q.external_id: q for q in existing if getattr(q, "external_id", None)
    }
    seen_questions = {q.query.strip().lower() for q in existing}

    created = updated = skipped = 0
    now = _datetime.datetime.now(tz=_datetime.timezone.utc)
    # Every row this file writes — new or updated — joins one batch, so the
    # Run tab can validate exactly this file's questions on their own.
    batch_id = _uuid.uuid4().hex
    batch = {
        "import_batch_id": batch_id,
        "import_batch_label": filename[:200],
        "import_batch_at": now,
    }
    for row in rows:
        target = by_external_id.get(row["external_id"]) if row["external_id"] else None
        if target is not None:
            target.query = row["query"]
            target.expected_answer = row["expected_answer"]
            target.expected_answer_contains = row["expected_answer_contains"]
            target.expected_source_labels = row["expected_source_labels"]
            target.category = row["category"]
            target.notes = row["notes"]
            target.updated_at = now
            target.import_batch_id = batch_id
            target.import_batch_label = filename[:200]
            target.import_batch_at = now
            await target.save()
            seen_questions.add(row["query"].strip().lower())
            updated += 1
            continue
        if not row["external_id"] and row["query"].strip().lower() in seen_questions:
            skipped += 1
            continue
        tq = KBTestQuery(
            knowledge_base_uuid=kb.uuid,
            query=row["query"],
            expected_answer=row["expected_answer"],
            expected_answer_contains=row["expected_answer_contains"],
            expected_source_labels=row["expected_source_labels"],
            category=row["category"],
            notes=row["notes"],
            external_id=row["external_id"],
            user_id=user.user_id,
            **batch,
        )
        await tq.insert()
        seen_questions.add(row["query"].strip().lower())
        if row["external_id"]:
            # A later row repeating the same ID updates this record instead of
            # inserting a duplicate.
            by_external_id[row["external_id"]] = tq
        created += 1

    # An expected-source label that matches no source in this KB can never be
    # credited, so every question carrying one scores 0 retrieval precision and
    # drags the KB's score down for a labelling mismatch rather than a
    # retrieval failure. Silently importing those is how a run ends up with an
    # unexplainable precision number, so report them as warnings.
    try:
        unmatched = await _unmatched_source_labels(kb, rows)
    except Exception:
        # The questions are already saved. A warning we failed to compute must
        # not turn a successful import into a 500 the user reads as data loss.
        logger.exception(
            "Could not check expected-source labels for KB %s", kb.uuid,
        )
        unmatched = []

    logger.info(
        "Test-query import for KB %s by user %s: %d created, %d updated, "
        "%d skipped, %d row errors, %d unmatched source labels (%s)",
        kb.uuid, user.user_id, created, updated, skipped, len(row_errors),
        len(unmatched), filename,
    )
    return {
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total_rows": len(rows) + len(row_errors),
        "errors": row_errors,
        "unmatched_source_labels": unmatched,
        # None when the file wrote nothing, so there is no batch to select.
        "import_batch_id": batch_id if (created or updated) else None,
    }


async def kb_source_names(kb_uuid: str) -> list[str]:
    """Every source name in a KB, as ingestion writes it into ChromaDB.

    Mirrors ``get_kb_manifest``'s resolution, and that matters: resolving a
    name as ``custom_name or url_title or url`` leaves a *document*-backed
    source with an empty name, because those two fields are only set for URL
    sources. Ingestion writes the document's title (``knowledge_base_tasks``),
    and that title is what a validation run matches against — so dropping them
    made every correct label in a document KB look unmatched.
    """
    sources = await svc.get_kb_sources(kb_uuid)
    titles = await svc.resolve_document_titles(sources)

    names: list[str] = []
    for s in sources:
        name = s.custom_name
        if not name:
            if s.source_type == "url":
                name = s.url_title or s.url
            else:
                name = titles.get(s.document_uuid or "") or s.document_uuid
        if name:
            names.append(name)
    return names


async def _unmatched_source_labels(kb: KnowledgeBase, rows: list[dict]) -> list[dict]:
    """Expected-source labels in ``rows`` that match no source name in ``kb``.

    Uses the same substring rule the validation run scores with
    (``kb_validation_service``), so a label reported clean here is one that run
    can actually credit.
    """
    names = [n.lower() for n in await kb_source_names(kb.uuid)]

    counts: dict[str, int] = {}
    for row in rows:
        for label in row["expected_source_labels"]:
            key = label.strip()
            if not key:
                continue
            if any(key.lower() in name for name in names):
                continue
            counts[key] = counts.get(key, 0) + 1

    return [
        {"label": label, "questions": n}
        for label, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


async def _require_manageable_kb(uuid: str, user: User, user_org_ancestry: list[str] | None) -> KnowledgeBase:
    """Resolve a KB for a manage-level action, distinguishing "no such KB" from
    "KB exists but you may not manage it".

    A bare manage lookup collapses both cases into a 404 "Knowledge base not
    found". That's misleading when the KB is sitting right there in the user's
    list (e.g. a bookmarked verified KB), and it leaves no trace in the logs —
    so a frontend/backend permission-gate mismatch reads as a missing record.
    Here we fall back to a view-level check: a viewable-but-unmanageable KB
    returns an actionable 403 and logs the role context needed to diagnose the
    gate; a genuinely missing/invisible KB still returns 404.
    """
    kb = await svc.get_knowledge_base(
        uuid, user, manage=True, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if kb:
        return kb
    viewable = await svc.get_knowledge_base(
        uuid, user, manage=False, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if viewable:
        logger.warning(
            "KB manage denied: user=%s (admin=%s examiner=%s) cannot manage KB %s "
            "(owner=%s verified=%s shared_with_team=%s) — has view access only",
            user.user_id, user.is_admin, user.is_examiner, viewable.uuid,
            viewable.user_id, viewable.verified, viewable.shared_with_team,
        )
        raise HTTPException(
            status_code=403,
            detail="You don't have permission to manage this knowledge base.",
        )
    logger.info(
        "KB manage lookup miss: user=%s requested manage on KB %s — not found or not visible",
        user.user_id, uuid,
    )
    raise HTTPException(status_code=404, detail="Knowledge base not found")


@router.post("/{uuid}/reingest", response_model=None)
async def reingest_knowledge_base(
    uuid: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Re-chunk and re-embed every source in the KB from stored text.

    Applies chunking improvements (e.g. table-aware splitting) to existing
    collections without re-uploading files. Runs as a background task; the KB
    reports ``building`` until it completes.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    kb.status = "building"
    await kb.save()

    from app.tasks.knowledge_base_tasks import kb_reingest
    task = kb_reingest.delay(kb.uuid)
    return {"task_id": task.id, "status": "queued"}


@router.post("/{uuid}/test-queries/generate", response_model=None)
async def generate_test_queries(
    uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Auto-generate KBTestQuery records from KB content using an LLM.

    Body:
      - coverage: "quick" | "standard" | "exhaustive" (default "standard").
      - async: bool — if true, enqueue Celery task and return {task_id}.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    body: dict = {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    coverage = (body.get("coverage") or "standard").strip()
    if coverage not in ("quick", "standard", "exhaustive"):
        coverage = "standard"
    async_run = bool(body.get("async", False))

    if async_run:
        from app.tasks.kb_validation_tasks import generate_test_queries_task
        task = generate_test_queries_task.delay(kb.uuid, user.user_id, coverage)
        return {"task_id": task.id, "status": "queued"}

    from app.services.kb_question_generator import KBQuestionGenerator
    try:
        created = await KBQuestionGenerator().generate(
            kb.uuid, user.user_id, coverage=coverage, persist=True,
        )
    except ValueError as e:
        # Expected, actionable conditions (empty KB, no model configured,
        # unparseable generator output) — surface the message to the user.
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        # Unexpected failure — most often a transient LLM/provider error on the
        # inline generation call. Log with context so it's diagnosable, and
        # return a clean 502 instead of an opaque 500 with no detail.
        logger.exception(
            "Test-query generation failed for KB %s (user=%s, coverage=%s): %s",
            kb.uuid, user.user_id, coverage, e,
        )
        raise HTTPException(
            status_code=502,
            detail="Question generation failed (the language model call did not "
            "complete). Please try again; if it persists, generate in the "
            "background instead.",
        )
    return {
        "created": len(created),
        "test_queries": [_serialize_test_query(q) for q in created],
    }



def _generation_failure_message(raw: str) -> str:
    """What to tell the person whose question-generation task failed, from the
    failure's type name and text (often all the result backend preserves)."""
    from app.services.llm_service import is_call_deadline_text

    lowered = raw.lower()
    # The spent call budget is recognised by its type name or stable wording,
    # not by happening to quote a provider error that says "timed out".
    if is_call_deadline_text(raw) or any(
        s in lowered for s in ("connection error", "modelapierror", "timed out", "timeout")
    ):
        return (
            "The language model was briefly unreachable, so question generation "
            "didn't finish. Please try again in a moment."
        )
    return "Question generation failed. Please try again."


@router.get("/{uuid}/test-queries/generate/status", response_model=None)
async def test_query_generation_status(
    uuid: str,
    task_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Poll an async test-query generation task (dispatched with async=true).

    Returns ``{status}`` while the task is pending/running, ``{status:
    "completed", created, test_queries}`` once the worker has persisted the
    queries (serialized in generation order), or ``{status: "failed", error}``
    if the task raised. Lets the frontend run generation off the request path —
    the inline LLM call could exceed the proxy's gateway timeout and surface as
    a 502 on larger KBs / slower models.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    from celery.result import AsyncResult
    from app.celery_app import celery

    result = AsyncResult(task_id, app=celery)
    if not result.ready():
        return {"status": result.state}
    if result.successful():
        payload = result.result if isinstance(result.result, dict) else {}
        uuids = payload.get("uuids", [])
        from app.models.kb_test_query import KBTestQuery
        rows = await KBTestQuery.find(
            {"uuid": {"$in": uuids}, "knowledge_base_uuid": kb.uuid},
        ).to_list()
        # Preserve the generation order the task reported.
        by_uuid = {q.uuid: q for q in rows}
        ordered = [by_uuid[u] for u in uuids if u in by_uuid]
        return {
            "status": "completed",
            "created": len(ordered),
            "test_queries": [_serialize_test_query(q) for q in ordered],
        }
    # The task failed. Celery often can't reconstruct the original exception
    # type across the result backend, so ``result.result`` is a generic whose
    # str is an opaque class repr — never surface that raw. Log it for
    # diagnosis and return a clean, actionable message instead.
    err = result.result
    raw = f"{type(err).__name__}: {err}" if isinstance(err, BaseException) else str(err)
    logger.warning(
        "Test-query generation task %s failed for KB %s: %s", task_id, kb.uuid, raw,
    )
    return {"status": "failed", "error": _generation_failure_message(raw)}


@router.patch("/{uuid}/test-queries/{query_uuid}", response_model=None)
async def update_test_query(
    uuid: str, query_uuid: str, request: Request, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Edit a test query's user-authored fields.

    Partial update: only keys present in the body are touched, so the caller
    can send just the field(s) that changed. Judge metadata (scores, source
    chunk ids, auto_generated) is server-owned and not editable here.
    """
    import datetime as _datetime

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    from app.models.kb_test_query import KBTestQuery
    tq = await KBTestQuery.find_one(
        KBTestQuery.uuid == query_uuid,
        KBTestQuery.knowledge_base_uuid == kb.uuid,
    )
    if not tq:
        raise HTTPException(status_code=404, detail="Test query not found")
    body = await request.json()
    if "query" in body:
        query = (body.get("query") or "").strip()
        if not query:
            raise HTTPException(status_code=400, detail="Query cannot be empty")
        tq.query = query
    if "expected_answer" in body:
        tq.expected_answer = body.get("expected_answer") or None
    if "expected_answer_contains" in body:
        tq.expected_answer_contains = body.get("expected_answer_contains") or None
    if "expected_source_labels" in body:
        tq.expected_source_labels = body.get("expected_source_labels") or []
    if "category" in body:
        tq.category = body.get("category") or None
    if "notes" in body:
        tq.notes = body.get("notes") or None
    if "external_id" in body:
        tq.external_id = body.get("external_id") or None
    tq.updated_at = _datetime.datetime.now(tz=_datetime.timezone.utc)
    await tq.save()
    return _serialize_test_query(tq)


@router.delete("/{uuid}/test-queries/{query_uuid}", response_model=None)
async def delete_test_query(uuid: str, query_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    from app.models.kb_test_query import KBTestQuery
    tq = await KBTestQuery.find_one(
        KBTestQuery.uuid == query_uuid,
        KBTestQuery.knowledge_base_uuid == kb.uuid,
    )
    if not tq:
        raise HTTPException(status_code=404, detail="Test query not found")
    await tq.delete()
    return {"ok": True}


# A KB's test set is a curation surface, not a data store — a few hundred
# questions is a large one. Cap the batch well above that so a malformed
# client can't ask for an unbounded delete.
_TEST_QUERY_BULK_DELETE_MAX = 2000
# Upper bound on ``query_uuids`` for POST /{uuid}/validate ("Run selected").
# A selection that large is a full run in disguise — and an unbounded ``$in``
# list is a free way to make Mongo and the judge do arbitrary work.
_VALIDATE_SELECTED_MAX = 500


class BulkDeleteTestQueriesBody(BaseModel):
    """Typed so a malformed body is a 422 rather than an unhandled 500.

    Reading the body with ``await request.json()`` — the older convention in
    this router — raises on an empty or non-JSON body, and ``.get`` raises again
    on a valid JSON non-object such as ``[]``. Both surfaced as 500s.

    The element type is deliberately loose. Declaring ``list[str]`` would make
    a single junk entry reject the whole request, but a stale list left open in
    another tab is the normal case here, and it should still delete what it
    legitimately can. Non-strings are dropped below, as before.
    """

    query_uuids: list[Any]


@router.post("/{uuid}/test-queries/bulk-delete", response_model=None)
async def bulk_delete_test_queries(
    uuid: str,
    body: BulkDeleteTestQueriesBody,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Delete several test queries in one call.

    Body: ``{"query_uuids": [str, ...]}``. Only queries belonging to this KB
    are touched; ids that don't match (already deleted, or another KB's) are
    ignored rather than failing the batch, so a stale client list still
    removes everything it legitimately can. Returns ``{"deleted": int}``.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    query_uuids = list(dict.fromkeys(
        q for q in body.query_uuids if isinstance(q, str) and q.strip()
    ))
    if not query_uuids:
        raise HTTPException(status_code=400, detail="No test queries selected")
    if len(query_uuids) > _TEST_QUERY_BULK_DELETE_MAX:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete more than {_TEST_QUERY_BULK_DELETE_MAX} test queries at once",
        )
    from app.models.kb_test_query import KBTestQuery
    result = await KBTestQuery.find(
        {"knowledge_base_uuid": kb.uuid, "uuid": {"$in": query_uuids}},
    ).delete()
    deleted = getattr(result, "deleted_count", 0) or 0
    return {"deleted": deleted}


# ---------------------------------------------------------------------------
# Autovalidate (optimizer)
# ---------------------------------------------------------------------------


def _iso_utc(dt: datetime.datetime | None) -> str | None:
    """ISO-8601 string with an explicit UTC offset.

    Datetimes read back from Mongo are naive (the Motor client isn't tz_aware),
    so a bare ``.isoformat()`` emits no offset and browsers parse it as *local*
    time. For users west of UTC that pushes ``started_at`` into the future, so
    the live elapsed-time readout clamps to 0s for the whole run. Treat naive
    values as UTC so the wire format is unambiguous.
    """
    if dt is None:
        return None
    import datetime as _dt
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.timezone.utc)
    return dt.astimezone(_dt.timezone.utc).isoformat()


def _elapsed_seconds(started_at: datetime.datetime | None, completed_at: datetime.datetime | None) -> int | None:
    """Server-authoritative elapsed seconds for the live run timer.

    Computed on the server so the readout can't be corrupted by client/server
    clock skew. The elapsed counter previously did ``Date.now() - started_at``
    in the browser, mixing the client wall clock with the server-set start
    timestamp; on a drifted backend (e.g. a Docker VM that fell behind the host
    after sleep) that made the counter jump by the full skew the moment polling
    replaced the optimistic client-side seed. The frontend now ticks forward
    from this base using client-clock *deltas* only.
    """
    if started_at is None:
        return None
    import datetime as _dt
    start = started_at if started_at.tzinfo else started_at.replace(tzinfo=_dt.timezone.utc)
    end = completed_at or _dt.datetime.now(tz=_dt.timezone.utc)
    if end.tzinfo is None:
        end = end.replace(tzinfo=_dt.timezone.utc)
    return max(0, int((end - start).total_seconds()))


def _serialize_optimization_run(run: KBOptimizationRun) -> dict:
    return {
        "uuid": run.uuid,
        "kb_uuid": run.kb_uuid,
        "status": run.status,
        "phase": run.phase,
        "progress_message": run.progress_message,
        "current_trial_index": run.current_trial_index,
        "total_trials_planned": run.total_trials_planned,
        "best_score_so_far": run.best_score_so_far,
        "best_config_so_far": run.best_config_so_far,
        "token_budget": run.token_budget,
        "tokens_used": run.tokens_used,
        "estimated_cost_usd": run.estimated_cost_usd,
        "actual_cost_usd": run.actual_cost_usd,
        "baseline_no_kb_score": run.baseline_no_kb_score,
        "baseline_default_score": run.baseline_default_score,
        "optimized_score": run.optimized_score,
        "judge_variance": run.judge_variance,
        "judge_model": run.judge_model,
        "best_config": run.best_config,
        "trials": run.trials,
        "default_per_query_results": getattr(run, "default_per_query_results", []) or [],
        "no_kb_per_query_results": getattr(run, "no_kb_per_query_results", []) or [],
        "rng_seed": getattr(run, "rng_seed", None),
        "judge_prompt_version": getattr(run, "judge_prompt_version", None),
        "judge_temperature": getattr(run, "judge_temperature", None),
        "test_query_snapshot": getattr(run, "test_query_snapshot", None),
        "judge_variance_meta": getattr(run, "judge_variance_meta", None),
        "lift_ci": getattr(run, "lift_ci", None),
        "cross_judge": getattr(run, "cross_judge", None),
        "optimized_score_train": getattr(run, "optimized_score_train", None),
        "holdout_default_score": getattr(run, "holdout_default_score", None),
        "holdout_optimized_score": getattr(run, "holdout_optimized_score", None),
        "train_query_uuids": getattr(run, "train_query_uuids", []) or [],
        "holdout_query_uuids": getattr(run, "holdout_query_uuids", []) or [],
        "overfitting_warning": getattr(run, "overfitting_warning", False),
        "stopped_reason": getattr(run, "stopped_reason", None),
        "data_source_suggestions": run.data_source_suggestions,
        "options": run.options,
        "error_message": run.error_message,
        "error_code": getattr(run, "error_code", None),
        "started_at": _iso_utc(run.started_at),
        "completed_at": _iso_utc(run.completed_at),
        "elapsed_seconds": _elapsed_seconds(run.started_at, run.completed_at),
        "cancel_requested": run.cancel_requested,
        "previous_override": getattr(run, "previous_override", None),
        "applied_at": _iso_utc(getattr(run, "applied_at", None)),
        "reverted_at": _iso_utc(getattr(run, "reverted_at", None)),
        "tied_with_baseline": getattr(run, "tied_with_baseline", False),
        "apply_preview": getattr(run, "apply_preview", None),
        "default_config": getattr(run, "default_config", None),
        "judge_source": getattr(run, "judge_source", None),
        "judge_model_fallback": getattr(run, "judge_model_fallback", None),
        "current_model": getattr(run, "current_model", None),
        "challenger_models": getattr(run, "challenger_models", []) or [],
        "judge_family_excluded_models": getattr(run, "judge_family_excluded_models", []) or [],
        "current_shares_judge_family": getattr(run, "current_shares_judge_family", False),
        "winner": getattr(run, "winner", None),
    }


@router.post("/{uuid}/optimize", response_model=None)
@limiter.limit("5/minute")
async def start_kb_optimization(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Kick off a KB Autovalidate optimization run.

    Body:
      - token_budget: int (required)
      - include_indexing_track: bool (v1 ignores this — cheap track only)
      - apply_on_finish: bool
      - autogen_coverage: "quick" | "standard" | "exhaustive" (generation tier)
      - test_set_build_mode: "existing" | "generate" | "combined" — how the
        Test-set wizard step built the eval set (audit/telemetry only).
      - test_query_uuids: list[str] — the exact reviewed test questions to grade
        against. When present this is authoritative (lets "generate only" exclude
        pre-existing saved questions, and "combine" mix both). Falls back to
        "use all saved, else auto-generate" when omitted.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    body = await request.json()
    try:
        token_budget = int(body.get("token_budget", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="token_budget must be an integer")
    if token_budget <= 0:
        raise HTTPException(status_code=400, detail="token_budget must be > 0")

    # Test-set build mode chosen in the wizard. The selection is made
    # authoritative by ``test_query_uuids`` (the exact reviewed set); the mode
    # string is retained for auditing and re-run display.
    test_set_build_mode = (body.get("test_set_build_mode") or "").strip()
    if test_set_build_mode not in ("existing", "generate", "combined"):
        test_set_build_mode = ""
    raw_uuids = body.get("test_query_uuids")
    test_query_uuids = (
        [str(u) for u in raw_uuids if u] if isinstance(raw_uuids, list) else []
    )

    # Judge and challengers chosen under the wizard's Advanced toggle. Omitted
    # means the defaults: the admin's Validation grader judges and every
    # eligible model competes. Validate now so a bad pick is a 400 here, not a
    # failed run later.
    judge_model = (body.get("judge_model") or "").strip() or None
    raw_challengers = body.get("challenger_models")
    if raw_challengers is not None and not isinstance(raw_challengers, list):
        raise HTTPException(status_code=400, detail="challenger_models must be a list")
    challenger_models = (
        [str(m) for m in raw_challengers if m] if raw_challengers is not None else None
    )
    from app.services import kb_optimizer as _kb_optimizer
    try:
        await _kb_optimizer.resolve_model_plan(
            kb.uuid, user.user_id,
            judge_model=judge_model, challenger_models=challenger_models,
        )
    except _kb_optimizer.ModelPlanError as e:
        raise HTTPException(status_code=400, detail=str(e))
    # Cross-resource cost governance: per-user concurrency cap + audit trail.
    from app.services import optimization_governance
    await optimization_governance.enforce_and_record_start(
        user,
        resource_type="knowledge_base",
        resource_id=kb.uuid,
        resource_name=getattr(kb, "title", None),
        team_id=getattr(kb, "team_id", None),
        token_budget=token_budget,
    )

    from app.services.optimization_actions import OptimizationActionError, start_kb_optimization as _start
    try:
        run = await _start(
            kb, user.user_id, token_budget,
            include_indexing_track=bool(body.get("include_indexing_track", False)),
            apply_on_finish=bool(body.get("apply_on_finish", False)),
            autogen_coverage=(body.get("autogen_coverage") or "standard").strip(),
            extra_options={
                "test_set_build_mode": test_set_build_mode,
                "test_query_uuids": test_query_uuids,
                "judge_model": judge_model,
                "challenger_models": challenger_models,
            },
        )
    except OptimizationActionError as e:
        raise HTTPException(
            status_code=409 if e.code == "active_run" else 400,
            detail=e.message,
        )
    return {"run_uuid": run.uuid, "status": "queued"}


@router.get("/{uuid}/optimize/models", response_model=None)
async def get_kb_optimization_models(
    uuid: str,
    judge_model: str | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """The judge / current / challenger plan a tuning run would use.

    Drives the wizard's model summary and its Advanced pickers. Pass
    ``judge_model`` to preview a different judge: eligibility depends on it.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    from app.services import kb_optimizer as _kb_optimizer
    try:
        return await _kb_optimizer.resolve_model_plan(
            kb.uuid, user.user_id, judge_model=judge_model,
        )
    except _kb_optimizer.ModelPlanError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{uuid}/optimize/active", response_model=None)
async def get_active_kb_optimization(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Return the active (queued/running) optimization run for this KB, or null."""
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.models.kb_optimization_run import KBOptimizationRun
    from app.services import kb_optimizer as _kb_optimizer
    run = await KBOptimizationRun.find_one(
        KBOptimizationRun.kb_uuid == kb.uuid,
        {"status": {"$in": ["queued", "running"]}},
    )
    # Self-heal an orphaned run on read; if reaped it's no longer active.
    run = await _kb_optimizer.reap_one(run)
    if run is not None and run.status not in ("queued", "running"):
        run = None
    return {"run": _serialize_optimization_run(run) if run else None}


def _summarise_optimization_run(run: KBOptimizationRun) -> dict:
    """Compact projection of a run for list views — drops trial detail and per-query
    judge bodies that bloat the response and aren't needed for a history list."""
    # Surface the eval-set size and judge-prompt version so the history list
    # can show "12 queries · kb-judge-abc" inline without having to fetch each
    # run's full payload.
    snapshot = getattr(run, "test_query_snapshot", None) or {}
    return {
        "uuid": run.uuid,
        "kb_uuid": run.kb_uuid,
        "status": run.status,
        "started_at": _iso_utc(run.started_at),
        "completed_at": _iso_utc(run.completed_at),
        "token_budget": run.token_budget,
        "tokens_used": run.tokens_used,
        "baseline_no_kb_score": run.baseline_no_kb_score,
        "baseline_default_score": run.baseline_default_score,
        "optimized_score": run.optimized_score,
        "judge_model": run.judge_model,
        "num_trials": len(run.trials or []),
        "best_config": run.best_config,
        "options": run.options,
        "error_message": run.error_message,
        "eval_set_size": snapshot.get("total"),
        "judge_prompt_version": getattr(run, "judge_prompt_version", None),
        "lift_ci": getattr(run, "lift_ci", None),
    }


@router.get("/{uuid}/optimize", response_model=None)
async def list_kb_optimization_history(
    uuid: str,
    limit: int = Query(20, ge=1, le=100),
    skip: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """List past optimization runs for this KB, newest first.

    Returns compact summaries (without per-trial detail) so a long history
    doesn't blow up response size. Use ``GET /{uuid}/optimize/{run_uuid}``
    to fetch the full payload for a specific run.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.models.kb_optimization_run import KBOptimizationRun
    runs = await (
        KBOptimizationRun.find(KBOptimizationRun.kb_uuid == kb.uuid)
        .sort("-started_at")
        .skip(skip)
        .limit(limit)
        .to_list()
    )
    return {
        "items": [_summarise_optimization_run(r) for r in runs],
        "skip": skip,
        "limit": limit,
        "count": len(runs),
    }


@router.get("/{uuid}/optimize/{run_uuid}", response_model=None)
async def get_kb_optimization(uuid: str, run_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Return the full state of an optimization run (for polling)."""
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    from app.models.kb_optimization_run import KBOptimizationRun
    run = await KBOptimizationRun.find_one(
        KBOptimizationRun.uuid == run_uuid,
        KBOptimizationRun.kb_uuid == kb.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    # Self-heal a forever-"Running…" run the next time it's polled.
    from app.services import kb_optimizer as _kb_optimizer
    run = await _kb_optimizer.reap_one(run)
    return _serialize_optimization_run(run)


@router.post("/{uuid}/optimize/{run_uuid}/cancel", response_model=None)
async def cancel_kb_optimization(uuid: str, run_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Request cancellation. The worker checks this flag between trials and
    transitions the run to status='cancelled' on its next loop iteration."""
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    from app.models.kb_optimization_run import KBOptimizationRun
    run = await KBOptimizationRun.find_one(
        KBOptimizationRun.uuid == run_uuid,
        KBOptimizationRun.kb_uuid == kb.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    if run.status not in ("queued", "running"):
        return {"ok": True, "status": run.status, "note": "not running"}
    run.cancel_requested = True
    await run.save()
    return {"ok": True, "status": "cancel_requested"}


@router.post("/{uuid}/optimize/{run_uuid}/apply", response_model=None)
async def apply_kb_optimization(
    uuid: str,
    run_uuid: str,
    request: Request,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Apply a completed optimization's best config to the KB's rag_config_override.

    This is for users who want to review trial results before applying. Runs
    started with apply_on_finish=True don't need to call this.

    Optional body: ``{"force": true}`` overrides the tied-with-baseline gate —
    for callers who reviewed the data and still want the tied config (e.g. it
    scored the same on a cheaper model).
    """
    # The UI calls this with no body; only API callers opting into force send one.
    try:
        body = await request.json()
    except Exception:
        body = {}
    force = bool(body.get("force", False)) if isinstance(body, dict) else False
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    from app.models.kb_optimization_run import KBOptimizationRun
    run = await KBOptimizationRun.find_one(
        KBOptimizationRun.uuid == run_uuid,
        KBOptimizationRun.kb_uuid == kb.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")

    from app.services.optimization_actions import OptimizationActionError, apply_kb_optimization as _apply
    try:
        return await _apply(kb, run, user.user_id, force=force)
    except OptimizationActionError as e:
        if e.code in ("tied_with_baseline", "current_settings_won"):
            raise HTTPException(
                status_code=409,
                detail={"code": e.code, "message": e.message},
            )
        raise HTTPException(status_code=400, detail=e.message)


@router.post("/{uuid}/optimize/{run_uuid}/revert", response_model=None)
async def revert_kb_optimization(uuid: str, run_uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Revert a previously-applied optimization. Restores the prior
    ``rag_config_override`` that this run replaced (which may be None — i.e.,
    using the system defaults again).
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)
    from app.models.kb_optimization_run import KBOptimizationRun
    run = await KBOptimizationRun.find_one(
        KBOptimizationRun.uuid == run_uuid,
        KBOptimizationRun.kb_uuid == kb.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    if not run.applied_at:
        raise HTTPException(status_code=400, detail="Run has not been applied — nothing to revert")
    if run.reverted_at:
        raise HTTPException(status_code=400, detail="Run has already been reverted")
    # Refuse to revert if this run is no longer the live one — the live
    # config was set by a later apply, so reverting here would silently
    # undo someone else's change.
    if kb.rag_config_override_run_uuid and kb.rag_config_override_run_uuid != run.uuid:
        raise HTTPException(
            status_code=409,
            detail="A later optimization is currently applied; revert it first.",
        )
    import datetime as _dt
    now = _dt.datetime.now(tz=_dt.timezone.utc)
    kb.rag_config_override = dict(run.previous_override) if run.previous_override else None
    kb.rag_config_override_set_at = now if kb.rag_config_override else None
    kb.rag_config_override_run_uuid = None
    run.reverted_at = now
    await kb.save()
    await run.save()
    return {
        "ok": True,
        "restored_config": kb.rag_config_override,
        "reverted_at": now.isoformat(),
    }


@router.post("/{uuid}/baseline-probe", response_model=None)
async def baseline_probe(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Cheap no-KB baseline probe — runs ``judge_baselines_only`` on a small
    sample of this KB's test queries so the tuning wizard can show the floor
    *before* the user commits a budget.

    Body:
      - sample_size: int, default 5. Ignored when ``query_uuids`` is provided.
      - query_uuids: list[str], optional. When provided, runs the probe on
        exactly these queries (used by the Preview → Baseline handoff).

    Returns:
      {
        "no_kb_score": float in [0,1] or null if nothing judgeable,
        "num_queries_judged": int,
        "sample_query_ids": list[str],
        "tokens_used": int,
        "duration_ms": int,
      }
    """
    import random
    import time
    from app.models.kb_test_query import KBTestQuery
    from app.services import kb_validation_service
    from app.services.workflow_validator import _resolve_model_name as _resolve_sync

    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await _require_manageable_kb(uuid, user, user_org_ancestry)

    body: dict = {}
    try:
        body = await request.json()
    except Exception:
        body = {}

    requested_uuids: list[str] = list(body.get("query_uuids") or [])
    try:
        sample_size = int(body.get("sample_size", 5))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="sample_size must be an integer")
    if sample_size < 1 or sample_size > 50:
        raise HTTPException(status_code=422, detail="sample_size must be between 1 and 50")

    # Load candidate test queries — only ones with expected_answer can be judged.
    # Dict-style query (rather than ``KBTestQuery.field == ...`` expression) so
    # the route is testable without Beanie's init_db wiring.
    query = KBTestQuery.find({"knowledge_base_uuid": kb.uuid})
    all_queries = await query.to_list()
    judgeable = [q for q in all_queries if getattr(q, "expected_answer", None)]
    if not judgeable:
        return {
            "no_kb_score": None,
            "num_queries_judged": 0,
            "sample_query_ids": [],
            "tokens_used": 0,
            "duration_ms": 0,
        }

    if requested_uuids:
        wanted = set(requested_uuids)
        sample = [q for q in judgeable if q.uuid in wanted]
    elif len(judgeable) <= sample_size:
        sample = list(judgeable)
    else:
        sample = random.sample(judgeable, sample_size)

    if not sample:
        return {
            "no_kb_score": None,
            "num_queries_judged": 0,
            "sample_query_ids": [],
            "tokens_used": 0,
            "duration_ms": 0,
        }

    model_name = await asyncio.to_thread(_resolve_sync, user.user_id)
    if not model_name:
        raise HTTPException(status_code=400, detail="No LLM model configured for this user")

    started = time.monotonic()
    result = await kb_validation_service.judge_baselines_only(sample, model_name)
    duration_ms = int((time.monotonic() - started) * 1000)

    return {
        "no_kb_score": result.get("avg_baseline_score"),
        "num_queries_judged": result.get("num_baselines_judged", 0),
        "sample_query_ids": [q.uuid for q in sample],
        "tokens_used": result.get("tokens_used", 0),
        "duration_ms": duration_ms,
    }


# ---------------------------------------------------------------------------
# Clone
# ---------------------------------------------------------------------------


@router.post("/{uuid}/clone", response_model=None)
async def clone_knowledge_base(uuid: str, request: Request, user: User = Depends(get_current_user)) -> KBResponse:
    kb = await _get_kb_or_404(uuid, user)
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    new_title = body.get("title")
    try:
        clone = await svc.clone_knowledge_base(kb, user, new_title=new_title)
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _kb_response(clone)


# ---------------------------------------------------------------------------
# Suggestions
# ---------------------------------------------------------------------------


@router.post("/{uuid}/suggestions", response_model=None)
async def create_suggestion(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    kb = await _get_kb_or_404(uuid, user)
    body = await request.json()
    suggestion_type = body.get("suggestion_type", "general")
    try:
        suggestion = await svc.create_suggestion(
            kb_uuid=kb.uuid,
            user=user,
            suggestion_type=suggestion_type,
            url=body.get("url"),
            document_uuid=body.get("document_uuid"),
            note=body.get("note"),
        )
    except ValueError as e:
        status_code = 404 if str(e) == "Knowledge base not found" else 400
        raise HTTPException(status_code=status_code, detail=str(e))
    return {
        "uuid": suggestion.uuid,
        "suggestion_type": suggestion.suggestion_type,
        "status": suggestion.status,
        "note": suggestion.note,
        "url": suggestion.url,
        "document_uuid": suggestion.document_uuid,
        "created_at": suggestion.created_at.isoformat() if suggestion.created_at else None,
    }


@router.get("/{uuid}/suggestions", response_model=None)
async def list_suggestions(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid, user, user_org_ancestry=user_org_ancestry, allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    suggestions = await svc.list_suggestions(kb.uuid)
    return {"suggestions": [
        {
            "uuid": s.uuid,
            "suggestion_type": s.suggestion_type,
            "url": s.url,
            "document_uuid": s.document_uuid,
            "note": s.note,
            "status": s.status,
            "suggested_by_name": s.suggested_by_name,
            "suggested_by_user_id": s.suggested_by_user_id,
            "reviewed_by_user_id": s.reviewed_by_user_id,
            "reviewed_at": s.reviewed_at.isoformat() if s.reviewed_at else None,
            "created_at": s.created_at.isoformat() if s.created_at else None,
        }
        for s in suggestions
    ]}


@router.patch("/{uuid}/suggestions/{suggestion_uuid}", response_model=None)
async def review_suggestion(uuid: str, suggestion_uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    kb = await _get_kb_or_404(uuid, user, manage=True)
    suggestion = await _get_kb_suggestion_or_404(kb.uuid, suggestion_uuid)
    body = await request.json()
    accept = body.get("accept", False)
    try:
        suggestion = await svc.review_suggestion(kb, suggestion, user, accept)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "uuid": suggestion.uuid,
        "status": suggestion.status,
        "reviewed_at": suggestion.reviewed_at.isoformat() if suggestion.reviewed_at else None,
    }


# ---------------------------------------------------------------------------
# References (bookmarks)
# ---------------------------------------------------------------------------


@router.post("/{uuid}/adopt", response_model=KBReferenceResponse)
async def adopt_knowledge_base(uuid: str, req: AdoptKBRequest, user: User = Depends(get_current_user)) -> KBReferenceResponse:
    """Create a lightweight bookmark to a verified/shared KB.

    ``team_id`` selects the destination: omit it (or pass null) to bookmark the
    KB privately, or pass the caller's current team to share it with that team.
    A team_id that isn't the caller's current team is rejected.
    """
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    team_id = req.team_id
    if team_id and team_id != (str(user.current_team) if user.current_team else None):
        raise HTTPException(
            status_code=403,
            detail="You can only add a knowledge base to your current team.",
        )
    try:
        ref = await svc.adopt_knowledge_base(
            uuid, user,
            note=req.note,
            team_id=team_id,
            user_org_ancestry=user_org_ancestry,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return KBReferenceResponse(
        uuid=ref.uuid,
        source_kb_uuid=ref.source_kb_uuid,
        user_id=ref.user_id,
        team_id=ref.team_id,
        note=ref.note,
        pinned=ref.pinned,
        created_at=ref.created_at.isoformat() if ref.created_at else None,
    )


# ---------------------------------------------------------------------------
# Status
# ---------------------------------------------------------------------------


@router.get("/{uuid}/status", response_model=KBStatusResponse)
async def get_status(uuid: str, user: User = Depends(get_current_user)) -> KBStatusResponse:
    user_org_ancestry = await organization_service.get_user_org_ancestry(user)
    kb = await svc.get_knowledge_base(
        uuid,
        user,
        user_org_ancestry=user_org_ancestry,
        allow_admin=True,
    )
    if not kb:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    sources = await svc.get_kb_sources(kb.uuid)
    return KBStatusResponse(
        uuid=kb.uuid,
        status=kb.status,
        total_sources=kb.total_sources,
        sources_ready=kb.sources_ready,
        sources_failed=kb.sources_failed,
        total_chunks=kb.total_chunks,
        sources=[
            {"uuid": s.uuid, "status": s.status, "error_message": s.error_message or "", "chunk_count": s.chunk_count}
            for s in sources
        ],
    )
