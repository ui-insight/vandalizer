"""Workflow API routes."""

from collections.abc import AsyncIterator
from typing import TypedDict

import asyncio
import base64
import csv
import datetime
import io
import json
import logging
import re
import tempfile
import zipfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from app.utils.timestamps import utc_iso
from app.dependencies import get_api_key_user, get_current_user, get_current_user_or_api_key
from app.exceptions import TrialSpendBlockedError
from app.models.user import User
from app.models.workflow_optimization_run import WorkflowOptimizationRun
from app.services.extraction_dispatch import record_extraction_dispatch
from app.services import access_control
from app.services.access_control import get_authorized_workflow
from app.schemas.workflows import (
    AddStepRequest,
    AddTaskRequest,
    BatchStatusResponse,
    CreateTempDocumentsRequest,
    CreateWorkflowRequest,
    ReorderStepsRequest,
    RunWorkflowRequest,
    TestStepRequest,
    UpdateStepRequest,
    UpdateTaskRequest,
    UpdateValidationInputsRequest,
    UpdateValidationPlanRequest,
    UpdateWorkflowRequest,
    ValidateWorkflowResponse,
    ValidationInputsResponse,
    ValidationPlanResponse,
    WorkflowPageResponse,
    WorkflowResponse,
    WorkflowStatusResponse,
)
from app.rate_limit import limiter
from app.services import workflow_service as svc
from app.services import step_knowledge_access
from app.services.workflow_service import FixedDocumentAccessError, ensure_step_document_readable
from app.services.docx_service import data_to_docx_bytes
from app.services.fixed_document_access import fixed_document_uuids
from app.services.name_conflicts import DuplicateNameError
from app.services.user_lookup import resolve_author, resolve_authors
from app.utils.content_disposition import content_disposition

logger = logging.getLogger(__name__)

router = APIRouter()


class _WorkflowContextOptions(TypedDict, total=False):
    project_context: dict


# Formats offered by both result-export surfaces (Download and Save to folder).
# Keep in sync with the frontend menus in WorkflowEditorPanel/RunHistoryTab/
# SaveWorkflowOutputDialog and the dispatch in output_handlers.save_results_to_folder.
VALID_EXPORT_FORMATS = frozenset({"json", "csv", "text", "markdown", "pdf", "docx"})


async def _check_validation_input_documents_exist(uuids: list[str]) -> dict[str, bool]:
    """Return {uuid: exists} for the supplied document UUIDs.

    A soft-deleted doc is treated as gone — the UI should warn the user
    before they try to run the workflow with it.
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


async def _workflow_response_from_dict(wf: dict) -> WorkflowResponse:
    """Build a WorkflowResponse from a workflow dict, resolving the author."""
    creator_id = wf.get("created_by_user_id") or wf.get("user_id")
    created_by = await resolve_author(creator_id)
    return WorkflowResponse(**{**wf, "created_by": created_by})


def _csv_cell(value: object) -> str:
    """Format a value for a CSV cell, serializing complex types as JSON."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


