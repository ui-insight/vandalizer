"""Export / Import service for workflows, search sets, and verified catalogs."""

from __future__ import annotations

import datetime
import logging
import uuid as uuid_mod
from typing import TYPE_CHECKING

from beanie import Document, PydanticObjectId

if TYPE_CHECKING:
    from app.models.knowledge import KnowledgeBase
    from app.models.user import User

from app.models.extraction_test_case import ExtractionTestCase
from app.models.library import LibraryItemKind
from app.models.search_set import SearchSet, SearchSetItem
from app.models.workflow import Workflow, WorkflowStep, WorkflowStepTask
from app.services import name_conflicts, search_set_service, verification_service, workflow_service

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 2


def _persisted_id(document: Document) -> PydanticObjectId:
    if document.id is None:
        raise ValueError("The imported object has no saved database identity")
    return document.id


# ---------------------------------------------------------------------------
# Envelope helpers
# ---------------------------------------------------------------------------


def _envelope(export_type: str, user_email: str, items: list[dict]) -> dict:
    return {
        "vandalizer_export": True,
        "schema_version": SCHEMA_VERSION,
        "export_type": export_type,
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "exported_by": user_email,
        "items": items,
    }


def validate_export_data(data: dict) -> str | None:
    """Return an error string if *data* is not a valid export envelope, else None."""
    if not isinstance(data, dict):
        return "Invalid JSON: expected an object"
    if not data.get("vandalizer_export"):
        return "Not a Vandalizer export file (missing vandalizer_export flag)"
    if data.get("schema_version") not in (1, SCHEMA_VERSION):
        return f"Unsupported schema version (expected 1 or {SCHEMA_VERSION})"
    if data.get("export_type") not in ("workflow", "search_set", "knowledge_base", "catalog"):
        return "Unknown export_type"
    if not isinstance(data.get("items"), list) or len(data["items"]) == 0:
        return "Export file contains no items"
    return None


# ---------------------------------------------------------------------------
# Plain extraction definitions
# ---------------------------------------------------------------------------
# Chat writes extraction field lists as plain JSON, and users paste them into a
# file and upload it. That JSON has no export envelope, so it used to fail with
# "missing vandalizer_export flag", which tells the user nothing they can act on.

NOT_AN_EXTRACTION_FILE = (
    "This file isn't an extraction definition. Upload a file from an "
    "extraction's Export button, or JSON listing the fields to extract: for "
    'example [{"name": "Award number", "description": "The sponsor\'s award ID"}].'
)

_LIST_KEYS = ("items", "fields", "extraction_fields", "extractions", "search_phrases", "searchphrases")
_TITLE_KEYS = ("title", "name", "extraction_name", "extraction_set_name", "set_name")
_FIELD_NAME_KEYS = ("searchphrase", "search_phrase", "name", "field_name", "field", "title", "label", "key")
_DESCRIPTION_KEYS = ("description", "instructions", "instruction", "definition", "guidance", "prompt")
_ENUM_KEYS = ("enum_values", "allowed_values", "options", "enum", "choices")

MAX_PLAIN_FIELDS = 500


def _first_str(obj: dict, keys: tuple[str, ...]) -> str | None:
    for k in keys:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _plain_field(entry: object) -> dict | None:
    if isinstance(entry, str):
        return {"searchphrase": entry.strip()} if entry.strip() else None
    if not isinstance(entry, dict):
        return None
    name = _first_str(entry, _FIELD_NAME_KEYS)
    if not name:
        return None
    field: dict = {"searchphrase": name}
    description = _first_str(entry, _DESCRIPTION_KEYS)
    if description:
        field["description"] = description
    for k in _ENUM_KEYS:
        values = entry.get(k)
        if isinstance(values, list) and values and all(isinstance(v, (str, int, float)) for v in values):
            field["enum_values"] = [str(v) for v in values]
            break
    if isinstance(entry.get("is_optional"), bool):
        field["is_optional"] = entry["is_optional"]
    elif isinstance(entry.get("optional"), bool):
        field["is_optional"] = entry["optional"]
    elif isinstance(entry.get("required"), bool):
        field["is_optional"] = not entry["required"]
    return field


def plain_extraction_export(data: object, title: str | None = None) -> dict | None:
    """A search_set export envelope built from a plain field list, or None.

    Accepts a list of field names or field objects, an object holding such a
    list under a common key (``fields``, ``items`` …), or an object mapping
    each field name to its description. Field objects take their name from
    ``name``/``field_name``/``searchphrase``/… and their description, allowed
    values and optional flag from the usual spellings. Every entry must yield
    a field: a half-recognised file is refused rather than imported partly.
    """
    entries: object = None
    found_title = None
    if isinstance(data, list):
        entries = data
    elif isinstance(data, dict):
        found_title = _first_str(data, _TITLE_KEYS)
        for k in _LIST_KEYS:
            if isinstance(data.get(k), list):
                entries = data[k]
                break
        else:
            if data and all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
                entries = [{"name": k, "description": v} for k, v in data.items()]
    if not isinstance(entries, list) or not entries or len(entries) > MAX_PLAIN_FIELDS:
        return None
    fields = [_plain_field(e) for e in entries]
    if any(f is None for f in fields):
        return None
    return {
        "vandalizer_export": True,
        "schema_version": SCHEMA_VERSION,
        "export_type": "search_set",
        "items": [{
            "title": (title or found_title or "Uploaded extraction").strip(),
            "set_type": "extraction",
            "items": fields,
        }],
    }


# ---------------------------------------------------------------------------
# Workflow export / import
# ---------------------------------------------------------------------------


async def _embed_knowledge_base(kb_uuid: str, user: "User | None" = None) -> dict | None:
    """Portable description of a knowledge base a task references.

    Carries the catalog ``seed_id`` when the base came from the verified
    catalog, so the importer can bind the task to the same catalog base on
    the target install instead of asking the operator to pick it by hand.
    A base the exporter cannot open is described as "Unknown" and nothing
    more: the block is kept, since importing relies on it to clear the id
    and ask for a local knowledge base.
    """
    from app.models.knowledge import KnowledgeBase
    from app.services import access_control

    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
    if not kb:
        return None
    readable = user is not None and await access_control.get_authorized_knowledge_base(
        kb_uuid, user, allow_admin=True,
    )
    if not readable:
        return {"title": "Unknown", "description": None}
    embedded: dict = {"title": kb.title, "description": kb.description}
    resource_config = getattr(kb, "resource_config", None)
    seed_id = resource_config.get("seed_id") if isinstance(resource_config, dict) else None
    if isinstance(seed_id, str) and seed_id:
        embedded["seed_id"] = seed_id
    return embedded


