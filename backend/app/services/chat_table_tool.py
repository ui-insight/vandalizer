"""The ``query_table`` chat tool: totals, counts and rankings from a spreadsheet's rows.

Feedback (#1291): "Total this column" got "there is no total in the document",
then a wrong total; counts for four categories and their ranking were wrong
more often than right. ``calculate`` is exact but only over the cells the model
copies into it, and nobody copies 400 cells reliably.

This tool reads the sheet itself (``spreadsheet_tables``) and returns the exact
figure with what it covered, so the model never needs the rows in its context:
a dense sheet cut to fit can still be totalled.

It reads only what this chat may read: a library document the user or their
team owns (the rule ``get_document_text`` applies), or a file attached to this
conversation.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field
from pydantic_ai.tools import RunContext

from app.services import spreadsheet_tables as st
from app.services.chat_deps import AgenticChatDeps

TOOL_NAME = "query_table"
MAX_SHEETS_DESCRIBED = 20
MAX_DOCUMENTS = 20


class TableFilter(BaseModel):
    column: str = Field(description="Column to test, by its header.")
    op: Literal["=", "!=", ">", ">=", "<", "<=", "contains", "is_blank", "not_blank"] = Field(
        default="=", description="Comparison. Ranges are two filters: >= and <=.",
    )
    value: Union[str, float, int] = Field(
        default="", description="Value to compare with: text, a number without separators, or a date as YYYY-MM-DD.",
    )


def _extension(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def is_spreadsheet_name(name: str | None) -> bool:
    return _extension(name or "") in st.SPREADSHEET_EXTENSIONS


def is_spreadsheet_document(doc: Any) -> bool:
    extension = (getattr(doc, "extension", "") or "").lower().lstrip(".")
    return extension in st.SPREADSHEET_EXTENSIONS or is_spreadsheet_name(getattr(doc, "title", None))


def _document_extension(doc: Any) -> str:
    extension = (getattr(doc, "extension", "") or "").lower().lstrip(".")
    return extension if extension in st.SPREADSHEET_EXTENSIONS else _extension(getattr(doc, "title", "") or "")


def _cache(deps: Any) -> dict[str, list[st.Table]]:
    cache = getattr(deps, "table_cache", None)
    if not isinstance(cache, dict):
        cache = {}
        try:
            deps.table_cache = cache
        except AttributeError:
            pass
    return cache


async def document_tables(deps: Any, doc: Any) -> list[st.Table]:
    """A library spreadsheet's tables, parsed once per turn."""
    cache = _cache(deps)
    key = f"document:{doc.uuid}"
    if key not in cache:
        cache[key] = await asyncio.to_thread(
            st.parse_tables, doc.raw_text or "", document=doc.title or doc.uuid, extension=_document_extension(doc),
        )
    return cache[key]


async def attachment_tables(deps: Any) -> dict[str, list[st.Table]]:
    """The tables of each spreadsheet attached to this conversation, by filename."""
    names = list(getattr(deps, "attachment_names", None) or [])
    texts = list(getattr(deps, "attachment_texts", None) or [])
    cache = _cache(deps)
    out: dict[str, list[st.Table]] = {}
    for index, (name, text) in enumerate(zip(names, texts)):
        if not is_spreadsheet_name(name):
            continue
        key = f"attachment:{index}"
        if key not in cache:
            cache[key] = await asyncio.to_thread(st.parse_tables, text, document=name, extension=_extension(name))
        out[name] = cache[key]
    return out


async def turn_tables(deps: Any) -> list[st.Table]:
    """Every spreadsheet table this turn has in play: attached or read
    library spreadsheets and spreadsheets attached to the chat."""
    from app.models.document import SmartDocument

    tables: list[st.Table] = []
    uuids = list(dict.fromkeys([*(getattr(deps, "context_document_uuids", None) or []),
                                *(getattr(deps, "documents_read", None) or [])]))[:MAX_DOCUMENTS]
    if uuids:
        for doc in await SmartDocument.find({"uuid": {"$in": uuids}}).to_list():
            if is_spreadsheet_document(doc):
                tables += await document_tables(deps, doc)
    for found in (await attachment_tables(deps)).values():
        tables += found
    return tables


