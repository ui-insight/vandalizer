"""SearchSet CRUD service."""

from __future__ import annotations

import asyncio
import threading
import logging
import re
import uuid as uuid_mod
from typing import TYPE_CHECKING

from beanie import PydanticObjectId

from app.models.document import SmartDocument
from app.models.search_set import SearchSet, SearchSetItem
from app.models.system_config import SystemConfig
from app.schemas.skills import clean_when_to_use
from app.services import name_conflicts
from app.services.config_service import get_user_model_name
from app.services.extraction_engine import ExtractionEngine

if TYPE_CHECKING:
    from app.models.user import User

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# SearchSet CRUD
# ---------------------------------------------------------------------------

async def create_search_set(
    title: str,
    user_id: str,
    set_type: str,
    extraction_config: dict | None = None,
    team_id: str | None = None,
    when_to_use: str | None = None,
) -> SearchSet:
    await name_conflicts.ensure_search_set_title_available(title, set_type, user_id, team_id)
    if when_to_use is not None:
        extraction_config = _with_when_to_use(extraction_config, set_type, when_to_use)
    ss = SearchSet(
        title=title,
        uuid=str(uuid_mod.uuid4()),
        status="active",
        set_type=set_type,
        user_id=user_id,
        team_id=team_id,
        created_by_user_id=user_id,
        extraction_config=extraction_config or {},
    )
    await ss.insert()

    # Same reasoning as create_workflow: extraction sets are listed only through
    # library bookmarks, and LibraryTab made the bookmark in a second request
    # guarded on a personal library being loaded. A new set goes in the
    # creator's personal library even when stamped with their current team:
    # it reaches the team's library only when its owner shares it (support
    # ticket: a new Skill appeared in teammates' Team tab unshared).
    from app.models.library import LibraryItemKind
    from app.services import library_service

    await library_service.ensure_bookmark(
        library_service._persisted_id(ss), LibraryItemKind.SEARCH_SET, user_id,
    )
    return ss


async def list_search_sets(
    user: User | None = None,
    skip: int = 0,
    limit: int = 100,
    scope: str | None = None,
    search: str | None = None,
) -> list[SearchSet]:
    if user is None:
        return await SearchSet.find().skip(skip).limit(limit).to_list()

    # Scope queries to the user's current team (matches Library behavior)
    current_team = str(user.current_team) if user.current_team else None

    # Teammates' items follow the Library: those shared to the current team's
    # library, plus the team's legacy items (see team_visibility). The team
    # stamp alone used to list a teammate's never-shared item (#1164).
    from app.models.library import LibraryItemKind
    from app.services import team_visibility

    team_clauses = (
        await team_visibility.team_visible_clauses(current_team, LibraryItemKind.SEARCH_SET)
        if scope != "mine" else []
    )

    if scope == "mine":
        # User's own search sets within the current team
        query: dict = {"user_id": user.user_id}
        if current_team:
            query["team_id"] = {"$in": [current_team, None]}
    elif scope == "team":
        if not current_team:
            return []
        query = {"$or": team_clauses, "user_id": {"$ne": user.user_id}}
    else:
        # Default: user's own (in current team) + what the team can see
        if current_team:
            conditions: list[dict] = [
                {"user_id": user.user_id, "team_id": {"$in": [current_team, None]}},
                *team_clauses,
            ]
            query = {"$or": conditions}
        else:
            query = {"user_id": user.user_id}

    # Add text search filter
    if search:
        # Escape before it reaches $regex: a title containing (, +, [ or * is
        # ordinary text, not a pattern. Unescaped, searching for "C++ (v2)"
        # raises an invalid-pattern error and returns nothing.
        query["title"] = {"$regex": re.escape(search), "$options": "i"}

    return await SearchSet.find(query).skip(skip).limit(limit).to_list()


async def get_search_set(search_set_uuid: str) -> SearchSet | None:
    return await SearchSet.find_one(SearchSet.uuid == search_set_uuid)


