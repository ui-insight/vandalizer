"""Reconcile assistant extraction summaries with the actual extraction result."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

_OF_FIELDS = re.compile(r"\b(\d+)\s+of\s+(\d+)\s+fields\b", re.IGNORECASE)
_POPULATED = re.compile(r"(?<!of )\b(\d+)\s+fields\s+(?:were\s+)?(?:successfully\s+)?(?:extracted|populated)\b", re.IGNORECASE)
_NOT_STATED = re.compile(r"\b(\d+)\s+fields\s+(?:(?:are|were)\s+)?(?:not stated|empty)\b", re.IGNORECASE)
_RETURNED_NOT_STATED = re.compile(r"\b(\d+)\s+fields\s+returned(?:\s+as)?\s+[\"“']?Not stated[\"”']?", re.IGNORECASE)
_CAME_BACK_EMPTY = re.compile(r"\b(\d+)\s+fields\s+came\s+back\s+empty\b", re.IGNORECASE)
_ALL_FIELDS = re.compile(r"\ball\s+(\d+)\s+fields\b", re.IGNORECASE)
_OUT_OF_TOTAL = re.compile(r"\b(\d+)\s+fields\s+with\s+verified\s+sources\s+out\s+of\s+(\d+)\s+total\s+fields\b", re.IGNORECASE)
_COMPLETE_TABLE_REQUEST = re.compile(
    r"\b(?:show|list|include|give)\b[^\n]*\b(?:every|all)\b[^\n]*\bfields?\b"
    r"|\bshow every field\b",
    re.IGNORECASE,
)
_PREVIOUSLY_VALIDATED = re.compile(r"\s*\(previously validated\)", re.IGNORECASE)
_TEMPLATE_IS_VERIFIED = re.compile(r"\bThe template is verified\b", re.IGNORECASE)


def _results(ctx: RunContext["AgenticChatDeps"]) -> list[dict]:
    messages: list[ModelMessage] = []
    for message in ctx.messages or []:
        if isinstance(message, ModelRequest) and any(isinstance(part, UserPromptPart) for part in message.parts):
            messages = []
        else:
            messages.append(message)
    results = []
    for message in messages:
        for part in getattr(message, "parts", ()):
            if not isinstance(part, ToolReturnPart) or part.tool_name != "run_extraction":
                continue
            content = part.content
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except ValueError:
                    continue
            if isinstance(content, dict) and isinstance(content.get("fields"), list):
                results.append(content)
    return results


def _filled(value: object) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def _entity_counts(result: dict) -> list[tuple[int, int, int]]:
    """(total, populated, empty) for each entity, over the template's fields."""
    fields = result["fields"]
    counts = []
    for entity in result.get("entities") or []:
        if not isinstance(entity, dict):
            continue
        populated = sum(_filled(entity.get(field)) for field in fields)
        counts.append((len(fields), populated, len(fields) - populated))
    return counts


def _counts(result: dict) -> tuple[int, int, int]:
    """Counts across the whole result: fields × entities, so populated ≤ total.

    One entity gives the plain per-document counts; several give the sum, so a
    reply that totals them ("16 of 20 fields") reads as correct too.
    """
    per_entity = _entity_counts(result)
    if not per_entity:
        total = len(result["fields"])
        return total, 0, total
    total = sum(item[0] for item in per_entity)
    populated = sum(item[1] for item in per_entity)
    return total, populated, total - populated


def _missing_fields(output: str, result: dict, user_message: str) -> list[str]:
    if not _COMPLETE_TABLE_REQUEST.search(user_message):
        return []
    normalized = output.casefold()
    return [field for field in result["fields"] if field.casefold() not in normalized]


def _cell(value: object) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return "Not stated"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, dict)):
        value = json.dumps(value, ensure_ascii=False)
    return str(value).replace("|", "\\|").replace("\n", " ")


def _source_label(source: object) -> str:
    if not isinstance(source, dict) or not source.get("quote"):
        return "Not traced"
    title = str(source.get("document_title") or "Source")
    page = source.get("page")
    label = f"{title}, p. {page}" if isinstance(page, int) else title
    return label if source.get("verified") else f"{label} · not verified"


def _complete_extraction_table(result: dict, populated: int, empty: int) -> str:
    """Render the requested full result without relying on model completeness."""
    lines = [
        f"Here are the extraction results from **{result.get('extraction_set') or 'the extraction template'}**.",
        "",
        "| Field | Value | Source |",
        "| :--- | :--- | :--- |",
    ]
    entities = result.get("entities") or []
    sources = result.get("sources") or []
    for entity_index, entity in enumerate(entities):
        if not isinstance(entity, dict):
            continue
        if len(entities) > 1:
            lines.extend([f"| **Entity {entity_index + 1}** | — | — |"])
        entity_sources = sources[entity_index] if entity_index < len(sources) else {}
        for field in result["fields"]:
            value = entity.get(field)
            source = _source_label(entity_sources.get(field)) if value not in (None, "", [], {}) else "—"
            lines.append(f"| {_cell(field)} | {_cell(value)} | {_cell(source)} |")
    lines.extend(["", f"**Summary:** {populated} fields were populated; {empty} fields are not stated in the document.", ""])
    return "\n".join(lines)


_EACH_ENTITY = re.compile(r"\b(?:each|every|per)\s+(?:document|file|entity|record|proposal|award)s?\b", re.IGNORECASE)
_STATEMENT_SPLIT = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-Z*])")


