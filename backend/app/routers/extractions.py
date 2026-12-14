"""Extraction API routes  - SearchSet CRUD and extraction execution."""

from __future__ import annotations
from collections.abc import AsyncIterator
from app.config import Settings
from app.models.search_set import SearchSet, SearchSetItem
from app.models.validation_run import ValidationRun
from app.models.extraction_optimization_run import ExtractionOptimizationRun
from app.schemas.extractions import ValidationPortability

import asyncio
import datetime
import json
import re
import logging
from typing import TYPE_CHECKING, Optional

from pydantic import BaseModel

if TYPE_CHECKING:
    from app.models.extraction_test_case import ExtractionTestCase

from beanie import PydanticObjectId
from fastapi import APIRouter, Body, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from app.utils.timestamps import utc_iso
from app.dependencies import get_api_key_user, get_current_user
from app.rate_limit import limiter
from app.models.activity import ActivityStatus, ActivityType
from app.models.user import User
from app.services.extraction_dispatch import record_extraction_dispatch
from app.services import access_control, activity_service, audit_service
from app.schemas.extractions import (
    BuildFromDocumentRequest,
    CreateSearchSetRequest,
    CreateTestCaseRequest,
    ExportPDFRequest,
    ReorderItemsRequest,
    RunExtractionSyncRequest,
    RunValidationRequest,
    RunValidationV2Request,
    SearchSetItemRequest,
    SearchSetItemResponse,
    SearchSetResponse,
    SuggestFieldsRequest,
    TestCaseResponse,
    UpdateSearchSetRequest,
    UpdateSearchSetItemRequest,
    UpdateTestCaseRequest,
)
from app.services import extraction_validation_service as val_svc
from app.services import search_set_service as svc
from app.services import skill_service, skill_share_service
from app.services.name_conflicts import DuplicateNameError
from app.utils.content_disposition import content_disposition

logger = logging.getLogger(__name__)

router = APIRouter()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

async def _attach_quality(ss: SearchSet) -> dict:
    """Query quality data for a SearchSet from VerifiedItemMetadata or latest ValidationRun."""
    from app.models.verification import VerifiedItemMetadata
    from app.services.quality_service import get_latest_validation

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == "search_set",
        VerifiedItemMetadata.item_id == ss.uuid,
    )
    if meta:
        return {
            "quality_score": meta.quality_score,
            "quality_tier": meta.quality_tier,
            "last_validated_at": meta.last_validated_at.isoformat() if meta.last_validated_at else None,
            "validation_run_count": meta.validation_run_count or 0,
            "regression_pending_review": meta.regression_pending_review,
        }

    latest = await get_latest_validation("search_set", ss.uuid)
    if latest:
        return {
            "quality_score": latest.get("score"),
            "quality_tier": None,
            "last_validated_at": latest.get("created_at"),
            "validation_run_count": 1,
            "regression_pending_review": False,
        }

    return {
        "quality_score": None, "quality_tier": None, "last_validated_at": None,
        "validation_run_count": 0, "regression_pending_review": False,
    }


async def _ss_response(ss: SearchSet, *, can_manage: bool = True) -> SearchSetResponse:
    """Build a SearchSetResponse with quality data attached.

    ``can_manage`` defaults True because most callers reach here only after a
    manage authorization has already passed (create/update/clone/import). The
    read paths (single GET, list) pass a real value so the UI can gate the
    "Validate & improve" controls for view-only users.
    """
    count = await ss.item_count()
    quality = await _attach_quality(ss)
    portability = await val_svc.portability_summary(ss.uuid)
    return SearchSetResponse(
        id=str(ss.id), title=ss.title, uuid=ss.uuid,
        status=ss.status, set_type=ss.set_type, user_id=ss.user_id,
        team_id=ss.team_id, is_global=ss.is_global, verified=ss.verified, item_count=count,
        extraction_config=ss.extraction_config,
        fillable_pdf_url=ss.fillable_pdf_url,
        can_manage=can_manage,
        validation_portability=ValidationPortability.model_validate(portability) if portability is not None else None,
        **quality,
    )


async def _get_search_set_or_404(
    uuid: str, user: User, *, manage: bool = False, workflow_id: str | None = None,
) -> SearchSet:
    """``workflow_id`` (view only) also admits someone who can open a
    workflow whose steps link this item (``get_search_set_linked_by_workflow``)."""
    if workflow_id and not manage:
        ss = await access_control.get_search_set_linked_by_workflow(uuid, user, workflow_id)
        if not ss:
            raise HTTPException(status_code=404, detail="SearchSet not found")
        return ss
    ss = await access_control.get_authorized_search_set(
        uuid,
        user,
        manage=manage,
        allow_admin=True,
    )
    if not ss:
        raise HTTPException(status_code=404, detail="SearchSet not found")
    return ss


async def _get_search_set_item_or_404(item_id: str, user: User) -> SearchSetItem:
    item = await svc.get_search_set_item(item_id)
    if not item or not item.searchset:
        raise HTTPException(status_code=404, detail="Item not found")
    await _get_search_set_or_404(item.searchset, user, manage=True)
    return item


async def _authorize_documents(document_uuids: list[str], user: User) -> list[str]:
    team_access = await access_control.get_team_access_context(user)
    authorized: list[str] = []
    for doc_uuid in document_uuids:
        doc = await access_control.get_authorized_document(
            doc_uuid,
            user,
            team_access=team_access,
            allow_admin=True,
        )
        if not doc:
            raise HTTPException(status_code=404, detail=f"Document not found: {doc_uuid}")
        authorized.append(doc.uuid)
    return authorized


# ---------------------------------------------------------------------------
# SearchSet CRUD
# ---------------------------------------------------------------------------