async def _resolve(context: RunContext[AgenticChatDeps], document: str | None) -> tuple[list[st.Table] | None, dict | None]:
    """The tables of the document asked for, or an error envelope."""
    from app.models.document import SmartDocument
    from app.services.chat_tools import GARBLED_TEXT_HINT, _err, _garbled_text_held_back, _may_read

    deps = context.deps
    attached = await attachment_tables(deps)
    wanted = (document or "").strip()
    if wanted:
        by_name = [name for name in attached if st.norm(name) == st.norm(wanted)]
        if len(by_name) == 1:
            return attached[by_name[0]], None
    context_uuids = list(dict.fromkeys(getattr(deps, "context_document_uuids", None) or []))
    doc = None
    if wanted:
        doc = await SmartDocument.find_one(SmartDocument.uuid == wanted)
        if doc is None and context_uuids:
            # The model named the file instead of its uuid: only among the
            # documents attached to this conversation.
            docs = await SmartDocument.find({"uuid": {"$in": context_uuids[:MAX_DOCUMENTS]}}).to_list()
            titled = [d for d in docs if st.norm(d.title or "") == st.norm(wanted)]
            doc = titled[0] if len(titled) == 1 else None
        if doc is None:
            return None, _err(
                f"No spreadsheet “{wanted}” is attached to this chat or in the library under that uuid.",
                hint="Pass a library document's uuid, or the filename of a file attached to this chat.",
            )
    else:
        docs = (await SmartDocument.find({"uuid": {"$in": context_uuids[:MAX_DOCUMENTS]}}).to_list()
                if context_uuids else [])
        sheets = [d for d in docs if is_spreadsheet_document(d)]
        if len(sheets) + len(attached) != 1:
            names = [f"{d.title} (uuid: {d.uuid})" for d in sheets] + [f"{name} (attached file)" for name in attached]
            return None, _err(
                "Say which spreadsheet to read." if names else "No spreadsheet is attached to this chat.",
                hint=("Pass document: " + "; ".join(names[:10]) if names
                      else "Pass the uuid of an .xlsx, .xls or .csv document from the library."),
            )
        if attached:
            return next(iter(attached.values())), None
        doc = sheets[0]
    if not _may_read(doc, deps):
        return None, {"error": "You do not have access to this document."}
    if _garbled_text_held_back(doc, deps):
        return None, _err(f"The stored text of '{doc.title or doc.uuid}' is garbled, so it is not read.",
                          hint=GARBLED_TEXT_HINT)
    if not is_spreadsheet_document(doc):
        return None, _err(
            f"“{doc.title or doc.uuid}” is not a spreadsheet (.xlsx, .xls or .csv).",
            hint="For figures in a PDF or Word table, read the table and use calculate.",
        )
    documents_read = getattr(deps, "documents_read", None)
    if isinstance(documents_read, list) and doc.uuid not in documents_read:
        documents_read.append(doc.uuid)
    return await document_tables(deps, doc), None


def table_formulas(answer: str, outputs: list[str], *, skip: frozenset[str] | set[str] = frozenset()) -> dict[str, str]:
    """The dollar amounts and percentages in *answer* that a ``query_table``
    aggregate produced, each mapped to what was computed and over which rows.

    As with ``calculate`` (``kb_answer_grounding.calculation_formulas``), a
    figure the tool worked out is listed under the reply as calculated from
    the sources, with its working, allowing for the rounding it was written
    with.
    """
    import json

    from app.services.kb_answer_grounding import _figure_value_and_unit, _money_values, _percent_values

    computed: list[tuple[float, str]] = []
    for text in outputs:
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if not isinstance(parsed, dict) or parsed.get("operation") != "aggregate":
            continue
        function = parsed.get("function")
        if function not in ("sum", "mean", "min", "max"):
            continue  # A count is not a dollar amount.
        what = str(parsed.get("description") or "").split(";")[0].rstrip(".")

        def add(value: Any, result: Any, working: str) -> None:
            try:
                computed.append((float(str(value)), f"{working} = {result}"))
            except ValueError:
                pass

        if parsed.get("value") is not None:
            add(parsed["value"], parsed.get("result"), what)
        overall = parsed.get("overall")
        if isinstance(overall, dict) and overall.get("value") is not None:
            add(overall["value"], overall.get("result"), what)
        for group in parsed.get("groups") or []:
            if isinstance(group, dict) and group.get("value") is not None:
                add(group["value"], group.get("result"),
                    f"{function} of {parsed.get('column')} where {parsed.get('group_by')} = {group.get('group')} "
                    f"({group.get('rows')} rows)")
    if not computed:
        return {}
    out: dict[str, str] = {}
    for label in [*_money_values(answer).values(), *_percent_values(answer).values()]:
        figure = _figure_value_and_unit(label)
        if label in skip or figure is None:
            continue
        value, unit = figure
        tolerance = 0 if value == 0 else unit / 2 + 1e-9
        working = next((formula for candidate, formula in computed if abs(candidate - value) <= tolerance), None)
        if working is not None:
            out[label] = working
    return out