async def _rebind_knowledge_base(
    embedded: dict, user_id: str, team_id: str | None,
) -> str | None:
    """The uuid of a local knowledge base matching an exported one, or None.

    Exact matches only — the same catalog seed first, then the exact title —
    and only among bases the importing user can see, so a workflow never
    silently binds to a stranger's base or a look-alike. A lookup failure
    counts as no match: the task is then left unbound with the note the
    editor shows, which is what happened before rebinding existed.
    """
    from app.models.knowledge import KnowledgeBase
    from app.services.knowledge_service import build_kb_list_query

    visible = build_kb_list_query(user_id, team_id, None, None) or {}
    conditions: list[dict] = []
    # The stand-in for a base the exporter could not open names nothing to
    # match on.
    if embedded.get("title") == "Unknown" and not embedded.get("description") and not embedded.get("seed_id"):
        return None
    seed_id = embedded.get("seed_id")
    if isinstance(seed_id, str) and seed_id:
        conditions.append({"resource_config.seed_id": seed_id})
    title = embedded.get("title")
    if isinstance(title, str) and title.strip():
        conditions.append({"title": title})
    for condition in conditions:
        try:
            kb = await KnowledgeBase.find_one({"$and": [visible, condition]})
        except Exception:  # noqa: BLE001
            return None
        uuid = getattr(kb, "uuid", None) if kb else None
        if isinstance(uuid, str) and uuid:
            return uuid
    return None


async def _rebind_many(
    embedded_list: list, user_id: str, team_id: str | None,
) -> tuple[list[str], list[str]]:
    """``(bound_uuids, unbound_titles)`` for a list of embedded bases."""
    bound: list[str] = []
    unbound: list[str] = []
    for embedded in embedded_list:
        if not isinstance(embedded, dict):
            continue
        uuid = await _rebind_knowledge_base(embedded, user_id, team_id)
        if uuid and uuid not in bound:
            bound.append(uuid)
        elif not uuid:
            unbound.append(embedded.get("title") or "Unknown")
    return bound, unbound


def _add_import_note(data: dict, note: str) -> None:
    """Add to a task's import note rather than replace it: a grounded task
    can lose both its knowledge bases and a selected document."""
    prev = data.get("_import_note")
    data["_import_note"] = f"{prev} {note}" if isinstance(prev, str) and prev else note


def _unbound_note(titles: list[str], *, what: str) -> str:
    quoted = ", ".join(f"\"{t}\"" for t in titles)
    plural = "s" if len(titles) != 1 else ""
    return (
        f"Originally referenced knowledge base{plural} {quoted} {what}. "
        f"No matching knowledge base was found here — please select a local "
        f"knowledge base{plural} for this step."
    )


async def _resolve_task_references(
    task_data: dict, task_name: str, user: "User | None" = None, *, internal: bool = False,
    workflow_id: str | None = None,
) -> dict:
    """Resolve external object references in a task and embed their data inline.

    This makes the export self-contained so it can be imported on a different
    system that doesn't share the same database.

    *user* is who is exporting. A knowledge base's or document's title goes
    into the file only if they can open it themselves: being able to view a
    workflow doesn't entitle someone to the names of everything it points at.
    The same goes for the text of a linked Library prompt or formatter.
    ``internal`` is for a read that hands nobody the file (the fingerprint):
    it takes the linked text whoever is asking.
    """
    data = dict(task_data)

    # --- Prompt / Formatter steps linked to a saved Library item: write the
    # item's current text into the step. A run takes its text from the item
    # (workflow_tasks._resolve_saved_prompt_formatter), and the inline copy
    # can be older, so without this the file would carry text the workflow
    # does not run, and its fingerprint would not change when the item does.
    # Only for an exporter who can open the item: otherwise the step keeps
    # the inline copy it already shows them.
    link_field, body_field = (
        ("saved_prompt_uuid", "prompt") if task_name == "Prompt"
        else ("saved_formatter_uuid", "format_template") if task_name in ("Formatter", "Format")
        else (None, None)
    )
    if link_field and body_field and isinstance(data.get(link_field), str) and data[link_field]:
        if internal:
            linked = await SearchSet.find_one(SearchSet.uuid == data[link_field])
        elif user is not None:
            from app.services import access_control

            linked = await access_control.get_authorized_search_set(data[link_field], user, allow_admin=True)
        else:
            linked = None
        if linked:
            first = await SearchSetItem.find_one(SearchSetItem.searchset == data[link_field])
            body = (first.searchphrase if first else None) or (linked.extraction_config or {}).get("content")
            if body:
                data[body_field] = body

    # --- Extraction tasks: embed the search set definition ---
    if task_name == "Extraction" and data.get("search_set_uuid"):
        ss_uuid = data["search_set_uuid"]
        if internal or user is None:
            # System exports (evaluations, fingerprints); every route passes
            # the exporter, which takes the branch below.
            ss = await SearchSet.find_one(SearchSet.uuid == ss_uuid)
        else:
            # As the editor shows it: the exporter's own access, or through
            # the workflow being exported (its creator's) (#1164).
            from app.services import access_control

            ss = await access_control.get_search_set_linked_by_workflow(ss_uuid, user, workflow_id)
            if ss is None and await SearchSet.find_one(SearchSet.uuid == ss_uuid) is not None:
                # The link travels without its definition; export_workflow
                # says so, and an import here clears it if it can't be opened.
                data["_import_note"] = (
                    "This step's extraction wasn't included in the export because the "
                    "exporter couldn't open it. Please select one of your own."
                )
        if ss:
            items = await SearchSetItem.find(
                SearchSetItem.searchset == ss_uuid,
                SearchSetItem.searchtype == "extraction",
            ).to_list()
            # Respect item_order
            if ss.item_order:
                order_map = {oid: idx for idx, oid in enumerate(ss.item_order)}
                items.sort(key=lambda i: order_map.get(str(i.id), len(order_map)))

            data["_embedded_search_set"] = {
                "title": ss.title,
                "extraction_config": ss.extraction_config,
                "domain": ss.domain,
                "cross_field_rules": ss.cross_field_rules,
                "items": [
                    {
                        "searchphrase": it.searchphrase,
                        "searchtype": it.searchtype,
                        "title": it.title,
                        "is_optional": it.is_optional,
                        "enum_values": it.enum_values,
                        "description": it.description,
                    }
                    for it in items
                ],
            }

    # --- KnowledgeBaseQuery tasks: embed KB metadata. A step saved with a
    # list mirrors its first base into kb_uuid for older readers; the list
    # is the whole truth, so only a single-base step embeds kb_uuid. ---
    kb_list = data.get("knowledge_bases") if task_name == "KnowledgeBaseQuery" else None
    if isinstance(kb_list, list) and any(kb_list):
        embedded_list = [
            e for e in [await _embed_knowledge_base(u, user) for u in kb_list if u]
            if e
        ]
        if embedded_list:
            data["_embedded_knowledge_bases"] = embedded_list
    elif task_name == "KnowledgeBaseQuery" and data.get("kb_uuid"):
        embedded = await _embed_knowledge_base(data["kb_uuid"], user)
        if embedded:
            data["_embedded_knowledge_base"] = embedded

    # --- Grounded tasks: embed every knowledge base they read, with the
    # queries that base is searched with, so import can rebind each one and
    # keep its queries ---
    grounding = data.get("kb_grounding")
    if isinstance(grounding, dict):
        from app.services.kb_grounding import grounding_targets

        grounding = dict(grounding)
        embedded_list = []
        for target in grounding_targets(grounding):
            embedded = await _embed_knowledge_base(target.kb_uuid, user)
            if embedded:
                embedded_list.append({**embedded, "queries": list(target.queries)})
        if embedded_list:
            grounding["_embedded_knowledge_bases"] = embedded_list
        # Pre-loaded run-time metadata never belongs in an export.
        grounding.pop("_kb_meta", None)
        data["kb_grounding"] = grounding
    data.pop("_kb_meta", None)

    # --- Tasks with selected_document_uuid: embed document title ---
    if data.get("input_source") == "select_document" and data.get("selected_document_uuid"):
        from app.models.document import SmartDocument
        doc = await SmartDocument.find_one(
            SmartDocument.uuid == data["selected_document_uuid"]
        )
        if doc:
            from app.services import access_control

            readable = user is not None and await access_control.get_authorized_document(
                data["selected_document_uuid"], user, allow_admin=True,
            )
            data["_embedded_document_ref"] = {
                "title": (getattr(doc, "title", None) or getattr(doc, "filename", None) or "Unknown") if readable else "Unknown",
                "uuid": data["selected_document_uuid"],
                "_portable": False,
                "_note": "This task references a specific document that must be re-selected after import.",
            }

    return data


