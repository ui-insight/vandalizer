"""The ``query_table`` chat tool: totals, counts and rankings from a spreadsheet's rows.

Feedback (#1291): "Total this column" got "there is no total in the document",
then a wrong total; counts for four categories and their ranking were wrong
more often than right. ``calculate`` is exact but only over the cells the model
copies into it, and nobody copies 400 cells reliably.

This tool reads the sheet itself (``spreadsheet_tables``) and returns the
figure with what it covered and how the sheet was read, so the model never
needs the rows in its context. A file attached to the chat is stored cut at
50,000 characters, and the model is shown the first 10,000 of that
(``att.content[:10000]`` in chat_service); the tool reads the whole sheet when
the upload kept the full text (``FileAttachment.table_text``, fetched by id
when a turn first computes over it) and says INCOMPLETE when not.

It reads only what this chat may read: a library document the user or their
team owns (the rule ``get_document_text`` applies), or a file attached to this
conversation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, Field
from pydantic_ai.tools import RunContext

from app.services import spreadsheet_tables as st
from app.services.chat_deps import AgenticChatDeps

logger = logging.getLogger(__name__)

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


def _cache(deps: Any) -> dict[str, Any]:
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
    tables: list[st.Table] = cache[key]
    return tables


async def stored_table_text(attachment_id: Any) -> str | None:
    """A spreadsheet attachment's whole text, where the upload kept one.

    Only this field is read. A failure costs the whole text, not the turn:
    the tool then computes over the cut copy and says it is INCOMPLETE.
    """
    if attachment_id is None:
        return None
    try:
        from app.models.chat import FileAttachment

        raw = await FileAttachment.get_motor_collection().find_one({"_id": attachment_id}, {"table_text": 1})
    except Exception:
        logger.warning("Could not load the full text of attachment %s", attachment_id, exc_info=True)
        return None
    text = (raw or {}).get("table_text")
    return text if isinstance(text, str) and text else None


async def attachment_tables(deps: Any) -> dict[str, list[st.Table]]:
    """The tables of each spreadsheet attached to this conversation, by the
    name the tool knows it under.

    That is the filename; two attachments with one filename are told apart as
    “budget.xlsx (attachment 1)” and “budget.xlsx (attachment 2)”, in the
    order they were attached, so neither silently stands for the other.
    """
    names = list(getattr(deps, "attachment_names", None) or [])
    texts = list(getattr(deps, "attachment_texts", None) or [])
    full = list(getattr(deps, "attachment_table_texts", None) or [])
    ids = list(getattr(deps, "attachment_ids", None) or [])
    cache = _cache(deps)
    sheets = [(index, name) for index, name in enumerate(names[: len(texts)]) if is_spreadsheet_name(name)]
    repeated = {st.norm(name) for _i, name in sheets if sum(1 for _j, other in sheets if st.norm(other) == st.norm(name)) > 1}
    out: dict[str, list[st.Table]] = {}
    copies: dict[str, int] = {}
    for index, name in sheets:
        label = name
        if st.norm(name) in repeated:
            copies[st.norm(name)] = copies.get(st.norm(name), 0) + 1
            label = f"{name} (attachment {copies[st.norm(name)]})"
        key = f"attachment:{index}"
        if key not in cache:
            # The whole sheet where the upload kept it (read from the database
            # now, once a turn, and only for a spreadsheet); else the cut copy.
            text = (full[index] if index < len(full) else None) or (
                await stored_table_text(ids[index]) if index < len(ids) else None) or texts[index]
            cache[key] = await asyncio.to_thread(st.parse_tables, text, document=label, extension=_extension(name))
        out[label] = cache[key]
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
        copies = [name for name in attached if st.norm(name).startswith(st.norm(wanted) + " (attachment ")]
        if copies:
            return None, _err(
                f"{len(copies)} files named “{wanted}” are attached to this chat.",
                hint="Say which one: pass document as " + " or ".join(f"“{name}”" for name in copies[:5])
                + ". If the user did not say which file they mean, ask.",
            )
    context_uuids = list(dict.fromkeys(getattr(deps, "context_document_uuids", None) or []))
    doc = None
    if wanted:
        doc = await SmartDocument.find_one(SmartDocument.uuid == wanted)
        if doc is None and context_uuids:
            # The model named the file instead of its uuid: only among the
            # documents attached to this conversation.
            docs = await SmartDocument.find({"uuid": {"$in": context_uuids[:MAX_DOCUMENTS]}}).to_list()
            titled = [d for d in docs if st.norm(d.title or "") == st.norm(wanted)]
            if len(titled) > 1:
                return None, _err(
                    f"{len(titled)} documents attached to this chat are titled “{wanted}”.",
                    hint="Pass the uuid of the one meant: " + "; ".join(d.uuid for d in titled[:5]),
                )
            doc = titled[0] if titled else None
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


_OPERATION_WORDS = {
    "sum": r"total\w*|sum\w*|adds?\s+up|altogether|in\s+all|combined",
    "mean": r"averag\w*|avg|mean",
    "min": r"lowest|smallest|minimum|min|least",
    "max": r"highest|largest|biggest|greatest|maximum|max|most",
}
# What may stand between a category and its figure for the figure to be the
# category's: "Law: $5.6M", "Law totals $5.6M", "| Law | $5.6M |".
_BESIDE = re.compile(
    r"(?:[\s:|()*=–—-]|\b(?:is|was|at|of|with|has|had|the|a|total\w*|sum\w*|averag\w*|mean|comes?\s+to)\b)*", re.I,
)


def _has_phrase(text: str, phrase: str) -> "re.Match[str] | None":
    return re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", text) if phrase else None


def table_formulas(answer: str, outputs: list[str], *, skip: frozenset[str] | set[str] = frozenset(),
                   only: set[str] | frozenset[str] | None = None) -> dict[str, str]:
    """The dollar amounts and percentages in *answer* that a ``query_table``
    aggregate produced, each mapped to what was computed and over which rows.

    As with ``calculate`` (``kb_answer_grounding.calculation_formulas``), a
    figure the tool worked out is listed under the reply as calculated from
    the sources, with its working, allowing for the rounding it was written
    with. ``only`` limits this to figures the sources do not themselves
    state: an amount quoted from a PDF that happens to equal a category's
    sum was not calculated.

    Equal value is not enough: "The sponsor's cap is $60.4M" after a sum of
    60,363,226 is not that sum. A figure is labelled only when its sentence
    says it is the thing computed:

    * the unit agrees: a percentage is only ever a result that is itself a
      percentage, never a sum of hours that happens to be 46;
    * a category's figure stands beside the category's name, as a whole
      word, in the same sentence ("IT" is not in "limit");
    * a figure for the whole column is in a sentence that names the column
      or the operation ("total", "average", "highest").

    Anything else is left to the unsupported-figure check. *outputs* may
    include earlier turns' results: a total computed two turns ago and
    repeated now was still calculated, and is labelled the same way.
    """
    import json

    from app.services.kb_answer_grounding import _figure_value_and_unit, _money_values, _percent_values

    # value, working, the group it belongs to ("" for a total), column, function, whether it is a percentage
    computed: list[tuple[float, str, str, str, str, bool]] = []
    for text in outputs:
        try:
            parsed = json.loads(text)
        except ValueError:
            continue
        if not isinstance(parsed, dict) or parsed.get("operation") != "aggregate":
            continue
        function = str(parsed.get("function") or "")
        if function not in ("sum", "mean", "min", "max"):
            continue  # A count is not a dollar amount.
        what = str(parsed.get("description") or "").split(";")[0].rstrip(".")
        column = st.norm(str(parsed.get("column") or ""))

        def add(value: Any, result: Any, working: str, group: str = "") -> None:
            try:
                computed.append((float(str(value)), f"{working} = {result}", group, column, function,
                                 "%" in str(result)))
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
                    f"({group.get('rows')} rows)", st.norm(str(group.get("group") or "")))
    if not computed:
        return {}
    out: dict[str, str] = {}
    sentences = [st.norm(part) for line in answer.splitlines() for part in re.split(r"(?<=[.!?;])\s+", line)]
    percents = set(_percent_values(answer).values())

    def says(sentence: str, label: str, group: str, column: str, function: str) -> bool:
        at = sentence.find(label)
        if group:
            named = _has_phrase(sentence, group)
            if not named:
                return False
            if _has_phrase(sentence, column):
                return True
            if named.end() > at:
                return bool(_BESIDE.fullmatch(sentence[at + len(label):named.start()]))
            between, after = sentence[named.end():at], sentence[at + len(label):].strip(" .!?;)*|")
            # "Law: $5.6M", or "Law received $5.6M." with nothing after it; not
            # "Law requested $5.6M in new equipment", which is about something else.
            return bool(_BESIDE.fullmatch(between)) or (not after and len(between.split()) <= 2)
        return bool(_has_phrase(sentence, column)) or bool(
            re.search(rf"(?<![a-z0-9])(?:{_OPERATION_WORDS[function]})(?![a-z0-9])", sentence))

    for label in [*_money_values(answer).values(), *percents]:
        figure = _figure_value_and_unit(label)
        if label in skip or figure is None or (only is not None and label not in only):
            continue
        value, unit = figure
        tolerance = 0 if value == 0 else unit / 2 + 1e-9
        beside = [sentence for sentence in sentences if st.norm(label) in sentence]
        working = next((
            formula for candidate, formula, group, column, function, percent in computed
            if abs(candidate - value) <= tolerance and percent == (label in percents)
            and any(says(sentence, st.norm(label), group, column, function) for sentence in beside)
        ), None)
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
    header_row: int | str | None = None,
) -> dict[str, Any]:
    """One table operation as the tool returns it; errors as an envelope."""
    try:
        result = _run(tables, operation, sheet=sheet, column=column, function=function, group_by=group_by,
                      filters=filters, descending=descending, limit=limit, columns=columns,
                      include_total_rows=include_total_rows, header_row=_header_row(header_row))
    except st.TableError as exc:
        error: dict[str, Any] = {"error": str(exc)}
        if exc.hint:
            error["hint"] = exc.hint
        return error
    except Exception as exc:  # A cell no rule foresaw must not end the turn.
        logger.warning("query_table failed: %s", exc, exc_info=True)
        return {
            "error": "This sheet could not be computed: a cell in it could not be read.",
            "hint": "Tell the user the tool could not read this sheet. Do not total it by reading the cells.",
        }
    if len(json.dumps(result, ensure_ascii=False, default=str)) > st.MAX_OUTPUT_CHARS * 3 // 2:
        return {
            "error": "The result is too large to return.",
            "hint": "Narrow the request: name one sheet, ask for fewer columns or a lower limit, or add filters.",
        }
    return result


def _header_row(value: int | str | None) -> int | None:
    """``header_row`` as the model may write it: a row number, 0, "none"."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    if not text:
        return None
    if text in ("none", "no", "headerless", "no header"):
        return 0
    if text.lstrip("-").isdigit():
        return int(text)
    raise st.TableError(f"header_row “{text[:20]}” is not a row number.",
                        hint="Give the number of the row that holds the column names, or 0 if the sheet has none.")


