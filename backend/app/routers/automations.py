"""Automation API routes."""
from collections.abc import Awaitable, Callable, Sequence
from app.schemas.automations import RunNowDocument

import asyncio
import datetime
import logging
import uuid as _uuid
from pathlib import Path
from typing import Optional

from beanie import PydanticObjectId
from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from starlette.responses import JSONResponse

from app.utils.timestamps import utc_iso
from app.dependencies import get_api_key_user, get_current_user
from app.models.automation import Automation
from app.models.document import SmartDocument
from app.models.passive import ExtractionTriggerEvent, WorkflowTriggerEvent
from app.models.user import User
from app.models.workflow import WorkflowResult
from app.rate_limit import limiter
from app.schemas.automations import (
    AutomationHistoryResponse,
    RunNowRequest,
    RunNowResponse,
    AutomationResponse,
    CreateAutomationRequest,
    SchedulePreviewRequest,
    SchedulePreviewResponse,
    TriggerEventStatusResponse,
    UpdateAutomationRequest,
)
from app.services.extraction_dispatch import record_extraction_dispatch
from app.services import access_control, audit_service
from app.services.access_control import get_authorized_search_set, get_authorized_workflow
from app.services import automation_service as svc
from app.services import automation_history, automation_run_now, automation_launch
from app.services import automation_schedule

logger = logging.getLogger(__name__)
router = APIRouter()


WORKFLOW_ACTION_TYPES = ("workflow", "task")


def _action_target_family(action_type: str | None) -> str | None:
    """Which kind of resource an action_type's action_id names.

    workflow and task both link a Workflow, so an action_id stays valid across
    that swap; extraction links a SearchSet and does not.
    """
    if action_type in WORKFLOW_ACTION_TYPES:
        return "workflow"
    return action_type


async def _validate_action_target(
    action_type: str | None,
    action_id: str | None,
    user: User,
) -> None:
    if not action_type or not action_id:
        return
    if action_type in WORKFLOW_ACTION_TYPES:
        workflow = await get_authorized_workflow(action_id, user)
        if not workflow:
            raise HTTPException(status_code=404, detail="Linked workflow not found")
    elif action_type == "extraction":
        search_set = await get_authorized_search_set(action_id, user)
        if not search_set:
            raise HTTPException(status_code=404, detail="Linked extraction not found")


async def _automation_owner(auto: Automation, caller: User) -> User:
    """The person who set the automation up, whose access its target follows."""
    if auto.user_id == caller.user_id:
        return caller
    owner = await User.find_one(User.user_id == auto.user_id)
    if not owner:
        raise HTTPException(status_code=404, detail="This automation's owner no longer exists.")
    return owner


async def _authorize_target_for_owner(auto: Automation, caller: User) -> None:
    """The linked workflow or extraction must be one the automation's owner can open.

    One rule for both kinds and for every way an automation is started (run
    now, the API trigger): a teammate who may run a team-shared automation
    runs it on the owner's behalf, so a target the owner kept unshared still
    works for them, and a target the owner has lost access to stops working
    for everyone (#1164). Background triggers (schedule, folder watch) run
    the same targets without a person attached.
    """
    owner = await _automation_owner(auto, caller)
    await _validate_action_target(auto.action_type, auto.action_id, owner)


async def _authorize_existing_documents(document_uuids: list[str], user: User) -> list[str]:
    team_access = await access_control.get_team_access_context(user)
    authorized_document_uuids: list[str] = []
    for doc_uuid in document_uuids:
        doc = await access_control.get_authorized_document(
            doc_uuid,
            user,
            team_access=team_access,
            allow_admin=True,
        )
        if not doc:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_uuid}")
        authorized_document_uuids.append(doc.uuid)
    return authorized_document_uuids


# A schedule names what it runs on up front and runs unattended, so the
# folder or documents it names must be ones the person setting it can open.
MAX_SCHEDULE_DOCUMENTS = 500


async def _prepare_schedule_config(trigger_config: dict | None, user: User) -> dict:
    """Normalize a schedule ``trigger_config`` (422 on a bad pick) and check
    the caller may use the folder or documents it names (404 otherwise)."""
    try:
        cfg = automation_schedule.normalize_schedule_config(trigger_config)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    uuids = cfg.get("document_uuids") or []
    if len(uuids) > MAX_SCHEDULE_DOCUMENTS:
        raise HTTPException(
            status_code=422,
            detail=f"A schedule can name at most {MAX_SCHEDULE_DOCUMENTS} documents; choose a folder instead.",
        )
    if uuids:
        cfg["document_uuids"] = await _authorize_existing_documents(uuids, user)
    folder_id = cfg.get("folder_id")
    if folder_id and not await access_control.get_authorized_folder(folder_id, user):
        raise HTTPException(status_code=404, detail="Folder not found")
    return cfg