def _parse_structured_string(text: str) -> object:
    """Best-effort extraction of structured data from a free-form string output.

    Tries, in order: fenced JSON blocks, raw JSON, and GitHub-flavored markdown
    tables. Returns the parsed value (list/dict) or None if nothing matched.
    """
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped:
        return None

    # 1. Fenced code blocks (```json ... ``` or plain ``` ... ```)
    for match in re.finditer(r"```(?:json|JSON)?\s*\n?(.*?)```", text, re.DOTALL):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue

    # 2. Raw JSON (already attempted upstream, but safe to retry)
    try:
        return json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        pass

    # 3. Markdown tables: a header row, a separator row of dashes, then body rows.
    lines = [ln.rstrip() for ln in text.splitlines()]
    for i in range(len(lines) - 1):
        header = lines[i].strip()
        sep = lines[i + 1].strip()
        if not (header.startswith("|") and sep.startswith("|")):
            continue
        if not re.fullmatch(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?", sep):
            continue
        headers = [c.strip() for c in header.strip("|").split("|")]
        rows: list[dict] = []
        for body in lines[i + 2:]:
            body = body.strip()
            if not body.startswith("|"):
                break
            cells = [c.strip() for c in body.strip("|").split("|")]
            if len(cells) < len(headers):
                cells += [""] * (len(headers) - len(cells))
            rows.append({headers[j]: cells[j] for j in range(len(headers))})
        if rows:
            return rows

    return None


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
# Workflow CRUD
# ---------------------------------------------------------------------------

@router.post("", response_model=WorkflowResponse)
async def create_workflow(req: CreateWorkflowRequest, user: User = Depends(get_current_user)) -> WorkflowResponse:
    team_id = str(user.current_team) if user.current_team else None
    try:
        wf = await svc.create_workflow(req.name, user.user_id, req.description, team_id=team_id)
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    created_by = await resolve_author(wf.created_by_user_id or wf.user_id)
    return WorkflowResponse(
        id=str(wf.id), name=wf.name, description=wf.description,
        user_id=wf.user_id, team_id=wf.team_id, num_executions=wf.num_executions,
        can_manage=True,  # creator can always manage
        created_by=created_by,
    )


@router.get("", response_model=WorkflowPageResponse)
async def list_workflows(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=500),
    scope: str | None = Query(default=None),
    search: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> WorkflowPageResponse:
    """One page of the caller's visible workflows, newest first.

    ``search`` filters server-side across the whole result set, not just the
    current page — filtering a capped page client-side made every workflow
    past the cap unfindable.
    """
    workflows = await svc.list_workflows(user=user, skip=skip, limit=limit, scope=scope, search=search)
    total = await svc.count_workflows(user=user, scope=scope, search=search)
    author_map = await resolve_authors(
        (wf.created_by_user_id or wf.user_id) for wf in workflows
    )
    # One team-access lookup powers can_manage for every workflow in the page.
    team_access = await access_control.get_team_access_context(user)
    # The listing never reaches a submission's verification request, so the
    # examiner carve-out is not visible here; the detail endpoint computes
    # can_validate exactly, and that is the one the editor reads.
    items = []
    for wf in workflows:
        can_manage = access_control.can_manage_workflow(wf, user, team_access)
        items.append(
            WorkflowResponse(
                id=str(wf.id), name=wf.name, description=wf.description,
                user_id=wf.user_id, team_id=wf.team_id, num_executions=wf.num_executions,
                can_manage=can_manage,
                can_validate=can_manage,
                created_by=author_map.get(wf.created_by_user_id or wf.user_id),
            )
        )
    return WorkflowPageResponse(
        items=items,
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get("/status", response_model=WorkflowStatusResponse)
async def get_workflow_status(
    session_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user_or_api_key),
) -> WorkflowStatusResponse:
    """Poll a workflow run by session id.

    Accepts a session cookie (the UI) or an ``x-api-key`` header — the run
    started by ``POST /run-integrated`` is polled here, and that endpoint is
    key-authenticated, so this one has to be too. Authorization is unchanged:
    the service resolves the result against the caller.
    """
    status = await svc.get_workflow_status(session_id, user=user, share_token=share_token)
    if not status:
        raise HTTPException(status_code=404, detail="Workflow result not found")
    return WorkflowStatusResponse(**status)


@router.get("/batch-status", response_model=BatchStatusResponse)
async def get_batch_status(
    batch_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> dict:
    status = await svc.get_batch_status(batch_id, user=user, share_token=share_token)
    if not status:
        raise HTTPException(status_code=404, detail="Batch not found")
    return status


@router.get("/status/stream", response_model=None)
async def stream_workflow_status(
    session_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user_or_api_key),
) -> StreamingResponse:
    """SSE endpoint that streams workflow status updates until completion."""
    initial_status = await svc.get_workflow_status(session_id, user=user, share_token=share_token)
    if not initial_status:
        raise HTTPException(status_code=404, detail="Workflow result not found")

    async def event_generator() -> AsyncIterator[str]:
        last_json = ""
        not_found_retries = 0
        while True:
            status = await svc.get_workflow_status(session_id, user=user, share_token=share_token)
            if not status:
                not_found_retries += 1
                # Allow a few retries for the workflow result to appear in the DB
                if not_found_retries > 10:
                    yield f"data: {json.dumps({'error': 'not_found'})}\n\n"
                    return
                await asyncio.sleep(1.0)
                continue

            current_json = json.dumps(status, default=str)
            # Only send if something changed
            if current_json != last_json:
                last_json = current_json
                yield f"data: {current_json}\n\n"

            if status.get("status") in ("completed", "error", "failed", "canceled"):
                return

            await asyncio.sleep(1.5)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/steps/test/{task_id}", response_model=None)
async def poll_step_test(task_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    return svc.get_test_status(task_id)


def _step_output_value(step_payload: object) -> object:
    """Extract the displayable value from a stored step output payload.

    Each entry in WorkflowResult.steps_output is the full node return dict
    ({"output": ..., "input": ..., "step_name": ..., "formatted_output": ...}).
    """
    if not isinstance(step_payload, dict):
        return step_payload
    return step_payload.get("formatted_output") or step_payload.get("output")


def _zip_member_for_step(step_name: str, value: object) -> tuple[str, bytes]:
    """Return (filename, bytes) for one step's output, for inclusion in a multi-output zip."""
    safe_name = re.sub(r"[^A-Za-z0-9_\-]+", "_", step_name).strip("_") or "step"

    if isinstance(value, dict) and value.get("type") == "file_download":
        filename = value.get("filename") or f"{safe_name}.bin"
        return filename, base64.b64decode(value.get("data_b64", ""))

    if isinstance(value, (dict, list)):
        return f"{safe_name}.json", json.dumps(value, indent=2, default=str).encode()

    if value is None:
        return f"{safe_name}.txt", b""

    return f"{safe_name}.txt", str(value).encode()


def _safe_zip_member(name: str) -> str:
    """Reduce a caller-supplied filename to a single safe archive member name.

    ``filename`` on a DataExport/DocumentRenderer/PackageBuilder step is free
    text from the workflow's own configuration and reaches us unsanitised, so a
    step named ``../../evil`` would be written into the ZIP verbatim. Archive
    tools that do not normalise member paths then extract it outside the target
    directory. Keep the last path component only, and refuse the traversal
    spellings outright.
    """
    cleaned = name.replace("\\", "/").split("/")[-1].strip()
    cleaned = "".join(c if c.isalnum() or c in " _-." else "_" for c in cleaned)
    cleaned = cleaned.lstrip(".") or "output"
    return cleaned


def _unique_member(member: str, seen: dict[str, int]) -> str:
    """A member name not yet used in this archive.

    The counter has to record the *resolved* name, not just the original:
    otherwise ``report.pdf`` colliding once yields ``report_1.pdf``, and a later
    run legitimately named ``report_1.pdf`` is not in ``seen`` and is written
    under the same name — zipfile emits a duplicate-name warning and one entry
    silently wins on extraction.
    """
    if member not in seen:
        seen[member] = 0
        return member
    stem, _, m_ext = member.rpartition(".")
    while True:
        seen[member] += 1
        n = seen[member]
        candidate = f"{stem}_{n}.{m_ext}" if m_ext else f"{member}_{n}"
        if candidate not in seen:
            seen[candidate] = 0
            return candidate


# Past this the request is refused with a clear message rather than quietly
# spending minutes and gigabytes. Nothing caps batch size — a folder can expand
# one arbitrarily — so an unbounded bundle is a worker-wide stall, not a slow
# response.
MAX_BATCH_DOWNLOAD_RUNS = 250

# Below this the archive stays in memory; above it, it spills to a temp file.
_ZIP_SPOOL_BYTES = 32 * 1024 * 1024


def _download_zone(tz: str | None) -> ZoneInfo | None:
    """The viewer's IANA time zone for naming a download, or None to use UTC.

    The server has no idea what time it is for the person clicking, and a
    file named for a UTC hour would read as the wrong time of day. The
    frontend sends the browser's zone; an unknown or missing one falls back.
    """
    if not tz:
        return None
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        # OSError: a tzdata directory ("America") or an over-long key is
        # opened as a file and fails there, not as "not found".
        return None


def _run_stamp(start_time: object, zone: ZoneInfo | None) -> str | None:
    """``2026-09-02 02-30 PM`` in ``zone``, or ``… UTC`` without one.

    Colons are not allowed in Windows file names, hence the dash in the time.
    """
    if isinstance(start_time, str):
        try:
            start_time = datetime.datetime.fromisoformat(start_time)
        except ValueError:
            return None
    if not isinstance(start_time, datetime.datetime):
        return None
    if start_time.tzinfo is None:
        # Mongo hands datetimes back naive; they were stored as UTC.
        start_time = start_time.replace(tzinfo=datetime.timezone.utc)
    if zone is None:
        return start_time.astimezone(datetime.timezone.utc).strftime("%Y-%m-%d %I-%M %p UTC")
    return start_time.astimezone(zone).strftime("%Y-%m-%d %I-%M %p")


def _session_base_filename(status: dict, session_id: str, zone: ZoneInfo | None = None) -> str:
    """Build a filesystem-safe base name (no extension) that says which run it is.

    ``<workflow>[ - <document>] <run date and time>``, e.g. ``Budget Prediction
    Flow 2026-09-02 02-30 PM``. The run id used to stand in for the time, which
    kept names unique but meant nothing to the person holding several
    downloads of the same workflow (support ticket). The time is to the minute
    because the same workflow is often run several times a day. Two runs of one
    workflow on one document in the same minute do share a name, and the
    browser numbers the second. A run with no recorded start falls back to the
    run id.
    """
    workflow_name = status.get("workflow_name")
    document_title = status.get("document_title")
    raw_base = workflow_name or "results"
    if document_title:
        doc_stem = document_title.rsplit(".", 1)[0] if "." in document_title else document_title
        raw_base = f"{raw_base} - {doc_stem}"
    stamp = _run_stamp(status.get("start_time"), zone)
    raw_base = f"{raw_base} {stamp}" if stamp else f"{raw_base}-{session_id[:8]}"
    return "".join(c if c.isalnum() or c in " _-." else "_" for c in raw_base).strip() or f"results-{session_id[:8]}"


def _render_workflow_output(status: dict, format: str, parse_structured: bool) -> tuple[bytes, str, str, str | None]:
    """Render a workflow result to bytes for download.

    Returns ``(content, media_type, ext, explicit_filename)``. When
    ``explicit_filename`` is set (a file-producing step already named its own
    file), the caller should use it verbatim; otherwise it should name the file
    ``<base>.<ext>``. Shared by the single-session download endpoint and the
    batch bundle so both format outputs identically.
    """
    workflow_name = status.get("workflow_name")
    final_output = status.get("final_output", {})
    steps_output = status.get("steps_output", {}) or {}
    output_step_names = [n for n in (status.get("output_step_names") or []) if n in steps_output]

    # Multiple deliverable steps → bundle one file per step into a ZIP.
    if len(output_step_names) >= 2:
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            seen: dict[str, int] = {}
            for name in output_step_names:
                value = _step_output_value(steps_output.get(name))
                filename, payload = _zip_member_for_step(name, value)
                # Disambiguate duplicate filenames.
                if filename in seen:
                    seen[filename] += 1
                    stem, _, ext = filename.rpartition(".")
                    filename = f"{stem}_{seen[filename]}.{ext}" if ext else f"{filename}_{seen[filename]}"
                else:
                    seen[filename] = 0
                zf.writestr(filename, payload)
        return zip_buf.getvalue(), "application/zip", "zip", None

    if len(output_step_names) == 1:
        output_data = _step_output_value(steps_output.get(output_step_names[0]))
    else:
        output_data = final_output.get("output", "") if isinstance(final_output, dict) else final_output

    # A step already produced a file (e.g. DataExport or DocumentRenderer) — hand
    # its bytes back untouched under its own filename, ignoring the requested format.
    if isinstance(output_data, dict) and output_data.get("type") == "file_download":
        file_bytes = base64.b64decode(output_data["data_b64"])
        media_type_map = {"pdf": "application/pdf", "csv": "text/csv", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "json": "application/json", "zip": "application/zip"}
        file_type = output_data.get("file_type", "")
        media_type = media_type_map.get(file_type, "application/octet-stream")
        return file_bytes, media_type, file_type or "bin", output_data.get("filename", "output")

    # The evidence behind the output: extracted fields' quotes and pages, and
    # passages knowledge-base steps retrieved. Carried into every format that
    # can hold it, so whoever receives the file can check it (#1008).
    from app.services.export_provenance import (
        append_sources_to_docx,
        collect_run_sources,
        field_source_cell,
        output_step_field_sources,
        sources_markdown,
    )

    source_rows = collect_run_sources(status)
    row_sources = output_step_field_sources(status)

    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        # Parse JSON strings so fields land in separate columns
        data = output_data
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except (json.JSONDecodeError, ValueError):
                if parse_structured:
                    parsed = _parse_structured_string(data)
                    if parsed is not None:
                        data = parsed
        if isinstance(data, list):
            if data and all(isinstance(row, dict) for row in data):
                # Collect keys from ALL items so no columns are missing
                headers = list(dict.fromkeys(k for row in data for k in row.keys()))
                # Each field's source sits beside it, when the rows are the
                # extraction's own (its sidecar is positional per row).
                with_sources = len(row_sources) == len(data) and any(row_sources)
                if with_sources:
                    writer.writerow([c for h in headers for c in (h, f"{h} (source)")])
                    for row, srcs in zip(data, row_sources):
                        writer.writerow([
                            c for h in headers
                            for c in (_csv_cell(row.get(h, "")), field_source_cell(srcs.get(h)))
                        ])
                else:
                    writer.writerow(headers)
                    for row in data:
                        writer.writerow([_csv_cell(row.get(h, "")) for h in headers])
            else:
                writer.writerow(["Value"])
                for item in data:
                    writer.writerow([str(item)])
        elif isinstance(data, dict):
            # Transpose to Field/Value rows instead of one wide row
            srcs = row_sources[0] if len(row_sources) == 1 else {}
            if srcs:
                writer.writerow(["Field", "Value", "Source"])
                for k, v in data.items():
                    writer.writerow([str(k), _csv_cell(v), field_source_cell(srcs.get(k))])
            else:
                writer.writerow(["Field", "Value"])
                for k, v in data.items():
                    writer.writerow([str(k), _csv_cell(v)])
        else:
            writer.writerow(["Output"])
            text = str(data)
            for line in text.split("\n"):
                if line.strip():
                    writer.writerow([line])
        return buf.getvalue().encode(), "text/csv", "csv", None

    if format == "text":
        if isinstance(output_data, str):
            text = output_data
        elif isinstance(output_data, dict):
            parts = []
            for k, v in output_data.items():
                parts.append(f"{k}: {v}")
            text = "\n".join(parts)
        elif isinstance(output_data, list):
            text = "\n".join(str(item) for item in output_data)
        else:
            text = str(output_data)
        return text.encode(), "text/plain", "txt", None

    if format == "markdown":
        from app.services.output_handlers import render_workflow_markdown

        md_text = render_workflow_markdown(output_data, title=workflow_name or "Workflow Results")
        if source_rows:
            md_text = f"{md_text.rstrip()}\n\n{sources_markdown(source_rows)}"
        return md_text.encode(), "text/markdown", "md", None

    if format == "pdf":
        from app.services.pdf_service import render_workflow_pdf

        if source_rows:
            # Rendered through Markdown so the Sources table follows the output.
            from app.services.output_handlers import render_workflow_markdown

            body = render_workflow_markdown(output_data, title=workflow_name or "Workflow Results")
            pdf_bytes = render_workflow_pdf(f"{body.rstrip()}\n\n{sources_markdown(source_rows)}", title="Workflow Results")
        else:
            pdf_bytes = render_workflow_pdf(output_data, title="Workflow Results")
        return pdf_bytes, "application/pdf", "pdf", None

    if format == "docx":
        docx_bytes = append_sources_to_docx(data_to_docx_bytes(output_data), source_rows)
        return (
            docx_bytes,
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "docx",
            None,
        )

    # Default: JSON
    json_bytes = json.dumps(output_data, indent=2, default=str).encode()
    return json_bytes, "application/json", "json", None


@router.get("/download", response_model=None)
async def download_results(
    session_id: str,
    format: str = "json",
    parse_structured: bool = False,
    tz: str | None = Query(default=None, description="IANA time zone for the run time in the file name"),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download workflow results in specified format.

    If the workflow has multiple steps marked as deliverables (is_output), the
    response is a ZIP bundle containing one file per marked step. With 0 or 1
    marked steps the single-output formatting paths apply.
    """
    if format not in VALID_EXPORT_FORMATS:
        raise HTTPException(status_code=400, detail=f"Invalid format. Use one of: {sorted(VALID_EXPORT_FORMATS)}")

    status = await svc.get_workflow_status(session_id, user=user)
    if not status:
        raise HTTPException(status_code=404, detail="Workflow result not found")

    base_filename = _session_base_filename(status, session_id, _download_zone(tz))
    content, media_type, ext, explicit_name = _render_workflow_output(status, format, parse_structured)
    filename = explicit_name or f"{base_filename}.{ext}"
    return StreamingResponse(
        io.BytesIO(content),
        media_type=media_type,
        headers={"Content-Disposition": content_disposition(filename)},
    )


@router.get("/batch-download", response_model=None)
async def download_batch_results(
    batch_id: str,
    format: str = "json",
    parse_structured: bool = False,
    share_token: str | None = Query(default=None),
    tz: str | None = Query(default=None, description="IANA time zone for run times in member names"),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Bundle every completed run in a batch into a single ZIP.

    One member per completed run, each formatted like the single-session
    download. Not-yet-finished and failed runs are skipped. 404 if the batch is
    unknown/unauthorized; 409 if it has no completed runs to bundle.
    """
    if format not in VALID_EXPORT_FORMATS:
        raise HTTPException(status_code=400, detail=f"Invalid format. Use one of: {sorted(VALID_EXPORT_FORMATS)}")

    # One pair of queries for the whole batch. get_workflow_status costs a
    # find_one plus a Workflow.get *per run*, so a 300-document batch was ~600
    # sequential round trips inside one request.
    completed = await svc.get_batch_completed_outputs(
        batch_id, user=user, share_token=share_token,
    )
    if completed is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    if not completed:
        raise HTTPException(status_code=409, detail="No completed runs to download yet")
    if len(completed) > MAX_BATCH_DOWNLOAD_RUNS:
        raise HTTPException(
            status_code=413,
            detail=(
                f"This batch has {len(completed)} completed runs; "
                f"downloads are limited to {MAX_BATCH_DOWNLOAD_RUNS} at a time."
            ),
        )

    zone = _download_zone(tz)

    def _build_zip() -> "tempfile.SpooledTemporaryFile[bytes]":
        """Render and compress every run.

        Off the event loop: rendering to pdf/docx is CPU-bound, and doing it
        inline stalled every other request the worker was serving for the
        duration. Spooled so a large bundle spills to disk instead of being held
        in memory in full.
        """
        buf = tempfile.SpooledTemporaryFile(max_size=_ZIP_SPOOL_BYTES)
        seen: dict[str, int] = {}
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for status in completed:
                sid = status["session_id"]
                content, _media_type, ext, explicit_name = _render_workflow_output(
                    status, format, parse_structured,
                )
                base = _session_base_filename(status, sid, zone)
                if explicit_name:
                    # A step-supplied filename is static config, identical for
                    # every run in the batch, so on its own it says nothing about
                    # which document produced it. Prefix the per-run base so the
                    # bundle stays readable.
                    member = f"{base}-{_safe_zip_member(explicit_name)}"
                else:
                    member = f"{base}.{ext}"
                zf.writestr(_unique_member(member, seen), content)
        buf.seek(0)
        return buf

    zip_buf = await run_in_threadpool(_build_zip)

    zip_name = "".join(c if c.isalnum() or c in " _-." else "_" for c in f"batch-{batch_id}").strip()
    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition(f"{zip_name}.zip")},
    )


class SaveOutputToFolderRequest(BaseModel):
    folder_uuid: str
    format: str = "pdf"  # any member of VALID_EXPORT_FORMATS
    file_name: str | None = None


@router.post("/sessions/{session_id}/save-to-folder", response_model=None)
async def save_session_output_to_folder(
    session_id: str,
    req: SaveOutputToFolderRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Save a workflow run's output as a SmartDocument in the chosen SmartFolder.

    Writes the rendered output to disk (PDF/Markdown/CSV/JSON/text) and inserts
    a SmartDocument record so the file shows up in the user's file structure.
    """
    from app.models.workflow import WorkflowResult
    from app.services.access_control import get_authorized_folder
    from app.services.output_handlers import save_results_to_folder

    if req.format not in VALID_EXPORT_FORMATS:
        raise HTTPException(status_code=400, detail=f"Invalid format. Use one of: {sorted(VALID_EXPORT_FORMATS)}")

    result = await WorkflowResult.find_one(WorkflowResult.session_id == session_id)
    if not result or not result.workflow:
        raise HTTPException(status_code=404, detail="Workflow result not found")
    wf = await get_authorized_workflow(str(result.workflow), user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow result not found")

    folder = await get_authorized_folder(req.folder_uuid, user, manage=True)
    if not folder:
        raise HTTPException(status_code=404, detail="Folder not found")

    storage_cfg: dict = {
        "destination_folder": req.folder_uuid,
        "format": req.format,
        "on_rerun": "new",
        "actor_user_id": user.user_id,
    }
    if req.file_name:
        safe = "".join(c if c.isalnum() or c in " _-." else "_" for c in req.file_name).strip()
        if safe:
            storage_cfg["file_naming"] = safe.rsplit(".", 1)[0] if "." in safe else safe

    result_doc = result.model_dump(by_alias=True)
    result_doc["_id"] = result.id
    result_doc["workflow"] = result.workflow

    try:
        file_path = await asyncio.to_thread(save_results_to_folder, result_doc, storage_cfg)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception:
        logger.exception("Failed to save workflow output to folder")
        raise HTTPException(status_code=500, detail="Failed to save output")

    return {"ok": True, "folder_uuid": req.folder_uuid, "file_path": file_path}


@router.get("/{workflow_id}/export", response_model=None)
async def export_workflow(workflow_id: str, user: User = Depends(get_current_user)) -> StreamingResponse:
    """Download workflow definition as a shareable JSON file."""
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not await svc.workflow_has_executable_steps(wf):
        raise HTTPException(
            status_code=400,
            detail="This workflow has no steps yet — add at least one step before exporting it.",
        )

    from app.services import export_import_service as eis

    try:
        data = await eis.export_workflow(workflow_id, user.email or user.user_id, user)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    json_bytes = json.dumps(data, indent=2, default=str).encode()
    safe_name = "".join(c if c.isalnum() or c in " _-" else "_" for c in (data["items"][0]["name"] or "workflow")).strip() or "workflow"
    return StreamingResponse(
        io.BytesIO(json_bytes),
        media_type="application/json",
        headers={"Content-Disposition": content_disposition(f"{safe_name}.vandalizer.json")},
    )


@router.post("/import", response_model=None)
async def import_workflow(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> WorkflowResponse:
    """Import a workflow from an exported JSON file."""
    from app.services import export_import_service as eis

    content = await file.read()
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    try:
        team_id = str(user.current_team) if user.current_team else None
        # What the file points at is added to a workflow by importing it, so
        # anything the importer can't open is cleared first.
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list) and items and isinstance(items[0], dict):
            await eis.drop_unreadable_import_references(items[0], user)
        wf = await eis.import_workflow(data, user.user_id, team_id=team_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await _workflow_response_from_dict(wf)


@router.post("/{workflow_id}/import", response_model=WorkflowResponse)
async def import_into_workflow(
    workflow_id: str,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
) -> WorkflowResponse:
    """Replace the contents of an existing workflow with imported JSON data.

    The workflow's id, name, and description are preserved; steps, tasks,
    and configs are replaced.
    """
    from app.services import export_import_service as eis

    target = await get_authorized_workflow(workflow_id, user, manage=True)
    if not target:
        raise HTTPException(status_code=404, detail="Workflow not found")

    content = await file.read()
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    try:
        team_id = str(user.current_team) if user.current_team else None
        # The file replaces the workflow's input settings and steps. Anything
        # it points at that the importer can't open is cleared first; what the
        # workflow already uses stays.
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list) and items and isinstance(items[0], dict):
            await eis.drop_unreadable_import_references(
                items[0], user, keep_fixed_documents=target.input_config,
                keep_documents=set(await svc.step_document_uuids(target)),
                keep_knowledge_bases=set(await step_knowledge_access.workflow_kb_uuids(target)),
                keep_linked_items=await access_control.workflow_linked_search_set_uuids(target),
                links_also_for=target,
            )
        wf = await eis.import_into_workflow(workflow_id, data, user.user_id, team_id=team_id)
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    return await _workflow_response_from_dict(wf)


@router.get("/{workflow_id}", response_model=WorkflowResponse)
async def get_workflow(
    workflow_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> WorkflowResponse:
    wf = await svc.get_workflow(workflow_id, user=user, share_token=share_token)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    # The Input tab lists fixed documents by their saved title; tell it which
    # ones have since been deleted from Files so it can say so.
    input_cfg = await svc.annotate_missing_fixed_documents(wf.get("input_config"))
    if input_cfg is not None:
        wf = {**wf, "input_config": input_cfg}
    return await _workflow_response_from_dict(wf)


@router.post("/{workflow_id}/share-token", response_model=None)
async def mint_workflow_share_token(workflow_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Mint (or return existing) view-only share token for a workflow.

    Manager-level access required: owners and team owner/admin can issue
    share links. Anyone holding the token can view and duplicate the
    workflow but cannot edit the original.
    """
    import secrets

    wf = await get_authorized_workflow(workflow_id, user, manage=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    if not wf.share_token:
        wf.share_token = secrets.token_urlsafe(32)
        await wf.save()
    return {"share_token": wf.share_token}


@router.patch("/{workflow_id}", response_model=WorkflowResponse)
async def update_workflow(workflow_id: str, req: UpdateWorkflowRequest, user: User = Depends(get_current_user)) -> WorkflowResponse:
    try:
        wf = await svc.update_workflow(
            workflow_id, user=user, name=req.name, description=req.description,
            input_config=req.input_config, output_config=req.output_config,
        )
    except DuplicateNameError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    # Flag stale verification if this workflow was verified
    from app.services.verification_service import check_and_flag_stale_verification
    await check_and_flag_stale_verification("workflow", str(wf.id))
    created_by = await resolve_author(wf.created_by_user_id or wf.user_id)
    return WorkflowResponse(
        id=str(wf.id), name=wf.name, description=wf.description,
        user_id=wf.user_id, team_id=wf.team_id, num_executions=wf.num_executions,
        input_config=wf.input_config,
        output_config=wf.output_config,
        can_manage=True,  # update already enforced manage authorization
        created_by=created_by,
    )


@router.delete("/{workflow_id}", response_model=None)
async def delete_workflow(workflow_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    ok = await svc.delete_workflow(workflow_id, user=user)
    if not ok:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return {"ok": True}


@router.post("/{workflow_id}/duplicate", response_model=WorkflowResponse)
async def duplicate_workflow(
    workflow_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> WorkflowResponse:
    team_id = str(user.current_team) if user.current_team else None
    wf = await svc.duplicate_workflow(
        workflow_id,
        user=user,
        user_id=user.user_id,
        team_id=team_id,
        share_token=share_token,
    )
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return await _workflow_response_from_dict(wf)


@router.delete("/{workflow_id}/team", response_model=WorkflowResponse)
async def remove_workflow_from_team(workflow_id: str, user: User = Depends(get_current_user)) -> WorkflowResponse:
    """Remove a workflow from its team library without deleting it.

    The workflow stays owned by its creator (``user_id``) and disappears from
    every other team member's view. Allowed for the creator or a team
    owner/admin (same set as ``can_manage_workflow``).
    """
    try:
        wf = await svc.remove_workflow_from_team(workflow_id, user=user)
    except svc.WorkflowNotInTeam:
        raise HTTPException(status_code=400, detail="Workflow is not in a team")
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    created_by = await resolve_author(wf.created_by_user_id or wf.user_id)
    return WorkflowResponse(
        id=str(wf.id),
        name=wf.name,
        description=wf.description,
        user_id=wf.user_id,
        team_id=wf.team_id,
        num_executions=wf.num_executions,
        input_config=wf.input_config,
        output_config=wf.output_config,
        can_manage=True,  # caller just managed it; trivially true
        created_by=created_by,
    )


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------

@router.post("/{workflow_id}/steps", response_model=None)
async def add_step(workflow_id: str, req: AddStepRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    try:
        step = await svc.add_step(workflow_id, req.name, user=user, data=req.data, is_output=req.is_output)
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    if not step:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return step


@router.patch("/steps/{step_id}", response_model=None)
async def update_step(step_id: str, req: UpdateStepRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    try:
        step = await svc.update_step(step_id, user=user, name=req.name, data=req.data, is_output=req.is_output)
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    if not step:
        raise HTTPException(status_code=404, detail="Step not found")
    # Flag stale verification on parent workflow
    from app.services.verification_service import check_and_flag_stale_verification
    wf = await svc._get_workflow_for_step(PydanticObjectId(step_id))
    if wf:
        await check_and_flag_stale_verification("workflow", str(wf.id))
    return step


@router.delete("/steps/{step_id}", response_model=None)
async def delete_step(step_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    ok = await svc.delete_step(step_id, user=user)
    if not ok:
        raise HTTPException(status_code=404, detail="Step not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

@router.post("/steps/{step_id}/tasks", response_model=None)
async def add_task(step_id: str, req: AddTaskRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    try:
        task = await svc.add_task(step_id, req.name, user=user, data=req.data)
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    if not task:
        status_code, detail = await _diagnose_step_mutation_failure(step_id, user)
        raise HTTPException(status_code=status_code, detail=detail)
    # A new task arrives with its details now (the editor creates it on Save,
    # not on pick), so flag a verified workflow as stale here, as update_task does.
    from app.services.verification_service import check_and_flag_stale_verification
    wf = await svc._get_workflow_for_step(PydanticObjectId(step_id))
    if wf:
        await check_and_flag_stale_verification("workflow", str(wf.id))
    return task


async def _diagnose_step_mutation_failure(step_id: str, user: User) -> tuple[int, str]:
    """Why did a step-scoped mutation return None?

    The service collapses "step missing", "orphan workflow", and "user lacks
    permission" into the same `None` return. This walks the same lookups to
    pick a clearer status + detail for the client.
    """
    from app.models.workflow import WorkflowStep

    try:
        step = await WorkflowStep.get(PydanticObjectId(step_id))
    except Exception:
        return 404, "Step not found"
    if not step or step.id is None:
        return 404, "Step not found"
    parent = await svc._get_workflow_for_step(step.id)
    if not parent:
        return 404, "Step's workflow not found"
    team_access = await access_control.get_team_access_context(user)
    if not access_control.can_manage_workflow(parent, user, team_access):
        return 403, "You don't have permission to edit this workflow"
    return 500, "Failed to update step"


async def _diagnose_task_mutation_failure(task_id: str, user: User) -> tuple[int, str]:
    """Why did a task-scoped mutation return None/False?

    Mirrors ``_diagnose_step_mutation_failure``: the service collapses "task
    missing", "orphan workflow", and "user lacks permission" into the same
    falsy return. Walk the same lookups to pick a clearer status + detail.
    """
    from app.models.workflow import WorkflowStepTask

    try:
        task = await WorkflowStepTask.get(PydanticObjectId(task_id))
    except Exception:
        return 404, "Task not found"
    if not task or task.id is None:
        return 404, "Task not found"
    parent = await svc._get_workflow_for_task(task.id)
    if not parent:
        return 404, "Task's workflow not found"
    team_access = await access_control.get_team_access_context(user)
    if not access_control.can_manage_workflow(parent, user, team_access):
        return 403, "You don't have permission to edit this workflow"
    return 500, "Failed to update task"


@router.patch("/tasks/{task_id}", response_model=None)
async def update_task(task_id: str, req: UpdateTaskRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    try:
        task = await svc.update_task(task_id, user=user, name=req.name, data=req.data)
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    if not task:
        status_code, detail = await _diagnose_task_mutation_failure(task_id, user)
        raise HTTPException(status_code=status_code, detail=detail)
    # Flag stale verification on parent workflow
    from app.services.verification_service import check_and_flag_stale_verification
    wf = await svc._get_workflow_for_task(PydanticObjectId(task_id))
    if wf:
        await check_and_flag_stale_verification("workflow", str(wf.id))
    return task


@router.delete("/tasks/{task_id}", response_model=None)
async def delete_task(task_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    ok = await svc.delete_task(task_id, user=user)
    if not ok:
        status_code, detail = await _diagnose_task_mutation_failure(task_id, user)
        raise HTTPException(status_code=status_code, detail=detail)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

@router.post("/{workflow_id}/run", response_model=None)
@limiter.limit("20/minute")
async def run_workflow(request: Request, workflow_id: str, req: RunWorkflowRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    from app.models.activity import ActivityType
    from app.services import activity_service
    from beanie import PydanticObjectId

    # Authorize and look up workflow name and step count for activity.
    # A share_token (present when the workflow was opened via a share link)
    # grants run access to a workflow the user doesn't own / isn't on the team for.
    wf = await get_authorized_workflow(workflow_id, user, share_token=req.share_token)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    # Checked here rather than only in the service so a blocked click doesn't
    # leave a failed activity behind in History for every attempt.
    if not await svc.workflow_has_executable_steps(wf):
        raise HTTPException(
            status_code=400,
            detail="This workflow has no steps yet — add at least one step before running it.",
        )
    project_context = None
    if req.project_context_uuid:
        from app.services.project_context import snapshot_project_context
        project_context = await snapshot_project_context(req.project_context_uuid, user)
    context_options: _WorkflowContextOptions = {"project_context": project_context} if project_context else {}
    document_uuids = await _authorize_documents(req.document_uuids, user)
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
        if not document_uuids and not fixed_document_uuids(wf.input_config):
            # Ticked folders with nothing in them: say so, rather than start a
            # run with no documents. A workflow with fixed documents still runs
            # on those, as it would with nothing ticked.
            raise HTTPException(
                status_code=400,
                detail=(
                    "The selected folder has no documents in it."
                    if len(req.folder_uuids) == 1
                    else "The selected folders have no documents in them."
                ),
            )
    initial_title = wf.name if wf else "Workflow Run"
    # steps count excludes the trigger step
    num_steps = max(0, len(wf.steps) - 1) if wf and wf.steps else 0

    activity = await activity_service.activity_start(
        type=ActivityType.WORKFLOW_RUN,
        title=initial_title,
        user_id=user.user_id,
        team_id=str(user.current_team) if user.current_team else None,
        workflow=PydanticObjectId(workflow_id),
        steps_total=num_steps,
        document_uuids=document_uuids,
    )
    if activity.id is None:
        raise RuntimeError("Workflow activity was not persisted")

    try:
        if req.batch_mode and len(document_uuids) > 1:
            batch_id = await svc.run_workflow_batch(
                workflow_id, document_uuids, user.user_id, req.model,
                activity_id=str(activity.id),
                user=user,
                share_token=req.share_token,
                **context_options,
            )
            return {"batch_id": batch_id, "activity_id": str(activity.id)}
        else:
            session_id = await svc.run_workflow(
                workflow_id, document_uuids, user.user_id, req.model,
                activity_id=str(activity.id),
                user=user,
                share_token=req.share_token,
                **context_options,
            )
            activity.workflow_session_id = session_id
            await activity.save()
            return {"session_id": session_id, "activity_id": str(activity.id)}
    except ValueError as e:
        from app.models.activity import ActivityStatus
        await activity_service.activity_finish(activity.id, ActivityStatus.FAILED, error=str(e))
        raise HTTPException(
            status_code=403 if isinstance(e, FixedDocumentAccessError) else 404, detail=str(e),
        )


@router.post("/sessions/{session_id}/cancel", response_model=None)
async def cancel_workflow_run(
    session_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Stop an in-flight workflow run (single-run sessions)."""
    result = await svc.cancel_workflow(session_id, user, share_token=share_token)
    if result is None:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return result


@router.post("/batches/{batch_id}/cancel", response_model=None)
async def cancel_batch_run(
    batch_id: str,
    share_token: str | None = Query(default=None),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Stop every in-flight run in a batch (per-document runs)."""
    result = await svc.cancel_batch(batch_id, user, share_token=share_token)
    if result is None:
        raise HTTPException(status_code=404, detail="Batch not found")
    return result


@router.post("/steps/test", response_model=None)
@limiter.limit("20/minute")
async def test_step(request: Request, req: TestStepRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    document_uuids = await _authorize_documents(req.document_uuids, user)
    # A step's selected document is read by the test too, so it needs the same
    # access as the documents passed alongside it.
    try:
        await ensure_step_document_readable(req.task_data, user)
        # ...and a Knowledge Base Query test searches the knowledge base it names.
        await step_knowledge_access.ensure_task_kb_readable(req.task_name, req.task_data, user)
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    # A test reads the extraction, prompt or formatter the settings link, so
    # each needs view access: the caller's own, or through the workflow
    # whose step links it, as a run does (#1164).
    # A link to an item that no longer exists is skipped, as a run skips it
    # and uses the step's inline text.
    # A Skill shared by link may be the step's prompt, as in chat.
    task_links = req.task_data if isinstance(req.task_data, dict) else {}
    for key in access_control.LINKED_SEARCH_SET_KEYS:
        linked_uuid = task_links.get(key)
        if not linked_uuid or not isinstance(linked_uuid, str):
            continue
        if await access_control.linked_item_refused(
            linked_uuid, user, req.workflow_id, allow_shared=access_control.shared_link_allowed(key),
        ):
            raise HTTPException(status_code=404, detail="Search set not found")
    # Authorize the workflow before reading anything off it, so this cannot
    # be used to learn another tenant's configured model.
    workflow_input_config = None
    if req.workflow_id:
        wf = await get_authorized_workflow(req.workflow_id, user)
        if not wf:
            raise HTTPException(status_code=404, detail="Workflow not found")
        workflow_input_config = wf.input_config
    task_id = await svc.test_step(
        req.task_name, req.task_data, document_uuids, user.user_id, req.model,
        workflow_input_config=workflow_input_config,
    )
    return {"task_id": task_id}


@router.post("/{workflow_id}/reorder-steps", response_model=None)
async def reorder_steps(workflow_id: str, req: ReorderStepsRequest, user: User = Depends(get_current_user)) -> dict[str, object]:
    ok = await svc.reorder_steps(workflow_id, req.step_ids, user=user)
    if not ok:
        raise HTTPException(status_code=400, detail="Invalid step IDs or workflow not found")
    return {"ok": True}


@router.get("/{workflow_id}/history", response_model=None)
async def get_workflow_history(
    workflow_id: str, limit: int = 50, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """List the current user's past runs of this workflow."""
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.activity import ActivityEvent
    from app.services.metering import run_model_fields

    events = (
        await ActivityEvent.find(
            ActivityEvent.workflow == wf.id,
            ActivityEvent.user_id == user.user_id,
            ActivityEvent.type == "workflow_run",
        )
        .sort("-started_at")
        .limit(limit)
        .to_list()
    )
    # What ran comes from the run's metered calls (model_usage). Runs recorded
    # before calls were metered have none; for those only, fall back to the
    # models their WorkflowResult recorded, in the same ``models`` field.
    from app.models.workflow import WorkflowResult
    unmetered = [ev.workflow_session_id for ev in events if ev.workflow_session_id and not ev.model_usage]
    recorded: dict[str, list[str]] = {}
    if unmetered:
        for r in await WorkflowResult.find({"session_id": {"$in": unmetered}}).to_list():
            used = [m for m in (r.models_used or []) if m]
            recorded[r.session_id] = used or ([r.model] if r.model else [])

    def models_of(ev: ActivityEvent) -> dict:
        fields = run_model_fields(ev.model_usage)
        if not fields["models"]:
            fields["models"] = recorded.get(ev.workflow_session_id or "", [])
        return fields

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
                "steps_completed": ev.steps_completed,
                "steps_total": ev.steps_total,
                "session_id": ev.workflow_session_id,
                "result_snapshot": ev.result_snapshot or {},
                # Set while the run is parked on an approval gate. Lets the
                # history row say "awaiting approval" and link to the review
                # instead of showing a run that has been "running" for days.
                "pending_review_uuid": (ev.meta_summary or {}).get("pending_review_uuid"),
                # What actually ran (support ticket: History couldn't say
                # which model a run used).
                **models_of(ev),
            }
            for ev in events
        ],
    }


class SaveWorkflowVersionRequest(BaseModel):
    note: str = ""


@router.get("/{workflow_id}/versions", response_model=None)
async def list_workflow_versions(workflow_id: str, user: User = Depends(get_current_user)) -> dict:
    """The workflow's version history, newest first."""
    from app.services import workflow_versions

    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    history = await workflow_versions.list_versions(wf)
    authors = await resolve_authors({v["created_by_user_id"] for v in history["versions"] if v["created_by_user_id"]})
    for v in history["versions"]:
        author = authors.get(v["created_by_user_id"]) if v["created_by_user_id"] else None
        v["created_by_name"] = (author.name or author.email) if author else None
    team_access = await access_control.get_team_access_context(user)
    history["can_manage"] = access_control.can_manage_workflow(wf, user, team_access)
    return history


@router.post("/{workflow_id}/versions", response_model=None)
async def save_workflow_version(
    workflow_id: str, body: SaveWorkflowVersionRequest, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Save the workflow as it stands now as a version, with an optional note."""
    from app.services import workflow_versions

    wf = await get_authorized_workflow(workflow_id, user, manage=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    latest = await workflow_versions.latest_version(str(wf.id))
    definition = await workflow_versions.current_definition(wf)
    if latest and latest.definition_hash == workflow_versions.definition_hash(definition):
        raise HTTPException(status_code=409, detail=f"Nothing has changed since version {latest.number}.")
    source = "editor" if latest else "original"
    version = await workflow_versions.record_version(
        wf, note=body.note.strip() or workflow_versions.SOURCE_LABELS[source], source=source,
        user_id=user.user_id, definition=definition,
    )
    return {"id": str(version.id), "number": version.number}


@router.post("/{workflow_id}/versions/{version_id}/restore", response_model=None)
async def restore_workflow_version(
    workflow_id: str, version_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Make an earlier version current again. Recorded as a new version."""
    from app.models.workflow import WorkflowVersion
    from app.services import workflow_versions

    wf = await get_authorized_workflow(workflow_id, user, manage=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    try:
        version = await WorkflowVersion.get(PydanticObjectId(version_id))
    except Exception:
        version = None
    if not version or version.workflow_id != str(wf.id):
        raise HTTPException(status_code=404, detail="Version not found")
    # An earlier version can name documents the workflow no longer reads;
    # bringing them back needs the same access as adding them.
    try:
        await svc.ensure_definition_documents_readable(
            version.definition, user, already_input_config=wf.input_config,
            already_step_documents=set(await svc.step_document_uuids(wf)),
        )
        await step_knowledge_access.ensure_definition_kbs_readable(
            version.definition, user, already=await step_knowledge_access.workflow_kb_uuids(wf),
        )
        await svc.ensure_definition_linked_items_readable(
            version.definition, user, already=await access_control.workflow_linked_search_set_uuids(wf),
            workflow=wf,
        )
    except FixedDocumentAccessError as e:
        raise HTTPException(status_code=403, detail=str(e))
    restored, name_note = await workflow_versions.restore_version(wf, version, user.user_id)
    return {"id": str(restored.id), "number": restored.number, "restored_from": version.number, "name_note": name_note}


@router.get("/{workflow_id}/quality-history", response_model=None)
async def get_workflow_quality_history(
    workflow_id: str, limit: int = 50, user: User = Depends(get_current_user),
) -> dict[str, object]:
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.services.quality_service import get_quality_history
    return {"runs": await get_quality_history("workflow", workflow_id, limit)}


@router.get("/{workflow_id}/quality", response_model=None)
async def get_workflow_quality(
    workflow_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Phase 3 unified quality endpoint — mirrors ``/api/knowledge/{uuid}/quality``.

    Returns ``{history, contract}`` so the shared QualityTimeline component
    (Phase 4) can render workflow scores on the same axes as KB scores.
    """
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.services import quality_service
    history = await quality_service.get_quality_history("workflow", workflow_id)
    contract = await quality_service.get_quality_contract_status("workflow", workflow_id)
    return {"history": history, "contract": contract}


@router.get("/{workflow_id}/quality-sparkline", response_model=None)
async def get_workflow_quality_sparkline(
    workflow_id: str, limit: int = 10, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Return compact score history for sparkline visualization."""
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.services.quality_service import get_quality_history
    runs = await get_quality_history("workflow", workflow_id, limit)
    scores = [{"score": r["score"], "created_at": r["created_at"]} for r in reversed(runs)]
    return {"scores": scores}


@router.post("/{workflow_id}/improvement-suggestions", response_model=None)
@limiter.limit("5/minute")
async def get_workflow_suggestions(
    request: Request,
    workflow_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Use LLM to suggest improvements based on the latest validation run."""
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")

    from app.services.quality_service import get_latest_validation, generate_improvement_suggestions

    latest = await get_latest_validation("workflow", workflow_id)
    if not latest:
        raise HTTPException(status_code=404, detail="No validation runs found for this workflow")
    result_snapshot = latest.get("result_snapshot", latest)
    suggestions = await generate_improvement_suggestions(
        "workflow", workflow_id, result_snapshot, user_id=user.user_id,
    )
    return {"suggestions": suggestions}


class ImprovePromptRequest(BaseModel):
    prompt: str
    input_source: str | None = None
    prev_step_name: str | None = None
    sample_input: str | None = None


@router.post("/improve-prompt", response_model=None)
@limiter.limit("10/minute")
async def improve_prompt_endpoint(
    request: Request,
    body: ImprovePromptRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """LLM-suggested rewrite of a Prompt task's prompt, with rationale."""
    if not body.prompt.strip():
        raise HTTPException(status_code=400, detail="Prompt is required")
    from app.services.prompt_improvement_service import improve_prompt
    try:
        return await improve_prompt(
            prompt=body.prompt,
            input_source=body.input_source,
            prev_step_name=body.prev_step_name,
            sample_input=body.sample_input,
            user_id=user.user_id,
        )
    except TrialSpendBlockedError:
        # Let the AppError handler answer with the gate's own status and
        # message; wrapping it in a 502 would report a trial limit as a
        # provider outage.
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to generate suggestion: {exc}")


class SuggestKbQueriesBase(BaseModel):
    title: str = Field(default="", max_length=500)
    description: str | None = Field(default=None, max_length=10_000)


class SuggestKbQueriesRequest(BaseModel):
    prompt: str
    task_name: str | None = None
    # The knowledge bases the task will read, so the queries target what
    # those bases actually cover. Client-supplied text bound for an LLM
    # prompt, so both the list and each string are capped.
    knowledge_bases: list[SuggestKbQueriesBase] = Field(default_factory=list, max_length=20)
    max_queries: int = 3


@router.post("/suggest-kb-queries")
@limiter.limit("10/minute")
async def suggest_kb_queries_endpoint(
    request: Request,
    body: SuggestKbQueriesRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """LLM-drafted retrieval queries for a task's knowledge-base grounding.

    Design-time only: the author edits and saves the result, so what a run
    retrieves is deterministic and reviewable in Test Step.
    """
    if not body.prompt.strip():
        raise HTTPException(status_code=400, detail="The task's instructions are required")
    from app.services.prompt_improvement_service import suggest_grounding_queries
    try:
        return await suggest_grounding_queries(
            prompt=body.prompt,
            task_name=body.task_name,
            knowledge_bases=[kb.model_dump() for kb in body.knowledge_bases],
            max_queries=body.max_queries,
            user_id=user.user_id,
        )
    except TrialSpendBlockedError:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to suggest queries: {exc}")


@router.get("/{workflow_id}/quality-status", response_model=None)
async def get_workflow_quality_status(
    workflow_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Return quality status for Quality Pulse card (mirrors extraction quality-status)."""
    import hashlib
    import datetime as _dt
    from app.models.verification import VerifiedItemMetadata
    from app.services.quality_service import get_latest_validation

    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")

    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == "workflow",
        VerifiedItemMetadata.item_id == workflow_id,
    )
    latest = await get_latest_validation("workflow", workflow_id)

    if not latest and not meta:
        return {
            "status": "unvalidated", "score": None, "tier": None,
            "config_changed": False, "stale": False, "last_validated_at": None,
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

    measured_meta = meta is not None and meta.quality_score is not None
    score = meta.quality_score if meta is not None and measured_meta else latest.get("score") if latest else None
    if meta is not None and measured_meta:
        tier = meta.quality_tier
    else:
        # A saved run can precede catalog metadata. Interpret it with the same
        # configured thresholds rather than presenting a missing tier as poor.
        from app.models.system_config import SystemConfig
        from app.services.quality_service import compute_quality_tier
        config = await SystemConfig.get_config()
        tier = compute_quality_tier(score, config.get_quality_config())
    last_at = (meta.last_validated_at.isoformat() if meta and meta.last_validated_at else
               latest.get("created_at") if latest else None)

    # Check if workflow steps changed since last validation
    config_changed = False
    if latest:
        last_config = latest.get("extraction_config", {})
        current_steps = [{"name": s.get("name", ""), "tasks": s.get("tasks", [])} for s in (dict(wf).get("steps_expanded", []) if isinstance(wf, dict) else [])]
        current_config: object
        if not current_steps:
            # Fallback: hash validation_plan + step IDs
            current_config = {"validation_plan": wf.validation_plan if hasattr(wf, "validation_plan") else [], "steps": [str(s) for s in (wf.steps if hasattr(wf, "steps") else [])]}
        else:
            current_config = current_steps
        current_hash = hashlib.sha256(json.dumps(current_config, sort_keys=True, default=str).encode()).hexdigest()
        last_hash = hashlib.sha256(json.dumps(last_config, sort_keys=True, default=str).encode()).hexdigest()
        config_changed = current_hash != last_hash

    # Check staleness (>14 days)
    stale = False
    now_utc = _dt.datetime.now(_dt.timezone.utc)
    if meta and meta.last_validated_at:
        lv = meta.last_validated_at
        if lv.tzinfo is None:
            lv = lv.replace(tzinfo=_dt.timezone.utc)
        stale = (now_utc - lv).days > 14
    elif latest and latest.get("created_at"):
        from dateutil.parser import isoparse
        created = isoparse(latest["created_at"])
        if created.tzinfo is None:
            created = created.replace(tzinfo=_dt.timezone.utc)
        stale = (now_utc - created).days > 14

    from app.services.quality_service import item_validation_drift

    drift = await item_validation_drift("workflow", latest, user_id=user.user_id, item=wf)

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


@router.get("/{workflow_id}/validation-plan", response_model=ValidationPlanResponse)
async def get_validation_plan(workflow_id: str, user: User = Depends(get_current_user)) -> ValidationPlanResponse:
    try:
        plan_info = await svc.get_validation_plan(workflow_id, user=user)
        return ValidationPlanResponse(**plan_info)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/{workflow_id}/validation-plan", response_model=ValidationPlanResponse)
async def update_validation_plan(
    workflow_id: str, req: UpdateValidationPlanRequest, user: User = Depends(get_current_user),
) -> ValidationPlanResponse:
    try:
        checks = await svc.update_validation_plan(workflow_id, [c.model_dump() for c in req.checks], user=user)
        return ValidationPlanResponse.model_validate({"checks": checks})
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{workflow_id}/validation-plan/generate", response_model=ValidationPlanResponse)
@limiter.limit("5/minute")
async def generate_validation_plan(request: Request, workflow_id: str, user: User = Depends(get_current_user)) -> ValidationPlanResponse:
    try:
        checks = await svc.generate_validation_plan(workflow_id, user=user)
        return ValidationPlanResponse.model_validate({"checks": checks})
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{workflow_id}/validation-report", response_model=None)
async def download_validation_report(
    workflow_id: str,
    format: str = Query("md"),
    user: User = Depends(get_current_user),
) -> Response:
    """Download the latest validation run as a report file (Markdown or JSON)."""
    fmt = (format or "md").lower()
    if fmt not in ("md", "json"):
        raise HTTPException(status_code=400, detail="format must be 'md' or 'json'")
    try:
        filename, content, media_type = await svc.build_validation_report(
            workflow_id, fmt, user=user,
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": content_disposition(filename)},
    )


@router.get("/{workflow_id}/validation-inputs", response_model=ValidationInputsResponse)
async def get_validation_inputs(workflow_id: str, user: User = Depends(get_current_user)) -> ValidationInputsResponse:
    try:
        inputs = await svc.get_validation_inputs(workflow_id, user=user)
        doc_uuids = [doc_uuid for inp in inputs if isinstance(doc_uuid := inp.get("document_uuid"), str) and doc_uuid]
        exists_map = await _check_validation_input_documents_exist(doc_uuids)
        for inp in inputs:
            if inp.get("document_uuid"):
                inp["document_exists"] = exists_map.get(inp["document_uuid"], False)
        return ValidationInputsResponse.model_validate({"inputs": inputs})
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/{workflow_id}/validation-inputs", response_model=ValidationInputsResponse)
async def update_validation_inputs(
    workflow_id: str, req: UpdateValidationInputsRequest, user: User = Depends(get_current_user),
) -> ValidationInputsResponse:
    try:
        inputs = await svc.update_validation_inputs(workflow_id, [i.model_dump() for i in req.inputs], user=user)
        return ValidationInputsResponse.model_validate({"inputs": inputs})
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{workflow_id}/create-temp-documents", response_model=None)
async def create_temp_documents(
    workflow_id: str, req: CreateTempDocumentsRequest, user: User = Depends(get_current_user),
) -> dict[str, object]:
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    uuids = await svc.create_temp_documents_from_text(req.texts, user.user_id)
    return {"document_uuids": uuids}


@router.post("/{workflow_id}/validate", response_model=ValidateWorkflowResponse)
async def validate_workflow(workflow_id: str, user: User = Depends(get_current_user)) -> ValidateWorkflowResponse:
    try:
        result = await svc.validate_workflow(workflow_id, user=user)
        return ValidateWorkflowResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{workflow_id}/save-expected-output", response_model=None)
async def save_expected_output(workflow_id: str, request: Request, user: User = Depends(get_current_user)) -> dict[str, object]:
    """Mark a completed workflow execution as expected output for validation."""
    body = await request.json()
    session_id = body.get("session_id")
    label = body.get("label")
    if not session_id:
        raise HTTPException(status_code=400, detail="session_id is required")
    try:
        result = await svc.save_expected_output(workflow_id, session_id, user, label=label)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{workflow_id}/expected-outputs", response_model=None)
async def get_expected_outputs(workflow_id: str, user: User = Depends(get_current_user)) -> dict[str, object]:
    """List stored expected outputs for a workflow."""
    try:
        outputs = await svc.get_expected_outputs(workflow_id, user)
        return {"expected_outputs": outputs}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete("/{workflow_id}/expected-outputs/{expected_id}", response_model=None)
async def delete_expected_output(
    workflow_id: str, expected_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Remove a stored expected output."""
    ok = await svc.delete_expected_output(workflow_id, expected_id, user)
    if not ok:
        raise HTTPException(status_code=404, detail="Expected output not found")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Test-case generator — proposes expected_output entries without manual saves.
# Removes the "No test inputs available" gate that blocks the optimizer for
# any workflow whose user hasn't yet manually marked a run as expected.
# ---------------------------------------------------------------------------


class TestCaseProposeRequest(BaseModel):
    limit: int = 5


class TestCaseAcceptRequest(BaseModel):
    session_ids: list[str]
    label_overrides: dict[str, str] | None = None


@router.post("/{workflow_id}/test-cases/propose", response_model=None)
@limiter.limit("10/minute")
async def propose_test_cases(
    request: Request,
    workflow_id: str,
    body: TestCaseProposeRequest | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Scan recent runs and return scored candidate test cases for review."""
    from app.services import workflow_test_case_generator as tcg

    limit = max(1, min(20, (body.limit if body else 5)))
    try:
        return await tcg.propose_from_history(workflow_id, user, limit=limit)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/{workflow_id}/test-cases/synthesize", response_model=None)
@limiter.limit("5/minute")
async def synthesize_test_case(
    request: Request,
    workflow_id: str,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Synthesize a candidate input document for a workflow with no history."""
    from app.services import workflow_test_case_generator as tcg

    try:
        return await tcg.synthesize_seed_input(workflow_id, user)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{workflow_id}/test-cases/accept", response_model=None)
async def accept_test_cases(
    workflow_id: str,
    body: TestCaseAcceptRequest,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Persist accepted proposals as expected_output entries."""
    from app.services import workflow_test_case_generator as tcg

    if not body.session_ids:
        raise HTTPException(status_code=400, detail="session_ids is required")
    try:
        return await tcg.accept_proposals(
            workflow_id, user, body.session_ids,
            label_overrides=body.label_overrides,
        )
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# ---------------------------------------------------------------------------
# External API integration endpoints (x-api-key auth)
# ---------------------------------------------------------------------------


@router.post("/run-integrated", response_model=None)
@limiter.limit("10/minute")
async def run_workflow_integrated(
    request: Request,
    workflow_id: str = Form(...),
    files: list[UploadFile] = File(default=[]),
    user: User = Depends(get_api_key_user),
) -> dict[str, object]:
    """Run a workflow via external API with file uploads."""
    import uuid as _uuid
    from pathlib import Path
    from app.config import Settings
    from app.models.document import SmartDocument
    from app.tasks.upload_tasks import dispatch_upload_tasks
    from app.models.activity import ActivityType
    from app.services import activity_service

    settings = Settings()
    doc_uuids: list[str] = []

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
            folder="0",
        )
        await doc.insert()

        task_id = dispatch_upload_tasks(
            document_uuid=uid, extension=ext, document_path=str(file_path),
            user_id=user.user_id,
        )
        await record_extraction_dispatch(doc, task_id)
        doc_uuids.append(uid)

    if not doc_uuids:
        raise HTTPException(status_code=400, detail="No files provided")

    # Create activity
    activity = await activity_service.activity_start(
        type=ActivityType.WORKFLOW_RUN,
        title=f"API Workflow {workflow_id}",
        user_id=user.user_id,
        workflow=PydanticObjectId(workflow_id),
    )
    if activity.id is None:
        raise RuntimeError("Workflow activity was not persisted")

    try:
        # The activity id ties the run's token and model usage to its
        # activity row, as the interactive run does; without it the API run's
        # usage was metered against nothing and its row stayed "running".
        session_id = await svc.run_workflow(
            workflow_id, doc_uuids, user.user_id,
            activity_id=str(activity.id),
            user=user,
        )
        activity.workflow_session_id = session_id
        await activity.save()
        return {
            "status": "queued",
            "activity_id": str(activity.id),
            "session_id": session_id,
        }
    except ValueError as e:
        from app.models.activity import ActivityStatus
        await activity_service.activity_finish(activity.id, ActivityStatus.FAILED, error=str(e))
        raise HTTPException(
            status_code=403 if isinstance(e, FixedDocumentAccessError) else 404, detail=str(e),
        )


# ---------------------------------------------------------------------------
# Workflow Autovalidate (optimizer)
#
# Mirrors KB / extraction autovalidate routes: queue, poll, cancel, apply,
# revert. The same shared frontend components consume these responses, so
# the field names mirror the KB optimization run serializer where possible.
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


def _serialize_workflow_optimization_run(run: WorkflowOptimizationRun) -> dict:
    return {
        "uuid": run.uuid,
        "workflow_id": run.workflow_id,
        "status": run.status,
        "phase": run.phase,
        "progress_message": run.progress_message,
        "current_trial_index": run.current_trial_index,
        "total_trials_planned": run.total_trials_planned,
        "best_score_so_far": run.best_score_so_far,
        "best_config_so_far": run.best_config_so_far,
        "token_budget": run.token_budget,
        "tokens_used": run.tokens_used,
        "baseline_no_workflow_score": run.baseline_no_workflow_score,
        "baseline_default_score": run.baseline_default_score,
        "optimized_score": run.optimized_score,
        "judge_variance": run.judge_variance,
        "judge_score_se": run.judge_score_se,
        "judge_model": run.judge_model,
        "winner_selection_reason": run.winner_selection_reason,
        "tied_with_baseline": run.tied_with_baseline,
        "best_config": run.best_config,
        "best_per_step_config": run.best_per_step_config,
        "step_breakdown": run.step_breakdown,
        "removed_steps": run.removed_steps,
        "trials": run.trials,
        "suggestions": run.suggestions,
        "previous_override": run.previous_override,
        "apply_preview": getattr(run, "apply_preview", None),
        "options": run.options,
        "error_message": run.error_message,
        "started_at": _iso_utc(run.started_at),
        "completed_at": _iso_utc(run.completed_at),
        "elapsed_seconds": _elapsed_seconds(run.started_at, run.completed_at),
        "cancel_requested": run.cancel_requested,
    }


def _summarise_workflow_optimization_run(run: WorkflowOptimizationRun) -> dict:
    return {
        "uuid": run.uuid,
        "workflow_id": run.workflow_id,
        "status": run.status,
        "started_at": _iso_utc(run.started_at),
        "completed_at": _iso_utc(run.completed_at),
        "token_budget": run.token_budget,
        "tokens_used": run.tokens_used,
        "baseline_no_workflow_score": run.baseline_no_workflow_score,
        "baseline_default_score": run.baseline_default_score,
        "optimized_score": run.optimized_score,
        "judge_model": run.judge_model,
        "num_trials": len(run.trials or []),
        "best_config": run.best_config,
        "options": run.options,
        "error_message": run.error_message,
    }


@router.post("/{workflow_id}/optimize", response_model=None)
@limiter.limit("5/minute")
async def start_workflow_optimization(
    workflow_id: str, request: Request, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Kick off a Workflow Autovalidate optimization run.

    Body (all optional):
      - token_budget: int — 0 (default) uses ``max_candidates`` as the cap.
      - max_candidates: int (default 10)
      - apply_on_finish: bool (default false)
      - include_judge: bool (default true — workflow scoring is judge-based)
    """
    wf = await get_authorized_workflow(workflow_id, user, validate=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")

    body: dict = {}
    try:
        body = await request.json()
    except Exception:
        body = {}

    # Starting a run only needs validate rights (an examiner grading a
    # submission), but applying the winner rewrites the workflow's config —
    # that stays with whoever may edit the workflow.
    apply_on_finish = bool(body.get("apply_on_finish", False))
    if apply_on_finish and not await get_authorized_workflow(workflow_id, user, manage=True):
        raise HTTPException(
            status_code=403,
            detail=(
                "Only the workflow owner or a team admin can apply optimized "
                "settings. Start the run without apply_on_finish to score it."
            ),
        )

    try:
        token_budget = int(body.get("token_budget", 0))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="token_budget must be an integer")

    try:
        max_candidates = int(body.get("max_candidates", 10))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="max_candidates must be an integer")
    if max_candidates < 1 or max_candidates > 50:
        raise HTTPException(status_code=400, detail="max_candidates must be in [1, 50]")

    include_judge = bool(body.get("include_judge", True))

    # Fail fast on missing preconditions so the user gets an immediate,
    # actionable 400 instead of a queued run that dies in the worker (and no
    # governance slot / failed run doc is spent on a doomed optimization). The
    # worker keeps the same guards as a safety net.
    if not wf.validation_plan:
        raise HTTPException(
            status_code=400,
            detail=(
                "Workflow has no validation plan. Generate or add checks first "
                "(Validate tab → Generate plan)."
            ),
        )
    from app.services.workflow_optimizer import _resolve_test_inputs, no_test_inputs_message
    unreadable: list[dict] = []
    if not await _resolve_test_inputs(wf, unreadable):
        raise HTTPException(
            status_code=400, detail=no_test_inputs_message(len(unreadable)),
        )

    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    from app.services.workflow_optimizer import reap_stale_runs

    # Recover any orphaned run first so a dead worker's "running" doc can't
    # permanently block new runs via the active check below — the sweep the
    # extraction start path already does.
    await reap_stale_runs(workflow_id)

    active = await WorkflowOptimizationRun.find_one(
        WorkflowOptimizationRun.workflow_id == workflow_id,
        {"status": {"$in": ["queued", "running"]}},
    )
    if active:
        raise HTTPException(
            status_code=409,
            detail=f"Optimization already in progress for this workflow (run {active.uuid})",
        )

    # Cross-resource cost governance: per-user concurrency cap + audit trail.
    from app.services import optimization_governance
    await optimization_governance.enforce_and_record_start(
        user,
        resource_type="workflow",
        resource_id=workflow_id,
        resource_name=getattr(wf, "name", None),
        team_id=getattr(wf, "team_id", None),
        token_budget=token_budget,
    )

    # Dispatch through the service (this branch's extraction of main's inline
    # block); the reap-on-start and celery_task_id capture that main added to
    # its inline version live inside start_workflow_optimization here.
    from app.services.optimization_actions import (
        OptimizationActionError,
        start_workflow_optimization as _start,
    )
    try:
        run = await _start(
            workflow_id, user.user_id,
            token_budget=token_budget,
            apply_on_finish=apply_on_finish,
            max_candidates=max_candidates,
            include_judge=include_judge,
        )
    except OptimizationActionError as e:
        raise HTTPException(
            status_code=409 if e.code == "active_run" else 400,
            detail=e.message,
        )
    return {"run_uuid": run.uuid, "status": "queued"}


@router.get("/{workflow_id}/optimize/active", response_model=None)
async def get_active_workflow_optimization(
    workflow_id: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    from app.services import workflow_optimizer as _workflow_optimizer
    run = await WorkflowOptimizationRun.find_one(
        WorkflowOptimizationRun.workflow_id == workflow_id,
        {"status": {"$in": ["queued", "running"]}},
    )
    # Self-heal an orphaned run on read; if reaped it's no longer active, so
    # the spinner stops on the next poll instead of at the next start attempt
    # or janitor pass (#835).
    run = await _workflow_optimizer.reap_one(run)
    if run is not None and run.status not in ("queued", "running"):
        run = None
    return {"run": _serialize_workflow_optimization_run(run) if run else None}


@router.get("/{workflow_id}/optimize", response_model=None)
async def list_workflow_optimization_history(
    workflow_id: str,
    limit: int = Query(20, ge=1, le=100),
    skip: int = Query(0, ge=0),
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """List past optimization runs for this workflow, newest first."""
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    runs = await (
        WorkflowOptimizationRun.find(WorkflowOptimizationRun.workflow_id == workflow_id)
        .sort("-started_at")
        .skip(skip)
        .limit(limit)
        .to_list()
    )
    return {
        "items": [_summarise_workflow_optimization_run(r) for r in runs],
        "skip": skip,
        "limit": limit,
        "count": len(runs),
    }


@router.get("/{workflow_id}/optimize/{run_uuid}", response_model=None)
async def get_workflow_optimization(
    workflow_id: str, run_uuid: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Full state of one optimization run (UI polls this while status=running)."""
    wf = await get_authorized_workflow(workflow_id, user)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    run = await WorkflowOptimizationRun.find_one(
        WorkflowOptimizationRun.uuid == run_uuid,
        WorkflowOptimizationRun.workflow_id == workflow_id,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    # Self-heal a forever-"Running…" run the next time it's polled.
    from app.services import workflow_optimizer as _workflow_optimizer
    run = await _workflow_optimizer.reap_one(run)
    return _serialize_workflow_optimization_run(run)


@router.post("/{workflow_id}/optimize/{run_uuid}/cancel", response_model=None)
async def cancel_workflow_optimization(
    workflow_id: str, run_uuid: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Request cancellation. The worker checks this flag between trials."""
    wf = await get_authorized_workflow(workflow_id, user, validate=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    run = await WorkflowOptimizationRun.find_one(
        WorkflowOptimizationRun.uuid == run_uuid,
        WorkflowOptimizationRun.workflow_id == workflow_id,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")
    # A reviewer with validate access may stop their own run, not the owner's.
    if run.user_id != user.user_id and not await get_authorized_workflow(workflow_id, user, manage=True):
        raise HTTPException(status_code=403, detail="You can only cancel optimization runs you started")
    if run.status not in ("queued", "running"):
        return {"ok": True, "status": run.status, "note": "not running"}
    run.cancel_requested = True
    await run.save()
    return {"ok": True, "status": "cancel_requested"}


class ApplyWorkflowOptimizationRequest(BaseModel):
    """Phase 3: optional per-step subset apply.

    When ``step_ids`` is provided, only the listed steps' overrides are
    promoted to the live config — useful when a user wants to ship the
    one or two clearly-winning step changes without bundling in less
    confident ones. ``None`` (the default) preserves the legacy
    apply-whole-config behavior.
    """
    step_ids: list[str] | None = None
    # Override the tied-with-baseline gate. Use when the caller has reviewed
    # the data and still wants the tied config applied.
    force: bool = False


@router.post("/{workflow_id}/optimize/{run_uuid}/apply", response_model=None)
async def apply_workflow_optimization(
    workflow_id: str,
    run_uuid: str,
    req: ApplyWorkflowOptimizationRequest | None = None,
    user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Apply a completed run's best config to ``Workflow.config_override``.

    Optional body: ``{"step_ids": ["step-uuid-1", "step-uuid-2"]}`` to
    promote only those step overrides (Phase 3 per-step apply). Omitting
    the body — or sending ``{}`` — applies all winning step overrides,
    matching the legacy behavior.
    """
    wf = await get_authorized_workflow(workflow_id, user, manage=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    run = await WorkflowOptimizationRun.find_one(
        WorkflowOptimizationRun.uuid == run_uuid,
        WorkflowOptimizationRun.workflow_id == workflow_id,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")

    from app.services.optimization_actions import (
        OptimizationActionError,
        apply_workflow_optimization as _apply,
    )
    try:
        return await _apply(
            wf, run, user.user_id,
            step_ids=req.step_ids if req else None,
            force=bool(req and req.force),
        )
    except OptimizationActionError as e:
        if e.code == "tied_with_baseline":
            raise HTTPException(
                status_code=409,
                detail={"code": e.code, "message": e.message},
            )
        raise HTTPException(status_code=400, detail=e.message)


@router.post("/{workflow_id}/optimize/{run_uuid}/revert", response_model=None)
async def revert_workflow_optimization(
    workflow_id: str, run_uuid: str, user: User = Depends(get_current_user),
) -> dict[str, object]:
    """Restore the config_override that was in effect before this run applied."""
    import datetime as _dt
    from app.models.workflow import Workflow

    wf = await get_authorized_workflow(workflow_id, user, manage=True)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")
    from app.models.workflow_optimization_run import WorkflowOptimizationRun
    run = await WorkflowOptimizationRun.find_one(
        WorkflowOptimizationRun.uuid == run_uuid,
        WorkflowOptimizationRun.workflow_id == workflow_id,
    )
    if not run:
        raise HTTPException(status_code=404, detail="Optimization run not found")

    if (wf.config_override or {}).get("from_run_uuid") != run_uuid:
        if wf.config_override == run.previous_override:
            return {"ok": True, "reverted_to": wf.config_override}
        raise HTTPException(status_code=409, detail="A different configuration is now active. Refresh before reverting it.")
    reverted_at = _dt.datetime.now(tz=_dt.timezone.utc) if run.previous_override else None
    result = await Workflow.get_motor_collection().update_one(
        {"_id": wf.id, "config_override": wf.config_override},
        {"$set": {"config_override": run.previous_override, "config_override_set_at": reverted_at}},
    )
    if result.modified_count != 1:
        raise HTTPException(status_code=409, detail="The configuration changed during this request. Refresh before reverting it.")
    return {"ok": True, "reverted_to": run.previous_override}