def effective_extraction_config(ss: SearchSet | dict | None) -> dict:
    """Resolve the extraction config that should actually be used at run time.

    When the optimizer has applied a config (``extraction_config_override`` is
    set), that wins. Otherwise the user's authored ``extraction_config`` is
    returned. Both empty → returns an empty dict.

    Accepts either a SearchSet Beanie document or a raw pymongo dict (Celery
    tasks read with `db.search_set.find_one` and don't bother hydrating).

    All ExtractionEngine callers should resolve through this helper so the
    optimizer's apply-back is honored uniformly across extraction, verification,
    workflow, and passive tasks.
    """
    if ss is None:
        return {}
    if isinstance(ss, dict):
        override = ss.get("extraction_config_override")
        base = ss.get("extraction_config")
    else:
        override = getattr(ss, "extraction_config_override", None)
        base = ss.extraction_config
    if isinstance(override, dict) and override:
        return override
    return base if isinstance(base, dict) else {}


async def get_search_set_item(item_id: str) -> SearchSetItem | None:
    try:
        return await SearchSetItem.get(PydanticObjectId(item_id))
    except Exception:
        return None


def _with_when_to_use(config: dict | None, set_type: str, when_to_use: str) -> dict:
    """A Skill's "when to use" line lives in its config beside the creation
    text, so cloning, sharing and export carry it. Other kinds have none."""
    merged = dict(config or {})
    if set_type != "prompt":
        return merged
    line = clean_when_to_use(when_to_use)
    if line:
        merged["when_to_use"] = line
    else:
        merged.pop("when_to_use", None)
    return merged


async def update_search_set(
    search_set_uuid: str, title: str | None = None, extraction_config: dict | None = None,
    when_to_use: str | None = None,
) -> SearchSet | None:
    ss = await get_search_set(search_set_uuid)
    if not ss:
        return None
    if title is not None:
        if title != ss.title:
            await name_conflicts.ensure_search_set_title_available(
                title, ss.set_type, ss.user_id, ss.team_id, exclude_uuid=ss.uuid,
            )
        ss.title = title
    if extraction_config is not None:
        ss.extraction_config = extraction_config
    if when_to_use is not None:
        ss.extraction_config = _with_when_to_use(ss.extraction_config, ss.set_type, when_to_use)
    await ss.save()
    return ss


async def delete_search_set(search_set_uuid: str) -> bool:
    ss = await get_search_set(search_set_uuid)
    if not ss:
        return False
    # Delete associated items
    await SearchSetItem.find(SearchSetItem.searchset == search_set_uuid).delete()
    # ...and its test cases, which only mean something with their extraction:
    # left behind, they could not be run and blocked nothing but the
    # management API, which could no longer authorize changing them.
    from app.models.extraction_test_case import ExtractionTestCase

    await ExtractionTestCase.find(ExtractionTestCase.search_set_uuid == search_set_uuid).delete()
    await ss.delete()
    return True


async def clone_search_set(search_set_uuid: str, user_id: str) -> SearchSet | None:
    original = await get_search_set(search_set_uuid)
    if not original:
        return None
    new_uuid = str(uuid_mod.uuid4())
    copy_title = await name_conflicts.next_available_name(
        f"{original.title} (Copy)",
        lambda t: name_conflicts.search_set_title_taken(
            t, original.set_type, user_id, original.team_id,
        ),
    )
    clone = SearchSet(
        title=copy_title,
        uuid=new_uuid,
        status="active",
        set_type=original.set_type,
        user_id=user_id,
        team_id=original.team_id,
        created_by_user_id=user_id,
        extraction_config=original.extraction_config,
    )
    await clone.insert()

    # Clone items
    items = await original.get_items()
    for item in items:
        new_item = SearchSetItem(
            searchphrase=item.searchphrase,
            searchset=new_uuid,
            searchtype=item.searchtype,
            title=item.title,
            user_id=user_id,
            is_optional=item.is_optional,
            enum_values=item.enum_values,
            description=item.description,
        )
        await new_item.insert()

    # A clone of a set that is in its team's library belongs there too, not in
    # the copier's personal library (#673). The clone keeps the original's
    # team stamp either way, but that stamp is on every set, shared or not, so
    # a clone of an unshared set goes to the copier's personal library.
    from app.models.library import LibraryItemKind
    from app.services import library_service

    shared = await library_service.in_team_library(
        library_service._persisted_id(original), LibraryItemKind.SEARCH_SET, original.team_id,
    )
    await library_service.ensure_bookmark(
        library_service._persisted_id(clone), LibraryItemKind.SEARCH_SET, user_id,
        team_id=original.team_id if shared else None,
    )

    return clone