def _schedule_times(auto: Automation) -> tuple[str | None, str | None]:
    """``(next_run_at, last_run_at)`` as ISO strings for a schedule automation."""
    if auto.trigger_type != "schedule" or not (auto.trigger_config or {}).get("cron_expression"):
        return None, None
    last = getattr(auto, "last_scheduled_run_at", None)
    if not isinstance(last, datetime.datetime):
        last = None
    try:
        now = datetime.datetime.now(tz=datetime.timezone.utc)
        base = automation_schedule.last_run_base(auto, now)
        next_run = automation_schedule.next_runs(auto.trigger_config, base)[0]
    except Exception:
        return None, utc_iso(last)
    return utc_iso(next_run), utc_iso(last)


async def _resolve_action_name(action_type: str | None, action_id: str | None) -> str | None:
    """Look up the name/title of the linked workflow or search set."""
    if not action_id:
        return None
    if action_type in ("workflow", "task"):
        from app.models.workflow import Workflow as WfModel
        try:
            wf = await WfModel.get(PydanticObjectId(action_id))
            return wf.name if wf else None
        except Exception:
            return None
    if action_type == "extraction":
        from app.models.search_set import SearchSet
        ss = await SearchSet.find_one(SearchSet.uuid == action_id)
        if not ss:
            # Fallback: action_id might be a MongoDB _id
            try:
                ss = await SearchSet.get(PydanticObjectId(action_id))
            except Exception:
                pass
        return ss.title if ss else None
    return None


async def _resolve_action_names_bulk(automations: list[Automation]) -> dict[str, str]:
    """Resolve linked workflow/extraction names for many automations in bulk.

    Returns a map keyed by ``action_id`` so callers avoid the N+1 of looking
    up each automation's action target one query at a time.
    """
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow as WfModel

    workflow_oids: list[PydanticObjectId] = []
    search_set_ids: list[str] = []
    for auto in automations:
        if not auto.action_id:
            continue
        if auto.action_type in ("workflow", "task"):
            try:
                workflow_oids.append(PydanticObjectId(auto.action_id))
            except Exception:
                pass
        elif auto.action_type == "extraction":
            search_set_ids.append(auto.action_id)

    names: dict[str, str] = {}
    # Name resolution only decorates the response; a lookup failure must degrade
    # to "unnamed" rather than 500 the whole list (the prior per-row resolver
    # swallowed errors the same way).
    if workflow_oids:
        try:
            workflows = await WfModel.find({"_id": {"$in": workflow_oids}}).to_list()
            for wf in workflows:
                names[str(wf.id)] = wf.name
        except Exception:
            logger.warning("Bulk workflow name resolution failed", exc_info=True)
    if search_set_ids:
        # action_id is normally the SearchSet uuid; fall back to _id matches.
        oid_candidates: list[PydanticObjectId] = []
        for sid in search_set_ids:
            try:
                oid_candidates.append(PydanticObjectId(sid))
            except Exception:
                pass
        try:
            search_sets = await SearchSet.find(
                {"$or": [
                    {"uuid": {"$in": search_set_ids}},
                    {"_id": {"$in": oid_candidates}},
                ]}
            ).to_list()
            for ss in search_sets:
                names[ss.uuid] = ss.title
                names[str(ss.id)] = ss.title
        except Exception:
            logger.warning("Bulk search-set name resolution failed", exc_info=True)
    return names


class _UnresolvedActionName:
    pass


_UNRESOLVED = _UnresolvedActionName()


async def _latest_run_summaries(automations: Sequence[Automation]) -> dict:
    """Resolve the latest event per authorized automation in two bounded queries."""
    ids = [str(auto.id) for auto in automations]
    if not ids:
        return {}
    summaries: dict[str, dict] = {}
    for model, key in ((WorkflowTriggerEvent, "trigger_context.automation_id"),
                       (ExtractionTriggerEvent, "automation_id")):
        pipeline = [
            {"$match": {key: {"$in": ids}}},
            {"$sort": {"created_at": -1, "_id": -1}},
            {"$group": {"_id": "$" + key, "status": {"$first": "$status"},
                        "created_at": {"$first": "$created_at"}}},
        ]
        for row in await model.aggregate(pipeline).to_list():
            previous = summaries.get(row["_id"])
            if previous is None or row["created_at"] > previous["created_at"]:
                summaries[row["_id"]] = row
    return summaries