async def export_workflow(
    workflow_id: str, user_email: str, user: "User | None" = None, *, with_evaluations: bool = True,
    internal: bool = False,
) -> dict:
    wf_data = await workflow_service.get_workflow(workflow_id)
    if not wf_data:
        raise ValueError("Workflow not found")

    # Also fetch the raw workflow for extra fields
    wf = await Workflow.get(PydanticObjectId(workflow_id))

    steps = []
    portability_warnings: list[str] = []
    for step in wf_data.get("steps", []):
        tasks = []
        for t in step.get("tasks", []):
            resolved_data = await _resolve_task_references(
                t.get("data", {}), t["name"], user, internal=internal, workflow_id=workflow_id,
            )
            tasks.append({"name": t["name"], "data": resolved_data})

            # Collect portability warnings for the user
            if resolved_data.get("_embedded_document_ref"):
                portability_warnings.append(
                    f"Step '{step['name']}' references a specific document "
                    f"(\"{resolved_data['_embedded_document_ref']['title']}\") "
                    f"that will need to be re-selected after import."
                )
            if t["name"] == "Extraction" and resolved_data.get("search_set_uuid") and not resolved_data.get("_embedded_search_set") and resolved_data.get("_import_note"):
                portability_warnings.append(
                    f"Step '{step['name']}' uses an extraction you can't open, so its definition was left out."
                )
            if t["name"] == "KnowledgeBaseQuery" and resolved_data.get("kb_uuid") and not resolved_data.get("_embedded_knowledge_base"):
                portability_warnings.append(
                    f"Step '{step['name']}' references a knowledge base that could not be found."
                )

        steps.append({
            "name": step["name"],
            "data": step.get("data", {}),
            "is_output": step.get("is_output", False),
            "tasks": tasks,
        })

    # Only include text-based validation inputs (exclude document references)
    validation_inputs = []
    for vi in (wf.validation_inputs if wf else []):
        if vi.get("type") == "text":
            validation_inputs.append({
                "type": "text",
                "text": vi.get("text", ""),
                "label": vi.get("label", ""),
            })

    item = {
        "name": wf_data["name"],
        "description": wf_data.get("description"),
        "steps": steps,
        "input_config": wf.input_config if wf else {},
        "output_config": wf.output_config if wf else {},
        "resource_config": wf.resource_config if wf else {},
        "validation_plan": wf.validation_plan if wf else [],
        "validation_inputs": validation_inputs,
    }
    if portability_warnings:
        item["portability_warnings"] = portability_warnings
    # The same value on every install with this exact workflow, so an
    # evaluation made elsewhere can say which workflow it is about.
    from app.services import workflow_fingerprint

    item["fingerprint"] = workflow_fingerprint.fingerprint(item)
    if with_evaluations:
        try:
            from app.services import external_evaluation_service

            evaluations = await external_evaluation_service.to_export(workflow_id, item["fingerprint"])
            if evaluations:
                item["evaluations"] = evaluations
        except Exception:
            logger.warning("Could not read the evaluations to export with workflow %s", workflow_id, exc_info=True)
    return _envelope("workflow", user_email, [item])


async def _keep_file_evaluations(item: dict, workflow_id: str, user_id: str) -> None:
    """Keep the evaluations a workflow file carries, for the workflow it was
    imported as. Never raises: they are notes about the workflow, and the
    import has already succeeded."""
    if not item.get("evaluations"):
        return
    try:
        from app.services import external_evaluation_service, workflow_fingerprint

        records = external_evaluation_service.parse_records(
            item["evaluations"], fingerprint=workflow_fingerprint.fingerprint(item),
        )
        await external_evaluation_service.store_imported(records, workflow_id, user_id)
    except Exception:
        logger.warning("Could not keep the evaluations in the file imported as workflow %s", workflow_id, exc_info=True)


_IMPORT_CLEARED_NOTE = (
    "This step referenced a {what} you don't have access to. Please select one of your own."
)


