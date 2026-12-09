"""A workflow's fingerprint: the same value on every install that has the same workflow.

An evaluation made somewhere else (another university's test set, a script
run from a coding agent) is about one exact workflow. The definition hash
used for validation plans cannot name it across installs: an import gives
every extraction a new id, and that id is in the hash. The fingerprint is
computed from the export form instead, with everything an install assigns
taken out, so the file someone evaluated, the copy imported here and a copy
of that copy all have the same one, until somebody edits a step.

What it covers: each step's name, whether it is an output, what it reads
(the previous step, the uploaded documents), and each task's name and settings (prompts, format templates, an extraction's fields and
settings).

A grounded step's search queries are covered too.

What it leaves out, and so cannot tell apart: which knowledge bases and
documents a step reads (they are different objects on every install), the
model (chosen at run time, and recorded on the evaluation instead), and
where results are delivered. An optimizer result applied to a workflow is
not in its export either; ``external_evaluation_service.overrides_applied``
is how the pill and the API account for that.

No database and no app imports: ``python -m app.services.workflow_fingerprint
file.vandalizer.json`` prints the fingerprint of an export file.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

VERSION = "vf1"
PREFIX = VERSION + ":"

# Task settings that name an object on one install, or that an import adds.
_INSTALL_KEYS = frozenset({
    "search_set_uuid", "kb_uuid", "knowledge_bases", "selected_document_uuid", "template_document_uuid",
    "_embedded_search_set", "_embedded_knowledge_base", "_embedded_knowledge_bases",
    "_embedded_document_ref", "_kb_meta", "_import_note",
    # A link to a saved Library prompt or formatter. The export writes the
    # linked item's current text into the step, which is what is hashed.
    "saved_prompt_uuid", "saved_formatter_uuid",
})
_GROUNDING_INSTALL_KEYS = frozenset({
    "kb_uuid", "knowledge_bases", "_embedded_knowledge_bases", "queries", "query", "_kb_meta",
})
# What a step reads (the previous step, the uploaded documents, earlier
# steps), kept on the step itself. The document a step is pinned to is not
# in it: that is a different object on every install.
_STEP_INPUT_KEYS = ("input_sources", "input_source")


def _field(item: Any) -> dict[str, Any]:
    """One extraction field, with the defaults an import fills in."""
    item = item if isinstance(item, dict) else {}
    phrase = item.get("searchphrase")
    return {
        "searchphrase": phrase,
        "title": item["title"] if "title" in item else phrase,
        "is_optional": bool(item.get("is_optional", False)),
        "enum_values": list(item.get("enum_values") or []),
        "description": item.get("description") or None,
    }


def _search_set(embedded: Any) -> dict[str, Any]:
    """An embedded extraction, without its title (an import renames it)."""
    embedded = embedded if isinstance(embedded, dict) else {}
    return {
        "extraction_config": embedded.get("extraction_config") or {},
        "domain": embedded.get("domain") or None,
        "cross_field_rules": embedded.get("cross_field_rules") or [],
        "items": [_field(item) for item in embedded.get("items") or []],
    }


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [v.strip() for v in value if isinstance(v, str) and v.strip()] if isinstance(value, (list, tuple)) else []


def _grounding_queries(grounding: dict[str, Any]) -> list[str]:
    """What a grounded step searches its knowledge bases for: authored text,
    unlike the bases themselves. Read the way a run reads them
    (``kb_grounding.grounding_targets``): each base's own queries, or the
    shared list for a base that has none. A shared list no base falls back
    on is not searched with, and an import drops it."""
    shared = _strings(grounding.get("queries")) or _strings(grounding.get("query"))
    # An export writes each base with the queries already resolved for it.
    entries = grounding.get("_embedded_knowledge_bases") or grounding.get("knowledge_bases")
    if isinstance(entries, str):
        entries = [entries]
    if not isinstance(entries, (list, tuple)) or not entries:
        # The older single base, searched with the shared list. None named:
        # nothing is searched.
        return sorted(set(shared)) if _strings(grounding.get("kb_uuid")) else []
    found: set[str] = set()
    for entry in entries:
        own = _strings(entry.get("queries")) if isinstance(entry, dict) else []
        found |= set(own or shared)
    return sorted(found)


def _task(task: Any) -> dict[str, Any]:
    task = task if isinstance(task, dict) else {}
    name = task.get("name", "")
    raw = task.get("data")
    raw = raw if isinstance(raw, dict) else {}
    data = {key: value for key, value in raw.items() if key not in _INSTALL_KEYS}
    # Older files keep a formatter's template under "prompt"; an import moves it.
    if name in ("Formatter", "Format") and "format_template" not in data and "prompt" in data:
        data["format_template"] = data.pop("prompt")
    grounding = data.get("kb_grounding")
    if isinstance(grounding, dict):
        kept = {k: v for k, v in grounding.items() if k not in _GROUNDING_INSTALL_KEYS}
        queries = _grounding_queries(grounding)
        if queries:
            kept["queries"] = queries
        data["kb_grounding"] = kept
    if "_embedded_search_set" in raw:
        data["search_set"] = _search_set(raw["_embedded_search_set"])
    return {"name": name, "data": data}


def _step(step: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": step.get("name", ""),
        "is_output": bool(step.get("is_output", False)),
        "tasks": [_task(task) for task in step.get("tasks") or []],
    }
    data = step.get("data")
    reads = {key: data[key] for key in _STEP_INPUT_KEYS if isinstance(data, dict) and key in data}
    if reads:
        out["input"] = reads
    return out


def canonical(item: Any) -> dict[str, Any]:
    """What the fingerprint is the hash of. ``item`` is one entry of an
    export file's ``items`` (``export_import_service.export_workflow``)."""
    item = item if isinstance(item, dict) else {}
    return {
        "steps": [_step(step) for step in item.get("steps") or [] if isinstance(step, dict)],
    }


def fingerprint(item: Any) -> str:
    raw = json.dumps(canonical(item), sort_keys=True, default=str, ensure_ascii=False)
    return PREFIX + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_fingerprint(value: Any) -> bool:
    return (
        isinstance(value, str) and value.startswith(PREFIX) and len(value) == len(PREFIX) + 64
        and all(c in "0123456789abcdef" for c in value[len(PREFIX):])
    )


def of_export_file(data: Any) -> str:
    """The fingerprint of a workflow export file's one workflow."""
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(data, dict) or data.get("export_type") != "workflow" or not isinstance(items, list) or not items:
        raise ValueError("Expected a Vandalizer workflow export file")
    return fingerprint(items[0])


if __name__ == "__main__":  # pragma: no cover
    import sys

    with open(sys.argv[1], encoding="utf-8") as handle:
        print(of_export_file(json.load(handle)))
