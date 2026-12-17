"""The ``edit_spreadsheet`` chat tool: change a workbook in Files and save the result (#1294).

Feedback: "I wish the tool had a way to create or directly modify the
spreadsheets rather than having to introduce coding myself." Asked to add a
Total column, chat gave a formula or VBA for the person to apply in Excel.

The tool applies a fixed set of operations (``spreadsheet_edits``) to a copy
of the stored .xlsx and saves the result through the same path as "Upload new
version" (``file_service.upload_document``), so the original stays as the
previous version, or as a new file beside it. Nothing is saved before the
user approves the card, and what the card shows is what is saved: the row
read as the header and its column names, each change in words with the number
of cells it writes, the cells that need a look, and the existing formulas
Vandalizer will read differently from the saved copy. Every changed cell can
be listed from the card (``edit_changes``, behind a route).

The workbook is opened in a child process with a time limit
(``spreadsheet_edit_worker``), a few at a time.

Who may do what follows the rules already in force:

* reading: the chat's rule for a library document (``_may_read``, as
  ``query_table`` and ``get_document_text`` apply it) and the Files rule
  (``access_control.get_authorized_document``);
* a new version: what "Upload new version" requires, manage access to the
  document. Someone who can only read it gets a new file of their own instead;
* a new file: beside the original when the person may add files to that
  folder, else in their own root folder. ``upload_document`` sets its owner
  and team as for any upload, and it takes the original's classification,
  retention hold and scheduled deletion, as a duplicate does.

A file attached to the chat itself (not from Files) is kept as text only, so
there is no workbook to edit: the tool says so.
"""

from __future__ import annotations

import base64
import hashlib
import logging
from types import SimpleNamespace
from typing import Any, Literal, Optional

from pydantic_ai.tools import RunContext

from app.services import spreadsheet_edit_worker as worker
from app.services import spreadsheet_edits as se
from app.services.chat_deps import AgenticChatDeps
from app.services.spreadsheet_edits import SheetEdit

logger = logging.getLogger(__name__)

TOOL_NAME = "edit_spreadsheet"
NO_ACCESS = "You do not have access to this document."
MAX_CELLS_PREVIEWED = 20
MAX_CELLS_LISTED = 100
MAX_ATTENTION_SHOWN = 20
MAX_DIFFERENCES_SHOWN = 20
MAX_COLUMNS_SHOWN = 40
MAX_VERSION_CHAIN = 50
MAX_COPY_NAMES = 20
FALLBACK_NAME = "spreadsheet.xlsx"
_CELL_CHARS = 60

_ATTACHED_ONLY_HINT = (
    "Ask the user to add the workbook to their Files (Files, then Upload) and attach it from there; chat can "
    "edit it then. You may offer to build a new spreadsheet from its rows with save_to_folder instead, saying "
    "that the original's formatting and other sheets will not carry over. Do not present code or formulas as "
    "if they had been applied."
)


def _clipped(cells: list[dict], most: int) -> list[dict]:
    """The first *most* cells as the card holds them: a cut is marked ("… (N more
    characters)") and flagged ``clipped``, so the card offers the full text."""
    out = []
    for cell in cells[:most]:
        before, cut_before = se.clip_shown(str(cell.get("before", "")), _CELL_CHARS)
        after, cut_after = se.clip_shown(str(cell.get("after", "")), _CELL_CHARS)
        out.append({**cell, "before": before, "after": after,
                    **({"clipped": True} if cut_before or cut_after or cell.get("clipped") else {})})
    return out


def _xlsx_name(title: str) -> str:
    title = (title or "").strip() or FALLBACK_NAME
    return title if title.lower().endswith(".xlsx") else f"{title}.xlsx"


def _upload_name(title: str) -> str:
    """A filename the upload path accepts for a file titled *title*.

    The upload path tidies names to ASCII (``secure_filename``): a title such
    as "预算.xlsx" comes out as "xlsx", which it then refuses. That used to
    surface only after the user had approved the edit.
    """
    from werkzeug.utils import secure_filename

    from app.utils.file_validation import is_allowed_file

    name = _xlsx_name(title)
    safe = secure_filename(name)
    return name if is_allowed_file(safe) and safe.lower() != ".xlsx" and safe[: -len(".xlsx")].strip("._-") else FALLBACK_NAME