async def drop_unreadable_import_references(
    item: dict, user: "User", *, keep_fixed_documents: dict | None = None,
    keep_documents: "set[str] | None" = None, keep_knowledge_bases: "set[str] | None" = None,
    keep_linked_items: "set[str] | None" = None,
    links_also_for: "Workflow | None" = None,
) -> dict:
    """Clear, in place, what an import file points at that *user* can't open.

    A file can name a fixed document, a step's document, a Form Filler
    template or a knowledge base by id. Importing is a way of adding those to
    a workflow, so each needs the same access as adding it in the editor, and
    the import goes ahead without the ones the importer can't open:

    * a step's document, template or knowledge base is cleared with a note on
      the step, the way imports already treat references that don't travel;
    * a fixed document that exists here but isn't the importer's to read is
      left out. One that doesn't exist here (a file from another deployment)
      is kept: the Input tab and the run already report it as missing, which
      is more honest than quietly running on fewer documents.

    * a step's link to a Library extraction, prompt or formatter is cleared
      the same way. A run reads the linked item directly, so keeping a link
      the importer can't open would hand them its contents (#1164). The
      step keeps the inline text the file carries.

    The ``keep_*`` arguments are what the target workflow already uses when
    importing into an existing one; those are left as they are. A new link
    in a file imported into an existing workflow (*links_also_for*) must
    also be one that workflow's creator can open, since reads through it
    follow its creator.

    Raises ``ValueError`` for a file whose settings aren't in the shape the
    editor writes. Anything else could carry a reference past these checks
    and still be read back as one when the workflow is saved or run.
    """
    from app.services import access_control
    from app.services.fixed_document_access import fixed_document_uuids
    from app.services.step_knowledge_access import KB_TASK_NAME

    kept_fixed = set(fixed_document_uuids({**(keep_fixed_documents or {}), "trigger_type": None}))
    kept_documents = keep_documents or set()
    kept_kbs = keep_knowledge_bases or set()
    kept_links = keep_linked_items or set()
    readable: dict[str, bool] = {}
    link_readable: dict[str, bool] = {}
    link_owners: dict = {}

    async def clear_linked_items(data: dict) -> None:
        for key in access_control.LINKED_SEARCH_SET_KEYS:
            uuid = data.get(key)
            if not isinstance(uuid, str) or not uuid.strip() or uuid in kept_links:
                continue
            # The import replaces this one with a copy made from the file.
            if key == "search_set_uuid" and data.get("_embedded_search_set"):
                continue
            cache_key = f"{key}:{uuid}"
            if cache_key not in link_readable:
                # One that doesn't exist here (a file from another deployment)
                # is kept: it reads nothing, as for documents.
                from app.services.workflow_service import _link_refused

                link_readable[cache_key] = not await _link_refused(
                    uuid, user, links_also_for, link_owners,
                    allow_shared=access_control.shared_link_allowed(key),
                )
            if not link_readable[cache_key]:
                data[key] = ""
                data["_import_note"] = _IMPORT_CLEARED_NOTE.format(what="Library item")

    async def can_read(doc_uuid: str) -> bool:
        if doc_uuid not in readable:
            document = await access_control.get_authorized_document(doc_uuid, user, allow_admin=True)
            readable[doc_uuid] = bool(document and not document.soft_deleted)
        return readable[doc_uuid]

    kb_readable: dict[str, bool] = {}

    async def can_read_kb(kb_uuid: str) -> bool:
        if kb_uuid in kept_kbs:
            return True
        if kb_uuid not in kb_readable:
            kb_readable[kb_uuid] = bool(
                await access_control.get_authorized_knowledge_base(kb_uuid, user, allow_admin=True)
            )
        return kb_readable[kb_uuid]

    def _entry_uuid(entry: object) -> str:
        if isinstance(entry, dict):
            entry = entry.get("kb_uuid") or entry.get("uuid")
        return entry.strip() if isinstance(entry, str) else ""

    async def clear_knowledge_bases(holder: dict, data: dict) -> None:
        """Drop the bases of a list (a lookup over several, or a grounded
        task's) that the importer cannot open, as a single kb_uuid is."""
        dropped = False
        entries = holder.get("knowledge_bases")
        if isinstance(entries, list):
            kept = []
            for entry in entries:
                uuid = _entry_uuid(entry)
                if uuid and not await can_read_kb(uuid):
                    dropped = True
                    continue
                kept.append(entry)
            holder["knowledge_bases"] = kept
        legacy = holder.get("kb_uuid")
        if holder is not data and isinstance(legacy, str) and legacy.strip() and not await can_read_kb(legacy.strip()):
            holder["kb_uuid"] = ""
            dropped = True
        if dropped:
            data["_import_note"] = _IMPORT_CLEARED_NOTE.format(what="knowledge base")

    from app.models.document import SmartDocument

    malformed = ValueError("This file isn't a valid workflow export: its settings are not in the expected format.")

    config = item.get("input_config")
    if config is not None and not isinstance(config, dict):
        raise malformed
    if isinstance(config, dict) and config.get("fixed_documents") is not None:
        if not isinstance(config["fixed_documents"], list):
            raise malformed
        allowed = []
        for entry in config["fixed_documents"]:
            if not isinstance(entry, (dict, str)):
                raise malformed
            doc_uuid = (entry.get("uuid") if isinstance(entry, dict) else entry) or ""
            if not isinstance(doc_uuid, str) or not doc_uuid:
                continue
            if doc_uuid in kept_fixed or await can_read(doc_uuid):
                allowed.append(entry)
            elif not await SmartDocument.find_one(
                {"uuid": doc_uuid, "soft_deleted": {"$ne": True}},
            ):
                allowed.append(entry)  # not here at all: reported as missing
        config["fixed_documents"] = allowed

    async def clear_document(data: dict, key: str) -> None:
        doc_uuid = data.get(key)
        if isinstance(doc_uuid, str) and doc_uuid.strip() and doc_uuid not in kept_documents and not await can_read(doc_uuid.strip()):
            data[key] = ""
            data["_import_note"] = _IMPORT_CLEARED_NOTE.format(what="document")

    steps = item.get("steps")
    if steps is not None and not isinstance(steps, list):
        raise malformed
    for step in steps or []:
        if not isinstance(step, dict):
            raise malformed
        if step.get("data") is not None and not isinstance(step["data"], dict):
            raise malformed
        if isinstance(step.get("data"), dict):
            await clear_document(step["data"], "selected_document_uuid")
        tasks = step.get("tasks")
        if tasks is not None and not isinstance(tasks, list):
            raise malformed
        for task in tasks or []:
            if not isinstance(task, dict):
                raise malformed
            data = task.get("data")
            if data is None:
                continue
            # A list of pairs would be turned into a dict when saved.
            if not isinstance(data, dict):
                raise malformed
            await clear_document(data, "selected_document_uuid")
            await clear_document(data, "template_document_uuid")
            await clear_linked_items(data)
            kb_uuid = data.get("kb_uuid")
            if (
                task.get("name") == KB_TASK_NAME and isinstance(kb_uuid, str) and kb_uuid.strip()
                # With the embedded block the import clears the id itself.
                and not data.get("_embedded_knowledge_base") and kb_uuid.strip() not in kept_kbs
                and not await access_control.get_authorized_knowledge_base(kb_uuid.strip(), user, allow_admin=True)
            ):
                data["kb_uuid"] = ""
                data["_import_note"] = _IMPORT_CLEARED_NOTE.format(what="knowledge base")
            # With the embedded blocks the import binds each list itself.
            if task.get("name") == KB_TASK_NAME and not data.get("_embedded_knowledge_bases"):
                await clear_knowledge_bases(data, data)
            grounding = data.get("kb_grounding")
            if grounding is not None and not isinstance(grounding, dict):
                raise malformed
            if isinstance(grounding, dict) and not grounding.get("_embedded_knowledge_bases"):
                await clear_knowledge_bases(grounding, data)
    return item


