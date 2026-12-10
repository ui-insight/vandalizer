"""Evaluations made outside this install, and what the pill says about them.

Two ways in, neither required:

* **The management API** (``/api/mgmt/v1/evaluations``), with a key an admin
  issued. Such a record applies to every workflow here with its fingerprint.
* **A workflow file** that carries an ``evaluations`` list. Anyone can write
  anything in a file, so such a record applies only to the workflow the file
  was imported as, is worded as the file's claim, and shows its links only
  when they point at a site the admins listed.

Nothing here is a score. The provenance pill shows these beside what this
install measured itself and never in place of it.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
from typing import Any, Optional

from pydantic import ValidationError
from pymongo.errors import DuplicateKeyError

from app.models.external_evaluation import EvaluationRecord, ExternalEvaluation
from app.services import workflow_fingerprint

logger = logging.getLogger(__name__)

# A file with more than this many is not describing one workflow's evaluations.
MAX_PER_FILE = 10
# Shown on one pill. Newest first; the rest are a count.
MAX_SHOWN = 3


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def identity(record: EvaluationRecord, *, exact: bool = False) -> str:
    """What makes two posts the same evaluation: the workflow, who evaluated
    it, where the results are, the model, their version label and the date.
    Posting it again with a corrected caveat replaces the first. ``exact`` (records from files) is the whole content:
    one person's file never rewrites what another person's file said."""
    if exact:
        key: Any = record.model_dump(mode="json")
    else:
        # One office can evaluate one workflow more than once: on another
        # model, on a later date, as a new version of its own test set.
        key = [
            record.fingerprint, record.issuer.casefold(), record.links[0].url if record.links else "",
            record.model.casefold(), record.version.casefold(), str(record.evaluated_on or ""),
        ]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode("utf-8")).hexdigest()[:40]


def parse_records(raw: Any, *, fingerprint: Optional[str] = None) -> list[EvaluationRecord]:
    """The valid records in a file's ``evaluations`` list. A malformed one is
    skipped: a bad note about a workflow never stops the workflow importing.

    ``fingerprint`` fills in a record that names none (a file's records are
    about the file's own workflow)."""
    if not isinstance(raw, list):
        return []
    records: list[EvaluationRecord] = []
    for entry in raw[:MAX_PER_FILE]:
        if not isinstance(entry, dict):
            continue
        try:
            records.append(EvaluationRecord.model_validate({"fingerprint": fingerprint, **entry} if fingerprint else entry))
        except ValidationError:
            logger.info("Skipped an evaluation record that is not in the expected form")
    return records


async def _exported_item(workflow_id: str) -> Optional[dict[str, Any]]:
    from app.services import export_import_service

    try:
        exported = await export_import_service.export_workflow(workflow_id, "", with_evaluations=False, internal=True)
    except Exception:
        return None
    item: dict[str, Any] = exported["items"][0]
    return item


async def workflow_fingerprint_of(workflow_id: str) -> Optional[str]:
    """The fingerprint of a workflow here, from its export form."""
    item = await _exported_item(workflow_id)
    return workflow_fingerprint.fingerprint(item) if item is not None else None


async def overrides_applied(workflow_id: str) -> bool:
    """Whether runs of this workflow here use something its export does not
    carry: an optimizer result applied to the workflow (a rewritten prompt,
    another model). The fingerprint is of the authored steps, so an
    evaluation of the file is not an evaluation of what such a run sends.

    An optimizer result applied to an extraction template is not counted:
    it changes that template's own runs, and a workflow's extraction step
    does not use it."""
    from beanie import PydanticObjectId

    from app.models.workflow import Workflow

    try:
        workflow = await Workflow.get(PydanticObjectId(workflow_id))
    except Exception:
        return False
    return bool(workflow is not None and workflow.config_override)


def _own_models(item: Optional[dict[str, Any]]) -> tuple[bool, bool]:
    """(some step names its own model, the workflow has an extraction step)."""
    tasks = [task for step in (item or {}).get("steps", []) for task in step.get("tasks", []) if isinstance(task, dict)]
    named = any(isinstance(t.get("data"), dict) and isinstance(t["data"].get("model"), str) and t["data"]["model"].strip() for t in tasks)
    return named, any(t.get("name") == "Extraction" for t in tasks)


def _pinned_extraction_models(config: dict[str, Any]) -> list[str]:
    """The models the system extraction settings pin: the one for every
    extraction, and the one for each pass of the mode extraction runs in
    (two passes, or one). These win over the model a run names
    (``ExtractionEngine``)."""
    pinned = [config.get("model")]
    mode = config.get("mode", "two_pass")
    if mode == "two_pass":
        two_pass = config.get("two_pass") or {}
        pinned += [(two_pass.get(name) or {}).get("model") for name in ("pass_1", "pass_2")]
    elif mode == "one_pass":
        pinned.append((config.get("one_pass") or {}).get("model"))
    return [name.strip() for name in pinned if isinstance(name, str) and name.strip()]


def _same_deployment(pinned: str, forced: str) -> bool:
    """Whether a pinned model is the one a run is forced onto. Stricter than
    ``same_model``, which is for wording: two names that each give a
    provider are the same only if the providers match (``azure/gpt-5`` is
    not ``openai/gpt-5``), since the pinned one is what would run."""
    providers = [name.rsplit("/", 1)[0].strip().casefold() for name in (pinned, forced) if "/" in name]
    return same_model(pinned, forced) and (len(providers) < 2 or providers[0] == providers[1])


async def forced_model_gap(workflow_id: str, model: str) -> Optional[str]:
    """Why a run forced onto ``model`` would not put every step on it, or
    None. An extraction step runs on the model the system extraction
    settings pin, whatever the run names, and the run would still list
    ``model`` as used. A template's own settings are not read here: a
    workflow's extraction step does not use them."""
    from app.models.system_config import SystemConfig

    item = await _exported_item(workflow_id)
    if not _own_models(item)[1]:
        return None
    pinned = _pinned_extraction_models((await SystemConfig.get_config()).get_extraction_config())
    other = sorted({name for name in pinned if not _same_deployment(name, model)})
    return ", ".join(other) or None

async def store_imported(records: list[EvaluationRecord], workflow_id: str, user_id: str) -> int:
    """Keep a file's records for the workflow it was imported as."""
    kept = 0
    for record in records:
        key = identity(record, exact=True)
        existing = await ExternalEvaluation.find_one({"identity": key, "source": "import"})
        if existing is not None:
            await existing.update({"$addToSet": {"item_ids": workflow_id}})
        else:
            try:
                await ExternalEvaluation(
                    record=record, fingerprint=record.fingerprint, identity=key, item_ids=[workflow_id],
                    source="import", added_by_user_id=user_id,
                ).insert()
            except DuplicateKeyError:
                # The same file imported twice at once: one record, both workflows.
                await ExternalEvaluation.find_one({"identity": key, "source": "import"}).update(
                    {"$addToSet": {"item_ids": workflow_id}},
                )
        kept += 1
    return kept


async def post(
    record: EvaluationRecord, *, workflow_id: Optional[str] = None, user_id: str = "", key_name: str = "",
) -> tuple[ExternalEvaluation, bool]:
    """Save a record posted through the management API. Returns it and
    whether it is new (False: it replaced the same evaluation posted before)."""
    key = identity(record)
    existing = await ExternalEvaluation.find_one({"identity": key, "source": "api"})
    if existing is not None:
        existing.record = record
        existing.updated_at = _now()
        existing.added_by_user_id = user_id
        existing.added_by_key = key_name
        if workflow_id and workflow_id not in existing.item_ids:
            existing.item_ids.append(workflow_id)
        await existing.save()
        return existing, False
    created = ExternalEvaluation(
        record=record, fingerprint=record.fingerprint, identity=key, item_ids=[workflow_id] if workflow_id else [],
        source="api", added_by_user_id=user_id, added_by_key=key_name,
    )
    try:
        await created.insert()
    except DuplicateKeyError:
        # Posted twice at once: the other call saved it first, so this one replaces it.
        return await post(record, workflow_id=workflow_id, user_id=user_id, key_name=key_name)
    return created, True


async def _settings() -> tuple[bool, tuple[str, ...]]:
    """(switched off, the sites whose links a file's record may show)."""
    from app.models.system_config import SystemConfig

    config = await SystemConfig.get_config()
    return (
        bool(getattr(config, "external_evaluations_off", False)),
        tuple(getattr(config, "evaluation_link_hosts", None) or ()),
    )


def _listed(url: str, hosts: tuple[str, ...]) -> bool:
    from app.services.browser_policy import host_of

    host = (host_of(url) or "").rstrip(".")
    return bool(host) and any(host == entry or host.endswith("." + entry) for entry in hosts)


def _date(value: Optional[datetime.date]) -> str:
    return f"{value.strftime('%b')} {value.day}, {value.year}" if value else ""


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else text + "."


def view(
    row: ExternalEvaluation, *, current_fingerprint: Optional[str], hosts: tuple[str, ...] = (), overridden: bool = False,
) -> dict[str, Any]:
    """One evaluation as the pill shows it. Pure: the wording is built here,
    once, so the card, chat and the tests agree."""
    record = row.record
    same_steps = bool(current_fingerprint) and record.fingerprint == current_fingerprint
    # ``overridden``: an optimizer result is applied here that the file they
    # evaluated does not carry, so runs here send something else.
    current = same_steps and not overridden
    # One posted with an admin's key is the admins' own. A file's record
    # stays its author's claim: links on a site the admins listed are shown,
    # but a page on a listed site does not make the claim the site's.
    confirmed = row.source == "api"
    listed = bool(record.links) and all(_listed(link.url, hosts) for link in record.links)
    show_links = confirmed or listed

    what = f"version {record.version} " if record.version else ""
    when = f" on {_date(record.evaluated_on)}" if record.evaluated_on else ""
    detail = ", ".join(part for part in (record.sample, f"with {record.model}" if record.model else "") if part)
    lead = (
        f"{record.issuer} evaluated {what}outside this site{when}" if confirmed
        else f"Its file says {record.issuer} evaluated {what.strip() or 'it'}{when}"
    )
    lines = [_sentence(f"{lead}: {detail}" if detail else lead)]
    if record.method:
        lines.append(_sentence(f"How it was scored: {record.method}"))
    if record.summary:
        lines.append(_sentence(f"What they report: {record.summary}"))
    for caveat in record.caveats:
        lines.append(_sentence(f"They caution: {caveat}"))
    for requirement in record.requirements:
        lines.append(_sentence(f"To run as evaluated: {requirement}"))
    if not same_steps:
        lines.append("This workflow has been changed since, so that evaluation is about an earlier version.")
    elif overridden:
        lines.append(
            "An optimizer result is applied to this workflow here, which changes what its steps send. "
            "Their evaluation did not include it."
        )
    if confirmed:
        lines.append("That is their result on their own documents. It was not measured here.")
    elif record.links and not listed:
        lines.append(
            "Nobody here has confirmed that, and its links are not shown because they are not on a site your administrators listed."
        )
    else:
        lines.append("Nobody here has confirmed that.")
    return {
        "uuid": row.uuid,
        "issuer": record.issuer,
        "lines": lines,
        "links": [{"label": link.label, "url": link.url} for link in record.links] if show_links else [],
        "current": current,
        # Why it is not current, when it is not: the steps were edited, or
        # an optimizer result is applied here.
        "changed": not same_steps,
        "overridden": same_steps and overridden,
        "confirmed": confirmed,
        "model": record.model,
    }


def _model_key(name: str) -> list[str]:
    """A model's name as people write it, reduced for comparison: the part
    after a provider prefix, split into its words ("moonshotai/kimi-k3" and
    "Kimi K3" are the same model). Version numbers keep their dots, and a
    longer name is a different model: "gpt-5" is not "gpt-5.5" or "gpt-5-mini"."""
    return [part for part in re.split(r"[^a-z0-9.]+", name.rsplit("/", 1)[-1].casefold()) if part.strip(".")]


def same_model(evaluated: str, running: str) -> bool:
    a, b = _model_key(evaluated), _model_key(running)
    return bool(a) and a == b


def with_run_model(
    views: list[dict[str, Any]], run_model: Optional[str], *, every_step: bool = True,
) -> list[dict[str, Any]]:
    """The views for a card about to run the workflow on ``run_model``: an
    evaluation of this version made with a different model says so, right
    under its first line. The fingerprint does not cover the model, so this
    is the one place the two are put side by side. Both names are stated
    as written; nothing is said when either is unknown or they match, or
    when ``run_model`` is not what every step will run on (``every_step``)."""
    if not run_model or not every_step:
        return views
    # They did evaluate it on this model, in another record: nothing to say.
    if any(shown.get("current") and same_model(shown.get("model") or "", run_model) for shown in views):
        return views
    out = []
    for shown in views:
        evaluated = shown.get("model") or ""
        if shown.get("current") and evaluated and not same_model(evaluated, run_model):
            note = f"Their result is for {evaluated}. This run will use {run_model}, which they did not evaluate."
            shown = {**shown, "lines": [shown["lines"][0], note, *shown["lines"][1:]], "model_differs": True}
        out.append(shown)
    return out


async def for_workflow(
    workflow_id: str, *, run_model: Optional[str] = None, run_model_forced: bool = False,
) -> list[dict[str, Any]]:
    """The evaluations to show for a workflow here, newest first. Costs one
    small query for a workflow nobody has attached anything to on an install
    with no posted records.

    ``run_model`` is the model a run card is about to start the workflow
    with, and ``run_model_forced`` whether every step is put on it."""
    off, hosts = await _settings()
    if off:
        return []
    if await ExternalEvaluation.find_one({"$or": [{"source": "api"}, {"item_ids": workflow_id}]}) is None:
        return []
    item = await _exported_item(workflow_id)
    current = workflow_fingerprint.fingerprint(item) if item is not None else None
    rows = _without_repeats(await ExternalEvaluation.find({"$or": [
        {"source": "api", "fingerprint": current},
        {"item_ids": workflow_id},
    ]}).sort("-updated_at").to_list())
    overridden = bool(rows) and await overrides_applied(workflow_id)
    views = [view(row, current_fingerprint=current, hosts=hosts, overridden=overridden) for row in rows]
    if run_model:
        # The run's model is a default: a step that names its own keeps it
        # unless the run forces one, and an extraction step runs on what the
        # extraction settings pin. Say "this run will use" only when it will.
        named, extracts = _own_models(item)
        views = with_run_model(views, run_model, every_step=not extracts and (run_model_forced or not named))
    # About this version first, then one made with the model about to run,
    # then the admins' own before a file's claim.
    views.sort(key=lambda v: (
        not v["current"], not (run_model and same_model(v.get("model") or "", run_model)), not v["confirmed"],
    ))
    return views[:MAX_SHOWN]


def _without_repeats(rows: list[ExternalEvaluation]) -> list[ExternalEvaluation]:
    """One row per evaluation. An export writes a posted record into the
    file, and importing that file here keeps it again as the file's claim:
    the posted one is the one to show."""
    posted = {identity(row.record) for row in rows if row.source == "api"}
    seen: set[str] = set()
    kept = []
    for row in rows:
        key = identity(row.record)
        if (row.source != "api" and key in posted) or (row.source != "api" and key in seen):
            continue
        seen.add(key)
        kept.append(row)
    return kept


def for_export(rows: list[ExternalEvaluation]) -> list[dict[str, Any]]:
    """Records as an export file carries them."""
    return [row.record.model_dump(mode="json", exclude_defaults=True) | {"fingerprint": row.fingerprint} for row in rows]


async def to_export(workflow_id: str, fingerprint: str) -> list[dict[str, Any]]:
    """The records that travel with a workflow's export: those about exactly
    this version. One about an earlier version stays behind."""
    rows = await ExternalEvaluation.find({"fingerprint": fingerprint, "$or": [
        {"source": "api"}, {"item_ids": workflow_id},
    ]}).sort("-updated_at").to_list()
    return for_export(_without_repeats(rows)[:MAX_PER_FILE])


def published_schema() -> dict[str, Any]:
    """The record's JSON Schema as docs/schemas/external-evaluation.schema.json
    publishes it, for people writing records outside this codebase."""
    schema = EvaluationRecord.model_json_schema()
    schema["properties"]["fingerprint"]["pattern"] = "^vf1:[0-9a-f]{64}$"
    schema["$defs"]["EvaluationLink"]["properties"]["url"]["pattern"] = "^https://"
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://github.com/ui-insight/vandalizer/blob/main/docs/schemas/external-evaluation.schema.json",
        "title": "Vandalizer external evaluation record",
        "description": (
            "A note that a workflow was evaluated outside a Vandalizer install. See docs/external-evaluations.md. "
            "Generated from EvaluationRecord in backend/app/models/external_evaluation.py; "
            "backend/tests/test_external_evaluations.py fails when the two differ."
        ),
        **{key: value for key, value in schema.items() if key not in ("title", "description")},
    }