# ---------------------------------------------------------------------------
# SearchSetItem CRUD
# ---------------------------------------------------------------------------

async def update_item(
    item_id: str,
    searchphrase: str | None = None,
    title: str | None = None,
    is_optional: bool | None = None,
    enum_values: list[str] | None = None,
    description: str | None = None,
) -> SearchSetItem | None:
    item = await SearchSetItem.get(PydanticObjectId(item_id))
    if not item:
        return None
    if searchphrase is not None:
        item.searchphrase = searchphrase
    if title is not None:
        item.title = title
    if is_optional is not None:
        item.is_optional = is_optional
    if enum_values is not None:
        item.enum_values = enum_values
    if description is not None:
        # An empty string clears it.
        item.description = description.strip() or None
    await item.save()
    return item


async def add_item(
    search_set_uuid: str,
    searchphrase: str,
    searchtype: str = "extraction",
    title: str | None = None,
    user_id: str | None = None,
    is_optional: bool = False,
    enum_values: list[str] | None = None,
    description: str | None = None,
) -> SearchSetItem:
    item = SearchSetItem(
        searchphrase=searchphrase,
        searchset=search_set_uuid,
        searchtype=searchtype,
        title=title or searchphrase,
        user_id=user_id,
        is_optional=is_optional,
        enum_values=enum_values or [],
        description=(description or "").strip() or None,
    )
    await item.insert()
    return item


async def list_items(search_set_uuid: str) -> list[SearchSetItem]:
    items = await SearchSetItem.find(SearchSetItem.searchset == search_set_uuid).to_list()
    # Respect item_order if set on the parent SearchSet
    ss = await SearchSet.find_one(SearchSet.uuid == search_set_uuid)
    if ss and ss.item_order:
        order_map = {oid: idx for idx, oid in enumerate(ss.item_order)}
        items.sort(key=lambda it: order_map.get(str(it.id), len(order_map)))
    return items


async def reorder_items(search_set_uuid: str, item_ids: list[str]) -> bool:
    ss = await SearchSet.find_one(SearchSet.uuid == search_set_uuid)
    if not ss:
        return False
    ss.item_order = item_ids
    await ss.save()
    return True


async def delete_item(item_id: str) -> bool:
    item = await get_search_set_item(item_id)
    if not item:
        return False
    await item.delete()
    return True


async def get_extraction_keys(search_set_uuid: str) -> list[str]:
    """Get list of extraction key phrases for a search set."""
    items = await SearchSetItem.find(
        SearchSetItem.searchset == search_set_uuid,
        SearchSetItem.searchtype == "extraction",
    ).to_list()
    return [item.searchphrase for item in items]


async def get_extraction_field_metadata(search_set_uuid: str) -> list[dict]:
    """Get per-field metadata (is_optional, enum_values) for a search set."""
    items = await SearchSetItem.find(
        SearchSetItem.searchset == search_set_uuid,
        SearchSetItem.searchtype == "extraction",
    ).to_list()
    return [
        {
            "key": item.searchphrase,
            "is_optional": item.is_optional,
            "enum_values": item.enum_values,
            "description": item.description,
        }
        for item in items
    ]