async def _reconstruct_task_references(
    task_data: dict,
    task_name: str,
    user_id: str,
    team_id: str | None,
) -> dict:
    """Reconstruct external objects from embedded data in an imported task.

    For v2 exports, embedded search set / KB data is used to create new local
    objects.  For v1 exports (no embedded data), the original UUID references
    are preserved as-is (they may or may not work on the target system).
    """
    data = dict(task_data)

    # --- Formatter tasks: canonicalize the template field name ---
    # Older exports store the format template under "prompt" (the same key the
    # Prompt task uses). The editor and engine canonical key is "format_template".
    if task_name in ("Formatter", "Format") and "format_template" not in data and "prompt" in data:
        data["format_template"] = data.pop("prompt")

    # --- Extraction tasks: create a new SearchSet from embedded data ---
    if task_name == "Extraction" and data.get("_embedded_search_set"):
        embedded = data.pop("_embedded_search_set")
        new_uuid = str(uuid_mod.uuid4())
        new_ss = SearchSet(
            title=f"{embedded['title']} (Imported)",
            uuid=new_uuid,
            status="active",
            set_type="extraction",
            user_id=user_id,
            team_id=team_id,
            created_by_user_id=user_id,
            extraction_config=embedded.get("extraction_config", {}),
            domain=embedded.get("domain"),
            cross_field_rules=embedded.get("cross_field_rules", []),
        )
        await new_ss.insert()

        for field in embedded.get("items", []):
            new_item = SearchSetItem(
                searchphrase=field["searchphrase"],
                searchset=new_uuid,
                searchtype=field.get("searchtype", "extraction"),
                title=field.get("title", field["searchphrase"]),
                user_id=user_id,
                is_optional=field.get("is_optional", False),
                enum_values=field.get("enum_values", []),
            description=field.get("description"),
            )
            await new_item.insert()

        # Point the task at the newly created search set
        data["search_set_uuid"] = new_uuid

    # --- KnowledgeBaseQuery: rebind to a local knowledge base, else clear ---
    if task_name == "KnowledgeBaseQuery" and data.get("_embedded_knowledge_base"):
        # The original kb_uuid won't exist on the target system. Bind to the
        # same catalog base (or an exact-title match) the importer can see;
        # otherwise clear it so the workflow doesn't silently query a base
        # that isn't there, and leave a note naming what to pick.
        embedded_kb = data.pop("_embedded_knowledge_base")
        rebound = await _rebind_knowledge_base(embedded_kb, user_id, team_id)
        if rebound:
            data["kb_uuid"] = rebound
        else:
            data["kb_uuid"] = ""
            data["_import_note"] = _unbound_note(
                [embedded_kb.get("title") or "Unknown"], what="for this lookup",
            )
    if task_name == "KnowledgeBaseQuery" and data.get("_embedded_knowledge_bases"):
        embedded_list = data.pop("_embedded_knowledge_bases")
        bound, unbound = await _rebind_many(embedded_list, user_id, team_id)
        data["knowledge_bases"] = bound
        # kb_uuid mirrors the first base, as the editor saves it.
        data["kb_uuid"] = bound[0] if bound else ""
        if unbound:
            data["_import_note"] = _unbound_note(unbound, what="for this lookup")
    elif task_name == "KnowledgeBaseQuery" and isinstance(data.get("knowledge_bases"), list) and any(data["knowledge_bases"]):
        # No embedded descriptions, as for grounding below: nothing to match
        # on, and the uuids won't exist here. The list is the whole truth and
        # kb_uuid only mirrors its first base, so both are cleared.
        data["knowledge_bases"] = []
        data["kb_uuid"] = ""
        _add_import_note(
            data,
            "This lookup read knowledge bases that do not exist here. "
            "Please select local knowledge bases for it.",
        )

    # --- Grounded tasks: same treatment for kb_grounding.knowledge_bases ---
    grounding = data.get("kb_grounding")
    if isinstance(grounding, dict):
        grounding = dict(grounding)
        embedded_list = grounding.pop("_embedded_knowledge_bases", None)
        if embedded_list:
            # Each base is rebound on its own and keeps the queries it was
            # exported with — the per-base form the editor writes.
            bound_entries: list[dict] = []
            unbound = []
            for embedded in embedded_list:
                if not isinstance(embedded, dict):
                    continue
                queries = [q for q in (embedded.get("queries") or []) if isinstance(q, str) and q.strip()]
                uuid = await _rebind_knowledge_base(embedded, user_id, team_id)
                same = next((e for e in bound_entries if e["kb_uuid"] == uuid), None) if uuid else None
                if same is not None:
                    # Two of the file's bases are one base here: it is
                    # searched with the queries of both, as a run merges a
                    # base listed twice (``grounding_targets``). Dropping
                    # the second's would also change the fingerprint.
                    same["queries"] += [q for q in queries if q not in same["queries"]]
                elif uuid:
                    bound_entries.append({"kb_uuid": uuid, "queries": queries})
                else:
                    unbound.append(embedded.get("title") or "Unknown")
            grounding["knowledge_bases"] = bound_entries
            # The shared list was folded into each entry at export time.
            grounding.pop("queries", None)
            if unbound:
                _add_import_note(data, _unbound_note(unbound, what="for grounding"))
        elif grounding.get("knowledge_bases"):
            # No embedded descriptions (an export from before rebinding, or of
            # bases deleted before export): nothing to match on, and the uuids
            # won't exist here. Clear them rather than let the step fail by
            # name on every run.
            grounding["knowledge_bases"] = []
            _add_import_note(
                data,
                "This step was grounded in knowledge bases that do not exist "
                "here. Please select local knowledge bases for it.",
            )
        data["kb_grounding"] = grounding

    # --- Document references: clear stale UUID ---
    if data.get("_embedded_document_ref"):
        ref = data.pop("_embedded_document_ref")
        data["selected_document_uuid"] = ""
        _add_import_note(
            data,
            f"Originally referenced document \"{ref.get('title', 'Unknown')}\". "
            f"Please select a local document for this step.",
        )

    return data