def _run(
    tables: list[st.Table],
    operation: str,
    *,
    sheet: str | None,
    column: str | None,
    function: str | None,
    group_by: str | None,
    filters: list[st.Filter] | None,
    descending: bool,
    limit: int | None,
    columns: list[str] | None,
    include_total_rows: bool,
    header_row: int | None = None,
) -> dict[str, Any]:
    operation = (operation or "").strip().lower()
    filters = filters or []
    if not tables:
        raise st.TableError(
            "No table could be read from this file.",
            hint="It may hold only charts or be empty. Read it with get_document_text to see what it contains.",
        )
    if operation == "describe":
        chosen = [st.pick_table(tables, sheet)] if sheet else tables[:MAX_SHEETS_DESCRIBED]
        if header_row is not None:
            if len(chosen) != 1:
                raise st.TableError("header_row applies to one sheet; say which with sheet.")
            chosen = [st.with_header_row(chosen[0], header_row)]
        result = st.describe(chosen)
        if not sheet and len(tables) > MAX_SHEETS_DESCRIBED:
            result["sheets_omitted"] = [t.sheet[:40] for t in tables[MAX_SHEETS_DESCRIBED:]][:50]
        return result
    named = [column, group_by, *(f.column for f in filters), *(columns or [])]
    if header_row is not None:
        # The columns have other names once the header moves: pick by sheet alone.
        table = st.with_header_row(st.pick_table(tables, sheet), header_row)
    else:
        table = st.pick_table(tables, sheet, named)
    if operation == "aggregate":
        if not function:
            raise st.TableError("aggregate needs a function.", hint="Use one of: " + ", ".join(st.FUNCTIONS) + ".")
        return st.aggregate(table, function, column, group_by=group_by, filters=filters,
                            include_total_rows=include_total_rows, limit=limit, ascending=not descending)
    if operation in ("sort", "top_n"):
        if not column:
            raise st.TableError("sort needs the column to order by.",
                                hint="Columns: " + st._names(table.columns, 40))
        return st.sort_rows(table, column, descending=descending, limit=limit, filters=filters,
                            columns=columns, include_total_rows=include_total_rows)
    raise st.TableError(f"Unknown operation “{operation[:20]}”.", hint="Use describe, aggregate, sort or top_n.")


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
    header_row: Optional[int] = None,
) -> dict:
    """Compute over every row of a spreadsheet (.xlsx, .xls, .csv).

    Use it for EVERY total, count, distinct count, average, minimum or maximum
    of a column, every per-category breakdown, every ranking or top-N, and
    every "how many rows where…" about a spreadsheet. Never add up, count or
    rank a sheet's cells by reading them, and never copy a column into
    calculate. If the sheet has no total row, compute the total here: "there is
    no total in the document" is not an answer to "total this column".

    Operations:
    - describe: each sheet's header row, columns with types and value counts,
      row counts, and rows left out as totals. Call it first when you don't
      know the exact column names.
    - aggregate: function (sum, count, count_distinct, mean, min, max) of
      column; with group_by, one result per value of that column, ranked.
      count without a column counts rows.
    - sort / top_n: the rows ordered by column (highest first unless
      descending is false), limit rows, each with its labels.

    filters narrow the rows first, e.g. Status = Active, Amount >= 10000. In a
    percentage column pass the percentage (20 for 20%), not the fraction.

    The arithmetic is done on the values as the file's text holds them (an
    .xlsx decimal is kept to 4 places). Reading a sheet takes judgement, and
    every result's ``description`` says what was assumed: the header row
    used, rows skipped above it, rows left out as "Total"/"Subtotal"/"Average"
    rows and whether their numbers confirmed that, cells skipped as blank or
    not numbers, blank labels read as the label above, a second table further
    down that was not included, hidden rows, anything rounded or INCOMPLETE.
    State the figure as returned AND pass on those caveats; if the description
    shows the sheet was read wrongly (the header is not the header, a row of
    data was taken for the header, a real category was left out as a total),
    adjust the call (header_row, include_total_rows) rather than using the
    figure. When a result gives two readings ("if … is a real line … instead")
    and you cannot tell which is right from the sheet, give both.
    An ``error`` means there is no figure: do not work one out by eye instead.
    Use ``value`` (no separators) in calculate for further arithmetic such as
    a share of the total.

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
        header_row: Only when a result's description shows the header was
            read wrongly: the number of the row that holds the column names
            (as the description numbers rows), or 0 when the sheet has no
            header row (columns are then "Column 1", "Column 2"…). It also
            addresses a second table further down the sheet, by its header row.
    """
    tables, error = await _resolve(context, document)
    if error is not None or tables is None:
        return error or {"error": "The spreadsheet could not be read."}
    parsed = [st.Filter(f.column, f.op, str(f.value)) for f in filters or []]
    return await asyncio.to_thread(
        run_query, tables, operation, sheet=sheet, column=column, function=function, group_by=group_by,
        filters=parsed, descending=descending, limit=limit, columns=columns,
        include_total_rows=include_total_rows, header_row=header_row,
    )