# Values that mean "the model found nothing", not a real data point. Excluded
# from the numeric/text vote so a numeric field that is often blank isn't
# misread as text.
_NUMERIC_SAMPLE_SENTINELS = {"", "n/a", "na", "none", "null", "-", "—",
                             "not found", "not applicable", "unknown"}


async def infer_numeric_fields(search_set_uuid: str, sample_runs: int = 5) -> dict[str, bool]:
    """Classify each field as numeric or not from recently-validated values.

    Walks the most recent validation runs for this search set and tallies, per
    field, how many real extracted values parse as numbers (reusing the same
    parser the cross-field validator uses). Returns ``{field_name: bool}`` only
    for fields with a confident verdict — fields never validated, or whose
    sample is too small or too mixed to call, are omitted so the caller falls
    back to name/enum heuristics.

    Used by the cross-field rule suggester to keep text fields out of numeric
    sum_equals rules.
    """
    from app.models.validation_run import ValidationRun
    from app.services.cross_field_validation import _try_parse_number

    runs = (
        await ValidationRun.find(
            ValidationRun.item_kind == "search_set",
            ValidationRun.item_id == search_set_uuid,
            ValidationRun.run_type == "extraction",
        )
        .sort("-created_at")
        .limit(sample_runs)
        .to_list()
    )

    # field_name -> [numeric_count, total_count]
    tallies: dict[str, list[int]] = {}
    for run in runs:
        snapshot = run.result_snapshot or {}
        for tc in snapshot.get("test_cases", []):
            for fr in tc.get("fields", []) or []:
                name = fr.get("field_name")
                if not name:
                    continue
                values = list(fr.get("extracted_values") or [])
                mcv = fr.get("most_common_value")
                if mcv is not None:
                    values.append(mcv)
                for v in values:
                    if v is None:
                        continue
                    s = str(v).strip()
                    if not s or s.lower() in _NUMERIC_SAMPLE_SENTINELS:
                        continue
                    tally = tallies.setdefault(name, [0, 0])
                    tally[1] += 1
                    if _try_parse_number(v) is not None:
                        tally[0] += 1

    verdicts: dict[str, bool] = {}
    for name, (numeric, total) in tallies.items():
        if total < 3:
            continue  # too few samples to call confidently
        frac = numeric / total
        if frac >= 0.8:
            verdicts[name] = True
        elif frac <= 0.2:
            verdicts[name] = False
    return verdicts


# ---------------------------------------------------------------------------
# Build from document (AI-powered field generation)
# ---------------------------------------------------------------------------

BUILD_FROM_DOC_SYSTEM_PROMPT = (
    "You are a data scientist working on a project to extract entities and their "
    "properties from a passage. You are tasked with extracting the entities and "
    "their properties from the following passage. Ensure all entity names are "
    "Human Readable with spaces, not underscores."
)

BUILD_FROM_DOC_USER_PROMPT = """Your job is to build an extraction set from the following information. \
Take the information given, and the instructions to extract the important information \
from this text. You will create an array of entities that an LLM could use and \
faithfully reproduce to extract the same values from this text every time. \
When asked to populate values for the entity types you return, it should give the user \
the important information from this document every time. \
Return JSON with the format {{"title": "Short Descriptive Name", "entities": ["value1", "value2", "etc"]}}. \
Do not nest values, keep the entities array flat and one-dimensional. \
Do not include the values, just the entity names in a single array of string values.

Important: The entity names should be Human Readable. Do not use underscores or camelCase. \
Use spaces and Title Case. For example, use "Invoice Number" instead of "invoice_number".

The "title" should be a short (3-8 word), specific, content-aware name for this kind of \
extraction template, reusable across similar documents. Prefer the document type plus a \
distinguishing identifier when one is clearly present (agency, program, award number, form \
number, contract ID, etc.). Examples: "NSF Award Notice Extraction", "NIH R01 Progress Report", \
"IRS Form 990 Extraction", "DOE SBIR Phase II Award". Avoid generic titles like "Extraction" \
or "Document Fields". Use Title Case. Do not include file extensions or timestamps.

Passage:
{doc_text}"""