async def _bookmark(
    item_id: PydanticObjectId,
    kind: LibraryItemKind,
    user_id: str,
) -> None:
    """Give an imported object a library bookmark so the importer can find it.

    Imports run from several surfaces (the library's upload-JSON modal, the
    examiner catalog importer, the ``/import`` endpoint used by scripts), and
    only the first one ever added the bookmark client-side. Objects from the
    others were invisible in every listing while still holding their name, so
    bookmarking moved server-side where all three paths meet.

    The bookmark is personal even though the object carries the importer's
    current team: like a newly created item, an import reaches the team's
    library only when its owner shares it.
    """
    from app.services import library_service

    await library_service.ensure_bookmark(item_id, kind, user_id)


async def import_workflow(
    data: dict,
    user_id: str,
    team_id: str | None = None,
) -> dict:
    """Import a workflow from export data. Returns the new workflow dict."""
    err = validate_export_data(data)
    if err:
        raise ValueError(err)
    if data["export_type"] != "workflow":
        raise ValueError("Expected a workflow export file")

    item = data["items"][0]

    # Create steps and tasks, reconstructing external objects from embedded data.
    new_step_ids = []
    for step_data in item.get("steps", []):
        new_task_ids = []
        for task_data in step_data.get("tasks", []):
            resolved_data = await _reconstruct_task_references(
                task_data.get("data", {}), task_data["name"], user_id, team_id,
            )
            new_task = WorkflowStepTask(
                name=task_data["name"],
                data=resolved_data,
            )
            await new_task.insert()
            new_task_ids.append(_persisted_id(new_task))

        new_step = WorkflowStep(
            name=step_data["name"],
            tasks=new_task_ids,
            data=step_data.get("data", {}),
            is_output=step_data.get("is_output", False),
        )
        await new_step.insert()
        new_step_ids.append(_persisted_id(new_step))

    imported_name = await name_conflicts.next_available_name(
        f"{item['name']} (Imported)",
        lambda n: name_conflicts.workflow_name_taken(n, user_id, team_id),
    )
    new_wf = Workflow(
        name=imported_name,
        description=item.get("description"),
        user_id=user_id,
        team_id=team_id,
        created_by_user_id=user_id,
        steps=new_step_ids,
        input_config=item.get("input_config", {}),
        output_config=item.get("output_config", {}),
        resource_config=item.get("resource_config", {}),
        validation_plan=item.get("validation_plan", []),
        validation_inputs=item.get("validation_inputs", []),
    )
    await new_wf.insert()
    await _bookmark(_persisted_id(new_wf), LibraryItemKind.WORKFLOW, user_id)
    await _keep_file_evaluations(item, str(_persisted_id(new_wf)), user_id)

    imported = await workflow_service.get_workflow(str(_persisted_id(new_wf)))
    if imported is None:
        raise ValueError("The imported workflow could not be read after saving")
    return imported


async def import_into_workflow(
    target_workflow_id: str,
    data: dict,
    user_id: str,
    team_id: str | None = None,
) -> dict:
    """Replace the contents of an existing workflow with imported export data.

    Steps and tasks are rebuilt from *data*; the workflow's id, name, and
    description are preserved. Old steps and tasks are deleted after the new
    ones are successfully constructed.
    """
    err = validate_export_data(data)
    if err:
        raise ValueError(err)
    if data["export_type"] != "workflow":
        raise ValueError("Expected a workflow export file")

    target = await Workflow.get(PydanticObjectId(target_workflow_id))
    if not target:
        raise ValueError("Target workflow not found")

    item = data["items"][0]

    # Build new steps and tasks first, so we don't destroy the existing
    # workflow if reconstruction fails partway through.
    new_step_ids: list[PydanticObjectId] = []
    for step_data in item.get("steps", []):
        new_task_ids: list[PydanticObjectId] = []
        for task_data in step_data.get("tasks", []):
            resolved_data = await _reconstruct_task_references(
                task_data.get("data", {}), task_data["name"], user_id, team_id,
            )
            new_task = WorkflowStepTask(
                name=task_data["name"],
                data=resolved_data,
            )
            await new_task.insert()
            new_task_ids.append(_persisted_id(new_task))

        new_step = WorkflowStep(
            name=step_data["name"],
            tasks=new_task_ids,
            data=step_data.get("data", {}),
            is_output=step_data.get("is_output", False),
        )
        await new_step.insert()
        new_step_ids.append(_persisted_id(new_step))

    old_step_ids = list(target.steps)

    target.steps = new_step_ids
    target.input_config = item.get("input_config", {})
    target.output_config = item.get("output_config", {})
    target.resource_config = item.get("resource_config", {})
    target.validation_plan = item.get("validation_plan", [])
    target.validation_inputs = item.get("validation_inputs", [])
    target.updated_at = datetime.datetime.now(datetime.timezone.utc)
    await target.save()

    for step_id in old_step_ids:
        step = await WorkflowStep.get(step_id)
        if step:
            for task_id in step.tasks:
                task = await WorkflowStepTask.get(task_id)
                if task:
                    await task.delete()
            await step.delete()
    await _keep_file_evaluations(item, str(_persisted_id(target)), user_id)

    imported = await workflow_service.get_workflow(str(_persisted_id(target)))
    if imported is None:
        raise ValueError("The imported workflow could not be read after saving")
    return imported


# ---------------------------------------------------------------------------
# Search set export / import
# ---------------------------------------------------------------------------