async def _resolve_document(context: Any, document: str | None, *, allow_superseded: bool = False) -> tuple[Any, dict | None]:
    """The library workbook asked for, once this chat may read it, or an error envelope."""
    from app.models.document import SmartDocument
    from app.services import access_control
    from app.services import spreadsheet_tables as st
    from app.services.chat_table_tool import MAX_DOCUMENTS, _document_extension, is_spreadsheet_document, is_spreadsheet_name
    from app.services.chat_tools import _err, _may_read

    deps = context.deps
    wanted = (document or "").strip()
    attached = [name for name in (getattr(deps, "attachment_names", None) or []) if is_spreadsheet_name(name)]
    context_uuids = list(dict.fromkeys(getattr(deps, "context_document_uuids", None) or []))[:MAX_DOCUMENTS]
    doc = None
    if wanted:
        doc = await SmartDocument.find_one(SmartDocument.uuid == wanted)
        if doc is None and context_uuids:
            # The model named the file instead of its uuid: only among the
            # documents attached to this conversation.
            docs = await SmartDocument.find({"uuid": {"$in": context_uuids}}).to_list()
            titled = [d for d in docs if st.norm(d.title or "") == st.norm(wanted)]
            if len(titled) > 1:
                return None, _err(
                    f"{len(titled)} documents attached to this chat are titled “{wanted}”.",
                    hint="Pass the uuid of the one meant: " + "; ".join(d.uuid for d in titled[:5]),
                )
            doc = titled[0] if titled else None
        if doc is None:
            if any(st.norm(name) == st.norm(wanted) for name in attached):
                return None, _err(
                    f"“{wanted}” was attached to this chat as text only: the workbook file itself was not kept, "
                    "so there is nothing to edit.", hint=_ATTACHED_ONLY_HINT,
                )
            return None, _err(
                f"No spreadsheet “{wanted}” is in the library under that uuid or attached from Files.",
                hint="Pass the uuid of an .xlsx document in the user's Files.",
            )
    else:
        docs = await SmartDocument.find({"uuid": {"$in": context_uuids}}).to_list() if context_uuids else []
        sheets = [d for d in docs if is_spreadsheet_document(d)]
        if len(sheets) != 1 or attached:
            if not sheets and attached:
                return None, _err(
                    f"“{attached[0]}” was attached to this chat as text only: the workbook file itself was not "
                    "kept, so there is nothing to edit.", hint=_ATTACHED_ONLY_HINT,
                )
            names = [f"{d.title} (uuid: {d.uuid})" for d in sheets]
            return None, _err(
                "Say which spreadsheet to edit." if names else "No spreadsheet from the user's Files is attached to this chat.",
                hint=("Pass document: " + "; ".join(names[:10]) if names
                      else "Pass the uuid of an .xlsx document in the user's Files."),
            )
        doc = sheets[0]
    if not _may_read(doc, deps) or getattr(doc, "soft_deleted", False) or not await access_control.get_authorized_document(
        doc.uuid, deps.user, team_access=deps.team_access,
    ):
        return None, {"error": NO_ACCESS}
    name = doc.title or doc.uuid
    extension = _document_extension(doc) if is_spreadsheet_document(doc) else ""
    if extension != "xlsx":
        if extension == "xlsm":
            return None, _err(f"“{name}” is a workbook with macros (.xlsm), which chat does not edit.",
                              hint="Tell the user chat edits .xlsx workbooks only.")
        if extension:
            return None, _err(
                f"“{name}” is a .{extension} file. Chat edits Excel workbooks (.xlsx) only.",
                hint="Ask the user to save it as an Excel Workbook (.xlsx) and upload that. query_table still "
                     "computes over it as it is.",
            )
        return None, _err(f"“{name}” is not a spreadsheet.", hint="Pass the uuid of an .xlsx document in the user's Files.")
    if getattr(doc, "superseded_by", None) and not allow_superseded:
        latest = doc
        for _ in range(MAX_VERSION_CHAIN):
            newer = await SmartDocument.find_one(SmartDocument.uuid == latest.superseded_by) if latest.superseded_by else None
            if newer is None or getattr(newer, "soft_deleted", False):
                break
            latest = newer
        shown = f" Pass document: {latest.uuid}" if latest is not doc and _may_read(latest, deps) else ""
        return None, _err(
            f"“{name}” has a newer version (this is version {doc.version_number or 1}); edits are made to the "
            "latest version.", hint=f"Edit the latest version instead.{shown}",
        )
    return doc, None