async def suggest_fields_from_documents(
    document_uuids: list[str],
    user_id: str,
    model: str | None = None,
) -> tuple[list[str], str | None]:
    """Use an LLM to analyze documents and suggest extraction field names.

    Pure suggestion — does not persist to any SearchSet. Use this when you need
    AI-suggested fields without a saved set (e.g., inside the workflow editor's
    manual-fields path).

    Returns a tuple of (field_names, suggested_title). The suggested title is
    a short, content-aware name callers can use when the user didn't supply
    one explicitly; it may be None if the LLM didn't produce a usable value.
    """
    import json as _json
    from app.services.llm_service import create_chat_agent

    doc_text = ""
    for doc_uuid in document_uuids:
        doc = await SmartDocument.find_one(SmartDocument.uuid == doc_uuid)
        if doc and doc.raw_text:
            doc_text += doc.raw_text + "\n"

    if not doc_text.strip():
        return [], None

    if not model:
        model = await get_user_model_name(user_id)

    sys_config = await SystemConfig.get_config()
    sys_config_doc = sys_config.model_dump() if sys_config else {}

    agent = create_chat_agent(
        model,
        system_prompt=BUILD_FROM_DOC_SYSTEM_PROMPT,
        system_config_doc=sys_config_doc,
    )

    prompt = BUILD_FROM_DOC_USER_PROMPT.format(doc_text=doc_text[:100000])
    try:
        from app.services.metering import metered_async
        async with metered_async("kb_field_suggest", user_id=user_id):
            result = await agent.run(prompt)
    except Exception as e:
        raise RuntimeError(f"LLM call failed: {e}") from e
    response_text = result.output

    text = response_text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    try:
        parsed = _json.loads(text)
    except _json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}") + 1
        if start >= 0 and end > start:
            parsed = _json.loads(text[start:end])
        else:
            return [], None

    entities = parsed.get("entities", [])
    if not isinstance(entities, list):
        return [], None

    suggested_title = parsed.get("title")
    if isinstance(suggested_title, str):
        suggested_title = suggested_title.strip() or None
    else:
        suggested_title = None

    cleaned: list[str] = []
    for entity_name in entities:
        if not isinstance(entity_name, str) or not entity_name.strip():
            continue
        cleaned.append(entity_name.strip())
    return cleaned, suggested_title


async def build_from_documents(
    search_set_uuid: str,
    document_uuids: list[str],
    user_id: str,
    model: str | None = None,
) -> tuple[list[str], str | None]:
    """Suggest extraction fields from documents and persist them into a SearchSet.

    Returns (added_field_names, suggested_title).
    """
    entities, suggested_title = await suggest_fields_from_documents(document_uuids, user_id, model)
    return await add_fields(search_set_uuid, entities, user_id), suggested_title


async def add_fields(search_set_uuid: str, names: list[str], user_id: str) -> list[str]:
    """Persist extraction field names into a SearchSet. Returns the names added."""
    added = []
    for name in names:
        await add_item(search_set_uuid, name, searchtype="extraction", title=name, user_id=user_id)
        added.append(name)
    return added


# ---------------------------------------------------------------------------
# Run extraction
# ---------------------------------------------------------------------------

_COMBINED_CONTEXT_SEP = "\n\n---\n\n"