async def export_search_set(search_set_uuid: str, user_email: str) -> dict:
    ss = await search_set_service.get_search_set(search_set_uuid)
    if not ss:
        raise ValueError("SearchSet not found")

    items_db = await ss.get_items()
    # Respect item_order
    if ss.item_order:
        order_map = {oid: idx for idx, oid in enumerate(ss.item_order)}
        items_db.sort(key=lambda i: order_map.get(str(i.id), len(order_map)))

    items_out = []
    for it in items_db:
        items_out.append({
            "searchphrase": it.searchphrase,
            "searchtype": it.searchtype,
            "title": it.title,
            "is_optional": it.is_optional,
            "enum_values": it.enum_values,
            "description": it.description,
        })

    # Text-only test cases
    test_cases = await ExtractionTestCase.find(
        ExtractionTestCase.search_set_uuid == search_set_uuid
    ).to_list()
    tc_out = []
    for tc in test_cases:
        if tc.source_type == "text" and tc.source_text:
            tc_out.append({
                "label": tc.label,
                "source_type": tc.source_type,
                "source_text": tc.source_text,
                "expected_values": tc.expected_values,
            })

    export_item = {
        "title": ss.title,
        "set_type": ss.set_type,
        "extraction_config": ss.extraction_config,
        "items": items_out,
        "test_cases": tc_out,
    }
    return _envelope("search_set", user_email, [export_item])


async def import_search_set(
    data: dict,
    user_id: str,
    team_id: str | None = None,
    target: SearchSet | None = None,
    *,
    title: str | None = None,
    accept_plain: bool = False,
) -> SearchSet:
    """Import a search set from export data.

    If *target* is provided, items and test cases are appended to it and its
    extraction_config is replaced with the imported one. Otherwise a new
    SearchSet is created, named *title* when given. Returns the target or
    newly-created SearchSet.

    ``accept_plain`` also takes a plain field list (see
    ``plain_extraction_export``); only an extraction upload sets it, so a
    Skill or Formatter upload never turns into an extraction.
    """
    plain = False
    if accept_plain and not (isinstance(data, dict) and data.get("vandalizer_export")):
        converted = plain_extraction_export(data, title)
        if converted is None:
            raise ValueError(NOT_AN_EXTRACTION_FILE)
        data, plain = converted, True
    err = validate_export_data(data)
    if err:
        raise ValueError(err)
    if data["export_type"] != "search_set":
        raise ValueError("Expected a search_set export file")

    item = data["items"][0]

    if target is not None:
        # A plain field list carries no extraction settings; it adds fields
        # and leaves the extraction's own settings alone.
        if not plain:
            target.extraction_config = item.get("extraction_config", {})
            await target.save()
        ss_uuid = target.uuid
        result = target
    else:
        ss_uuid = str(uuid_mod.uuid4())
        set_type = item.get("set_type", "extraction")
        imported_title = await name_conflicts.next_available_name(
            title.strip() if title and title.strip() else f"{item['title']} (Imported)",
            lambda t: name_conflicts.search_set_title_taken(t, set_type, user_id, team_id),
        )
        result = SearchSet(
            title=imported_title,
            uuid=ss_uuid,
            team_id=team_id,
            status="active",
            set_type=set_type,
            user_id=user_id,
            created_by_user_id=user_id,
            extraction_config=item.get("extraction_config", {}),
        )
        await result.insert()

    for field in item.get("items", []):
        new_item = SearchSetItem(
            searchphrase=field["searchphrase"],
            searchset=ss_uuid,
            searchtype=field.get("searchtype", "extraction"),
            title=field.get("title", field["searchphrase"]),
            user_id=user_id,
            is_optional=field.get("is_optional", False),
            enum_values=field.get("enum_values", []),
            description=field.get("description"),
        )
        await new_item.insert()

    # Import text-based test cases
    for tc_data in item.get("test_cases", []):
        tc = ExtractionTestCase(
            search_set_uuid=ss_uuid,
            label=tc_data.get("label", "Imported test case"),
            source_type="text",
            source_text=tc_data.get("source_text", ""),
            expected_values=tc_data.get("expected_values", {}),
            user_id=user_id,
        )
        await tc.insert()

    # Only a set this import *created* needs a bookmark. On the append branch
    # `result` is the caller's existing target, which may be a team set they
    # manage but do not own — filing it into their personal library on an
    # import of fields is not something they asked for.
    if target is None:
        await _bookmark(_persisted_id(result), LibraryItemKind.SEARCH_SET, user_id)
    return result


# ---------------------------------------------------------------------------
# Knowledge base export / import
# ---------------------------------------------------------------------------


async def export_knowledge_base(kb_uuid: str, user_email: str) -> dict:
    """Export a knowledge base as a manifest with source list and cached content."""
    from app.models.knowledge import KnowledgeBase, KnowledgeBaseSource

    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == kb_uuid)
    if not kb:
        raise ValueError("Knowledge base not found")

    sources = await KnowledgeBaseSource.find(
        KnowledgeBaseSource.knowledge_base_uuid == kb_uuid,
    ).to_list()

    sources_out = []
    for src in sources:
        entry = {
            "source_type": src.source_type,
            "url": src.url,
            "url_title": src.url_title,
            "custom_name": src.custom_name,
            "document_uuid": src.document_uuid,
            # A held page's text was never reviewed; leaving it out makes the
            # import re-fetch and screen the page instead of embedding it.
            "content": "" if src.status == "held" else (src.content or "")[:100000],
        }
        sources_out.append(entry)

    item = {
        "title": kb.title,
        "description": kb.description,
        "sources": sources_out,
    }
    return _envelope("knowledge_base", user_email, [item])


async def import_knowledge_base(
    data: dict,
    user_id: str,
    team_id: str | None = None,
) -> "KnowledgeBase":
    """Import a knowledge base from export data."""
    from app.models.knowledge import KnowledgeBase, KnowledgeBaseSource
    from app.services import knowledge_service

    err = validate_export_data(data)
    if err:
        raise ValueError(err)
    if data["export_type"] != "knowledge_base":
        raise ValueError("Expected a knowledge_base export file")

    item = data["items"][0]
    kb = KnowledgeBase(
        title=f"{item['title']} (Imported)",
        description=item.get("description"),
        user_id=user_id,
        team_id=team_id,
    )
    await kb.insert()

    for src_data in item.get("sources", []):
        src = KnowledgeBaseSource(
            knowledge_base_uuid=kb.uuid,
            source_type=src_data.get("source_type", "url"),
            url=src_data.get("url"),
            url_title=src_data.get("url_title"),
            custom_name=src_data.get("custom_name"),
            document_uuid=src_data.get("document_uuid"),
            content=src_data.get("content"),
        )
        # Exports taken before the unique (kb, url) index may repeat a URL —
        # import it once instead of failing the whole import.
        if not await knowledge_service._insert_source_unless_duplicate(src):
            continue

        # Ingest from cached content or re-fetch
        if src.content:
            from app.services.document_manager import get_document_manager
            import asyncio
            dm = get_document_manager()
            try:
                chunk_count = await asyncio.to_thread(
                    dm.add_to_kb, kb.uuid, src.uuid,
                    src.custom_name or src.url_title or src.url or "Imported", src.content,
                )
                src.chunk_count = chunk_count
                src.status = "ready"
                await src.save()
            except Exception:
                src.status = "error"
                await src.save()
        elif src.source_type == "url" and src.url:
            await knowledge_service._ingest_url_source(src, kb)
        elif src.source_type == "document" and src.document_uuid:
            await knowledge_service._ingest_document_source(src, kb)

    await knowledge_service.recalculate_stats(kb)
    return kb