async def _destination(context: Any, doc: Any, save_as: str) -> dict[str, Any]:
    """Where the edited workbook goes, by the access the user has."""
    from app.services import access_control

    deps = context.deps
    version = (doc.version_number or 1) + 1
    filename = _upload_name(doc.title or "")
    may_manage = await access_control.get_authorized_document(
        doc.uuid, deps.user, manage=True, team_access=deps.team_access,
    )
    if save_as == "new_version" and may_manage:
        return {
            "save_as": "new_version", "folder": None, "label": "Save new version", "filename": filename,
            "said": f"save it as version {version}. Version {version - 1}, the file as it is now, stays in the "
                    "file's version history",
        }
    folder = None
    where = "the user's root folder"
    if doc.folder and doc.folder != "0":
        found = await access_control.get_authorized_folder(
            doc.folder, deps.user, team_access=deps.team_access, contribute=True,
        )
        if found:
            folder, where = found.uuid, f"the folder “{found.title}”, beside the original"
    why = "" if save_as == "new_file" else " (the user can open this file but not replace it, so no new version is made)"
    stem = filename[: -len(".xlsx")]
    return {
        "save_as": "new_file", "folder": folder, "label": "Save as new file", "filename": filename,
        "said": f"save it as a new file named “{stem}-edited.xlsx” in {where}{why}. The original file is not changed",
    }


async def _expected_headers(context: Any, doc: Any) -> dict[str, list[str]]:
    """Each sheet's column names as the app's own reading of the file has them."""
    from app.services.chat_table_tool import document_tables

    if not (getattr(doc, "raw_text", "") or "").strip():
        return {}
    try:
        found: dict[str, list[str]] = {}
        for table in await document_tables(context.deps, doc):
            found.setdefault(table.sheet, list(table.columns))  # a sheet's first table is the one edited
        return found
    except Exception:
        logger.warning("edit_spreadsheet could not read the tables of %s", doc.uuid, exc_info=True)
        return {}


def _too_large(size: int) -> dict[str, Any]:
    from app.services.chat_tools import _err

    return _err(
        f"This workbook is {size / (1024 * 1024):.1f} MB; chat edits workbooks up to "
        f"{se.MAX_FILE_BYTES // (1024 * 1024)} MB.",
        hint="Tell the user the file is too large for chat to edit. Nothing was changed.",
    )


async def _read_workbook(doc: Any) -> tuple[bytes | None, dict[str, Any] | None]:
    """The stored workbook's bytes, or an error, never reading more than the limit.

    Uploads may be far larger than chat edits (hundreds of MB): the size is
    asked of the store first, so a large file is refused before it is read
    into this process, let alone copied to the child.
    """
    from app.dependencies import get_settings
    from app.services.chat_tools import _err
    from app.services.storage import get_storage

    storage = get_storage(get_settings())
    path = str(doc.path or doc.downloadpath)
    unreadable = _err(f"The stored file of “{doc.title or doc.uuid}” could not be read.",
                      hint="Tell the user the file could not be opened for editing. Nothing was changed.")
    try:
        size = await storage.size(path) if hasattr(storage, "size") else None
    except Exception:
        logger.warning("edit_spreadsheet could not size the stored file of %s", doc.uuid, exc_info=True)
        return None, unreadable
    if size is not None and size > se.MAX_FILE_BYTES:
        return None, _too_large(size)
    try:
        data = await storage.read(path)
    except Exception:
        logger.warning("edit_spreadsheet could not read the stored file of %s", doc.uuid, exc_info=True)
        return None, unreadable
    if len(data) > se.MAX_FILE_BYTES:
        return None, _too_large(len(data))
    return data, None