async def _to_response(
    auto: Automation, *, can_manage: bool = True, action_name: str | None | _UnresolvedActionName=_UNRESOLVED, last_event: dict | None=None
) -> AutomationResponse:
    # When action_name is left unresolved, look it up individually. Callers that
    # have already batch-resolved names (e.g. list_automations) pass the value
    # in — including None for a deleted target — to avoid a per-row N+1.
    if isinstance(action_name, _UnresolvedActionName):
        action_name = await _resolve_action_name(auto.action_type, auto.action_id)
    next_run_at, last_run_at = _schedule_times(auto)
    return AutomationResponse(
        id=str(auto.id),
        name=auto.name,
        description=auto.description,
        enabled=auto.enabled,
        trigger_type=auto.trigger_type,
        trigger_config=auto.trigger_config,
        action_type=auto.action_type,
        action_id=auto.action_id,
        action_name=action_name,
        user_id=auto.user_id,
        team_id=auto.team_id,
        shared_with_team=auto.shared_with_team,
        output_config=auto.output_config,
        created_at=utc_iso(auto.created_at),
        updated_at=utc_iso(auto.updated_at),
        can_manage=can_manage,
        next_run_at=next_run_at,
        last_run_at=last_run_at,
        last_event_status=last_event["status"] if last_event else None,
        last_event_at=utc_iso(last_event["created_at"]) if last_event else None,
    )


async def _load_authorized_automation(
    automation_id: str,
    user: User,
    *,
    manage: bool = False,
) -> tuple[Automation, access_control.TeamAccessContext]:
    """Load an automation by id, returning (automation, team_access).

    Raises 404 if the automation doesn't exist; 403 if the caller lacks the
    requested permission. Distinguishing these statuses lets the frontend show
    a meaningful error instead of "not found" for permission failures.
    """
    try:
        auto = await Automation.get(PydanticObjectId(automation_id))
    except Exception:
        raise HTTPException(status_code=404, detail="Automation not found")
    if not auto:
        raise HTTPException(status_code=404, detail="Automation not found")

    team_access = await access_control.get_team_access_context(user)
    if manage:
        allowed = access_control.can_manage_automation(auto, user, team_access)
        forbidden_msg = "You don't have permission to manage this automation"
    else:
        allowed = access_control.can_view_automation(auto, user, team_access)
        forbidden_msg = "You don't have permission to view this automation"
    if not allowed:
        raise HTTPException(status_code=403, detail=forbidden_msg)
    return auto, team_access