# ---------------------------------------------------------------------------
# Catalog export / import
# ---------------------------------------------------------------------------


async def export_catalog(user_email: str, user: "User | None" = None) -> dict:
    """Export all verified catalog items with their full definitions."""
    result = await verification_service.list_verified_items(limit=10000)
    verified = result["items"]
    catalog_items: list[dict] = []

    # Creator credit travels as static text so it survives import/seeding on
    # installs where the user doesn't exist. Fall back from explicit credit to
    # the live submitter/creator, with the deployment's institution as org.
    from app.models.system_config import SystemConfig
    cfg = await SystemConfig.get_config()
    deployment_org = (cfg.org_name or "").strip() or None

    def _credit_for(vi: dict) -> dict | None:
        credit = vi.get("credit")
        if credit and credit.get("name"):
            return {"name": credit["name"], "org": credit.get("org") or deployment_org}
        for ref_key in ("submitted_by", "created_by"):
            ref = vi.get(ref_key) or {}
            if ref.get("name") and ref.get("user_id") not in (None, "system"):
                return {"name": ref["name"], "org": deployment_org}
        return None

    for vi in verified:
        item_kind = vi["kind"]
        item_id = vi["item_id"]

        # Build the definition
        definition: dict | None = None
        if item_kind == "workflow":
            try:
                wf_export = await export_workflow(item_id, user_email, user)
                definition = wf_export["items"][0]
            except Exception:
                continue
        elif item_kind == "search_set":
            # item_id for search_set catalog items is the ObjectId string;
            # we need the uuid
            ss = await SearchSet.get(PydanticObjectId(item_id))
            if not ss:
                continue
            try:
                ss_export = await export_search_set(ss.uuid, user_email)
                definition = ss_export["items"][0]
            except Exception:
                continue

        if not definition:
            continue

        catalog_items.append({
            "item_kind": item_kind,
            "metadata": {
                "display_name": vi.get("display_name") or vi.get("name"),
                "description": vi.get("description"),
                "quality_tier": vi.get("quality_tier"),
                "quality_grade": vi.get("quality_grade"),
                "credit": _credit_for(vi),
            },
            "definition": definition,
        })

    # Also include verified knowledge bases (which are in LibraryItem now)
    from app.models.knowledge import KnowledgeBase as KB
    for vi in verified:
        if vi["kind"] != "knowledge_base":
            continue
        kb = await KB.get(PydanticObjectId(vi["item_id"]))
        if not kb:
            continue
        try:
            kb_export = await export_knowledge_base(kb.uuid, user_email)
            definition = kb_export["items"][0]
        except Exception:
            continue
        catalog_items.append({
            "item_kind": "knowledge_base",
            "metadata": {
                "display_name": vi.get("display_name") or vi.get("name"),
                "description": vi.get("description"),
                "quality_tier": vi.get("quality_tier"),
                "quality_grade": vi.get("quality_grade"),
                "credit": _credit_for(vi),
            },
            "definition": definition,
        })

    return _envelope("catalog", user_email, catalog_items)


def preview_catalog_import(data: dict) -> list[dict]:
    """Parse a catalog export and return a preview list (no DB writes)."""
    err = validate_export_data(data)
    if err:
        raise ValueError(err)
    if data["export_type"] != "catalog":
        raise ValueError("Expected a catalog export file")

    preview = []
    for idx, item in enumerate(data["items"]):
        defn = item.get("definition", {})
        meta = item.get("metadata", {})
        preview.append({
            "index": idx,
            "item_kind": item.get("item_kind", "unknown"),
            "name": meta.get("display_name") or defn.get("name") or defn.get("title") or "Unnamed",
            "description": meta.get("description") or "",
            "quality_tier": meta.get("quality_tier"),
            "quality_grade": meta.get("quality_grade"),
        })
    return preview


async def import_catalog_items(
    data: dict,
    selected_indices: list[int],
    user_id: str,
    space: str | None = None,
    team_id: str | None = None,
    *,
    user: "User",
) -> list[dict]:
    """Import selected catalog items. Returns list of created item summaries.

    A workflow definition goes through ``drop_unreadable_import_references``
    first, as for the workflow import routes: anything it names (documents,
    knowledge bases, linked extractions, prompts and formatters) that
    *user* can't open is cleared, so a catalog file can't be used to attach
    someone else's item to a new workflow (#1164).
    """
    err = validate_export_data(data)
    if err:
        raise ValueError(err)
    if data["export_type"] != "catalog":
        raise ValueError("Expected a catalog export file")

    results: list[dict] = []
    for idx in selected_indices:
        if idx < 0 or idx >= len(data["items"]):
            continue
        catalog_item = data["items"][idx]
        item_kind = catalog_item.get("item_kind")
        definition = catalog_item.get("definition", {})

        if item_kind == "workflow":
            if not isinstance(definition, dict):
                raise ValueError("This file isn't a valid catalog export: a workflow has no definition.")
            await drop_unreadable_import_references(definition, user)
            wrapper = _envelope("workflow", "", [definition])
            wf = await import_workflow(wrapper, user_id, team_id=team_id)
            results.append({"kind": "workflow", "id": wf["id"], "name": wf["name"]})
        elif item_kind == "search_set":
            wrapper = _envelope("search_set", "", [definition])
            ss = await import_search_set(wrapper, user_id, team_id=team_id)
            results.append({"kind": "search_set", "uuid": ss.uuid, "name": ss.title})
        elif item_kind == "knowledge_base":
            wrapper = _envelope("knowledge_base", "", [definition])
            kb = await import_knowledge_base(wrapper, user_id, team_id=team_id)
            results.append({"kind": "knowledge_base", "uuid": kb.uuid, "name": kb.title})

    return results