def merge_combined_context(
    doc_texts: list[str], doc_metadata: list[dict],
) -> tuple[str, dict]:
    """Merge per-document texts and markers into one extraction context.

    Markers and per-doc spans are re-offset into the merged text so source
    passages still resolve to the right page and document. Marker provenance
    is restored *per document, before the shift*: uniform spacing is how
    legacy interpolated page markers are recognized, and merging destroys
    that signature — and one modern document's already-flagged markers would
    exempt a legacy sibling's from detection entirely.
    """
    from app.services.page_locator import with_marker_provenance

    sep = _COMBINED_CONTEXT_SEP
    merged_parts: list[str] = []
    merged_markers: list[dict] = []
    doc_spans: list[dict] = []
    cursor = 0
    for text, meta in zip(doc_texts, doc_metadata):
        if not text:
            continue
        if merged_parts:
            cursor += len(sep)
        for m in with_marker_provenance(meta.get("text_markers")) or []:
            merged_markers.append({**m, "char_offset": m.get("char_offset", 0) + cursor})
        doc_spans.append({
            "start": cursor,
            "end": cursor + len(text),
            "uuid": meta.get("uuid"),
            "title": meta.get("title"),
        })
        merged_parts.append(text)
        cursor += len(text)
    return sep.join(merged_parts), {
        "uuid": None,
        "title": None,
        "text_markers": merged_markers,
        "doc_spans": doc_spans,
    }


def _flag_no_extractable_text(
    document_warnings: list[dict] | None, doc_uuid: str | None, title: str | None,
) -> None:
    """Upsert a per-document ``no_extractable_text`` warning entry.

    One writer for the three disclosure points (nothing-readable pre-flight,
    combined-context merge, engine-skipped documents) so the entry shape and
    dedupe rule cannot drift between them.
    """
    if document_warnings is None:
        return
    from app.services import document_service

    entry = next(
        (w for w in document_warnings if w.get("document_uuid") == doc_uuid),
        None,
    )
    if entry is not None:
        if "no_extractable_text" not in entry["codes"]:
            entry["codes"].append("no_extractable_text")
            # Recompose: the strip renders `text`, so leaving it stale told
            # the user the document was merely thin when it in fact
            # contributed nothing — the severer caveat rendering as the
            # milder one.
            entry["text"] = document_service.warning_text_for_codes(entry["codes"])
        return
    document_warnings.append({
        "document_uuid": doc_uuid,
        "title": title or doc_uuid,
        "codes": ["no_extractable_text"],
        "text": document_service.warning_text_for_codes(["no_extractable_text"]),
    })


def _flag_spreadsheet_read_in_parts(document_warnings: list[dict] | None, read: dict) -> None:
    """Record that a spreadsheet was read in parts (``ExtractionEngine.spreadsheet_reads``).

    The words are the engine's, which knows the sheets, rows and parts; they
    are added to any caveat the document already carries.
    """
    if document_warnings is None:
        return
    from app.services.spreadsheet_parts import READ_IN_PARTS_CODE

    doc_uuid = read.get("document_uuid")
    text = str(read.get("text") or "")
    entry = next((w for w in document_warnings if w.get("document_uuid") == doc_uuid), None)
    if entry is None:
        entry = {
            "document_uuid": doc_uuid,
            "title": read.get("title") or doc_uuid,
            "codes": [READ_IN_PARTS_CODE],
            "text": text,
        }
        document_warnings.append(entry)
    elif READ_IN_PARTS_CODE not in entry["codes"]:
        entry["codes"].append(READ_IN_PARTS_CODE)
        entry["text"] = "; ".join(t for t in (entry.get("text"), text) if t)
    # Fields the parts gave different values for, left empty in the result.
    # Named apart from the sentence so a caller about to keep these values
    # (a test case's expected values) can leave them out.
    if read.get("conflict_fields"):
        entry["conflict_fields"] = list(read["conflict_fields"])