@router.post("/schedule/preview", response_model=SchedulePreviewResponse)
async def preview_schedule(req: SchedulePreviewRequest, user: User = Depends(get_current_user)) -> SchedulePreviewResponse:
    """The next three run times for a schedule pick, before it is saved — the
    same computation the scheduler uses, so the wizard shows what will happen."""
    try:
        cfg = automation_schedule.normalize_schedule_config(req.trigger_config)
        runs = automation_schedule.next_runs(
            cfg, datetime.datetime.now(tz=datetime.timezone.utc), count=3,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return SchedulePreviewResponse(
        cron_expression=cfg["cron_expression"],
        timezone=cfg["timezone"],
        next_runs=[r.isoformat() for r in runs],
    )


@router.post("", response_model=AutomationResponse)
async def create_automation(req: CreateAutomationRequest, user: User = Depends(get_current_user)) -> AutomationResponse:
    await _validate_action_target(req.action_type, req.action_id, user)
    trigger_config = req.trigger_config
    if req.trigger_type == "schedule":
        trigger_config = await _prepare_schedule_config(trigger_config, user)
    team_id = str(user.current_team) if user.current_team else None
    auto = await svc.create_automation(
        req.name, user.user_id, req.description,
        req.trigger_type, trigger_config=trigger_config,
        action_type=req.action_type, action_id=req.action_id,
        team_id=team_id, shared_with_team=req.shared_with_team,
        output_config=req.output_config,
    )
    return await _to_response(auto)


@router.get("", response_model=list[AutomationResponse])
async def list_automations(user: User = Depends(get_current_user)) -> list[AutomationResponse]:
    team_id = str(user.current_team) if user.current_team else None
    automations = await svc.list_automations(
        user_id=user.user_id, team_id=team_id,
    )
    team_access = await access_control.get_team_access_context(user)
    action_names = await _resolve_action_names_bulk(automations)
    last_events = await _latest_run_summaries(automations)
    return [
        await _to_response(
            a,
            can_manage=access_control.can_manage_automation(a, user, team_access),
            action_name=action_names.get(a.action_id) if a.action_id else None,
            last_event=last_events.get(str(a.id)),
        )  # action_name is always supplied here, so no per-row fallback fires
        for a in automations
    ]


@router.get("/active", response_model=None)
async def get_active_automations(user: User = Depends(get_current_user)) -> dict[str, object]:
    """Return IDs of automations whose linked workflows/extractions/tasks are currently running,
    plus recently completed automations (within the last 30 seconds) for toast notifications."""
    import datetime

    now = datetime.datetime.now(datetime.timezone.utc)
    recent_cutoff = now - datetime.timedelta(seconds=30)

    active_events = await WorkflowTriggerEvent.find(
        {"status": {"$in": ["pending", "queued", "running"]}}
    ).to_list()

    # Also find recently completed/failed events for toast notifications
    recent_events = await WorkflowTriggerEvent.find(
        {"status": {"$in": ["completed", "failed"]}, "completed_at": {"$gte": recent_cutoff}}
    ).to_list()

    active_workflow_ids = {e.workflow for e in active_events if e.workflow}
    recent_workflow_map: dict[str, dict] = {}
    for e in recent_events:
        if e.workflow:
            wf_id_str = str(e.workflow)
            recent_workflow_map[wf_id_str] = {
                "status": e.status,
                "documents": [str(d) for d in e.documents],
            }

    team_id = str(user.current_team) if user.current_team else None
    user_query: dict = {"user_id": user.user_id, "enabled": True}
    if team_id:
        team_query: dict = {"shared_with_team": True, "team_id": team_id, "enabled": True}
        automations = await Automation.find({"$or": [user_query, team_query]}).to_list()
    else:
        automations = await Automation.find(user_query).to_list()

    active_ids = []
    recently_completed: list[dict] = []

    for a in automations:
        if not a.action_id:
            continue
        a_id_str = str(a.id)

        if a.action_type in ("workflow", "task"):
            try:
                oid = PydanticObjectId(a.action_id)
                if oid in active_workflow_ids:
                    active_ids.append(a_id_str)
                elif a.action_id in recent_workflow_map:
                    info = recent_workflow_map[a.action_id]
                    recently_completed.append({
                        "id": a_id_str,
                        "name": a.name,
                        "status": info["status"],
                        "document_oids": info["documents"],
                    })
            except Exception:
                pass
        elif a.action_type == "extraction":
            raw = await Automation.get_motor_collection().find_one(
                {"_id": a.id}, {"_running": 1}
            )
            # A queued or running extraction run (Run now or a watched
            # folder) counts too; only the old inline path set _running.
            in_flight = await ExtractionTriggerEvent.find(
                {"automation_id": a_id_str, "status": {"$in": ["queued", "running"]}},
            ).count()
            if (raw and raw.get("_running")) or in_flight:
                active_ids.append(a_id_str)

    # Resolve document ObjectIds to uuid+title for recently completed
    all_doc_oids: list[PydanticObjectId] = []
    for rc in recently_completed:
        for d_oid_str in rc.get("document_oids", []):
            try:
                all_doc_oids.append(PydanticObjectId(d_oid_str))
            except Exception:
                pass

    doc_info_map: dict[str, dict] = {}  # oid_str -> {uuid, title}
    if all_doc_oids:
        docs = await SmartDocument.find({"_id": {"$in": all_doc_oids}}).to_list()
        for d in docs:
            doc_info_map[str(d.id)] = {"uuid": d.uuid, "title": d.title}

    for rc in recently_completed:
        resolved = []
        for d_oid_str in rc.pop("document_oids", []):
            if d_oid_str in doc_info_map:
                resolved.append(doc_info_map[d_oid_str])
        rc["documents"] = resolved

    return {"active_automation_ids": active_ids, "recently_completed": recently_completed}


# ---------------------------------------------------------------------------
# API trigger: polling endpoint for run status / results
# ---------------------------------------------------------------------------


async def _trigger_event_status(trigger_event_id: str, *, may_view: Callable[[str | None, str | None], Awaitable[bool]]) -> TriggerEventStatusResponse | JSONResponse:
    """Status + output of a trigger event, for the API-key route and the
    editor's cookie-auth route alike. ``may_view(automation_id | None,
    event_user_id | None)`` decides whether the caller may see the event;
    a refusal is a 404 so ids cannot be probed."""
    try:
        oid = ObjectId(trigger_event_id)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid trigger_event_id")

    wf_event = await WorkflowTriggerEvent.find_one({"_id": oid})
    if wf_event:
        ctx = wf_event.trigger_context or {}
        if not await may_view(ctx.get("automation_id"), None):
            raise HTTPException(status_code=404, detail="Trigger event not found")
        output = None
        if wf_event.status == "completed" and wf_event.workflow_result:
            result = await WorkflowResult.get(wf_event.workflow_result)
            if result and result.final_output:
                output = result.final_output.get("output")
        resp = TriggerEventStatusResponse(
            trigger_event_id=trigger_event_id,
            status=wf_event.status,
            action_type="workflow",
            created_at=utc_iso(wf_event.created_at),
            started_at=utc_iso(wf_event.started_at),
            completed_at=utc_iso(wf_event.completed_at),
            output=output,
            error=wf_event.error,
        )
        if wf_event.status in ("pending", "queued", "running"):
            return JSONResponse(
                content=resp.model_dump(),
                headers={"Retry-After": "5"},
            )
        return resp

    ext_event = await ExtractionTriggerEvent.find_one({"_id": oid})
    if ext_event:
        if not await may_view(ext_event.automation_id, ext_event.user_id):
            raise HTTPException(status_code=404, detail="Trigger event not found")
        resp = TriggerEventStatusResponse(
            trigger_event_id=trigger_event_id,
            status=ext_event.status,
            action_type="extraction",
            created_at=utc_iso(ext_event.created_at),
            started_at=utc_iso(ext_event.started_at),
            completed_at=utc_iso(ext_event.completed_at),
            output=ext_event.result,
            error=ext_event.error,
        )
        if ext_event.status in ("pending", "queued", "running"):
            return JSONResponse(
                content=resp.model_dump(),
                headers={"Retry-After": "5"},
            )
        return resp

    raise HTTPException(status_code=404, detail="Trigger event not found")


@router.get("/runs/{trigger_event_id}", response_model=TriggerEventStatusResponse)
@limiter.limit("60/minute")
async def get_trigger_event_status(
    request: Request,
    trigger_event_id: str,
    user: User = Depends(get_api_key_user),
) -> TriggerEventStatusResponse | JSONResponse:
    """Poll the status and output of a triggered automation run.

    Works for both workflow and extraction trigger events.
    Returns output data once the run has completed.
    """
    async def _owner_only(automation_id: str | None, event_user_id: str | None) -> bool:
        if event_user_id is not None:
            return event_user_id == user.user_id
        if not automation_id:
            return True
        try:
            auto = await Automation.get(PydanticObjectId(automation_id))
        except Exception:
            auto = None
        return bool(auto and auto.user_id == user.user_id)

    return await _trigger_event_status(trigger_event_id, may_view=_owner_only)


# ---------------------------------------------------------------------------
# CRUD endpoints with path params (must come after /runs, /active etc.)
# ---------------------------------------------------------------------------


@router.get("/{automation_id}", response_model=AutomationResponse)
async def get_automation(automation_id: str, user: User = Depends(get_current_user)) -> AutomationResponse:
    auto, team_access = await _load_authorized_automation(automation_id, user)
    can_manage = access_control.can_manage_automation(auto, user, team_access)
    return await _to_response(auto, can_manage=can_manage)


@router.patch("/{automation_id}", response_model=AutomationResponse)
async def update_automation(automation_id: str, req: UpdateAutomationRequest, user: User = Depends(get_current_user)) -> AutomationResponse:
    current, _ = await _load_authorized_automation(automation_id, user, manage=True)

    # Switching to an action type that names a different kind of resource
    # (workflow/task <-> extraction) leaves the stored action_id dangling: it
    # points at a Workflow that can't resolve as a SearchSet, or vice versa.
    # Drop the stale link instead of validating it against the new type — the
    # UI's flow is pick the new type, then pick its target, same two-step shape
    # as a trigger_type switch.
    clear_action_id = (
        req.action_type is not None
        and req.action_id is None
        and _action_target_family(req.action_type) != _action_target_family(current.action_type)
    )
    action_type = req.action_type if req.action_type is not None else current.action_type
    action_id = None if clear_action_id else (req.action_id if req.action_id is not None else current.action_id)
    # Check the target only when this edit changes it, so an automation whose
    # target its owner can no longer open (or whose owner is gone) can still
    # be renamed or switched off; running it is refused instead.
    if (action_type, action_id) != (current.action_type, current.action_id):
        await _validate_action_target(action_type, action_id, user)
        # It runs on its owner's access (_authorize_target_for_owner), so a
        # co-manager cannot point it at something the owner cannot open.
        if current.user_id != user.user_id:
            owner = await _automation_owner(current, user)
            await _validate_action_target(action_type, action_id, owner)

    # The editor saves a changed schedule without restating trigger_type, so
    # the effective type decides whether this config is a schedule.
    trigger_config = req.trigger_config
    if trigger_config and (req.trigger_type or current.trigger_type) == "schedule":
        trigger_config = await _prepare_schedule_config(trigger_config, user)

    auto = await svc.apply_automation_update(
        current,
        name=req.name,
        description=req.description,
        enabled=req.enabled,
        trigger_type=req.trigger_type,
        trigger_config=trigger_config,
        action_type=req.action_type,
        action_id=req.action_id,
        clear_action_id=clear_action_id,
        shared_with_team=req.shared_with_team,
        output_config=req.output_config,
    )
    return await _to_response(auto, can_manage=True)


@router.delete("/{automation_id}", response_model=None)
async def delete_automation(automation_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    auto, _ = await _load_authorized_automation(automation_id, user, manage=True)
    await auto.delete()
    await audit_service.log_event(
        action="automation.delete",
        actor_user_id=user.user_id,
        resource_type="automation",
        resource_id=automation_id,
        resource_name=auto.name,
        team_id=auto.team_id,
        detail={"trigger_type": auto.trigger_type, "action_type": auto.action_type},
    )
    return {"ok": True}


# ---------------------------------------------------------------------------
# API trigger endpoint (x-api-key auth)
# ---------------------------------------------------------------------------


@router.post("/{automation_id}/run-now", response_model=RunNowResponse)
@limiter.limit("10/minute")
async def run_automation_now(
    request: Request,
    automation_id: str,
    body: RunNowRequest | None = None,
    user: User = Depends(get_current_user),
) -> RunNowResponse:
    """Run an automation once, immediately, the way its trigger would.

    A real run: the documents go through the passive pipeline and every
    configured output — saved results, notifications, webhooks — fires. That
    is the point (those are the parts most likely to be set up wrong), and
    the editor says so before the click. Works on a disabled automation, so
    it can be tested before it is switched on. Manage rights required.
    """
    auto, _team_access = await _load_authorized_automation(automation_id, user, manage=True)
    chosen = [u.strip() for u in (body.document_uuids if body else None) or [] if u and u.strip()]
    request_id = body.request_id if body else None
    if request_id:
        recovered = await automation_launch.recover(automation_id, user.user_id, request_id, chosen)
        if recovered:
            return recovered
    if not auto.action_id:
        raise HTTPException(status_code=400, detail="This automation has no action target selected yet.")
    # Before anything is reserved: a refusal is a plain 404, not a launch
    # whose outcome is unknown.
    await _authorize_target_for_owner(auto, user)

    if chosen:
        chosen = await _authorize_existing_documents(chosen, user)
    selection = await automation_run_now.select_run_now_documents(auto, chosen_uuids=chosen)
    if not selection["documents"]:
        raise HTTPException(status_code=400, detail=selection["reason"] or "No documents to run with.")

    doc_uuids = [d["uuid"] for d in selection["documents"]]
    receipt = None
    if request_id:
        receipt, recovered = await automation_launch.reserve(
            automation_id, user.user_id, request_id, chosen, selection, auto.action_type,
        )
        if recovered:
            return recovered
    try:
        result = await _dispatch_action(
            auto, user, doc_uuids, None, False, 30, None,
            trigger_type="manual",
            extra_context={"manual_run": True, "run_by_user_id": user.user_id,
                           **({"launch_request_id": request_id} if request_id else {})},
        )
    except Exception:
        if receipt is None:
            raise
        logger.exception("Manual automation launch outcome uncertain: %s", request_id)
        raise HTTPException(status_code=503, detail="Launch outcome is not confirmed. Reconnect using the same request; do not start another run.")
    if isinstance(result, JSONResponse):  # pragma: no cover - wait=False never returns one
        raise HTTPException(status_code=500, detail="Unexpected dispatch response")

    if receipt:
        receipt.response = automation_launch.response_for(receipt, result["trigger_event_id"]).model_dump()
        await receipt.save()

    await audit_service.log_event(
        action="automation.run_now",
        actor_user_id=user.user_id,
        resource_type="automation",
        resource_id=automation_id,
        detail={"trigger_event_id": result["trigger_event_id"], "document_count": len(doc_uuids)},
    )
    return RunNowResponse(
        status="queued",
        trigger_event_id=result["trigger_event_id"],
        action_type=auto.action_type,
        documents=[RunNowDocument(uuid=d["uuid"], title=d["title"]) for d in selection["documents"]],
        document_source=selection["source"],
        documents_matched=selection["matched"],
    )


@router.get("/{automation_id}/runs", response_model=AutomationHistoryResponse)
@limiter.limit("120/minute")
async def get_automation_history(
    request: Request,
    automation_id: str,
    limit: int = Query(20, ge=1, le=100),
    before: datetime.datetime | None = None,
    before_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    user: User = Depends(get_current_user),
) -> dict:
    auto, _team_access = await _load_authorized_automation(automation_id, user)
    if (before is None) != (before_id is None):
        raise HTTPException(status_code=400, detail="Both history cursor fields are required")
    return await automation_history.list_runs(str(auto.id), limit, before, before_id)


@router.get("/{automation_id}/runs/{trigger_event_id}", response_model=TriggerEventStatusResponse)
@limiter.limit("120/minute")
async def get_automation_run_status(
    request: Request,
    automation_id: str,
    trigger_event_id: str,
    user: User = Depends(get_current_user),
) -> TriggerEventStatusResponse | JSONResponse:
    """Cookie-auth twin of ``GET /runs/{id}`` for the editor: anyone who can
    see the automation can watch its run."""
    auto, _team_access = await _load_authorized_automation(automation_id, user)

    async def _same_automation(event_automation_id: str | None, _event_user_id: str | None) -> bool:
        return str(event_automation_id or "") == str(auto.id)

    return await _trigger_event_status(trigger_event_id, may_view=_same_automation)


@router.post("/{automation_id}/trigger", response_model=None)
@limiter.limit("20/minute")
async def trigger_automation(
    request: Request,
    automation_id: str,
    files: list[UploadFile] = File(default=[]),
    document_uuids: Optional[str] = Form(None),
    text: Optional[str] = Form(None),
    callback_url: Optional[str] = Form(None),
    wait: bool = Query(False),
    timeout: int = Query(30, ge=5, le=120),
    user: User = Depends(get_api_key_user),
) -> dict | JSONResponse:
    """Trigger an automation via API. Accepts file uploads, existing document UUIDs, and/or plain text.

    Requires ``x-api-key`` header. The automation must be enabled and have an action configured.

    For workflow/task actions, creates a WorkflowTriggerEvent and dispatches
    execution through the passive pipeline (with budget/throttle checks, retry,
    and output delivery).
    """
    from app.config import Settings
    from app.tasks.upload_tasks import dispatch_upload_tasks

    auto = await svc.get_automation(automation_id, user=user)
    if not auto:
        raise HTTPException(status_code=404, detail="Automation not found")
    if not auto.enabled:
        raise HTTPException(status_code=400, detail="Automation is disabled")
    if not auto.action_id:
        raise HTTPException(status_code=400, detail="Automation has no action configured")

    # Validate callback_url if provided (SSRF protection)
    if callback_url:
        from app.utils.url_validation import load_allowed_hosts, validate_outbound_url
        try:
            validate_outbound_url(callback_url, allowed_hosts=await load_allowed_hosts())
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"Invalid callback_url: {e}")

    # Before any input is stored: a refused trigger must not leave documents,
    # files or processing tasks behind.
    await _authorize_target_for_owner(auto, user)

    settings = Settings()
    team_id = str(user.current_team) if user.current_team else None
    existing_doc_uuids: list[str] = []
    all_doc_uuids: list[str] = []
    temp_doc_uuids: list[str] = []  # Track temporary docs for cleanup after processing

    try:
        # Parse existing document UUIDs
        if document_uuids:
            existing_doc_uuids.extend(u.strip() for u in document_uuids.split(",") if u.strip())
            existing_doc_uuids = await _authorize_existing_documents(existing_doc_uuids, user)
            all_doc_uuids.extend(existing_doc_uuids)

        # Handle plain text input — create a temporary document
        if text and text.strip():
            uid = _uuid.uuid4().hex.upper()
            doc = SmartDocument(
                title=f"API Input {uid[:8]}",
                processing=False,
                valid=True,
                raw_text=text.strip(),
                downloadpath="",
                path="",
                extension="txt",
                uuid=uid,
                user_id=user.user_id,
                team_id=team_id,
                folder="0",
            )
            await doc.insert()
            all_doc_uuids.append(uid)
            temp_doc_uuids.append(uid)

        # Handle file uploads
        for upload in files:
            if not upload.filename:
                continue
            uid = _uuid.uuid4().hex.upper()
            ext = (upload.filename.rsplit(".", 1)[-1] if "." in upload.filename else "pdf").lower()
            relative_path = Path(user.user_id) / f"{uid}.{ext}"
            upload_dir = Path(settings.upload_dir) / user.user_id
            upload_dir.mkdir(parents=True, exist_ok=True)
            file_path = upload_dir / f"{uid}.{ext}"
            file_data = await upload.read()
            file_path.write_bytes(file_data)

            doc = SmartDocument(
                title=upload.filename,
                processing=True,
                validating=True,
                valid=True,
                raw_text="",
                downloadpath=str(relative_path),
                path=str(relative_path),
                extension=ext,
                uuid=uid,
                user_id=user.user_id,
                team_id=team_id,
                folder="0",
            )
            await doc.insert()

            task_id = dispatch_upload_tasks(
                document_uuid=uid, extension=ext, document_path=str(file_path),
                user_id=user.user_id,
            )
            await record_extraction_dispatch(doc, task_id)
            all_doc_uuids.append(uid)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error preparing trigger inputs for automation %s: %s", automation_id, e)
        raise HTTPException(status_code=500, detail=f"Error preparing inputs: {e}")

    if not all_doc_uuids:
        raise HTTPException(status_code=400, detail="No input provided. Send files, document_uuids, or text.")

    # Route to the appropriate action
    try:
        return await _dispatch_action(auto, user, all_doc_uuids, callback_url, wait, timeout, temp_doc_uuids)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Error dispatching action for automation %s: %s", automation_id, e)
        raise HTTPException(status_code=500, detail=f"Error dispatching action: {e}")


async def _dispatch_action(
    auto: Automation, user: User, all_doc_uuids: list[str], callback_url: str | None, wait: bool, timeout: int, temp_doc_uuids: list[str] | None=None,
    *, trigger_type: str = "api", extra_context: dict | None = None,
) -> dict | JSONResponse:
    if not auto.action_id:
        raise HTTPException(
            status_code=400,
            detail="This automation has no action target selected yet.",
        )
    # Callers authorize the target for the automation's owner first
    # (_authorize_target_for_owner), before reserving or preparing anything.
    if auto.action_type in WORKFLOW_ACTION_TYPES:
        # Resolve document UUIDs to ObjectIds for the trigger event
        doc_records = await SmartDocument.find(
            {"uuid": {"$in": all_doc_uuids}},
        ).to_list()
        doc_oids = [d.id for d in doc_records]

        # Create a WorkflowTriggerEvent so API triggers get the same
        # tracking, retry, and output delivery as other trigger types
        from app.services.passive_triggers import create_api_trigger

        auto_dict = {
            "_id": auto.id,
            "name": auto.name,
            "user_id": auto.user_id,
        }
        trigger_event = create_api_trigger(
            automation_doc=auto_dict,
            workflow_id=auto.action_id,
            document_oids=doc_oids,
            callback_url=callback_url,
            temp_doc_uuids=temp_doc_uuids or [],
            trigger_type=trigger_type,
            extra_context=extra_context,
        )

        # Dispatch to the passive execution pipeline
        from app.tasks.passive_tasks import execute_workflow_passive
        execute_workflow_passive.delay(str(trigger_event["_id"]))

        trigger_event_id = str(trigger_event["_id"])

        if wait:
            output = await _wait_for_workflow_event(trigger_event_id, timeout)
            if output is not None:
                return {
                    "status": "completed",
                    "trigger_event_id": trigger_event_id,
                    "action_type": auto.action_type,
                    "documents": all_doc_uuids,
                    "output": output,
                }
            # Timed out — return 202
            return JSONResponse(
                status_code=202,
                content={
                    "status": "running",
                    "trigger_event_id": trigger_event_id,
                    "action_type": auto.action_type,
                    "documents": all_doc_uuids,
                    "output": None,
                    "message": f"Still running. Poll GET /api/automations/runs/{trigger_event_id} for results.",
                },
            )

        return {
            "status": "queued",
            "trigger_event_id": trigger_event_id,
            "action_type": auto.action_type,
            "documents": all_doc_uuids,
        }

    elif auto.action_type == "extraction":

        # Create tracking event for extractions
        trigger_ctx: dict = {}
        if callback_url:
            trigger_ctx["callback_url"] = callback_url
        if temp_doc_uuids:
            trigger_ctx["temp_doc_uuids"] = temp_doc_uuids
        if extra_context:
            trigger_ctx.update(extra_context)
        if trigger_type != "api":
            trigger_ctx["trigger_type"] = trigger_type
        ext_event = ExtractionTriggerEvent(
            automation_id=str(auto.id),
            search_set_uuid=auto.action_id,
            user_id=user.user_id,
            status="queued",
            document_uuids=all_doc_uuids,
            trigger_context=trigger_ctx,
        )
        await ext_event.insert()

        # Dispatch extraction + output processing asynchronously via Celery
        from app.tasks.passive_tasks import process_extraction_outputs
        process_extraction_outputs.delay(
            automation_id=str(auto.id),
            search_set_uuid=auto.action_id,
            document_uuids=all_doc_uuids,
            user_id=user.user_id,
            extraction_event_id=str(ext_event.id),
        )

        trigger_event_id = str(ext_event.id)

        if wait:
            output = await _wait_for_extraction_event(trigger_event_id, timeout)
            if output is not None:
                return {
                    "status": "completed",
                    "trigger_event_id": trigger_event_id,
                    "action_type": "extraction",
                    "documents": all_doc_uuids,
                    "output": output,
                }
            return JSONResponse(
                status_code=202,
                content={
                    "status": "running",
                    "trigger_event_id": trigger_event_id,
                    "action_type": "extraction",
                    "documents": all_doc_uuids,
                    "output": None,
                    "message": f"Still running. Poll GET /api/automations/runs/{trigger_event_id} for results.",
                },
            )

        return {
            "status": "queued",
            "trigger_event_id": trigger_event_id,
            "action_type": "extraction",
            "documents": all_doc_uuids,
        }

    else:
        raise HTTPException(status_code=400, detail=f"Unsupported action type: {auto.action_type}")


# ---------------------------------------------------------------------------
# Sync-wait helpers
# ---------------------------------------------------------------------------


async def _wait_for_workflow_event(trigger_event_id: str, timeout: int) -> object:
    """Poll WorkflowTriggerEvent until completed/failed or timeout. Returns output or None."""
    oid = ObjectId(trigger_event_id)
    elapsed = 0
    while elapsed < timeout:
        await asyncio.sleep(2)
        elapsed += 2
        event = await WorkflowTriggerEvent.find_one({"_id": oid})
        if not event:
            return None
        if event.status == "completed" and event.workflow_result:
            result = await WorkflowResult.get(event.workflow_result)
            if result and result.final_output:
                return result.final_output.get("output")
            return {}
        if event.status == "failed":
            return None
    return None


async def _wait_for_extraction_event(trigger_event_id: str, timeout: int) -> object:
    """Poll ExtractionTriggerEvent until completed/failed or timeout. Returns output or None."""
    oid = ObjectId(trigger_event_id)
    elapsed = 0
    while elapsed < timeout:
        await asyncio.sleep(2)
        elapsed += 2
        event = await ExtractionTriggerEvent.find_one({"_id": oid})
        if not event:
            return None
        if event.status == "completed":
            return event.result
        if event.status == "failed":
            return None
    return None