def run_query(
    tables: list[st.Table],
    operation: str,
    *,
    sheet: str | None = None,
    column: str | None = None,
    function: str | None = None,
    group_by: str | None = None,
    filters: list[st.Filter] | None = None,
    descending: bool = True,
    limit: int | None = None,
    columns: list[str] | None = None,
    include_total_rows: bool = False,
) -> dict[str, Any]:
    """One table operation as the tool returns it; errors as an envelope."""
    operation = (operation or "").strip().lower()
    filters = filters or []
    try:
        if not tables:
            raise st.TableError(
                "No table could be read from this file.",
                hint="It may hold only charts or be empty. Read it with get_document_text to see what it contains.",
            )
        if operation == "describe":
            chosen = [st.pick_table(tables, sheet)] if sheet else tables[:MAX_SHEETS_DESCRIBED]
            result = st.describe(chosen)
            if not sheet and len(tables) > MAX_SHEETS_DESCRIBED:
                result["sheets_omitted"] = [t.sheet for t in tables[MAX_SHEETS_DESCRIBED:]][:50]
            return result
        named = [column, group_by, *(f.column for f in filters), *(columns or [])]
        table = st.pick_table(tables, sheet, named)
        if operation == "aggregate":
            if not function:
                raise st.TableError("aggregate needs a function.", hint="Use one of: " + ", ".join(st.FUNCTIONS) + ".")
            return st.aggregate(table, function, column, group_by=group_by, filters=filters,
                                include_total_rows=include_total_rows, limit=limit, ascending=not descending)
        if operation in ("sort", "top_n"):
            if not column:
                raise st.TableError("sort needs the column to order by.",
                                    hint="Columns: " + ", ".join(table.columns[: st.MAX_COLUMNS_DESCRIBED]))
            return st.sort_rows(table, column, descending=descending, limit=limit, filters=filters,
                                columns=columns, include_total_rows=include_total_rows)
        raise st.TableError(f"Unknown operation “{operation}”.", hint="Use describe, aggregate, sort or top_n.")
    except st.TableError as exc:
        error: dict[str, Any] = {"error": str(exc)}
        if exc.hint:
            error["hint"] = exc.hint
        return error


async def query_table(
    context: RunContext[AgenticChatDeps],
    operation: Literal["describe", "aggregate", "sort", "top_n"],
    document: Optional[str] = None,
    sheet: Optional[str] = None,
    column: Optional[str] = None,
    function: Optional[Literal["sum", "count", "count_distinct", "mean", "min", "max"]] = None,
    group_by: Optional[str] = None,
    filters: Optional[list[TableFilter]] = None,
    descending: bool = True,
    limit: Optional[int] = None,
    columns: Optional[list[str]] = None,
    include_total_rows: bool = False,
) -> dict:
    """Compute over every row of a spreadsheet (.xlsx, .xls, .csv), exactly.

    Use it for EVERY total, count, distinct count, average, minimum or maximum
    of a column, every per-category breakdown, every ranking or top-N, and
    every "how many rows where…" about a spreadsheet. Never add up, count or
    rank a sheet's cells by reading them, and never copy a column into
    calculate. If the sheet has no total row, compute the total here: "there is
    no total in the document" is not an answer to "total this column".

    Operations:
    - describe: each sheet's header row, columns with types and value counts,
      row counts, and any "Total" rows. Call it first when you don't know the
      exact column names.
    - aggregate: function (sum, count, count_distinct, mean, min, max) of
      column; with group_by, one result per value of that column, ranked.
      count without a column counts rows.
    - sort / top_n: the rows ordered by column (highest first unless
      descending is false), limit rows, each with its labels.

    filters narrow the rows first, e.g. Status = Active, Amount >= 10000.
    "Total" and "Subtotal" rows in the sheet are left out so nothing is
    counted twice; each result says which. State the figures exactly as
    returned, with what they cover from ``description`` (rows counted, blank
    or non-numeric cells skipped). Use ``value`` (no separators) in calculate
    for further arithmetic such as a share of the total.

    Args:
        context: The call context.
        operation: describe, aggregate, sort or top_n.
        document: The spreadsheet: a library document's uuid, or the filename
            of a file attached to this chat. Omit when one spreadsheet is attached.
        sheet: Sheet name. Omit when the workbook has one sheet.
        column: Column to aggregate or sort by, by its header.
        function: For aggregate.
        group_by: For aggregate: the column whose values define the groups.
        filters: Rows to keep; all must hold.
        descending: Highest first (default). False for lowest first.
        limit: Rows (default 10, at most 50) or groups (at most 50) to return.
        columns: For sort / top_n: the columns to show for each row.
        include_total_rows: Treat the sheet's Total rows as data. Leave false
            unless the user asks for them.
    """
    tables, error = await _resolve(context, document)
    if error is not None or tables is None:
        return error or {"error": "The spreadsheet could not be read."}
    parsed = [st.Filter(f.column, f.op, str(f.value)) for f in filters or []]
    return await asyncio.to_thread(
        run_query, tables, operation, sheet=sheet, column=column, function=function, group_by=group_by,
        filters=parsed, descending=descending, limit=limit, columns=columns,
        include_total_rows=include_total_rows,
    )
