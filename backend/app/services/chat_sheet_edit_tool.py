"""The ``edit_spreadsheet`` chat tool: change a workbook in Files and save the result (#1294).

Feedback: "I wish the tool had a way to create or directly modify the
spreadsheets rather than having to introduce coding myself." Asked to add a
Total column, chat gave a formula or VBA for the person to apply in Excel.

The tool applies a fixed set of operations (``spreadsheet_edits``) to a copy
of the stored .xlsx and saves the result through the same path as "Upload new
version" (``file_service.upload_document``), so the original stays as the
previous version, or as a new file beside it. Nothing is saved before the
user approves the card that lists the changes.

Who may do what follows the rules already in force:

* reading: the chat's rule for a library document (``_may_read``, as
  ``query_table`` and ``get_document_text`` apply it) and the Files rule
  (``access_control.get_authorized_document``);
* a new version: what "Upload new version" requires, manage access to the
  document. Someone who can only read it gets a new file of their own instead;
* a new file: beside the original when the person may add files to that
  folder, else in their own root folder. ``upload_document`` sets its owner
  and team as for any upload.

A file attached to the chat itself (not from Files) is kept as text only, so
there is no workbook to edit: the tool says so.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from typing import Any, Literal, Optional

from pydantic_ai.tools import RunContext

from app.services import spreadsheet_edits as se
from app.services.chat_deps import AgenticChatDeps
from app.services.spreadsheet_edits import SheetEdit

logger = logging.getLogger(__name__)

TOOL_NAME = "edit_spreadsheet"
MAX_CELLS_PREVIEWED = 20
MAX_CELLS_LISTED = 100
MAX_VERSION_CHAIN = 50
MAX_COPY_NAMES = 20
_CELL_CHARS = 60

_ATTACHED_ONLY_HINT = (
    "Ask the user to add the workbook to their Files (Files, then Upload) and attach it from there; chat can "
    "edit it then. You may offer to build a new spreadsheet from its rows with save_to_folder instead, saying "
    "that the original's formatting and other sheets will not carry over. Do not present code or formulas as "
    "if they had been applied."
)


def _cells_listed(cells: list[se.CellChange], most: int) -> list[dict[str, str]]:
    return [{"cell": c.cell, "before": c.before[:_CELL_CHARS], "after": c.after[:_CELL_CHARS], "kind": c.kind}
            for c in cells[:most]]


def _xlsx_name(title: str) -> str:
    title = (title or "").strip() or "workbook.xlsx"
    return title if title.lower().endswith(".xlsx") else f"{title}.xlsx"


async def _resolve_document(context: RunContext[AgenticChatDeps], document: str | None) -> tuple[Any, dict | None]:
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
        return None, {"error": "You do not have access to this document."}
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
    if getattr(doc, "superseded_by", None):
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


async def _destination(context: RunContext[AgenticChatDeps], doc: Any, save_as: str) -> dict[str, Any]:
    """Where the edited workbook goes, by the access the user has."""
    from app.services import access_control

    deps = context.deps
    version = (doc.version_number or 1) + 1
    may_manage = await access_control.get_authorized_document(
        doc.uuid, deps.user, manage=True, team_access=deps.team_access,
    )
    if save_as == "new_version" and may_manage:
        return {
            "save_as": "new_version", "folder": None, "label": "Save new version",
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
    return {
        "save_as": "new_file", "folder": folder, "label": "Save as new file",
        "said": f"save it as a new file in {where}{why}. The original file is not changed",
    }


async def _save(context: RunContext[AgenticChatDeps], doc: Any, destination: dict[str, Any], data: bytes) -> dict[str, Any]:
    """Store *data* through the upload path; returns its result or an error envelope."""
    from werkzeug.utils import secure_filename

    from app.dependencies import get_settings
    from app.models.document import SmartDocument
    from app.services import file_service
    from app.services.chat_tools import _err

    deps = context.deps
    settings = get_settings()
    blob = base64.b64encode(data).decode("ascii")
    name = _xlsx_name(doc.title or "")
    try:
        if destination["save_as"] == "new_version":
            saved = await file_service.upload_document(
                blob=blob, filename=name, raw_extension="xlsx", user=deps.user, settings=settings, replaces=doc,
            )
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
            return dict(saved)
        stem = name[: -len(".xlsx")]
        for attempt in range(1, MAX_COPY_NAMES + 1):
            copy_name = f"{stem}-edited{'' if attempt == 1 else f'-{attempt}'}.xlsx"
            saved = await file_service.upload_document(
                blob=blob, filename=copy_name, raw_extension="xlsx", user=deps.user, settings=settings,
                folder=destination["folder"],
            )
            if not saved.get("exists"):
                return {**saved, "title": copy_name}
        return _err("An edited copy could not be saved: too many files there already have that name.",
                    hint="Ask the user to rename or remove earlier edited copies.")
    except ValueError as exc:
        return _err(f"The edited workbook was not saved: {exc}",
                    hint="Nothing was changed. Tell the user what went wrong; do not say it was saved.")


async def _edit(
    context: RunContext[AgenticChatDeps], operations: list[SheetEdit], document: str | None, sheet: str | None,
    header_row: int | None, save_as: str, confirmed: bool,
) -> dict:
    from app.dependencies import get_settings
    from app.services.chat_tools import _armed_stash, _confirm_gate, _err
    from app.services.storage import get_storage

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
    try:
        data = await get_storage(get_settings()).read(str(doc.path or doc.downloadpath))
    except Exception:
        logger.warning("edit_spreadsheet could not read the stored file of %s", doc.uuid, exc_info=True)
        return _err(f"The stored file of “{name}” could not be read.",
                    hint="Tell the user the file could not be opened for editing. Nothing was changed.")
    try:
        result = await asyncio.to_thread(se.apply_edits, data, operations, sheet=sheet, header_row=header_row)
    except se.EditError as exc:
        return _err(str(exc), hint=exc.hint)

    source = hashlib.sha256(data).hexdigest()
    key = {
        "document": doc.uuid, "sheet": result.sheet, "header_row": result.header_row,
        "save_as": destination["save_as"], "folder": destination["folder"],
        "operations": [op.model_dump(exclude_none=True, exclude_defaults=True) for op in operations],
    }
    changed = len(result.cells)
    cells_said = f"{changed:,} cell{'s' if changed != 1 else ''}"
    preview = {
        "action": TOOL_NAME,
        "preview": f"Change “{name}” and {destination['said']}. " + "; ".join(result.summaries)
                   + f". {cells_said} change{'s' if changed == 1 else ''}.",
        "needs_confirmation": True,
        "approval_label": destination["label"],
        # The card lists the changes itself; this line says where the result goes.
        "destination": destination["said"][0].upper() + destination["said"][1:] + ".",
        "document_title": name,
        "sheet": result.sheet,
        "header_row": result.header_row,
        "saves_as": destination["save_as"],
        "changes": result.summaries,
        "cells_changed": changed,
        "cells": _cells_listed(result.cells, MAX_CELLS_PREVIEWED),
        "notes": result.notes,
        "warnings": result.warnings,
    }
    stash = _armed_stash(context, TOOL_NAME, key)
    if confirmed and stash is not None and stash.get("source") not in (None, source):
        return _err(f"“{name}” changed after these edits were previewed, so they were not saved.",
                    hint="Call edit_spreadsheet again with confirmed=false to show the user a fresh preview.")
    gate = await _confirm_gate(context, tool_name=TOOL_NAME, key=key, confirmed=confirmed, preview=preview,
                               stash={"source": source})
    if gate is not None:
        return gate

    saved = await _save(context, doc, destination, result.data)
    if saved.get("error") or not saved.get("uuid"):
        return saved if saved.get("error") else _err("The edited workbook was not saved.")
    new_version = destination["save_as"] == "new_version"
    title = name if new_version else str(saved.get("title") or name)
    version = saved.get("version_number") if new_version else None
    return {
        "status": "saved",
        "document_uuid": saved["uuid"],
        "title": title,
        "saved_as": destination["save_as"],
        "version_number": version,
        "previous_version_uuid": doc.uuid if new_version else None,
        "original_document_uuid": doc.uuid,
        "sheet": result.sheet,
        "changes": result.summaries,
        "cells_changed": changed,
        "cells": _cells_listed(result.cells, MAX_CELLS_LISTED),
        "cells_omitted": max(0, changed - MAX_CELLS_LISTED),
        "notes": result.notes,
        "warnings": result.warnings,
        "message": (
            (f"Saved “{title}” as version {version}; the earlier version is kept in the file's version history. "
             if new_version else f"Saved the edited workbook as a new file, “{title}”; the original is unchanged. ")
            + f"{cells_said} changed. It is in Files now and can be opened or downloaded there. Formulas show their "
            "results when the file is opened in Excel. Vandalizer is reading the new file now: for totals from it or "
            f"further edits, use document {saved['uuid']} once that finishes."
        ),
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
    add_column and fill_column, name a column by its header in braces and
    the tool writes each row's own cell: ={Personnel}+{Fringe}+{Travel}
    becomes =D2+E2+F2 on row 2. A formula may use cells of this workbook and
    common functions (SUM, IF, ROUND, VLOOKUP, TEXT, DATE and the like); it
    cannot link to other files or the web. Use query_table (describe) first
    when you do not know the exact headers.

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
            rows. Omit to use the first row that looks like a header; the
            preview says which row was used.
        save_as: "new_version" (default) or "new_file" for a separate copy.
        confirmed: Must be true to save. If false, returns a preview.
    """
    from app.services.chat_tools import _err

    try:
        return await _edit(context, list(operations or []), document, sheet, header_row, save_as, confirmed)
    except Exception:  # Nothing here may end the turn.
        logger.exception("edit_spreadsheet failed")
        return _err("The spreadsheet could not be edited because of an unexpected problem.",
                    hint="Nothing was saved. Tell the user the edit failed; do not describe it as done.")