@router.post("/search-sets", response_model=SearchSetResponse)
async def create_search_set(req: CreateSearchSetRequest, user: User = Depends(get_current_user)) -> SearchSetResponse:
    team_id = str(user.current_team) if user.current_team else None
    try:
        ss = await svc.create_search_set(
            req.title,
            user.user_id,
            req.set_type,
            extraction_config=req.extraction_config,
            team_id=team_id,
            when_to_use=req.when_to_use,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return await _ss_response(ss)


@router.get("/search-sets", response_model=list[SearchSetResponse])
async def list_search_sets(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    scope: str | None = Query(default=None),
    search: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> list[SearchSetResponse]:
    sets = await svc.list_search_sets(user=user, skip=skip, limit=limit, scope=scope, search=search)
    team_access = await access_control.get_team_access_context(user)
    return [
        await _ss_response(
            ss,
            can_manage=access_control.can_manage_search_set(
                ss, user, allow_admin=True, team_access=team_access,
            ),
        )
        for ss in sets
    ]


@router.get("/search-sets/{uuid}", response_model=SearchSetResponse)
async def get_search_set(
    uuid: str, workflow_id: str | None = None, user: User = Depends(get_current_user),
) -> SearchSetResponse:
    # workflow_id: read it as a step of that workflow uses it (view only).
    ss = await _get_search_set_or_404(uuid, user, workflow_id=workflow_id)
    team_access = await access_control.get_team_access_context(user)
    can_manage = access_control.can_manage_search_set(
        ss, user, allow_admin=True, team_access=team_access,
    )
    return await _ss_response(ss, can_manage=can_manage)


class _ShareTokenBody(BaseModel):
    share_token: str


_NOT_A_SKILL = "Only Skills have a share link that works outside the team."


@router.post("/search-sets/{uuid}/share-token", response_model=None)
async def mint_search_set_share_token(uuid: str, user: User = Depends(get_current_user)) -> dict[str, str]:
    """Create (or return) a Skill's share link token.

    Only the Skill's creator, or an owner or admin of its team, can make its
    link. Anyone signed in
    who opens the link can then read the Skill and use it in their chats;
    they cannot edit it or see anything else attached to it.
    """
    ss = await _get_search_set_or_404(uuid, user, manage=True)
    if ss.set_type != "prompt":
        raise HTTPException(status_code=400, detail=_NOT_A_SKILL)
    if not await access_control.can_share_search_set_outside_team(ss, user):
        raise HTTPException(
            status_code=403,
            detail="Only the Skill's creator or a team owner or admin can share it outside the team.",
        )
    token = await skill_share_service.create_link(ss.uuid, user.user_id)
    await audit_service.log_event(
        action="skill.share_link_copy", actor_user_id=user.user_id,
        resource_type="search_set", resource_id=ss.uuid, resource_name=ss.title,
        team_id=ss.team_id,
    )
    return {"share_token": token}


@router.delete("/search-sets/{uuid}/share-token", response_model=None)
async def revoke_search_set_share_token(uuid: str, user: User = Depends(get_current_user)) -> dict[str, bool]:
    """Turn the share link off: the token stops working and everyone who got
    access through it loses that access."""
    ss = await _get_search_set_or_404(uuid, user, manage=True)
    removed = await skill_share_service.turn_off(ss.uuid)
    await audit_service.log_event(
        action="skill.share_link_off", actor_user_id=user.user_id,
        resource_type="search_set", resource_id=ss.uuid, resource_name=ss.title,
        team_id=ss.team_id, detail={"recipients_removed": removed},
    )
    return {"ok": True}


@router.post("/search-sets/{uuid}/share-token/redeem", response_model=None)
@limiter.limit("30/minute")
async def redeem_search_set_share_token(
    request: Request, uuid: str, body: _ShareTokenBody, user: User = Depends(get_current_user),
) -> dict[str, str]:
    """Open a share link: record the signed-in person as someone the Skill is
    shared with. A wrong token and a Skill that does not exist answer alike."""
    invalid = HTTPException(status_code=404, detail="This share link is not valid. Ask for a new one.")
    if not await skill_share_service.open_link(uuid, body.share_token, user.user_id):
        raise invalid
    ss = await SearchSet.find_one(SearchSet.uuid == uuid)
    if not ss or ss.set_type != "prompt":
        raise invalid
    await audit_service.log_event(
        action="skill.share_link_open", actor_user_id=user.user_id,
        resource_type="search_set", resource_id=ss.uuid, resource_name=ss.title,
        team_id=ss.team_id,
    )
    return {"uuid": ss.uuid, "title": ss.title}


@router.patch("/search-sets/{uuid}", response_model=SearchSetResponse)
async def update_search_set(uuid: str, req: UpdateSearchSetRequest, user: User = Depends(get_current_user)) -> SearchSetResponse:
    await _get_search_set_or_404(uuid, user, manage=True)
    core_before = await skill_service.core_version_before_edit(user, uuid)
    try:
        ss = await svc.update_search_set(
            uuid, title=req.title, extraction_config=req.extraction_config, when_to_use=req.when_to_use,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    if not ss:
        raise HTTPException(status_code=404, detail="SearchSet not found")
    # A new extraction_config replaces the stored instructions and line too.
    edited = skill_service.SKILL_PARTS if req.extraction_config is not None else frozenset(
        part for part, value in (("title", req.title), ("when_to_use", req.when_to_use)) if value is not None
    )
    await skill_service.keep_own_edit_accepted(user, uuid, core_before, edited)
    # Flag stale verification if this search set was verified
    from app.services.verification_service import check_and_flag_stale_verification
    await check_and_flag_stale_verification("search_set", str(ss.id))
    return await _ss_response(ss)


@router.delete("/search-sets/{uuid}", response_model=None)
async def delete_search_set(uuid: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    ss = await _get_search_set_or_404(uuid, user, manage=True)
    ok = await svc.delete_search_set(uuid)
    if not ok:
        raise HTTPException(status_code=404, detail="SearchSet not found")
    try:
        # A deleted Skill's link has nothing left to open; this only tidies up.
        await skill_share_service.turn_off(uuid)
    except Exception:
        logger.warning("Could not remove the share link of deleted search set %s", uuid, exc_info=True)
    await audit_service.log_event(
        action="extraction.delete",
        actor_user_id=user.user_id,
        resource_type="extraction",
        resource_id=uuid,
        resource_name=ss.title,
        team_id=ss.team_id,
    )
    return {"ok": True}


@router.post("/search-sets/{uuid}/clone", response_model=SearchSetResponse)
async def clone_search_set(uuid: str, user: User = Depends(get_current_user)) -> SearchSetResponse:
    await _get_search_set_or_404(uuid, user)
    ss = await svc.clone_search_set(uuid, user.user_id)
    if not ss:
        raise HTTPException(status_code=404, detail="SearchSet not found")
    return await _ss_response(ss)


@router.get("/search-sets/{uuid}/export", response_model=None)
async def export_search_set(uuid: str, user: User = Depends(get_current_user)) -> StreamingResponse:
    """Download extraction definition as a shareable JSON file."""
    import io
    from app.services import export_import_service as eis

    await _get_search_set_or_404(uuid, user)
    try:
        data = await eis.export_search_set(uuid, user.email or user.user_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    json_bytes = json.dumps(data, indent=2, default=str).encode()
    safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in (data["items"][0]["title"] or "extraction")).strip() or "extraction"
    return StreamingResponse(
        io.BytesIO(json_bytes),
        media_type="application/json",
        headers={"Content-Disposition": content_disposition(f"{safe_name}.vandalizer.json")},
    )


@router.get("/search-sets/{uuid}/download-validation", response_model=None)
async def download_validation_zip(uuid: str, user: User = Depends(get_current_user)) -> StreamingResponse:
    """Download a zip with the full validation setup: setup metadata, answer key,
    snapshotted source text for every test case, and original source documents
    where available and accessible.
    """
    import datetime
    import io
    import zipfile
    from app.config import Settings
    from app.services import file_service

    ss = await _get_search_set_or_404(uuid, user)
    items = await svc.list_items(uuid)
    if ss.item_order:
        order_map = {oid: idx for idx, oid in enumerate(ss.item_order)}
        items = sorted(items, key=lambda i: order_map.get(str(i.id), 9999))

    test_cases = await val_svc.list_test_cases(uuid)

    settings = Settings()

    def _safe(name: str | None, fallback: str) -> str:
        cleaned = "".join(c if c.isalnum() or c in " _-." else "_" for c in (name or "")).strip()
        return cleaned or fallback

    safe_title = _safe(ss.title, "extraction")

    buf = io.BytesIO()
    case_entries: list[dict] = []
    answer_key: dict[str, dict] = {}

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for tc in test_cases:
            short = tc.uuid[:8]
            base = f"{_safe(tc.label, 'case')}__{short}"

            source_text_path: str | None = None
            if tc.source_text:
                source_text_path = f"sources/{base}.txt"
                zf.writestr(source_text_path, tc.source_text)

            document_path: str | None = None
            document_filename: str | None = None
            if tc.document_uuid:
                dl = await file_service.download_document(tc.document_uuid, settings, user=user)
                if dl:
                    document_filename = dl.title
                    document_path = f"documents/{base}__{_safe(dl.title, 'document')}"
                    zf.writestr(document_path, dl.data)

            case_entries.append({
                "uuid": tc.uuid,
                "label": tc.label,
                "source_type": tc.source_type,
                "document_uuid": tc.document_uuid,
                "document_filename": document_filename,
                "document_path": document_path,
                "source_text_path": source_text_path,
                "expected_values": tc.expected_values,
                "created_at": tc.created_at.isoformat() if tc.created_at else None,
            })
            answer_key[tc.uuid] = {
                "label": tc.label,
                "expected_values": tc.expected_values,
            }

        setup = {
            "format": "vandalizer.validation-setup.v1",
            "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "exported_by_user_id": user.user_id,
            "search_set": {
                "uuid": ss.uuid,
                "title": ss.title,
                "set_type": ss.set_type,
                "extraction_config": ss.extraction_config or {},
                "items": [
                    {
                        "id": str(item.id),
                        "searchphrase": item.searchphrase,
                        "title": item.title,
                        "is_optional": item.is_optional,
                        "enum_values": item.enum_values or [],
                    }
                    for item in items
                ],
            },
            "test_cases": case_entries,
        }
        answer_key_payload = {
            "search_set_uuid": ss.uuid,
            "search_set_title": ss.title,
            "test_cases": answer_key,
        }

        zf.writestr(
            "validation-setup.json",
            json.dumps(setup, indent=2, default=str),
        )
        zf.writestr(
            "expected-values.json",
            json.dumps(answer_key_payload, indent=2, default=str),
        )
        zf.writestr(
            "README.txt",
            (
                "Vandalizer validation setup export\n"
                "==================================\n\n"
                f"Extraction: {ss.title}\n"
                f"Test cases: {len(test_cases)}\n\n"
                "validation-setup.json — full setup metadata, extraction field schema,\n"
                "  and per-test-case expected values + paths to source content.\n"
                "expected-values.json — flat answer key keyed by test case uuid.\n"
                "sources/ — snapshotted text content for every test case (the text\n"
                "  validation runs against).\n"
                "documents/ — original source files for test cases that reference a\n"
                "  document, when the file was available and you have access.\n"
            ),
        )

    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition(f"{safe_title}_validation.zip")},
    )


def _build_validation_results_export(
    *,
    ss_uuid: str,
    ss_title: str,
    vr: ValidationRun,
    doc_by_case: dict[str, dict],
    exported_by_user_id: str,
    exported_at: str,
) -> tuple[dict, list[list]]:
    """Reshape a persisted validation run into an export payload + flat CSV rows.

    Pure (no I/O) so it's unit-testable. ``vr`` is a ValidationRun whose
    ``result_snapshot`` holds the full per-replicate result; ``doc_by_case`` maps
    a test-case uuid to ``{"document_uuid", "source_type"}`` recovered from the
    current test cases (best-effort — a since-deleted case just resolves to
    None). Returns ``(json_payload, csv_rows)`` where each CSV row is one
    (document, field, replicate) observation.
    """
    snap = vr.result_snapshot or {}
    # The snapshot key has been "test_cases" historically; tolerate "sources".
    cases = snap.get("test_cases") or snap.get("sources") or []
    num_runs = snap.get("num_runs") or getattr(vr, "num_runs", None) or 1

    documents: list[dict] = []
    csv_rows: list[list] = []
    for tcr in cases:
        tc_uuid = tcr.get("uuid") or tcr.get("test_case_uuid") or ""
        label = tcr.get("label") or tcr.get("source_label") or ""
        doc_info = doc_by_case.get(tc_uuid, {})
        document_uuid = doc_info.get("document_uuid")
        source_type = doc_info.get("source_type") or tcr.get("source_type")

        fields_out: list[dict] = []
        for fr in tcr.get("fields", []):
            field_name = fr.get("field_name", "")
            expected = fr.get("expected")
            extracted = fr.get("extracted_values", []) or []
            fields_out.append({
                "field_name": field_name,
                "expected": expected,
                # One entry per replicate (run), in run order.
                "replicates": [{"run": i + 1, "value": v} for i, v in enumerate(extracted)],
                "most_common_value": fr.get("most_common_value"),
                "accuracy": fr.get("accuracy"),
                "consistency": fr.get("consistency"),
                "error_types": fr.get("error_types", {}),
            })
            for i, v in enumerate(extracted):
                csv_rows.append([
                    tc_uuid,
                    label,
                    document_uuid or "",
                    field_name,
                    "" if expected is None else expected,
                    i + 1,
                    "" if v is None else v,
                ])

        documents.append({
            "test_case_uuid": tc_uuid,
            "label": label,
            "source_type": source_type,
            "document_uuid": document_uuid,
            "overall_accuracy": tcr.get("overall_accuracy"),
            "overall_consistency": tcr.get("overall_consistency"),
            "per_run_correct": tcr.get("per_run_correct", []),
            "fields": fields_out,
        })

    payload = {
        "format": "vandalizer.validation-results.v1",
        "exported_at": exported_at,
        "exported_by_user_id": exported_by_user_id,
        "search_set": {"uuid": ss_uuid, "title": ss_title},
        "validation_run": {
            "uuid": vr.uuid,
            "created_at": vr.created_at.isoformat() if getattr(vr, "created_at", None) else None,
            "model": vr.model,
            "num_runs": num_runs,
            "num_test_cases": getattr(vr, "num_test_cases", None),
            "accuracy": vr.accuracy,
            "consistency": vr.consistency,
            "score": vr.score,
            "aggregate_accuracy": snap.get("aggregate_accuracy"),
            "aggregate_consistency": snap.get("aggregate_consistency"),
        },
        "documents": documents,
    }
    return payload, csv_rows


@router.get("/search-sets/{uuid}/download-results", response_model=None)
async def download_validation_results(
    uuid: str,
    run_uuid: Optional[str] = Query(default=None),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download the raw results of a validation run: the extracted value for
    every replicate of every document/field, with expected values and per-field
    accuracy/consistency. Defaults to the most recent extraction validation run
    for this search set; pass ``run_uuid`` to export a specific run.

    Companion to ``download-validation`` (which exports the validation *setup*) —
    this exports the *results*, so they can be ingested into an external
    evaluation data repository and compared against other models/platforms.
    """
    import datetime
    import io
    import zipfile

    ss = await _get_search_set_or_404(uuid, user)

    from app.models.validation_run import ValidationRun

    if run_uuid:
        vr = await ValidationRun.find_one(
            ValidationRun.uuid == run_uuid,
            ValidationRun.item_id == ss.uuid,
            ValidationRun.item_kind == "search_set",
        )
    else:
        latest = await (
            ValidationRun.find(
                ValidationRun.item_id == ss.uuid,
                ValidationRun.item_kind == "search_set",
                ValidationRun.run_type == "extraction",
            )
            .sort("-created_at")
            .limit(1)
            .to_list()
        )
        vr = latest[0] if latest else None

    if not vr:
        raise HTTPException(
            status_code=404,
            detail="No validation results found. Run a validation first.",
        )

    # Recover the source document reference per test case (the snapshot keeps the
    # case uuid/label but not the doc link). Best-effort by uuid.
    doc_by_case = {
        tc.uuid: {"document_uuid": tc.document_uuid, "source_type": tc.source_type}
        for tc in await val_svc.list_test_cases(ss.uuid)
    }

    payload, csv_rows = _build_validation_results_export(
        ss_uuid=ss.uuid,
        ss_title=ss.title,
        vr=vr,
        doc_by_case=doc_by_case,
        exported_by_user_id=user.user_id,
        exported_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )

    def _safe(name: str | None, fallback: str) -> str:
        cleaned = "".join(c if c.isalnum() or c in " _-." else "_" for c in (name or "")).strip()
        return cleaned or fallback

    safe_title = _safe(ss.title, "extraction")

    # Build the tidy CSV (one row per document × field × replicate) by hand —
    # the values are already escaped-safe small strings; quote anything risky.
    def _csv_cell(v: object) -> str:
        s = str(v)
        if any(c in s for c in (",", '"', "\n", "\r")):
            return '"' + s.replace('"', '""') + '"'
        return s

    csv_lines = ["test_case_uuid,document_label,document_uuid,field_name,expected,run,extracted_value"]
    csv_lines.extend(",".join(_csv_cell(c) for c in row) for row in csv_rows)
    csv_text = "\n".join(csv_lines) + "\n"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("validation-results.json", json.dumps(payload, indent=2, default=str))
        zf.writestr("extracted-values.csv", csv_text)
        zf.writestr(
            "README.txt",
            (
                "Vandalizer validation results export\n"
                "====================================\n\n"
                f"Extraction: {ss.title}\n"
                f"Validation run: {vr.uuid}\n"
                f"Documents: {len(payload['documents'])}\n"
                f"Replicates per document/field: {payload['validation_run']['num_runs']}\n\n"
                "validation-results.json — structured results: for every document and\n"
                "  field, the expected value and the extracted value of each replicate\n"
                "  (run), plus per-field accuracy/consistency and run-level metadata.\n"
                "extracted-values.csv — the same raw data in tidy long form, one row\n"
                "  per (document, field, replicate): test_case_uuid, document_label,\n"
                "  document_uuid, field_name, expected, run, extracted_value. Convenient\n"
                "  for ingestion and for comparing against other models/platforms.\n"
            ),
        )

    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition(f"{safe_title}_validation-results.zip")},
    )


@router.post("/search-sets/import", response_model=SearchSetResponse)
async def import_search_set(
    file: UploadFile = File(...),
    target_uuid: Optional[str] = Form(None),
    title: Optional[str] = Form(None),
    kind: Optional[str] = Form(None),
    user: User = Depends(get_current_user),
) -> SearchSetResponse:
    """Import an extraction from an exported JSON file.

    If *target_uuid* is provided, items are appended to that existing SearchSet
    and its extraction_config is replaced. Otherwise a new SearchSet is created,
    named *title* when given.

    An upload into an extraction (``kind=extraction``, or a target that is
    one) also accepts a plain JSON field list, as chat writes it.
    """
    from app.services import export_import_service as eis

    content = await file.read()
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError):
        # JSON copied out of a chat answer can bring its ```json fence along.
        text = content.decode("utf-8-sig", errors="replace").strip()
        fenced = re.fullmatch(r"```[a-zA-Z]*\s*\n(.*?)\n?```", text, re.DOTALL)
        try:
            data = json.loads(fenced.group(1)) if fenced else None
        except json.JSONDecodeError:
            data = None
        if data is None:
            raise HTTPException(status_code=400, detail="Invalid JSON file")

    target = None
    if target_uuid:
        target = await _get_search_set_or_404(target_uuid, user, manage=True)
    accept_plain = (target.set_type == "extraction") if target is not None else kind == "extraction"

    team_id = str(user.current_team) if user.current_team else None
    try:
        ss = await eis.import_search_set(
            data, user.user_id, team_id=team_id, target=target,
            title=(title or "").strip()[:100] or None, accept_plain=accept_plain,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await _ss_response(ss)


@router.post("/search-sets/{uuid}/upload-template", response_model=SearchSetResponse)
@limiter.limit("10/minute")
async def upload_pdf_template(
    request: Request,
    uuid: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> SearchSetResponse:
    """Attach a fillable PDF template; auto-generate extraction items from its form fields."""
    from pathlib import Path
    from pydantic import BaseModel as PydanticBase
    from pypdf import PdfReader
    from app.config import Settings
    from app.models.search_set import SearchSetItem
    from app.services.llm_service import create_chat_agent
    from app.services.config_service import get_default_model_name

    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted")

    ss = await _get_search_set_or_404(uuid, user, manage=True)

    settings = Settings()
    file_bytes = await file.read()

    # Read the form fields BEFORE writing anything: this template file is
    # named after the search set, so saving first meant a PDF that turns out
    # to have no fields overwrote the bytes of the template already attached.
    import io
    try:
        reader = PdfReader(io.BytesIO(file_bytes))
        raw_fields = reader.get_fields() or {}
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="That file could not be read as a PDF. Attach a fillable PDF.",
        )
    if not raw_fields:
        raise HTTPException(
            status_code=422,
            detail=(
                "This PDF has no form fields, so there is nothing to build "
                "extraction fields from. Attach Template needs a fillable PDF "
                "(one with form fields you can type into). To build fields from "
                "a regular document, use From Document instead."
            ),
        )

    # Save template file
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    template_filename = f"{uuid}_template.pdf"
    template_path = upload_dir / template_filename
    template_path.write_bytes(file_bytes)

    # Build field info dict: {field_name: value_or_options}
    field_info: dict[str, object] = {}
    for name, field_obj in raw_fields.items():
        if hasattr(field_obj, "get"):
            options = field_obj.get("/Opt")
            field_info[name] = options if options else None
        else:
            field_info[name] = None

    # Use LLM to map field names to human-readable extraction prompts
    class FieldMapping(PydanticBase):
        mappings: dict[str, str]  # {pdf_field_name: human_readable_prompt}

    from app.models.system_config import SystemConfig
    sys_cfg = await SystemConfig.get_config()
    sys_config_doc = sys_cfg.model_dump() if sys_cfg else {}

    model_name = await get_default_model_name()
    if not model_name:
        model_name = "gpt-4o-mini"
    agent = create_chat_agent(
        model_name,
        system_prompt=(
            "You are a document intelligence assistant. Given PDF form field names and their "
            "possible values, produce a JSON object with a 'mappings' key whose value maps each "
            "field name to a short, clear English extraction prompt (what to extract from a document "
            "to fill that field). Return only valid JSON."
        ),
        system_config_doc=sys_config_doc,
    )
    prompt = (
        f"PDF form fields and their options:\n{field_info}\n\n"
        "Return a JSON object with key 'mappings' mapping each field name to a human-readable "
        "extraction prompt."
    )
    from app.services.metering import metered_async
    async with metered_async(
        "extraction_template",
        user_id=user.user_id,
        team_id=str(user.current_team) if user.current_team else None,
    ):
        result = await agent.run(prompt, output_type=FieldMapping)
    mappings: dict[str, str] = result.output.mappings

    # Replace all existing items with new ones from the mapping
    existing = await SearchSetItem.find(SearchSetItem.searchset == uuid).to_list()
    for item in existing:
        await item.delete()

    new_items = []
    for field_name, human_prompt in mappings.items():
        item = SearchSetItem(
            searchphrase=human_prompt,
            searchset=uuid,
            searchtype="extraction",
            pdf_binding=field_name,
            user_id=user.user_id,
        )
        await item.insert()
        new_items.append(item)

    # Update search set
    ss.fillable_pdf_url = template_filename
    ss.item_order = [str(i.id) for i in new_items]
    await ss.save()

    return await _ss_response(ss)


@router.post("/search-sets/{uuid}/generate-template", response_model=None)
@limiter.limit("10/minute")
async def generate_pdf_template(
    request: Request,
    uuid: str,
    user: User = Depends(get_current_user),
) -> Response:
    """Generate an example fillable PDF from the current extraction items and attach it as the template."""
    from pathlib import Path
    from app.config import Settings
    from app.models.search_set import SearchSetItem
    from app.services.pdf_service import generate_fillable_template

    ss = await _get_search_set_or_404(uuid, user, manage=True)

    items = await SearchSetItem.find(SearchSetItem.searchset == uuid).to_list()
    if ss.item_order:
        order_map = {oid: idx for idx, oid in enumerate(ss.item_order)}
        items = sorted(items, key=lambda i: order_map.get(str(i.id), 9999))

    if not items:
        raise HTTPException(status_code=400, detail="No items to generate template from")

    pdf_bytes, field_names = generate_fillable_template(ss.title or "Extraction Template", items)

    settings = Settings()
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    template_filename = f"{uuid}_template.pdf"
    (upload_dir / template_filename).write_bytes(pdf_bytes)

    for i, item in enumerate(items):
        item.pdf_binding = field_names[i]
        await item.save()

    ss.fillable_pdf_url = template_filename
    await ss.save()

    safe_title = "".join(c if c.isalnum() or c in " _-" else "_" for c in (ss.title or "template")).strip() or "template"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(f"{safe_title}_template.pdf")},
    )


@router.post("/search-sets/{uuid}/export-pdf", response_model=None)
async def export_pdf(
    uuid: str,
    req: ExportPDFRequest,
    user: User = Depends(get_current_user),
) -> Response:
    """Download a filled PDF template or a clean report PDF with extraction results."""
    from pathlib import Path
    from app.config import Settings
    from app.models.search_set import SearchSetItem
    from app.services.pdf_service import generate_extraction_pdf

    ss = await _get_search_set_or_404(uuid, user)

    items = await SearchSetItem.find(SearchSetItem.searchset == uuid).to_list()
    # Respect item_order if present
    if ss.item_order:
        order_map = {oid: idx for idx, oid in enumerate(ss.item_order)}
        items = sorted(items, key=lambda i: order_map.get(str(i.id), 9999))

    safe_title = "".join(c if c.isalnum() or c in " _-" else "_" for c in ss.title).strip() or "extraction"

    if ss.fillable_pdf_url:
        # Fill the PDF template
        from io import BytesIO
        from pypdf import PdfReader, PdfWriter

        settings = Settings()
        template_path = Path(settings.upload_dir) / ss.fillable_pdf_url
        if not template_path.exists():
            raise HTTPException(status_code=404, detail="Template file not found on server")

        bindings: dict[str, str] = {}
        for item in items:
            if item.pdf_binding and item.searchphrase in req.results:
                bindings[item.pdf_binding] = req.results[item.searchphrase]

        reader = PdfReader(str(template_path))
        writer = PdfWriter()
        writer.append(reader)
        if bindings:
            writer.update_page_form_field_values(writer.pages[0], bindings, auto_regenerate=False)

        buf = BytesIO()
        writer.write(buf)
        pdf_bytes = buf.getvalue()
    else:
        pdf_bytes = generate_extraction_pdf(
            title=ss.title,
            items=items,
            results=req.results,
            document_names=req.document_names,
        )

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition(f"{safe_title}.pdf")},
    )


# ---------------------------------------------------------------------------
# SearchSetItem CRUD
# ---------------------------------------------------------------------------

@router.post("/search-sets/{uuid}/items", response_model=SearchSetItemResponse)
async def add_item(uuid: str, req: SearchSetItemRequest, user: User = Depends(get_current_user)) -> SearchSetItemResponse:
    await _get_search_set_or_404(uuid, user, manage=True)
    core_before = await skill_service.core_version_before_edit(user, uuid)
    item = await svc.add_item(
        uuid, req.searchphrase, req.searchtype, req.title, user.user_id,
        is_optional=req.is_optional, enum_values=req.enum_values or [],
        description=req.description,
    )
    await skill_service.keep_own_edit_accepted(user, uuid, core_before, frozenset({"instructions"}))
    return SearchSetItemResponse(
        id=str(item.id), searchphrase=item.searchphrase, searchset=item.searchset,
        searchtype=item.searchtype, title=item.title,
        is_optional=item.is_optional, enum_values=item.enum_values,
        description=item.description,
    )


@router.get("/search-sets/{uuid}/items", response_model=list[SearchSetItemResponse])
async def list_items(
    uuid: str, workflow_id: str | None = None, user: User = Depends(get_current_user),
) -> list[SearchSetItemResponse]:
    await _get_search_set_or_404(uuid, user, workflow_id=workflow_id)
    items = await svc.list_items(uuid)
    return [
        SearchSetItemResponse(
            id=str(item.id), searchphrase=item.searchphrase, searchset=item.searchset,
            searchtype=item.searchtype, title=item.title,
            is_optional=item.is_optional, enum_values=item.enum_values,
            description=item.description, pdf_binding=item.pdf_binding,
        )
        for item in items
    ]


@router.patch("/items/{item_id}", response_model=SearchSetItemResponse)
async def update_item(item_id: str, req: UpdateSearchSetItemRequest, user: User = Depends(get_current_user)) -> SearchSetItemResponse:
    existing = await _get_search_set_item_or_404(item_id, user)
    parent_uuid = str(existing.searchset)  # the guard 404s an item with no set
    core_before = await skill_service.core_version_before_edit(user, parent_uuid)
    item = await svc.update_item(
        item_id, searchphrase=req.searchphrase, title=req.title,
        is_optional=req.is_optional, enum_values=req.enum_values,
        description=req.description,
    )
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    await skill_service.keep_own_edit_accepted(user, parent_uuid, core_before, frozenset({"instructions"}))
    # Flag stale verification on parent search set
    if item.searchset:
        from app.models.search_set import SearchSet
        from app.services.verification_service import check_and_flag_stale_verification
        parent_ss = await SearchSet.find_one(SearchSet.uuid == item.searchset)
        if parent_ss:
            await check_and_flag_stale_verification("search_set", str(parent_ss.id))
    return SearchSetItemResponse(
        id=str(item.id), searchphrase=item.searchphrase, searchset=item.searchset,
        searchtype=item.searchtype, title=item.title,
        is_optional=item.is_optional, enum_values=item.enum_values,
        description=item.description,
    )


@router.post("/search-sets/{uuid}/reorder-items", response_model=None)
async def reorder_items(uuid: str, req: ReorderItemsRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    await _get_search_set_or_404(uuid, user, manage=True)
    ok = await svc.reorder_items(uuid, req.item_ids)
    if not ok:
        raise HTTPException(status_code=404, detail="SearchSet not found")
    return {"ok": True}


@router.delete("/items/{item_id}", response_model=None)
async def delete_item(item_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    await _get_search_set_item_or_404(item_id, user)
    ok = await svc.delete_item(item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Extraction execution
# ---------------------------------------------------------------------------

@router.post("/search-sets/{uuid}/build-from-document", response_model=None)
@limiter.limit("10/minute")
async def build_from_document(request: Request, uuid: str, req: BuildFromDocumentRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Use AI to analyze selected documents and generate extraction fields."""
    await _get_search_set_or_404(uuid, user)
    document_uuids = await _authorize_documents(req.document_uuids, user)
    try:
        entities, _ = await svc.build_from_documents(
            search_set_uuid=uuid,
            document_uuids=document_uuids,
            user_id=user.user_id,
            model=req.model,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {"entities": entities}


@router.post("/suggest-fields", response_model=None)
@limiter.limit("10/minute")
async def suggest_fields(request: Request, req: SuggestFieldsRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    """AI-suggest extraction field names from documents without persisting to a SearchSet.

    Used by the workflow editor's manual-fields path so users can get AI suggestions
    without first creating a saved extraction set.
    """
    document_uuids = await _authorize_documents(req.document_uuids, user)
    try:
        entities, _ = await svc.suggest_fields_from_documents(
            document_uuids=document_uuids,
            user_id=user.user_id,
            model=req.model,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))
    return {"entities": entities}


EXTRACTION_NO_VALUES_ERROR = (
    "Extraction returned no values — no field could be read from the selected "
    "document(s). Check the fields and the documents, then run again."
)


def _entity_has_values(entity: object) -> bool:
    """Whether an extracted entity carries at least one real value.

    A dict of nothing but nulls is not a result. Testing the dict for
    truthiness (the previous check) passed it, so a run where every field came
    back null — a key-mismatched fallback parse, a document whose text never
    loaded — was recorded as completed and rendered as a confident set of
    "not found" answers. The source sidecar is skipped: it is metadata about
    the values, not a value.
    """
    from app.services.extraction_sources import SOURCE_KEY

    if not isinstance(entity, dict):
        return False
    return any(
        value not in (None, "", [], {})
        for key, value in entity.items()
        if key != SOURCE_KEY
    )


def _evaluate_cross_field_rules(search_set: SearchSet, values: dict) -> Optional[dict]:
    """Run a search set's cross-field rules over one run's merged values.

    Returns ``{"results", "summary"}``, or None when the set has no rules — so
    the response shape is self-describing: absent means "nothing to check",
    not "everything passed". Never raises: a rule engine fault must not fail
    an extraction that already produced values.
    """
    if not search_set or not getattr(search_set, "cross_field_rules", None):
        return None
    try:
        from app.services.cross_field_validation import (
            CrossFieldValidator,
            summarize_results,
        )

        rules = search_set.normalized_cross_field_rules()
        results = CrossFieldValidator().validate(values, rules)
        if not results:
            return None
        return {"results": results, "summary": summarize_results(results)}

    except Exception:
        logger.exception(
            "Cross-field evaluation failed for search set %s",
            getattr(search_set, "uuid", "?"),
        )
        return None


async def run_recorded_extraction(
    ss: SearchSet,
    document_uuids: list[str],
    *,
    user_id: str,
    team_id: Optional[str],
    model: Optional[str] = None,
    extraction_config_override: Optional[dict] = None,
    combined_context: bool = False,
    tags: Optional[list[str]] = None,
    source_conversation_id: Optional[str] = None,
) -> dict:
    """Run an extraction set and record it as a run in History.

    The one implementation behind the editor's Run and chat's run_extraction,
    so the same set on the same document gives the same values and sources
    either way, and both runs open from History with their real duration.
    Chat once ran its own copy of the engine call, with the set's raw config
    instead of the optimizer's, domain prompt hints the editor never used, and
    no model, and logged a zero-length run with nothing to open.

    Callers authorize *ss* and *document_uuids* and check the set has fields.
    Returns the run-sync response plus ``activity_id``.
    """
    activity = await activity_service.activity_start(
        type=ActivityType.SEARCH_SET_RUN,
        title=ss.title,
        user_id=user_id,
        team_id=team_id,
        search_set_uuid=ss.uuid,
        tags=tags,
        document_uuids=document_uuids,
        source_conversation_id=source_conversation_id,
    )
    assert activity.id is not None

    try:
        from app.services.metering import metered_async, model_usage_rows, summarize_model_usage
        async with metered_async(
            "extraction",
            user_id=user_id,
            team_id=team_id,
            activity_id=str(activity.id),
        ) as meter:
            # Degraded inputs the run should disclose: text that is garbled,
            # or that is only part of the document. Chat already warns about
            # these; a wrong extracted deadline or dollar amount is the more
            # expensive place to stay quiet.
            document_warnings: list[dict] = []
            results = await svc.run_extraction_sync(
                search_set_uuid=ss.uuid,
                document_uuids=document_uuids,
                user_id=user_id,
                model=model,
                extraction_config_override=extraction_config_override,
                combined_context=combined_context,
                capture_sources=True,
                document_warnings=document_warnings,
            )
        # A run that produced no values at all extracted nothing; recording
        # it as completed gives History a green tick with nothing behind it.
        # It is finished as failed with the reason, and the client is told
        # so on the response rather than being pointed at details that
        # don't exist. "No values" covers both shapes: no entities, and
        # entities whose every field is null.
        no_values = not any(_entity_has_values(e) for e in results)
        if no_values:
            await activity_service.activity_finish(
                activity.id, ActivityStatus.FAILED, error=EXTRACTION_NO_VALUES_ERROR,
            )
        else:
            await activity_service.activity_finish(activity.id, ActivityStatus.COMPLETED)
        # Split the per-field source sidecar out of each entity so `results`
        # keeps its historical flat {field: value} shape. `sources` stays
        # index-aligned with `results`.
        from app.services.extraction_sources import SOURCE_KEY
        sources: list[dict] = []
        for entity in results:
            if isinstance(entity, dict):
                sources.append(entity.pop(SOURCE_KEY, None) or {})
            else:
                sources.append({})
        # Merge all result entities into a single normalized map so the
        # activity rail can restore results when the user reopens the run.
        normalized: dict = {}
        merged_sources: dict = {}
        for entity, entity_sources in zip(results, sources):
            if isinstance(entity, dict):
                normalized.update(entity)
                merged_sources.update(entity_sources)
        # Cross-field rules run on every run that has them, not only when
        # someone remembers to open the Validate tab. These are the checks that
        # catch a wrong number — a budget that doesn't add up, an end date
        # before a start date, a required field missing given its trigger — and
        # leaving them behind a separate button meant a production extraction
        # shipped with none of them applied. Read-only: evaluation counters
        # stay tied to validation runs, where the user can mark a false
        # positive, so this doesn't quietly move a rule toward auto-disable.
        # Off the event loop: a `custom_expression` rule runs through
        # `execute_sandboxed_code`, which joins a worker thread with a 5s
        # timeout plus stop-grace. On the opt-in Validate button that stalled
        # one request; on the hot path of every extraction it would stall the
        # whole server, repeatedly, for one bad expression.
        # One report per result set, index-aligned with `results` exactly like
        # `sources` — because `normalized` is a last-document-wins merge. On a
        # 5-proposal run the merged map is document 5's values, so a single
        # report rendered above a per-document selector told a user reading
        # document 1 that document 5's budget added up. Rules are per-document
        # claims; the report has to be too.
        cross_field_sets: list[Optional[dict]] = []
        if not no_values:
            for entity in results:
                cross_field_sets.append(
                    await asyncio.to_thread(
                        _evaluate_cross_field_rules,
                        ss,
                        entity if isinstance(entity, dict) else {},
                    )
                )
        # The merged report stays for the combined-context case and for any
        # consumer that wants one answer for the run. For a single result set
        # it is the same evaluation, so reuse it rather than paying for it
        # twice — a `custom_expression` rule costs up to 5s of thread time per
        # evaluation, and N+1 of those on a 20-document run is a minute of
        # worker time bought for nothing.
        if no_values:
            cross_field = None
        elif len(cross_field_sets) == 1:
            cross_field = cross_field_sets[0]
        else:
            cross_field = await asyncio.to_thread(
                _evaluate_cross_field_rules, ss, normalized,
            )

        await activity_service.activity_update(
            activity.id,
            documents_touched=len(document_uuids),
            result_snapshot={
                "normalized": normalized,
                "sources": merged_sources,
                "cross_field": cross_field,
                "cross_field_sets": cross_field_sets,
                # Stored with the values, for the same reason the cross-field
                # verdict is: a run reopened from the rail without its caveats
                # looks exactly like a run over documents read whole.
                "document_warnings": document_warnings,
                "document_uuids": document_uuids,
                "search_set_uuid": ss.uuid,
            },
        )

        if no_values:
            # Same keys as the success return. A caller should not have to
            # branch on which shape it got to know that no rules ran — the
            # values are absent, so the rule outcomes are too, and saying so
            # explicitly is cheaper than an optional key with two meanings.
            return {
                "results": results,
                "sources": sources,
                "cross_field": None,
                "cross_field_sets": [],
                "document_warnings": document_warnings,
                "error": EXTRACTION_NO_VALUES_ERROR,
                "activity_id": str(activity.id),
                "models": summarize_model_usage(model_usage_rows(meter))["models"],
            }

        # Fire-and-forget auto-validation if test cases exist
        from app.tasks.quality_tasks import auto_validate_extraction
        auto_validate_extraction.delay(ss.uuid, user_id, model)

        return {
            "results": results,
            "sources": sources,
            "cross_field": cross_field,
            "cross_field_sets": cross_field_sets,
            "document_warnings": document_warnings,
            "activity_id": str(activity.id),
            # The models the run's calls used, for the results export.
            "models": summarize_model_usage(model_usage_rows(meter))["models"],
        }
    except asyncio.CancelledError:
        # The caller gave up (chat's tool timeout). Without this the run
        # would show as running in History forever.
        await asyncio.shield(activity_service.activity_finish(
            activity.id, ActivityStatus.FAILED, error="Extraction was cancelled before it finished",
        ))
        raise
    except Exception as e:
        await activity_service.activity_finish(
            activity.id, ActivityStatus.FAILED, error=str(e),
        )
        from app.exceptions import AppError

        if isinstance(e, (AppError, HTTPException)):
            raise  # already carry their own status and message (trial limits, …)
        # Re-raised, this reached the browser as a plain-text 500 — production
        # has no catch-all handler — which the client can only show as
        # "Request failed", while History held the real reason (support
        # ticket). The engine already logged it (Sentry for anything not an
        # outage); the user gets a reason they can act on.
        from app.services.extraction_errors import describe_extraction_failure

        status_code, message = describe_extraction_failure(e)
        if status_code == 500:
            logger.exception("Extraction run failed for search set %s", ss.uuid)
        raise HTTPException(status_code=status_code, detail=message) from e


@router.post("/run-sync")
@limiter.limit("30/minute")
async def run_extraction_sync(request: Request, req: RunExtractionSyncRequest, user: User = Depends(get_current_user)) -> dict:
    ss = await _get_search_set_or_404(req.search_set_uuid, user)
    document_uuids = await _authorize_documents(req.document_uuids, user)

    # Nothing to extract with: refuse before a run exists. The service
    # returns [] for a fieldless set, so this used to record a "completed"
    # run in a few milliseconds — green tick in History, nothing to open —
    # once per click (support ticket).
    if not await svc.get_extraction_keys(req.search_set_uuid):
        raise HTTPException(
            status_code=400,
            detail="This extraction has no fields yet — add at least one field before running it",
        )

    return await run_recorded_extraction(
        ss,
        document_uuids,
        user_id=user.user_id,
        team_id=str(user.current_team) if user.current_team else None,
        model=req.model,
        extraction_config_override=req.extraction_config_override,
        combined_context=req.combined_context,
    )


# ---------------------------------------------------------------------------
# External API integration endpoints (x-api-key auth)
# ---------------------------------------------------------------------------


@router.post("/run-integrated")
@limiter.limit("10/minute")
async def run_extraction_integrated(
    request: Request,
    search_set_uuid: str = Form(...),
    document_uuids: Optional[str] = Form(None),
    text: Optional[str] = Form(None),
    text_title: Optional[str] = Form(None),
    ephemeral: bool = Form(True),
    files: list[UploadFile] = File(default=[]),
    user: User = Depends(get_api_key_user),
) -> dict:
    """Run extraction via external API.

    Accepts any combination of file uploads, existing document UUIDs, and a
    raw ``text`` payload. At least one must be provided. When ``ephemeral``
    is true (default), documents created by this request are deleted after
    the extraction completes; existing ``document_uuids`` are never touched.
    """
    import uuid as _uuid
    from pathlib import Path
    from app.config import Settings
    from app.models.document import SmartDocument
    from app.tasks.upload_tasks import dispatch_upload_tasks

    settings = Settings()
    all_doc_uuids: list[str] = []
    # Docs created by THIS request — only these are ever cleaned up.
    created_doc_uuids: list[str] = []

    # Parse existing document UUIDs
    if document_uuids:
        all_doc_uuids.extend(u.strip() for u in document_uuids.split(",") if u.strip())

    # Handle raw text — store as a SmartDocument with raw_text set, skipping
    # the file pipeline since there's nothing to parse.
    if text and text.strip():
        uid = _uuid.uuid4().hex.upper()
        doc = SmartDocument(
            title=(text_title or "API text input")[:200],
            processing=False,
            valid=True,
            raw_text=text,
            downloadpath="",
            path="",
            extension="txt",
            uuid=uid,
            user_id=user.user_id,
            folder="0",
        )
        await doc.insert()
        all_doc_uuids.append(uid)
        created_doc_uuids.append(uid)

    # Handle file uploads
    for upload in files:
        if not upload.filename:
            continue
        file_data = await upload.read()
        # Reject zero-byte uploads. The most common cause is a curl invocation
        # like `-F "files=@document.pdf"` run from a directory that doesn't
        # contain the file — curl prints a warning to stderr but still POSTs an
        # empty part, and without this guard the request would silently produce
        # an empty extraction result.
        if not file_data:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Uploaded file '{upload.filename}' is empty. "
                    "If you used curl with -F files=@<path>, check that the path "
                    "is correct relative to your current working directory "
                    "(consider using an absolute path)."
                ),
            )
        uid = _uuid.uuid4().hex.upper()
        ext = (upload.filename.rsplit(".", 1)[-1] if "." in upload.filename else "pdf").lower()
        relative_path = Path(user.user_id) / f"{uid}.{ext}"
        upload_dir = Path(settings.upload_dir) / user.user_id
        upload_dir.mkdir(parents=True, exist_ok=True)
        file_path = upload_dir / f"{uid}.{ext}"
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
            folder="0",
        )
        await doc.insert()

        task_id = dispatch_upload_tasks(
            document_uuid=uid, extension=ext, document_path=str(file_path),
            user_id=user.user_id,
        )
        await record_extraction_dispatch(doc, task_id)
        all_doc_uuids.append(uid)
        created_doc_uuids.append(uid)

    if not all_doc_uuids:
        raise HTTPException(
            status_code=400,
            detail="Provide at least one of: files, document_uuids, text",
        )

    # Look up the search set
    ss = await _get_search_set_or_404(search_set_uuid, user)
    existing_doc_uuids = await _authorize_documents(all_doc_uuids, user)
    new_doc_uuids = [doc_uuid for doc_uuid in all_doc_uuids if doc_uuid not in existing_doc_uuids]
    all_doc_uuids = existing_doc_uuids + new_doc_uuids

    # Create activity
    activity = await activity_service.activity_start(
        type=ActivityType.SEARCH_SET_RUN,
        title=ss.title,
        user_id=user.user_id,
        search_set_uuid=search_set_uuid,
        document_uuids=all_doc_uuids,
    )
    assert activity.id is not None

    try:
        # Same disclosure the in-app run makes: a document whose text is only
        # partly there produces answers that look exactly like answers read
        # from all of it. An API caller has even less chance of noticing.
        document_warnings: list[dict] = []
        results = await svc.run_extraction_sync(
            search_set_uuid=search_set_uuid,
            document_uuids=all_doc_uuids,
            user_id=user.user_id,
            document_warnings=document_warnings,
        )
        # The same all-null run /run-sync now fails. Reporting it "completed"
        # here just moves the confident set of "not found" answers onto the
        # external API, where the caller has even less chance of noticing.
        no_values = not any(_entity_has_values(e) for e in results)
        await activity_service.activity_finish(
            activity.id,
            ActivityStatus.FAILED if no_values else ActivityStatus.COMPLETED,
            error=EXTRACTION_NO_VALUES_ERROR if no_values else None,
        )
        await activity_service.activity_update(activity.id, documents_touched=len(all_doc_uuids))

        # Per-document diagnostics. Empty results when uploading a file are
        # almost always one of: still-processing (extraction worker behind),
        # task_status="error" (text extraction failed), or task_status="complete"
        # with raw_text_len=0 (e.g. scanned PDF with no OCR available). Surfacing
        # this in the response lets API callers tell those cases apart without
        # having to dig into server logs.
        doc_diagnostics = []
        for doc_uuid in all_doc_uuids:
            diagnostic_doc = await SmartDocument.find_one(SmartDocument.uuid == doc_uuid)
            if diagnostic_doc:
                doc_diagnostics.append({
                    "uuid": diagnostic_doc.uuid,
                    "title": diagnostic_doc.title,
                    "task_status": getattr(diagnostic_doc, "task_status", None),
                    "processing": diagnostic_doc.processing,
                    "raw_text_len": len(diagnostic_doc.raw_text or ""),
                    "error_message": getattr(diagnostic_doc, "error_message", None),
                })

        return {
            "status": "error" if no_values else "completed",
            "activity_id": str(activity.id),
            "results": results,
            "documents": doc_diagnostics,
            "document_warnings": document_warnings,
            **({"error": EXTRACTION_NO_VALUES_ERROR} if no_values else {}),
        }
    except Exception as e:
        await activity_service.activity_finish(activity.id, ActivityStatus.FAILED, error=str(e))
        raise
    finally:
        if ephemeral and created_doc_uuids:
            await _cleanup_ephemeral_docs(created_doc_uuids, user, settings)


async def _cleanup_ephemeral_docs(uuids: list[str], user: User, settings: Settings) -> None:
    """Best-effort delete of API-created docs (Mongo + file + ChromaDB).

    Failures are logged and swallowed so cleanup never surfaces as an error
    after the extraction itself has already succeeded.
    """
    from app.services import file_service

    dm = None
    try:
        from app.services.document_manager import DocumentManager

        dm = DocumentManager(persist_directory=settings.chromadb_persist_dir)
    except Exception:
        logger.warning("Could not initialize DocumentManager for ephemeral cleanup", exc_info=True)

    for uid in uuids:
        if dm is not None:
            try:
                dm.delete_document(user.user_id, uid)
            except Exception:
                logger.warning("ChromaDB cleanup failed for ephemeral doc %s", uid, exc_info=True)
        try:
            await file_service.delete_document(uid, settings, user=user)
        except Exception:
            logger.warning("Mongo/file cleanup failed for ephemeral doc %s", uid, exc_info=True)


@router.get("/status/{activity_id}")
async def get_extraction_status(
    activity_id: str,
    user: User = Depends(get_api_key_user),
) -> dict:
    """Check extraction status by activity ID."""
    try:
        activity_oid = PydanticObjectId(activity_id)
    except Exception as exc:
        raise HTTPException(status_code=404, detail="Activity not found") from exc

    activity = await activity_service.get_activity(activity_oid, user.user_id)
    if not activity:
        raise HTTPException(status_code=404, detail="Activity not found")
    return {
        "status": activity.status,
        "title": activity.title,
        "started_at": utc_iso(activity.started_at),
        "finished_at": utc_iso(activity.finished_at),
        "error": activity.error,
        "documents_touched": activity.documents_touched,
        "result_snapshot": activity.result_snapshot,
    }


# ---------------------------------------------------------------------------
# Extraction test cases & validation
# ---------------------------------------------------------------------------

def _tc_response(
    tc: "ExtractionTestCase",
    document_exists: Optional[bool] = None,
) -> TestCaseResponse:
    return TestCaseResponse(
        id=str(tc.id),
        uuid=tc.uuid,
        search_set_uuid=tc.search_set_uuid,
        label=tc.label,
        source_type=tc.source_type,
        source_text=tc.source_text,
        document_uuid=tc.document_uuid,
        document_exists=document_exists,
        expected_values=tc.expected_values,
        user_id=tc.user_id,
        created_at=tc.created_at.isoformat(),
    )


async def _check_documents_exist(uuids: list[str]) -> dict[str, bool]:
    """Return {uuid: exists} for the supplied document UUIDs.

    A document counts as 'existing' if it's present and not soft-deleted —
    a soft-deleted doc is on its way out and the UI should treat it the
    same as gone.
    """
    from app.models.document import SmartDocument

    if not uuids:
        return {}
    unique = list({u for u in uuids if u})
    if not unique:
        return {}
    found = await SmartDocument.find(
        {"uuid": {"$in": unique}, "soft_deleted": {"$ne": True}}
    ).to_list()
    present = {d.uuid for d in found}
    return {u: (u in present) for u in unique}


@router.post("/test-cases", response_model=TestCaseResponse)
async def create_test_case(req: CreateTestCaseRequest, user: User = Depends(get_current_user)) -> TestCaseResponse:
    await _get_search_set_or_404(req.search_set_uuid, user, manage=True)
    if req.document_uuid:
        await _authorize_documents([req.document_uuid], user)
    tc = await val_svc.create_test_case(
        search_set_uuid=req.search_set_uuid,
        label=req.label,
        source_type=req.source_type,
        user_id=user.user_id,
        source_text=req.source_text,
        document_uuid=req.document_uuid,
        expected_values=req.expected_values,
    )
    exists_map = await _check_documents_exist([tc.document_uuid] if tc.document_uuid else [])
    return _tc_response(tc, document_exists=exists_map.get(tc.document_uuid) if tc.document_uuid else None)


@router.get("/test-cases", response_model=list[TestCaseResponse])
async def list_test_cases(search_set_uuid: str, user: User = Depends(get_current_user)) -> list[TestCaseResponse]:
    # Reading is view-level, like download-validation: a teammate who opens
    # the extraction sees its test cases; changing them needs manage.
    await _get_search_set_or_404(search_set_uuid, user)
    tcs = await val_svc.list_test_cases(search_set_uuid)
    exists_map = await _check_documents_exist([tc.document_uuid for tc in tcs if tc.document_uuid])
    return [
        _tc_response(tc, document_exists=exists_map.get(tc.document_uuid) if tc.document_uuid else None)
        for tc in tcs
    ]


@router.patch("/test-cases/{uuid}", response_model=TestCaseResponse)
async def update_test_case(uuid: str, req: UpdateTestCaseRequest, user: User = Depends(get_current_user)) -> TestCaseResponse:
    current = await val_svc.get_test_case(uuid)
    if not current:
        raise HTTPException(status_code=404, detail="Test case not found")
    await _get_search_set_or_404(current.search_set_uuid, user, manage=True)
    if req.document_uuid:
        await _authorize_documents([req.document_uuid], user)
    tc = await val_svc.update_test_case(
        uuid,
        label=req.label,
        source_type=req.source_type,
        source_text=req.source_text,
        document_uuid=req.document_uuid,
        expected_values=req.expected_values,
    )
    if not tc:
        raise HTTPException(status_code=404, detail="Test case not found")
    exists_map = await _check_documents_exist([tc.document_uuid] if tc.document_uuid else [])
    return _tc_response(tc, document_exists=exists_map.get(tc.document_uuid) if tc.document_uuid else None)


@router.delete("/test-cases/{uuid}")
async def delete_test_case(uuid: str, user: User = Depends(get_current_user)) -> dict:
    current = await val_svc.get_test_case(uuid)
    if not current:
        raise HTTPException(status_code=404, detail="Test case not found")
    await _get_search_set_or_404(current.search_set_uuid, user, manage=True)
    ok = await val_svc.delete_test_case(uuid)
    if not ok:
        raise HTTPException(status_code=404, detail="Test case not found")
    return {"ok": True}


@router.post("/test-cases/from-extraction")
@limiter.limit("10/minute")
async def create_test_cases_from_extraction(request: Request, user: User = Depends(get_current_user)) -> dict:
    """Run extraction on documents and auto-create test cases from results.

    The 'extract once, review, save as test case' flow. Users can then
    edit the expected_values on each test case to correct any mistakes.
    """
    body = await request.json()
    search_set_uuid = body.get("search_set_uuid")
    document_uuids = body.get("document_uuids", [])
    model = body.get("model")

    if not search_set_uuid:
        raise HTTPException(status_code=400, detail="search_set_uuid is required")
    if not document_uuids:
        raise HTTPException(status_code=400, detail="At least one document_uuid is required")

    await _get_search_set_or_404(search_set_uuid, user, manage=True)
    await _authorize_documents(document_uuids, user)

    try:
        test_cases = await val_svc.create_test_cases_from_extraction(
            search_set_uuid=search_set_uuid,
            document_uuids=document_uuids,
            user_id=user.user_id,
            model=model,
        )
        exists_map = await _check_documents_exist([tc.document_uuid for tc in test_cases if tc.document_uuid])
        return {
            "test_cases": [
                _tc_response(tc, document_exists=exists_map.get(tc.document_uuid) if tc.document_uuid else None)
                for tc in test_cases
            ],
            "count": len(test_cases),
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# Test-case auto-generator (Phase 1B)
# Two-step flow: generate proposals → user reviews + approves → persisted.
# Distinct from "from-extraction" above: that flow saves immediately and bakes
# in the current config's bias. This flow lets the user vet each proposal first.
# ---------------------------------------------------------------------------


class GenerateTestCasesRequest(BaseModel):
    document_uuids: list[str]
    coverage: str = "standard"  # "quick" | "standard" | "exhaustive"


@router.post("/search-sets/{uuid}/generate-test-cases")
@limiter.limit("5/minute")
async def generate_test_case_proposals(
    request: Request,
    uuid: str,
    req: GenerateTestCasesRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Generate proposed test cases from documents. Proposals are NOT saved
    until the caller passes them to /test-cases/approve-bulk.

    Body: ``{document_uuids, coverage}``
    Returns: ``{proposals: [...], errors: [...]}``
    """
    await _get_search_set_or_404(uuid, user, manage=True)
    if not req.document_uuids:
        raise HTTPException(status_code=400, detail="At least one document_uuid is required")
    await _authorize_documents(req.document_uuids, user)
    coverage = req.coverage if req.coverage in ("quick", "standard", "exhaustive") else "standard"

    from app.services.extraction_test_case_generator import generate_proposals
    try:
        out = await generate_proposals(
            search_set_uuid=uuid,
            user_id=user.user_id,
            document_uuids=req.document_uuids,
            coverage=coverage,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return out


class ApproveProposalsRequest(BaseModel):
    proposals: list[dict]


@router.post("/search-sets/{uuid}/test-cases/approve-bulk")
async def approve_test_case_proposals(
    uuid: str,
    req: ApproveProposalsRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Persist approved proposals as ExtractionTestCase records.

    Caller provides the list returned from generate-test-cases (optionally
    filtered or edited). Each proposal becomes one test case.
    """
    await _get_search_set_or_404(uuid, user, manage=True)
    from app.services.extraction_test_case_generator import persist_approved_proposals

    saved = await persist_approved_proposals(
        search_set_uuid=uuid,
        user_id=user.user_id,
        proposals=req.proposals,
    )
    return {
        "count": len(saved),
        "test_cases": [
            {
                "uuid": tc.uuid,
                "label": tc.label,
                "source_type": tc.source_type,
                "document_uuid": tc.document_uuid,
                "expected_values": tc.expected_values,
            }
            for tc in saved
        ],
    }


@router.get("/search-sets/{uuid}/history")
async def get_extraction_history(
    uuid: str, limit: int = 50, user: User = Depends(get_current_user),
) -> dict:
    """List the current user's past runs of this extraction."""
    await _get_search_set_or_404(uuid, user)
    from app.models.activity import ActivityEvent
    from app.services.metering import run_model_fields

    events = (
        await ActivityEvent.find(
            ActivityEvent.search_set_uuid == uuid,
            ActivityEvent.user_id == user.user_id,
            ActivityEvent.type == "search_set_run",
        )
        .sort("-started_at")
        .limit(limit)
        .to_list()
    )
    return {
        "runs": [
            {
                "id": str(ev.id),
                "status": ev.status,
                "started_at": utc_iso(ev.started_at),
                "finished_at": utc_iso(ev.finished_at),
                "duration_ms": ev.duration_ms,
                "error": ev.error or "",
                "tokens_input": ev.tokens_input,
                "tokens_output": ev.tokens_output,
                "documents_touched": ev.documents_touched,
                "result_snapshot": ev.result_snapshot or {},
                # What actually ran, from the metered calls (support ticket:
                # History couldn't say which model a run used). Empty for runs
                # recorded before models were.
                **run_model_fields(ev.model_usage),
            }
            for ev in events
        ],
    }


@router.get("/search-sets/{uuid}/quality-history")
async def get_extraction_quality_history(
    uuid: str, limit: int = 50, user: User = Depends(get_current_user),
) -> dict:
    await _get_search_set_or_404(uuid, user)
    from app.services.quality_service import get_quality_history
    return {"runs": await get_quality_history("search_set", uuid, limit)}


@router.get("/search-sets/{uuid}/quality-history/{run_uuid}/results")
async def get_extraction_quality_run_results(
    uuid: str, run_uuid: str, user: User = Depends(get_current_user),
) -> dict:
    """One validation run's per-document, per-field results, for the Quality
    History row that expands to show which fields matched or missed.

    The same shape the results download carries (``documents``), as JSON.
    """
    import datetime

    from app.models.validation_run import ValidationRun

    ss = await _get_search_set_or_404(uuid, user)
    vr = await ValidationRun.find_one(
        ValidationRun.uuid == run_uuid,
        ValidationRun.item_id == ss.uuid,
        ValidationRun.item_kind == "search_set",
    )
    if not vr:
        raise HTTPException(status_code=404, detail="Validation run not found")
    payload, _ = _build_validation_results_export(
        ss_uuid=ss.uuid,
        ss_title=ss.title,
        vr=vr,
        doc_by_case={},
        exported_by_user_id=user.user_id,
        exported_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
    )
    return {"run": payload["validation_run"], "documents": payload["documents"]}


@router.get("/search-sets/{uuid}/quality-sparkline")
async def get_extraction_quality_sparkline(
    uuid: str, limit: int = 10, user: User = Depends(get_current_user),
) -> dict:
    """Return compact score history for sparkline visualization."""
    await _get_search_set_or_404(uuid, user)
    from app.services.quality_service import get_quality_history
    runs = await get_quality_history("search_set", uuid, limit)
    scores = [{"score": r["score"], "created_at": r["created_at"]} for r in reversed(runs)]
    return {"scores": scores}


@router.get("/search-sets/{uuid}/quality-status")
async def get_extraction_quality_status(
    uuid: str, user: User = Depends(get_current_user),
) -> dict:
    """Return quality status for Quality Pulse card."""
    import hashlib
    import json
    from app.models.verification import VerifiedItemMetadata
    from app.services.quality_service import get_latest_validation

    ss = await _get_search_set_or_404(uuid, user)

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == "search_set",
        VerifiedItemMetadata.item_id == uuid,
    )
    latest = await get_latest_validation("search_set", uuid)

    if not latest and not meta:
        return {
            "status": "unvalidated", "score": None, "tier": None,
            "config_changed": False, "stale": False,
            "regression_pending_review": False,
        }

    # A catalog tier with no score and no run behind it is the author's claim,
    # not a measurement (#1013 §5): report the item as unvalidated and pass
    # the claim separately so the card can say whose rating it is.
    if not latest and meta and meta.quality_score is None:
        return {
            "status": "unvalidated", "score": None, "tier": None,
            "tier_asserted": meta.quality_tier,
            "config_changed": False, "stale": False, "last_validated_at": None,
            "regression_pending_review": bool(meta.regression_pending_review),
        }

    measured_meta = meta if meta is not None and meta.quality_score is not None else None
    score = measured_meta.quality_score if measured_meta else latest.get("score") if latest else None
    if measured_meta:
        tier = measured_meta.quality_tier
    else:
        # A saved run can precede catalog metadata. Interpret it with the same
        # configured thresholds rather than presenting a missing tier as poor.
        from app.models.system_config import SystemConfig
        from app.services.quality_service import compute_quality_tier
        config = await SystemConfig.get_config()
        tier = compute_quality_tier(score, config.get_quality_config())
    last_at = (meta.last_validated_at.isoformat() if meta and meta.last_validated_at else
               latest.get("created_at") if latest else None)

    # Check if config changed since last validation
    config_changed = False
    if latest:
        last_config = latest.get("extraction_config", {})
        current_config = ss.extraction_config or {}
        current_hash = hashlib.sha256(json.dumps(current_config, sort_keys=True).encode()).hexdigest()
        last_hash = hashlib.sha256(json.dumps(last_config, sort_keys=True).encode()).hexdigest()
        config_changed = current_hash != last_hash

    # Check staleness (>14 days)
    import datetime
    stale = False
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if meta and meta.last_validated_at:
        lv = meta.last_validated_at
        if lv.tzinfo is None:
            lv = lv.replace(tzinfo=datetime.timezone.utc)
        stale = (now_utc - lv).days > 14
    elif latest and latest.get("created_at"):
        from dateutil.parser import isoparse
        created = isoparse(latest["created_at"])
        if created.tzinfo is None:
            created = created.replace(tzinfo=datetime.timezone.utc)
        stale = (now_utc - created).days > 14

    from app.services.quality_service import item_validation_drift

    drift = await item_validation_drift("search_set", latest, user_id=user.user_id, item=ss)

    return {
        "status": "validated",
        "score": score,
        "tier": tier,
        "last_validated_at": last_at,
        "num_test_cases": latest.get("num_test_cases") if latest else None,
        "num_runs": latest.get("num_runs") if latest else None,
        "config_changed": config_changed,
        "stale": stale,
        **drift,
        # Monitoring already decided this item regressed and nobody has looked
        # at it yet; the badge says so instead of showing the tier alone.
        "regression_pending_review": bool(meta and meta.regression_pending_review),
    }


@router.get("/search-sets/{uuid}/quality-contract")
async def get_extraction_quality_contract(
    uuid: str, user: User = Depends(get_current_user),
) -> dict:
    """Return quality contract status for a search set."""
    await _get_search_set_or_404(uuid, user)
    from app.services.quality_service import get_quality_contract_status
    return await get_quality_contract_status("search_set", uuid)


@router.get("/search-sets/{uuid}/verification-readiness")
async def check_verification_readiness(uuid: str, user: User = Depends(get_current_user)) -> dict:
    """Check if a search set meets minimum thresholds for verification submission."""
    await _get_search_set_or_404(uuid, user)
    from app.services.quality_service import check_verification_readiness as check_ready
    return await check_ready("search_set", uuid)


@router.post("/search-sets/{uuid}/improvement-suggestions")
@limiter.limit("5/minute")
async def get_extraction_suggestions(
    request: Request,
    uuid: str, user: User = Depends(get_current_user),
) -> dict:
    """Use LLM to suggest improvements based on validation results or field config."""
    await _get_search_set_or_404(uuid, user)
    from app.services.quality_service import get_latest_validation, generate_improvement_suggestions

    latest = await get_latest_validation("search_set", uuid)
    result_snapshot = (latest.get("result_snapshot") or {}) if latest else {}

    # If no validation run or no test cases, build a basic snapshot from field config
    if not result_snapshot.get("test_cases"):
        items = await svc.list_items(uuid)
        result_snapshot = {
            "aggregate_accuracy": None,
            "aggregate_consistency": None,
            "test_cases": [{
                "label": "Field Configuration Review",
                "overall_accuracy": None,
                "overall_consistency": None,
                "fields": [
                    {
                        "field_name": item.searchphrase,
                        "expected": "N/A",
                        "most_common_value": "not yet run",
                        "accuracy": None,
                        "consistency": None,
                        "is_optional": item.is_optional,
                        "enum_values": item.enum_values,
                    }
                    for item in items if item.searchphrase
                ],
            }],
        }

    suggestions = await generate_improvement_suggestions(
        "search_set", uuid, result_snapshot, user_id=user.user_id,
    )
    return {"suggestions": suggestions}


@router.post("/search-sets/{uuid}/find-best-settings")
@limiter.limit("3/minute")
async def find_best_settings(
    request: Request,
    uuid: str,
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Try multiple extraction configurations via SSE, streaming results as each finishes."""
    await _get_search_set_or_404(uuid, user, manage=True)
    body = await request.json() if request.headers.get("content-type", "").startswith("application/json") else {}
    num_runs = body.get("num_runs", 2)
    max_candidates = body.get("max_candidates", 8)

    from app.services.extraction_tuning_service import find_best_settings_stream

    async def generate() -> AsyncIterator[str]:
        try:
            async for event in find_best_settings_stream(
                search_set_uuid=uuid,
                user_id=user.user_id,
                num_runs=min(num_runs, 5),
                max_candidates=min(max_candidates, 12),
            ):
                yield f"data: {json.dumps(event)}\n\n"
        except ValueError as e:
            yield f"data: {json.dumps({'kind': 'error', 'detail': str(e)})}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'kind': 'error', 'detail': str(e)})}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


@router.get("/search-sets/{uuid}/tuning-result")
async def get_tuning_result(uuid: str, user: User = Depends(get_current_user)) -> dict:
    """Return the persisted tuning result for a search set, or null."""
    ss = await _get_search_set_or_404(uuid, user)
    return {"tuning_result": ss.tuning_result}


@router.delete("/search-sets/{uuid}/tuning-result")
async def clear_tuning_result(uuid: str, user: User = Depends(get_current_user)) -> dict:
    """Clear the persisted tuning result."""
    ss = await _get_search_set_or_404(uuid, user, manage=True)
    ss.tuning_result = None
    await ss.save()
    return {"ok": True}


# ---------------------------------------------------------------------------
# Extraction optimization — orchestrates baselines + sweep + best-config apply.
# Mirrors the KB Autovalidate route surface so the shared frontend can reuse
# its polling + progress + comparison-card UI.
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


def _serialize_extraction_optimization_run(run: ExtractionOptimizationRun) -> dict:
    return {
        "uuid": run.uuid,
        "search_set_uuid": run.search_set_uuid,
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
        "baseline_no_tool_score": run.baseline_no_tool_score,
        "baseline_default_score": run.baseline_default_score,
        "optimized_score": run.optimized_score,
        "judge_variance": run.judge_variance,
        "judge_score_se": getattr(run, "judge_score_se", None),
        "tied_with_baseline": getattr(run, "tied_with_baseline", False),
        "winner_selection_reason": getattr(run, "winner_selection_reason", None),
        "excluded_models": getattr(run, "excluded_models", []) or [],
        "judge_model": run.judge_model,
        "best_config": run.best_config,
        "best_trial_id": getattr(run, "best_trial_id", None),
        "baseline_model": getattr(run, "baseline_model", None),
        "trials": run.trials,
        "field_breakdown": run.field_breakdown,
        "winner_cross_field_summary": getattr(run, "winner_cross_field_summary", None),
        "winner_cross_field_rule_breakdown": getattr(run, "winner_cross_field_rule_breakdown", []) or [],
        "post_apply_validation": getattr(run, "post_apply_validation", None),
        "suggestions": run.suggestions,
        "previous_override": run.previous_override,
        "apply_preview": getattr(run, "apply_preview", None),
        "options": run.options,
        "error_message": run.error_message,
        "started_at": _iso_utc(run.started_at),
        "completed_at": _iso_utc(run.completed_at),
        "elapsed_seconds": _elapsed_seconds(run.started_at, run.completed_at),
        "cancel_requested": run.cancel_requested,
        "cancel_requested_at": _iso_utc(getattr(run, "cancel_requested_at", None)),
    }


class StartExtractionOptimizationRequest(BaseModel):
    token_budget: int = 0  # 0 = use max_candidates directly (Phase 1A default)
    max_candidates: int = 8
    apply_on_finish: bool = False
    # Phase 1B: when true, the optimizer uses an LLM judge for semantic-equality
    # scoring instead of strict string matching. Costs more tokens; produces
    # less false-failure noise on date/name/format variation.
    include_judge: bool = False
    # Wizard checkbox selection: when provided, the run uses exactly these test
    # cases. None/empty means "use every test case for the set" (legacy behavior).
    test_case_uuids: list[str] | None = None


@router.post("/search-sets/{uuid}/baseline-probe", response_model=None)
async def extraction_baseline_probe(
    uuid: str, request: Request, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Cheap no-settings baseline probe for the tuning wizard.

    Runs extraction with empty config_override against a sample of test cases
    that have expected values, judged by the user's resolved model. Lets the
    wizard show the floor *before* the user commits a budget — mirrors KB's
    ``/baseline-probe`` so both wizards build budget trust the same way.

    Body:
      - sample_size: int, default 5. Capped at [1, 50].
      - case_uuids: list[str], optional. When provided, runs the probe on
        exactly these test cases.

    Returns:
      {
        "no_settings_score": float in [0,1] or null if nothing judgeable,
        "num_cases_judged": int,
        "sample_case_ids": list[str],
        "tokens_used": int,
        "duration_ms": int,
      }
    """
    import random
    import time

    from app.models.extraction_test_case import ExtractionTestCase
    from app.models.system_config import SystemConfig
    from app.services.config_service import get_user_model_name
    from app.services.extraction_optimizer import _score_to_unit
    from app.services.extraction_tuning_service import _run_single_config
    from app.services.search_set_service import (
        get_extraction_field_metadata,
        get_extraction_keys,
    )

    ss = await _get_search_set_or_404(uuid, user, manage=True)

    body: dict = {}
    try:
        body = await request.json()
    except Exception:
        body = {}

    requested_uuids: list[str] = list(body.get("case_uuids") or [])
    try:
        sample_size = int(body.get("sample_size", 5))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="sample_size must be an integer")
    if sample_size < 1 or sample_size > 50:
        raise HTTPException(status_code=422, detail="sample_size must be between 1 and 50")

    all_cases = await ExtractionTestCase.find(
        {"search_set_uuid": ss.uuid},
    ).to_list()
    judgeable = [
        tc for tc in all_cases
        if getattr(tc, "expected_values", None)
        and any(v for v in tc.expected_values.values())
    ]
    if not judgeable:
        return {
            "no_settings_score": None,
            "num_cases_judged": 0,
            "sample_case_ids": [],
            "tokens_used": 0,
            "duration_ms": 0,
        }

    if requested_uuids:
        wanted = set(requested_uuids)
        sample = [tc for tc in judgeable if tc.uuid in wanted]
    elif len(judgeable) <= sample_size:
        sample = list(judgeable)
    else:
        sample = random.sample(judgeable, sample_size)

    if not sample:
        return {
            "no_settings_score": None,
            "num_cases_judged": 0,
            "sample_case_ids": [],
            "tokens_used": 0,
            "duration_ms": 0,
        }

    baseline_model = await get_user_model_name(user.user_id)
    if not baseline_model:
        raise HTTPException(status_code=400, detail="No LLM model configured for this user")

    keys = await get_extraction_keys(ss.uuid)
    if not keys:
        raise HTTPException(status_code=400, detail="No extraction fields defined")

    sys_config = await SystemConfig.get_config()
    sys_config_doc = sys_config.model_dump() if sys_config else {}
    field_metadata = await get_extraction_field_metadata(ss.uuid)

    started = time.monotonic()
    result = await _run_single_config(
        candidate={
            "label": "baseline-probe",
            "model": baseline_model,
            "config_override": {},
        },
        keys=keys,
        test_cases=sample,
        sys_config_doc=sys_config_doc,
        field_metadata=field_metadata,
        num_runs=1,
        judge_model=baseline_model,
        cross_field_rules=[],
    )
    duration_ms = int((time.monotonic() - started) * 1000)

    return {
        "no_settings_score": _score_to_unit(result.get("score")),
        "num_cases_judged": len(sample),
        "sample_case_ids": [tc.uuid for tc in sample],
        "tokens_used": int(result.get("judge_tokens", 0) or 0),
        "duration_ms": duration_ms,
    }


@router.post("/search-sets/{uuid}/optimize")
@limiter.limit("5/minute")
async def start_extraction_optimization(
    request: Request,
    uuid: str,
    req: StartExtractionOptimizationRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Kick off an extraction optimization run.

    Returns ``{run_uuid, status: "queued"}``. The UI polls
    ``GET /search-sets/{uuid}/optimize/{run_uuid}`` for progress.
    """
    from app.services.optimization_actions import (
        OptimizationActionError,
        start_extraction_optimization as _start,
    )

    ss = await _get_search_set_or_404(uuid, user, manage=True)

    # Cross-resource cost governance: per-user concurrency cap + audit trail.
    from app.services import optimization_governance
    await optimization_governance.enforce_and_record_start(
        user,
        resource_type="extraction",
        resource_id=ss.uuid,
        resource_name=getattr(ss, "title", None),
        team_id=getattr(ss, "team_id", None),
        token_budget=int(req.token_budget),
    )

    try:
        run = await _start(
            ss, user.user_id,
            token_budget=int(req.token_budget),
            apply_on_finish=bool(req.apply_on_finish),
            max_candidates=int(req.max_candidates),
            include_judge=bool(req.include_judge),
            test_case_uuids=req.test_case_uuids,
        )
    except OptimizationActionError as e:
        raise HTTPException(
            status_code=409 if e.code == "active_run" else 400,
            detail=e.message,
        )
    return {"run_uuid": run.uuid, "status": "queued"}


@router.get("/search-sets/{uuid}/optimize/active")
async def get_active_extraction_optimization(
    uuid: str,
    user: User = Depends(get_current_user),
) -> dict:
    """Return the active (queued/running) optimization run, or null."""
    from app.models.extraction_optimization_run import ExtractionOptimizationRun
    from app.services.extraction_optimizer import reap_one

    ss = await _get_search_set_or_404(uuid, user)
    run = await ExtractionOptimizationRun.find_one(
        ExtractionOptimizationRun.search_set_uuid == ss.uuid,
        {"status": {"$in": ["queued", "running"]}},
    )
    # Self-heal an orphaned run on read; if reaped it's no longer active.
    run = await reap_one(run)
    if run is not None and run.status not in ("queued", "running"):
        run = None
    return {"run": _serialize_extraction_optimization_run(run) if run else None}


def _summarise_extraction_optimization_run(run: ExtractionOptimizationRun) -> dict:
    """Compact projection of a run for history list views — drops trials and
    field_breakdown that bloat the response and aren't needed for a list.
    Mirrors the shape KB's _summarise_optimization_run uses so the shared
    frontend list pattern works."""
    return {
        "uuid": run.uuid,
        "search_set_uuid": run.search_set_uuid,
        "status": run.status,
        "started_at": _iso_utc(run.started_at),
        "completed_at": _iso_utc(run.completed_at),
        "token_budget": run.token_budget,
        "tokens_used": run.tokens_used,
        "baseline_no_tool_score": run.baseline_no_tool_score,
        "baseline_default_score": run.baseline_default_score,
        "optimized_score": run.optimized_score,
        "judge_model": run.judge_model,
        "num_trials": len(run.trials or []),
        "best_config": run.best_config,
        "options": run.options,
        "error_message": run.error_message,
    }


@router.get("/search-sets/{uuid}/optimize")
async def list_extraction_optimization_history(
    uuid: str,
    limit: int = Query(20, ge=1, le=100),
    skip: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
) -> dict:
    """List past optimization runs for this SearchSet, newest first.

    Returns compact summaries (without per-trial detail) so a long history
    doesn't blow up response size. Use ``GET .../optimize/{run_uuid}`` to fetch
    the full payload for a specific run.
    """
    from app.models.extraction_optimization_run import ExtractionOptimizationRun

    ss = await _get_search_set_or_404(uuid, user)
    runs = await (
        ExtractionOptimizationRun.find(ExtractionOptimizationRun.search_set_uuid == ss.uuid)
        .sort("-started_at")
        .skip(skip)
        .limit(limit)
        .to_list()
    )
    return {
        "items": [_summarise_extraction_optimization_run(r) for r in runs],
        "skip": skip,
        "limit": limit,
        "count": len(runs),
    }


@router.get("/search-sets/{uuid}/optimize/{run_uuid}")
async def get_extraction_optimization(
    uuid: str,
    run_uuid: str,
    user: User = Depends(get_current_user),
) -> dict:
    """Full state of an optimization run (for polling)."""
    from app.models.extraction_optimization_run import ExtractionOptimizationRun
    from app.services.extraction_optimizer import reap_one

    ss = await _get_search_set_or_404(uuid, user)
    run = await ExtractionOptimizationRun.find_one(
        ExtractionOptimizationRun.uuid == run_uuid,
        ExtractionOptimizationRun.search_set_uuid == ss.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    # Self-heal a forever-"Cancelling…"/"Running…" run the next time it's polled.
    run = await reap_one(run)
    if run is None:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    return _serialize_extraction_optimization_run(run)


@router.post("/search-sets/{uuid}/optimize/{run_uuid}/cancel")
async def cancel_extraction_optimization(
    uuid: str,
    run_uuid: str,
    user: User = Depends(get_current_user),
) -> dict:
    """Request cancellation.

    The worker re-reads this flag every few seconds and finalizes promptly. We
    also hard-revoke the Celery task as a fallback for a worker too wedged to
    reach its next poll; if even that fails, the stale-run watchdog finalizes
    the run on the next read.
    """
    from app.models.extraction_optimization_run import ExtractionOptimizationRun
    from app.services.extraction_optimizer import _revoke_task

    ss = await _get_search_set_or_404(uuid, user, manage=True)
    run = await ExtractionOptimizationRun.find_one(
        ExtractionOptimizationRun.uuid == run_uuid,
        ExtractionOptimizationRun.search_set_uuid == ss.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    if run.status not in ("queued", "running"):
        return {"ok": True, "status": run.status, "note": "not running"}
    run.cancel_requested = True
    run.cancel_requested_at = datetime.datetime.now(tz=datetime.timezone.utc)
    await run.save()
    _revoke_task(run)
    return {"ok": True, "status": "cancel_requested"}


class ApplyExtractionOptimizationRequest(BaseModel):
    # Minimum cross-field pass-rate (0..1) the winning config must hit on the
    # rules evaluated during the run. When omitted, the check is skipped.
    # When set and the winner's pass_rate falls below this, returns 409 with
    # the violating rules unless ``force=True``.
    min_cf_pass_rate: Optional[float] = None
    # Override the cross-field gate. Use when the user has reviewed the
    # violations and still wants the config applied.
    force: bool = False


@router.post("/search-sets/{uuid}/optimize/{run_uuid}/apply")
async def apply_extraction_optimization(
    uuid: str,
    run_uuid: str,
    # Body is optional — the existing UI calls this endpoint with no body. Use
    # ``Body(None)`` so FastAPI treats a missing body as None rather than 422.
    req: Optional[ApplyExtractionOptimizationRequest] = Body(default=None),
    user: User = Depends(get_current_user),
) -> dict:
    """Apply a completed run's best_config to the SearchSet override.

    When ``min_cf_pass_rate`` is supplied and the winning config's cross-field
    pass rate falls below it, returns 409 with a structured payload listing the
    failing rules. The caller can resubmit with ``force=True`` to apply anyway.
    """
    from app.models.extraction_optimization_run import ExtractionOptimizationRun

    ss = await _get_search_set_or_404(uuid, user, manage=True)
    run = await ExtractionOptimizationRun.find_one(
        ExtractionOptimizationRun.uuid == run_uuid,
        ExtractionOptimizationRun.search_set_uuid == ss.uuid,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")

    # Normalize missing body to a defaults instance — UI callers don't send one.
    body = req or ApplyExtractionOptimizationRequest()

    from app.services.optimization_actions import (
        OptimizationActionError,
        apply_extraction_optimization as _apply,
    )
    try:
        return await _apply(
            ss, run, user.user_id,
            min_cf_pass_rate=body.min_cf_pass_rate,
            force=body.force,
        )
    except OptimizationActionError as e:
        if e.code in ("cross_field_below_threshold", "tied_with_baseline", "no_baseline"):
            raise HTTPException(
                status_code=409,
                detail={"code": e.code, "message": e.message, **e.detail},
            )
        raise HTTPException(status_code=400, detail=e.message)


# ---------------------------------------------------------------------------
# Optimizer apply-back: write the chosen config to extraction_config_override.
# Revert clears it. The optimization-run document records what was overridden
# so future revert/apply cycles still see the original authored config.
# ---------------------------------------------------------------------------


class ApplyExtractionConfigRequest(BaseModel):
    config: dict  # the optimizer-chosen config to apply


@router.post("/search-sets/{uuid}/apply-config")
async def apply_extraction_config(
    uuid: str,
    req: ApplyExtractionConfigRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Apply an optimizer-chosen extraction config to this SearchSet.

    Sets ``extraction_config_override`` (takes precedence over the user's
    authored ``extraction_config`` at run time). The previous override (if
    any) is included in the response so callers can persist it for revert.
    """
    if not isinstance(req.config, dict) or not req.config:
        raise HTTPException(status_code=400, detail="config must be a non-empty dict")
    ss = await _get_search_set_or_404(uuid, user, manage=True)
    previous = ss.extraction_config_override
    ss.extraction_config_override = req.config
    ss.extraction_config_override_set_at = datetime.datetime.now(tz=datetime.timezone.utc)
    await ss.save()
    return {
        "ok": True,
        "applied_at": ss.extraction_config_override_set_at.isoformat(),
        "previous_override": previous,
    }


@router.post("/search-sets/{uuid}/revert-config")
async def revert_extraction_config(
    uuid: str,
    user: User = Depends(get_current_user),
) -> dict:
    """Clear the optimizer override. The user's authored extraction_config is
    used again at run time.
    """
    ss = await _get_search_set_or_404(uuid, user, manage=True)
    ss.extraction_config_override = None
    ss.extraction_config_override_set_at = None
    await ss.save()
    return {"ok": True}


@router.post("/validate")
@limiter.limit("10/minute")
async def run_validation(request: Request, req: RunValidationRequest, user: User = Depends(get_current_user)) -> dict:
    await _get_search_set_or_404(req.search_set_uuid, user, manage=True)
    try:
        result = await val_svc.run_validation(
            search_set_uuid=req.search_set_uuid,
            user_id=user.user_id,
            test_case_uuids=req.test_case_uuids or None,
            num_runs=req.num_runs,
            model=req.model,
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/validate-v2")
@limiter.limit("10/minute")
async def run_validation_v2(request: Request, req: RunValidationV2Request, user: User = Depends(get_current_user)) -> dict:
    await _get_search_set_or_404(req.search_set_uuid, user, manage=True)
    document_uuids = [source.document_uuid for source in req.sources if source.document_uuid]
    if document_uuids:
        await _authorize_documents(document_uuids, user)
    try:
        result = await val_svc.run_validation_v2(
            search_set_uuid=req.search_set_uuid,
            user_id=user.user_id,
            sources=[s.model_dump() for s in req.sources],
            num_runs=req.num_runs,
            model=req.model,
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ---------------------------------------------------------------------------
# Cross-Field Validation Rules
# ---------------------------------------------------------------------------

@router.get("/search-sets/{uuid}/cross-field-rules")
async def get_cross_field_rules(uuid: str, user: User = Depends(get_current_user)) -> dict:
    """Get cross-field validation rules for a search set."""
    ss = await _get_search_set_or_404(uuid, user)
    rules = ss.normalized_cross_field_rules()
    # Stamp normalized ids/counters back to disk on read — one-time migration
    # for legacy rules. After this, every persisted rule carries an id.
    if rules != ss.cross_field_rules:
        ss.cross_field_rules = rules
        await ss.save()
    return {"rules": rules}


@router.put("/search-sets/{uuid}/cross-field-rules")
async def update_cross_field_rules(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict:
    """Update cross-field validation rules for a search set.

    Preserves counters on rules that the client sends back with an existing
    id — UI edits the params but shouldn't reset eval/pass/fail history.
    """
    from app.services.cross_field_rules import (
        normalize_rules,
        validate_rule_shape,
    )

    body = await request.json()
    incoming = body.get("rules", [])

    ss = await _get_search_set_or_404(uuid, user, manage=True)

    for r in incoming:
        ok, err = validate_rule_shape(r)
        if not ok:
            raise HTTPException(status_code=400, detail=err)

    existing_by_id = {r.get("id"): r for r in ss.cross_field_rules if r.get("id")}
    merged: list[dict] = []
    for incoming_rule in incoming:
        rid = incoming_rule.get("id")
        if rid and rid in existing_by_id:
            base = dict(existing_by_id[rid])
            base.update(incoming_rule)
            merged.append(base)
        else:
            merged.append(incoming_rule)

    ss.cross_field_rules = normalize_rules(merged)
    await ss.save()
    return {"rules": ss.cross_field_rules}


@router.post("/search-sets/{uuid}/validate-cross-field")
async def validate_cross_field(uuid: str, request: Request, user: User = Depends(get_current_user)) -> dict:
    """Run cross-field validation rules against provided extraction data."""
    body = await request.json()
    data = body.get("data", {})

    ss = await _get_search_set_or_404(uuid, user)

    if not ss.cross_field_rules:
        return {"results": [], "message": "No cross-field rules defined"}

    from app.services.cross_field_validation import CrossFieldValidator, summarize_results
    validator = CrossFieldValidator()
    rules = ss.normalized_cross_field_rules()
    results = validator.validate(data, rules)
    summary = summarize_results(results)
    return {
        "results": results,
        "summary": summary,
    }


@router.post("/search-sets/{uuid}/cross-field-rules/{rule_id}/mark-false-positive")
async def mark_rule_false_positive(
    uuid: str,
    rule_id: str,
    user: User = Depends(get_current_user),
) -> dict:
    """Mark a rule's most recent verdict as a false positive.

    Bumps the rule's fp_count. If fp_count/eval_count crosses the threshold,
    the rule is auto-disabled so it stops dragging down the optimizer score
    until the user fixes or re-enables it.
    """
    from app.services.cross_field_rules import apply_false_positive, normalize_rules

    ss = await _get_search_set_or_404(uuid, user, manage=True)
    rules = ss.normalized_cross_field_rules()
    changed, rule = apply_false_positive(rules, rule_id)
    if not changed:
        raise HTTPException(status_code=404, detail="Rule not found")
    ss.cross_field_rules = normalize_rules(rules)
    await ss.save()
    return {"rule": rule}


@router.post("/search-sets/{uuid}/cross-field-rules/suggest")
async def suggest_cross_field_rules(uuid: str, user: User = Depends(get_current_user)) -> dict:
    """Propose cross-field rules from the search set's field metadata."""
    from app.services.cross_field_rules import suggest_rules
    from app.services.search_set_service import (
        get_extraction_field_metadata,
        infer_numeric_fields,
    )

    ss = await _get_search_set_or_404(uuid, user)
    field_metadata = await get_extraction_field_metadata(ss.uuid)
    # Stamp a data-driven numeric/text verdict (from past validation runs) onto
    # each field so the suggester won't sum a text field into a numeric total.
    numeric_by_field = await infer_numeric_fields(ss.uuid)
    for fm in field_metadata:
        if fm.get("key") in numeric_by_field:
            fm["is_numeric"] = numeric_by_field[fm["key"]]
    suggestions = suggest_rules(field_metadata, ss.normalized_cross_field_rules())
    return {"suggestions": suggestions}
