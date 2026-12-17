"""Runs one spreadsheet edit in a process of its own (#1294).

Opening a workbook with openpyxl costs seconds and hundreds of megabytes for
a large one, and nothing running in a thread can be stopped. So the web
process never opens a workbook to edit it: it starts this module
(``python -m app.services.spreadsheet_edit_worker``), writes one JSON request
to its standard input, reads one JSON answer from its standard output, and
kills it when it takes too long (``run``). ``edit_spreadsheet`` and the route
that lists an edit's cells both go through ``run``, a few at a time.

Requests: ``{"task": "edit", "data": <base64>, "operations": [...], "sheet",
"header_row", "expected_headers"}`` and ``{"task": "check", "original",
"edited", "sheet", "touched"}``. An answer with ``error`` is an edit that
cannot be made (``spreadsheet_edits.EditError``), with its ``hint``.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

from app.services import spreadsheet_edits as se

logger = logging.getLogger(__name__)

#: Wall-clock limits, in seconds, after which the child is killed.
EDIT_TIMEOUT = 45.0
CHECK_TIMEOUT = 30.0
#: Edits in flight in this web process, and how long one waits for a turn.
MAX_CONCURRENT = 2
QUEUE_TIMEOUT = 20.0

_BUSY = "Other spreadsheet edits are running at the moment."
_BUSY_HINT = "Nothing was changed. Try again in a moment."
_SLOW = "This workbook took too long to open and edit, so the edit was stopped."
_SLOW_HINT = "Nothing was changed. Tell the user the workbook is too large or complex for chat to edit."
_BROKEN = "The spreadsheet could not be edited because of an unexpected problem."
_BROKEN_HINT = "Nothing was saved. Tell the user the edit failed; do not describe it as done."

_slots: dict[int, asyncio.Semaphore] = {}


def handle(request: dict[str, Any]) -> dict[str, Any]:
    """The answer to one request. Runs in the child (and in tests, in place)."""
    try:
        if request.get("task") == "check":
            from app.services.document_readers import _evaluate_xlsx_formulas

            return se.reading_differences(
                base64.b64decode(request["original"]), base64.b64decode(request["edited"]),
                str(request["sheet"]), set(request.get("touched") or []), _evaluate_xlsx_formulas,
            )
        operations = [se.SheetEdit.model_validate(item) for item in request.get("operations") or []]
        result = se.apply_edits(
            base64.b64decode(request["data"]), operations, sheet=request.get("sheet"),
            header_row=request.get("header_row"), expected_headers=request.get("expected_headers"),
        )
    except se.EditError as exc:
        return {"error": str(exc), "hint": exc.hint}
    except Exception:
        logger.exception("spreadsheet edit worker: %s failed", request.get("task") or "edit")
        return {"error": _BROKEN, "hint": _BROKEN_HINT}
    return {
        "data": base64.b64encode(result.data).decode("ascii"), "sheet": result.sheet,
        "header_row": result.header_row, "columns": result.columns, "summaries": result.summaries,
        "counts": result.counts, "cells": [cell.as_dict() for cell in result.cells],
        "attention": [cell.as_dict() for cell in result.attention], "attention_omitted": result.attention_omitted,
        "notes": result.notes, "warnings": result.warnings, "formulas_before": result.formulas_before,
        "formulas_after": result.formulas_after,
    }


def _slot() -> asyncio.Semaphore:
    loop = id(asyncio.get_running_loop())
    if loop not in _slots:
        _slots.clear()  # one event loop at a time outside tests
        _slots[loop] = asyncio.Semaphore(MAX_CONCURRENT)
    return _slots[loop]


async def _child(request: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Start the child, hand it *request*, and return its answer or an error."""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.services.spreadsheet_edit_worker",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        cwd=str(Path(__file__).resolve().parents[2]),
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(json.dumps(request).encode("utf-8")), timeout)
    except asyncio.TimeoutError:
        return {"error": _SLOW, "hint": _SLOW_HINT, "timed_out": True}
    finally:
        if process.returncode is None:
            # Timed out or cancelled (the user stopped the reply): the work stops too.
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
    if process.returncode != 0:
        logger.warning("spreadsheet edit worker exited %s: %s", process.returncode,
                       err.decode("utf-8", "replace")[-2000:])
        return {"error": _BROKEN, "hint": _BROKEN_HINT}
    try:
        answer = json.loads(out)
    except ValueError:
        logger.warning("spreadsheet edit worker answered with something that is not JSON")
        return {"error": _BROKEN, "hint": _BROKEN_HINT}
    return answer if isinstance(answer, dict) else {"error": _BROKEN, "hint": _BROKEN_HINT}


async def run(request: dict[str, Any], timeout: float = EDIT_TIMEOUT) -> dict[str, Any]:
    """One request, in a child process, when a slot is free."""
    slot = _slot()
    try:
        await asyncio.wait_for(slot.acquire(), QUEUE_TIMEOUT)
    except asyncio.TimeoutError:
        return {"error": _BUSY, "hint": _BUSY_HINT}
    try:
        return await _child(request, timeout)
    finally:
        slot.release()


def main() -> None:
    answer_to = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    # Anything a library prints goes to the log, never into the answer.
    sys.stdout = sys.stderr
    os.dup2(sys.stderr.fileno(), 1)
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    request = json.loads(sys.stdin.buffer.read())
    answer = handle(request)
    answer_to.write(json.dumps(answer).encode("utf-8"))
    answer_to.close()


if __name__ == "__main__":
    main()