async def _run_edit(data: bytes, operations: list[SheetEdit], sheet: str | None, header_row: int | None,
                    expected_headers: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """The edit, made in a child process. ``error`` in the answer means it was not made."""
    if len(data) > se.MAX_FILE_BYTES:  # never copied to the child
        return dict(_too_large(len(data)))
    return await worker.run({
        "task": "edit", "data": base64.b64encode(data).decode("ascii"),
        "operations": [op.model_dump(exclude_none=True) for op in operations],
        "sheet": sheet, "header_row": header_row, "expected_headers": expected_headers or {},
    })


async def _formula_check(data: bytes, result: dict[str, Any]) -> dict[str, Any]:
    """Which existing formulas Vandalizer will read differently from the edited copy."""
    before, after = int(result.get("formulas_before") or 0), int(result.get("formulas_after") or 0)
    if not before:
        return {"checked": True, "total": 0, "differences": []}
    if after > se.MAX_FORMULAS_CHECKED:
        return {"checked": False, "why": f"the edited workbook has {after:,} formulas, too many to check here"}
    answer = await worker.run({
        "task": "check", "original": base64.b64encode(data).decode("ascii"), "edited": result["data"],
        "sheet": result["sheet"], "touched": [cell["cell"] for cell in result["cells"]],
    }, worker.CHECK_TIMEOUT)
    if answer.get("error") or not answer.get("checked"):
        return {"checked": False, "why": "the check took too long" if answer.get("timed_out") else "the check could not be run"}
    return {"checked": True, "total": int(answer.get("total") or 0), "compared": int(answer.get("compared") or 0),
            "differences": list(answer.get("differences") or [])[:MAX_DIFFERENCES_SHOWN]}


def _formula_warnings(check: dict[str, Any]) -> list[str]:
    if not check.get("checked"):
        return [
            "Whether Vandalizer will read this workbook's existing formulas as it does now could not be checked "
            f"({check.get('why') or 'the check could not be run'}). Until the file is opened and re-saved in Excel, "
            "chat may read some of them differently from the edited copy."
        ]
    total = int(check.get("total") or 0)
    if not total:
        return []
    shown = "; ".join(
        f"{d['sheet']}!{d['cell']} {d['formula']} reads {d['before']} now and will read {d['after']}"
        for d in check["differences"][:5]
    )
    return [
        f"{total:,} existing formula{'s' if total != 1 else ''} will read differently in Vandalizer once this is "
        f"saved, until the file is opened and re-saved in Excel: {shown}"
        + (f"; and {total - 5:,} more" if total > 5 else "") + ". In Excel they calculate as before."
    ]


async def _already_saved(context: Any, doc: Any, destination: dict[str, Any], copy_name: str | None) -> dict[str, Any] | None:
    """The record a failed upload left behind, if it got as far as storing one."""
    from werkzeug.utils import secure_filename

    from app.models.document import SmartDocument

    try:
        if destination["save_as"] == "new_version":
            fresh = await SmartDocument.find_one(SmartDocument.uuid == doc.uuid)
            new_uuid = getattr(fresh, "superseded_by", None)
            return {"uuid": new_uuid, "version_number": (doc.version_number or 1) + 1, "unread": True} if new_uuid else None
        found = await SmartDocument.find_one({
            "title": secure_filename(copy_name or ""), "user_id": context.deps.user_id, "folder": destination["folder"] or "0",
            "superseded_by": None, "soft_deleted": {"$ne": True},
        })
        return {"uuid": found.uuid, "title": copy_name, "unread": True} if found else None
    except Exception:
        logger.warning("edit_spreadsheet could not tell whether %s was saved", doc.uuid, exc_info=True)
        return None


async def _save(context: Any, doc: Any, destination: dict[str, Any], data: bytes) -> dict[str, Any]:
    """Store *data* through the upload path; returns its result or an error envelope."""
    from werkzeug.utils import secure_filename

    from app.dependencies import get_settings
    from app.models.document import SmartDocument
    from app.services import file_service
    from app.services.chat_tools import _err

    deps = context.deps
    settings = get_settings()
    blob = base64.b64encode(data).decode("ascii")
    name = destination["filename"]
    copy_name: str | None = None
    try:
        if destination["save_as"] == "new_version":
            saved = dict(await file_service.upload_document(
                blob=blob, filename=name, raw_extension="xlsx", user=deps.user, settings=settings, replaces=doc,
            ))
            if saved.get("uuid") and doc.title and secure_filename(name) != doc.title:
                # The upload path tidies a filename ("FY26 Budget.xlsx" becomes
                # "FY26_Budget.xlsx"); a new version keeps the name it had.
                # One field only: the reader is already at work on this record.
                try:
                    await SmartDocument.get_motor_collection().update_one(
                        {"uuid": saved["uuid"]}, {"$set": {"title": doc.title}},
                    )
                except Exception:
                    logger.warning("Could not keep the title of %s on its new version", doc.uuid, exc_info=True)
            return saved
        stem = name[: -len(".xlsx")]
        for attempt in range(1, MAX_COPY_NAMES + 1):
            copy_name = f"{stem}-edited{'' if attempt == 1 else f'-{attempt}'}.xlsx"
            saved = dict(await file_service.upload_document(
                blob=blob, filename=copy_name, raw_extension="xlsx", user=deps.user, settings=settings,
                # As a duplicate does: the copy keeps the original's
                # classification, must not outlive its scheduled deletion,
                # and is held by a hold on it.
                folder=destination["folder"], copy_of=doc,
            ))
            if not saved.get("exists"):
                break
        else:
            return _err("An edited copy could not be saved: too many files there already have that name.",
                        hint="Ask the user to rename or remove earlier edited copies.")
        saved["title"] = secure_filename(copy_name or "") or copy_name
        return saved
    except ValueError as exc:
        return _err(f"The edited workbook was not saved: {exc}",
                    hint="Nothing was changed. Tell the user what went wrong; do not say it was saved.")
    except Exception:
        # upload_document stores the file and the record before it starts the
        # reading task: a failure after that leaves a saved file behind.
        logger.exception("edit_spreadsheet: saving the edit of %s failed", doc.uuid)
        left = await _already_saved(context, doc, destination, copy_name)
        if left is not None:
            return left
        return _err("The edited workbook was not saved because of an unexpected problem.",
                    hint="Nothing was changed. Tell the user the save failed; do not say it was saved.")


def _described(result: dict[str, Any], check: dict[str, Any], most_cells: int) -> dict[str, Any]:
    """What an edit does, as the card shows it and the model reads it."""
    changed = len(result["cells"])
    attention = list(result.get("attention") or [])
    flagged = sum(1 for cell in result["cells"] if cell.get("flag"))
    return {
        "sheet": result["sheet"],
        "header_row": result["header_row"],
        "columns": list(result.get("columns") or [])[:MAX_COLUMNS_SHOWN],
        "columns_omitted": max(0, len(result.get("columns") or []) - MAX_COLUMNS_SHOWN),
        "changes": result["summaries"],
        "operations": [{"summary": summary, "cells": count}
                       for summary, count in zip(result["summaries"], result.get("counts") or [])],
        "cells_changed": changed,
        # Cells that need a look come first, so they are among those shown.
        "cells": _clipped(result["cells"], most_cells),
        "cells_flagged": flagged,
        "attention": _clipped(attention, MAX_ATTENTION_SHOWN),
        "attention_total": len(attention) + int(result.get("attention_omitted") or 0),
        "notes": result.get("notes") or [],
        "warnings": [*(result.get("warnings") or []), *_formula_warnings(check)],
        "formula_differences": check.get("differences") or [],
        "formula_differences_total": int(check.get("total") or 0),
    }


async def _edit(
    context: RunContext[AgenticChatDeps], operations: list[SheetEdit], document: str | None, sheet: str | None,
    header_row: int | None, save_as: str, confirmed: bool,
) -> dict:
    from app.services.chat_tools import _armed_stash, _confirm_gate, _err

    if not operations:
        return _err("There are no operations to apply.", hint="Use any of: " + ", ".join(se.OPERATIONS) + ".")
    if len(operations) > se.MAX_OPERATIONS:
        return _err(f"One edit takes at most {se.MAX_OPERATIONS} operations; this has {len(operations)}.",
                    hint="Make the first ones now and the rest in a second edit of the new version.")
    doc, error = await _resolve_document(context, document)
    if error is not None or doc is None:
        return error or {"error": "The spreadsheet could not be found."}
    name = doc.title or doc.uuid
    destination = await _destination(context, doc, save_as)
    data, error = await _read_workbook(doc)
    if error is not None or data is None:
        return error or _err(f"The stored file of “{name}” could not be read.")
    expected = await _expected_headers(context, doc) if header_row is None else {}
    result = await _run_edit(data, operations, sheet, header_row, expected)
    if result.get("error"):
        return _err(str(result["error"]), hint=result.get("hint"))

    source = hashlib.sha256(data).hexdigest()
    key = {
        "document": doc.uuid, "sheet": result["sheet"], "header_row": result["header_row"],
        "save_as": destination["save_as"], "folder": destination["folder"],
        "operations": [op.model_dump(exclude_none=True, exclude_defaults=True) for op in operations],
    }
    stash = _armed_stash(context, TOOL_NAME, key)
    if confirmed and stash is not None and stash.get("source") not in (None, source):
        return _err(f"“{name}” changed after these edits were previewed, so they were not saved.",
                    hint="Call edit_spreadsheet again with confirmed=false to show the user a fresh preview.")
    # The comparison a preview of this exact edit already made is used again:
    # the file is the same (checked above), so the answer is too.
    reuse = stash is not None and stash.get("source") == source and isinstance(stash.get("formula_check"), dict)
    check = stash["formula_check"] if reuse and stash is not None else await _formula_check(data, result)
    described = _described(result, check, MAX_CELLS_PREVIEWED)
    changed = described["cells_changed"]
    cells_said = f"{changed:,} cell{'s' if changed != 1 else ''}"
    edit_request: dict[str, Any] = {"document_uuid": doc.uuid, "sheet": result["sheet"],
                                    "header_row": result["header_row"], "operations": key["operations"]}
    edit_request["signature"] = sign_edit_request(context.deps.user_id, edit_request)
    header_said = f"Row {result['header_row']} of sheet “{result['sheet']}” is read as the header"
    preview = {
        "action": TOOL_NAME,
        "preview": f"Change “{name}” and {destination['said']}. {header_said}. " + "; ".join(result["summaries"])
                   + f". {cells_said} change{'s' if changed == 1 else ''}.",
        "needs_confirmation": True,
        "approval_label": destination["label"],
        # The card lists the changes itself; this line says where the result goes.
        "destination": destination["said"][0].upper() + destination["said"][1:] + ".",
        "document_title": name,
        "source_document_uuid": doc.uuid,
        # What the card sends to list every changed cell (``edit_changes``):
        # this edit exactly, with the header row it was read with.
        "edit_request": edit_request,
        "saves_as": destination["save_as"],
        **described,
    }
    gate = await _confirm_gate(context, tool_name=TOOL_NAME, key=key, confirmed=confirmed, preview=preview,
                               stash={"source": source, "formula_check": check})
    if gate is not None:
        return gate

    saved = await _save(context, doc, destination, base64.b64decode(result["data"]))
    if saved.get("error") or not saved.get("uuid"):
        return saved if saved.get("error") else _err("The edited workbook was not saved.")
    new_version = destination["save_as"] == "new_version"
    title = name if new_version else str(saved.get("title") or name)
    version = saved.get("version_number") if new_version else None
    reading = (
        "It was saved, but Vandalizer could not start reading it: it may show as not read in Files, where Retry "
        f"starts the reading again. Tell the user that. Its document id is {saved['uuid']}."
        if saved.get("unread") else
        "Vandalizer is reading the new file now: for totals from it or further edits, use document "
        f"{saved['uuid']} once that finishes."
    )
    return {
        "status": "saved",
        "document_uuid": saved["uuid"],
        "title": title,
        "saved_as": destination["save_as"],
        "version_number": version,
        "previous_version_uuid": doc.uuid if new_version else None,
        "original_document_uuid": doc.uuid,
        **{**described, "cells": _clipped(result["cells"], MAX_CELLS_LISTED)},
        "cells_omitted": max(0, changed - MAX_CELLS_LISTED),
        "edit_request": edit_request,
        "reading_started": not saved.get("unread"),
        "message": (
            (f"Saved “{title}” as version {version}; the earlier version is kept in the file's version history. "
             if new_version else f"Saved the edited workbook as a new file, “{title}”; the original is unchanged. ")
            + f"{cells_said} changed. It is in Files now and can be opened or downloaded there. Formulas show their "
            f"results when the file is opened in Excel. {reading}"
        ),
    }


def _canonical(value: Any) -> Any:
    """*value* as JSON round-trips it through the browser: 2.0 and 2 are one number."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def sign_edit_request(user_id: str, request: dict[str, Any]) -> str:
    """A signature binding an ``edit_request`` to the user whose preview made it.

    The full list of an edit's cells (``edit_changes``) is made only for an
    edit a preview of this user produced, never for operations sent by hand.
    """
    import hmac
    import json

    from app.dependencies import get_settings

    secret = str(getattr(get_settings(), "jwt_secret_key", "") or "")
    body = {key: request.get(key) for key in ("document_uuid", "sheet", "header_row", "operations")}
    message = json.dumps({"user": user_id, "request": _canonical(body)}, sort_keys=True, separators=(",", ":"))
    return hmac.new(f"sheet-edit-changes:{secret}".encode(), message.encode(), hashlib.sha256).hexdigest()


async def edit_changes(user: Any, team_access: Any, request: dict[str, Any], signature: str) -> dict[str, Any]:
    """Every cell an edit changes, for the card's full list.

    The card holds the first cells only, so the chat's history stays small.
    This makes the same edit again on the same stored file, for the same
    person under the same reading rules, and saves nothing. Only an edit a
    preview of this user produced is made (``sign_edit_request``). An older
    version is allowed: after the save, the file the edit was made from is
    one. A document that does not exist and one the user may not read get
    the same answer.
    """
    import hmac

    from app.models.document import SmartDocument

    if not hmac.compare_digest(sign_edit_request(user.user_id, request), str(signature or "")):
        return {"error": "This is not an edit a preview of yours produced.", "status": 403}
    try:
        operations = [SheetEdit.model_validate(item) for item in request.get("operations") or []]
    except ValueError:
        return {"error": "These are not spreadsheet edits.", "status": 422}
    if not operations or len(operations) > se.MAX_OPERATIONS:
        return {"error": f"An edit has between 1 and {se.MAX_OPERATIONS} operations.", "status": 422}
    document_uuid = str(request.get("document_uuid") or "")
    if not document_uuid or await SmartDocument.find_one(SmartDocument.uuid == document_uuid) is None:
        return {"error": NO_ACCESS, "status": 404}
    deps = SimpleNamespace(
        user=user, user_id=user.user_id, team_id=str(user.current_team) if getattr(user, "current_team", None) else None,
        team_access=team_access, context_document_uuids=[], attachment_names=[],
    )
    doc, error = await _resolve_document(SimpleNamespace(deps=deps), document_uuid, allow_superseded=True)
    if error is not None or doc is None:
        message = str((error or {}).get("error") or NO_ACCESS)
        return {"error": message, "status": 404 if message == NO_ACCESS else 422}
    data, error = await _read_workbook(doc)
    if error is not None or data is None:
        return {"error": str((error or {}).get("error") or "The stored file could not be read."), "status": 422}
    result = await _run_edit(data, operations, request.get("sheet"), request.get("header_row"))
    if result.get("error"):
        return {"error": str(result["error"]), "status": 422}
    return {
        "sheet": result["sheet"], "header_row": result["header_row"], "total": len(result["cells"]),
        "cells": result["cells"], "attention": result.get("attention") or [],
        "attention_omitted": int(result.get("attention_omitted") or 0),
        "operations": [{"summary": summary, "cells": count}
                       for summary, count in zip(result["summaries"], result.get("counts") or [])],
    }


async def edit_spreadsheet(
    context: RunContext[AgenticChatDeps],
    operations: list[SheetEdit],
    document: Optional[str] = None,
    sheet: Optional[str] = None,
    header_row: Optional[int] = None,
    save_as: Literal["new_version", "new_file"] = "new_version",
    confirmed: bool = False,
) -> dict:
    """Change an Excel workbook (.xlsx) in the user's Files and save the result.

    Use it when the user asks to change their spreadsheet: add a column
    ("add a Total column = Personnel + Fringe + Travel"), fill or correct
    cells, add a total row, rename a header, show a column as currency or a
    percentage, tidy a column's text. Do this instead of giving the user a
    formula, a macro or code to apply themselves. To make a NEW spreadsheet
    from a table you wrote, use save_to_folder.

    The user's file is never changed: the result is saved as a new version of
    it (the earlier version stays in its history), or as a new file with
    save_as="new_file". Call first with confirmed=false: nothing is saved, and
    the user is shown the planned changes on an approval card. Call again with
    the same arguments and confirmed=true only after they approve.

    Operations, applied in order to one sheet (each is one item of
    ``operations`` with ``op`` set):
    - add_column: ``header`` plus ``formula`` or ``value`` (or neither, for
      an empty column), optionally ``format``. The column goes to the right
      of the sheet's last column.
    - fill_column: ``column`` plus ``formula`` or ``value``; replaces what is
      there, or only empty cells with ``only_blank``.
    - rename_column: ``column`` and the new ``header``.
    - set_cells: ``cells``, each ``{"cell": "H2", "value": ...}`` or
      ``{"cell": "H2", "formula": "=..."}``. An empty value clears the cell.
    - format_column: ``column`` and ``format`` (currency, percent, number,
      integer, date, text), optionally ``decimals``.
    - clean_column: ``column`` and ``clean``, any of trim, collapse_spaces,
      upper, lower, title, to_number (text such as "$1,200" becomes a number).
    - add_total_row: ``columns`` and ``function`` (sum unless given); adds a
      row under the last row with a formula over the rows above.

    Formulas: when the user wants something calculated, write a formula, not
    the worked-out values, so the sheet keeps calculating in Excel. In
    add_column and fill_column the formula is written on every row: name this
    row's cells by column header in braces, and the tool writes each row's
    own cell (={Personnel}+{Fringe}+{Travel} becomes =D2+E2+F2 on row 2,
    =D3+E3+F3 on row 3). Do NOT write this row's cells as addresses (=D2+E2 is
    refused: it would be the same on every row). A cell that is the same for
    every row takes $ signs ({Personnel}*$B$1). A formula may use cells of
    this workbook and common functions (SUM, IF, ROUND, VLOOKUP, TEXT, DATE
    and the like); it cannot link to other files or the web. Use query_table
    (describe) first when you do not know the exact headers.

    The header row: on a plain table it is found for you. When the sheet has
    a title or other rows above the table, or the names are not certain, the
    tool asks for ``header_row`` and shows the sheet's first rows; pass the
    row number. The approval card shows the user the row used and its names.

    The preview's ``warnings`` and ``attention`` are shown to the user on the
    card. Mention any warning in your reply, in particular existing formulas
    that Vandalizer will read differently from the saved copy.

    Not available: deleting or reordering rows, inserting a column between
    existing ones, .xls or .csv files, and files attached to the chat that
    are not in Files. If the user needs one of those, say so plainly.

    An ``error`` means nothing was saved: say what went wrong, and do not
    describe the edit as done.

    Args:
        context: The call context.
        operations: The changes, at most 20.
        document: The workbook: a library document's uuid, or its filename
            when it is attached to this chat. Omit when one is attached.
        sheet: Sheet name. Omit when the workbook has one visible sheet.
        header_row: The row that holds the column names, as Excel numbers
            rows. Omit on a plain table; pass it when the tool asks.
        save_as: "new_version" (default) or "new_file" for a separate copy.
        confirmed: Must be true to save. If false, returns a preview.
    """
    from app.services.chat_tools import _err

    try:
        return await _edit(context, list(operations or []), document, sheet, header_row, save_as, confirmed)
    except Exception:  # Nothing here may end the turn.
        logger.exception("edit_spreadsheet failed")
        return _err("The spreadsheet could not be edited because of an unexpected problem.",
                    hint="Tell the user the edit failed, and to check Files before trying again in case a copy "
                         "was saved; do not describe the edit as done.")