async def run_extraction_sync(
    search_set_uuid: str,
    document_uuids: list[str],
    user_id: str,
    model: str | None = None,
    extraction_config_override: dict | None = None,
    combined_context: bool = False,
    capture_sources: bool = False,
    document_warnings: list[dict] | None = None,
    result_documents: list | None = None,
    spreadsheet_call_budget: int | None = None,
    stop_event: "threading.Event | None" = None,
) -> list:
    """Run extraction synchronously via asyncio.to_thread.

    ``result_documents``, when given, is filled with one entry per returned
    entity: the uuid of the document it came from (None for a combined-context
    run, whose one text is every document). A document can yield no entity or
    several, so a caller must not pair result *i* with document *i*.

    ``spreadsheet_call_budget`` and ``stop_event`` are for a caller that can
    only wait so long (see ``ExtractionEngine``): a spreadsheet whose parts
    would need more model calls than the budget is refused before any call,
    and setting the event stops a run between documents and parts.

    With ``capture_sources``, each returned entity carries a
    ``SOURCE_KEY`` sidecar mapping field names to the verified verbatim
    passage + page the value came from (see ``extraction_sources``).

    ``document_warnings``, when given, collects one entry per input document
    whose stored text is known to be degraded — garbled, or only part of the
    document — or that contributed nothing to the run at all (code
    ``no_extractable_text``: no stored text and no loadable file). Chat
    already warned about these; extraction did not, which is the surface
    where being quietly wrong costs the most. Passed as an out-list
    rather than returned so the historical ``list[entity]`` return stands.
    """
    keys = await get_extraction_keys(search_set_uuid)
    if not keys:
        logger.warning(
            "Extraction skipped: search_set %s has no extraction keys",
            search_set_uuid,
        )
        return []

    # Wait for any documents still being processed (e.g. file uploads where
    # text extraction hasn't finished yet) before reading their text.
    import asyncio as _asyncio
    _PROCESSING_POLL_INTERVAL = 3  # seconds
    _PROCESSING_TIMEOUT = 90  # seconds
    _waited = 0
    while _waited < _PROCESSING_TIMEOUT:
        still_processing = await SmartDocument.find(
            {"uuid": {"$in": document_uuids}, "processing": True},
        ).count()
        if still_processing == 0:
            break
        await _asyncio.sleep(_PROCESSING_POLL_INTERVAL)
        _waited += _PROCESSING_POLL_INTERVAL
    else:
        still_processing = await SmartDocument.find(
            {"uuid": {"$in": document_uuids}, "processing": True},
        ).count()
        if still_processing:
            logger.warning(
                "Extraction proceeding after %ds with %d/%d docs still processing "
                "for search_set %s — results will likely be empty for those docs",
                _PROCESSING_TIMEOUT, still_processing, len(document_uuids),
                search_set_uuid,
            )

    # Pre-load document texts and file paths
    import os
    from app.config import Settings
    upload_dir = Settings().upload_dir

    doc_texts: list[str] = []
    doc_file_paths: list[str] = []
    doc_metadata: list[dict] = []
    empty_text_docs: list[str] = []
    from app.services import document_service
    for doc_uuid in document_uuids:
        doc = await SmartDocument.find_one(SmartDocument.uuid == doc_uuid)
        if doc is not None and document_warnings is not None:
            # Completeness codes only. hidden_text_unchecked is the INVERSE
            # risk — extra unvetted content, not missing content — and the
            # strip headlines these as "not read in full"; chat keeps the two
            # apart for the same reason (see document_service's
            # COMPLETENESS_WARNING_CODES).
            codes = [
                c for c in document_service.ingestion_warnings(doc)
                if c in document_service.COMPLETENESS_WARNING_CODES
            ]
            if document_service.is_extraction_low_quality(doc):
                codes.append("low_quality_text")
            if codes:
                document_warnings.append({
                    "document_uuid": doc_uuid,
                    "title": doc.title or doc_uuid,
                    "codes": codes,
                    "text": document_service.warning_text_for_codes(codes),
                })
        doc_metadata.append({
            "uuid": doc_uuid,
            "title": doc.title if doc else None,
            "text_markers": (doc.text_markers if doc else None) or [],
            # A spreadsheet too large for the model is read in parts of rows
            # (#1280); the engine needs to know which texts are spreadsheets.
            "extension": (doc.extension if doc else None) or "",
        })
        if doc and doc.raw_text:
            doc_texts.append(doc.raw_text)
        else:
            # Placeholder to keep indices aligned with doc_file_paths
            doc_texts.append("")
            if doc:
                empty_text_docs.append(
                    f"{doc_uuid}(status={getattr(doc, 'task_status', None)!r})"
                )
        if doc and doc.path:
            doc_file_paths.append(os.path.join(upload_dir, doc.path))
        else:
            doc_file_paths.append("")

    if empty_text_docs:
        logger.warning(
            "Extraction has %d/%d docs with empty raw_text for search_set %s: %s",
            len(empty_text_docs), len(document_uuids), search_set_uuid,
            ", ".join(empty_text_docs),
        )

    if not any(doc_texts) and not any(doc_file_paths):
        # Nothing readable at all. The empty result used to be
        # indistinguishable from "ran fine, zero matches" — record every
        # input document as contributing nothing so the run says so.
        for meta in doc_metadata:
            _flag_no_extractable_text(
                document_warnings, meta.get("uuid"), meta.get("title"),
            )
        return []

    # Combined context: merge all documents into a single text for extraction.
    if combined_context and len(doc_texts) > 1:
        # Combined mode reads text only (image mode unsupported below), so a
        # document with no stored text contributes nothing to the merge —
        # flag it here, because the post-run engine check cannot: the merge
        # collapses everything to one text and drops per-document indices.
        for text, meta in zip(doc_texts, doc_metadata):
            if not (text or "").strip():
                _flag_no_extractable_text(
                    document_warnings, meta.get("uuid"), meta.get("title"),
                )
        merged_text, merged_meta = merge_combined_context(doc_texts, doc_metadata)
        doc_texts = [merged_text]
        doc_metadata = [merged_meta]
        doc_file_paths = []  # image mode not supported for combined

    # Resolve model
    if not model:
        model = await get_user_model_name(user_id)

    # Load per-searchset config (optimizer override wins, else user's authored config)
    ss = await get_search_set(search_set_uuid)
    combined_override = {}
    combined_override.update(effective_extraction_config(ss))
    if extraction_config_override:
        combined_override.update(extraction_config_override)

    # Pre-fetch system config for sync engine
    sys_config = await SystemConfig.get_config()
    sys_config_doc = sys_config.model_dump() if sys_config else {}

    # Fetch field metadata for enum/optional hints
    field_metadata = await get_extraction_field_metadata(search_set_uuid)

    engine = ExtractionEngine(system_config_doc=sys_config_doc)
    engine.spreadsheet_call_budget = spreadsheet_call_budget
    engine.stop_event = stop_event

    # Run in thread to avoid blocking the event loop
    result = await asyncio.to_thread(
        engine.extract,
        extract_keys=keys,
        model=model,
        doc_texts=doc_texts,
        extraction_config_override=combined_override or None,
        field_metadata=field_metadata,
        doc_file_paths=doc_file_paths,
        capture_sources=capture_sources,
        doc_metadata=doc_metadata,
    )

    # A document the engine skipped entirely (unloadable file and/or no
    # extracted text) contributed zero entities; without an entry here the
    # run reads as "completed, this document just had no matches" — the
    # silent-green path #805 names. Indices are only meaningful for the
    # per-document run (combined context collapses to one merged text whose
    # emptiness the pre-flight above already handles).
    if not (combined_context and len(document_uuids) > 1):
        for idx in engine.skipped_doc_indices:
            if idx >= len(document_uuids):
                continue
            meta = doc_metadata[idx] if idx < len(doc_metadata) else {}
            _flag_no_extractable_text(
                document_warnings, document_uuids[idx], meta.get("title"),
            )

    # A spreadsheet read in parts was read in full, but no single request saw
    # all of it: the run says so, and what that means for the values.
    for read in engine.spreadsheet_reads:
        _flag_spreadsheet_read_in_parts(document_warnings, read)

    if result_documents is not None:
        combined = combined_context and len(document_uuids) > 1
        for idx in engine.result_doc_indices[:len(result)]:
            result_documents.append(None if combined or idx >= len(document_uuids) else document_uuids[idx])

    return result