def _stated_counts(statement: str) -> list[tuple[str, int]]:
    """The (kind, number) counts one statement makes: kind is total, populated or empty."""
    stated: list[tuple[str, int]] = []
    for pattern in (_OF_FIELDS, _OUT_OF_TOTAL):
        for match in pattern.finditer(statement):
            stated += [("populated", int(match.group(1))), ("total", int(match.group(2)))]
    stated += [("populated", int(match.group(1))) for match in _POPULATED.finditer(statement)]
    stated += [
        ("empty", int(match.group(1)))
        for pattern in (_NOT_STATED, _RETURNED_NOT_STATED, _CAME_BACK_EMPTY)
        for match in pattern.finditer(statement)
    ]
    stated += [("total", int(match.group(1))) for match in _ALL_FIELDS.finditer(statement)]
    return stated


def _mismatches(output: str, result: dict) -> bool:
    """Whether a statement's counts fit no single (total, populated, empty) triple.

    The numbers one statement gives are checked together, against one entity's
    counts or the total across entities: "8 populated; 7 not stated" is wrong
    when one entity has 8 of 10 and another 3 of 10, though each number alone
    matches something. "Each document" wording is accepted only when every
    entity has that same count.
    """
    per_entity = _entity_counts(result)
    overall = _counts(result)
    shared = set(per_entity) if len(set(per_entity)) == 1 else set()
    for statement in _STATEMENT_SPLIT.split(output):
        stated = _stated_counts(statement)
        if not stated:
            continue
        valid = shared if _EACH_ENTITY.search(statement) and len(per_entity) > 1 else {overall, *per_entity}
        if _fits(stated, valid):
            continue
        # "Proposal A: 8 of 10 fields populated; Proposal B: 3 of 10 fields
        # populated": one sentence, a full count per document. Each clause that
        # gives its own total and populated count is checked on its own; a
        # clause with only part of a count ("7 not stated") still has to fit
        # with the rest of the sentence.
        clauses = [_stated_counts(clause) for clause in _CLAUSE_SPLIT.split(statement)]
        clauses = [clause for clause in clauses if clause]
        if len(clauses) > 1 and all({"total", "populated"} <= {kind for kind, _ in clause} for clause in clauses):
            if all(_fits(clause, valid) for clause in clauses):
                continue
        return True
    return False


_COUNT_INDEX = {"total": 0, "populated": 1, "empty": 2}
_CLAUSE_SPLIT = re.compile(r";\s*|,\s*(?=[A-Z(]|and\b)|\s+and\s+(?=[A-Z])")


def _fits(stated: list[tuple[str, int]], valid: set[tuple[int, int, int]]) -> bool:
    return any(all(triple[_COUNT_INDEX[kind]] == number for kind, number in stated) for triple in valid)


def _correct_counts(output: str, total: int, populated: int, empty: int) -> str:
    output = _OF_FIELDS.sub(f"{populated} of {total} fields", output)
    output = _POPULATED.sub(
        lambda match: f"{populated} fields were {'populated' if 'populated' in match.group(0).lower() else 'extracted'}",
        output,
    )
    output = _NOT_STATED.sub(f"{empty} fields are not stated", output)
    output = _RETURNED_NOT_STATED.sub(f"{empty} fields are not stated", output)
    output = _CAME_BACK_EMPTY.sub(f"{empty} fields are not stated", output)
    output = _ALL_FIELDS.sub(f"all {total} fields", output)
    output = _OUT_OF_TOTAL.sub(f"{populated} fields with verified sources out of {total} total fields", output)
    return output


def require_reconciled_extraction_counts(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Retry once on wrong totals, then correct only the numeric phrases."""
    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    results = _results(ctx)
    if not results:
        return output
    result = results[-1]
    # Catalog verification is not a measured validation run. Preserve the
    # catalog fact without implying test cases, a score, or prior evaluation.
    output = _PREVIOUSLY_VALIDATED.sub("", output)
    output = _TEMPLATE_IS_VERIFIED.sub("The template is marked verified in the catalog", output)
    total, populated, empty = _counts(result)
    per_entity = _entity_counts(result)
    missing_fields = _missing_fields(output, result, getattr(deps, "user_message", "") or "")
    if not _mismatches(output, result) and not missing_fields:
        return output
    if getattr(deps, "extraction_count_retry_used", False):
        if missing_fields:
            return _complete_extraction_table(result, populated, empty)
        if len(per_entity) > 1:
            # Which entity, or the total, a wrong count meant is ambiguous;
            # a rewrite could only guess, so leave the reply as the model wrote it.
            return output
        return _correct_counts(output, total, populated, empty)
    deps.extraction_count_retry_used = True
    field_count = len(result["fields"])
    completeness = (
        f" Include all {field_count} fields by name, including empty fields, with their sources."
        if missing_fields else ""
    )
    if len(per_entity) > 1:
        breakdown = "; ".join(
            f"entity {index}: {count} populated and {blank} not stated"
            for index, (_, count, blank) in enumerate(per_entity, start=1)
        )
        summary = (
            f"The extraction result has {field_count} fields for each of {len(per_entity)} entities "
            f"({breakdown}; {populated} of {total} populated in all)."
        )
    else:
        summary = f"The extraction result has {total} fields: {populated} populated and {empty} not stated."
    raise ModelRetry(
        f"{summary} "
        "Correct every field count in your summary to match those values. Preserve the complete "
        f"field table and do not change any extracted value or supporting source.{completeness}"
    )
