"""The Agreement pre-review starter: a catalog Skill and workflow an office
copies and fills in with its own contracting positions (#1287).

It ships placeholders, not policy: no institution's position, no law or
regulation stated or cited, and no quality tier until it has been measured.
An upgrade adds both items once and leaves an office's copies alone.
"""

import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.schemas.skills import WHEN_TO_USE_MAX, clean_when_to_use
from app.services import skill_service
from app.services.workflow_diagnostics import inline_extraction_fields
from app.services.workflow_engine import _build_combined_context, _resolve_input_sources
from scripts import seed_catalog
from scripts.seed_catalog import skill_seed_problem

ROOT = Path(__file__).resolve().parents[2]
SEEDS = ROOT / "backend" / "seeds"
GUIDE = ROOT / "docs" / "agreement-pre-review-starter.md"
SKILL_SEED = json.loads((SEEDS / "search_sets" / "agreement_pre_review_skill.json").read_text())
WORKFLOW_SEED = json.loads((SEEDS / "workflows" / "agreement_pre_review.json").read_text())

SKILL = SKILL_SEED["items"][0]
WORKFLOW = WORKFLOW_SEED["items"][0]
INSTRUCTIONS = SKILL["items"][0]["searchphrase"]
EXTRACT, COMPARE, FORMAT = (step["tasks"][0]["data"] for step in WORKFLOW["steps"])

TERMS = [
    "Indemnification", "Limitation of liability", "Publication rights and delays",
    "Intellectual property ownership and licensing", "Confidentiality term", "Governing law and venue",
    "Export control", "Payment terms", "Termination", "Insurance", "Audit rights",
]
COLUMNS = ["Term", "Why it may be a problem", "Where it appears", "Suggested fallback"]
DISCLAIMER = "Pre-review only. Not legal advice. A contract reviewer decides what is acceptable."
# A statute, regulation or sponsor rulebook named as authority.
LEGAL_CITATION = re.compile(
    r"\bC\.?F\.?R\b|U\.S\.C|§|\bFAR\b|\bDFARS\b|\bITAR\b|\bEAR\b|Bayh|Uniform Guidance|\bNIH\b|\bNSF\b|\bFDP\b|\bAct\b"
)


def _positions(text):
    start = text.index("## This office's positions")
    end = text.index("\n", text.index("- Other terms this office always checks:"))
    return text[start:end]


def _shipped_texts():
    yield "skill instructions", INSTRUCTIONS
    yield "skill when to use", SKILL["extraction_config"]["when_to_use"]
    yield "workflow prompt", COMPARE["prompt"]
    yield "workflow formatter", FORMAT["prompt"]
    yield "extraction fields", json.dumps(EXTRACT["field_descriptions"])
    yield "validation plan", json.dumps(WORKFLOW["validation_plan"])
    yield "example", json.dumps(WORKFLOW["validation_inputs"])
    for seed in (SKILL_SEED, WORKFLOW_SEED):
        yield seed["_seed_meta"]["seed_id"], seed["_seed_meta"]["description"]
    yield "guide", GUIDE.read_text()


# --- The Skill --------------------------------------------------------------

def test_the_skill_seed_is_installable_and_says_when_to_use_it():
    assert SKILL["set_type"] == "prompt"
    assert skill_seed_problem(SKILL) is None
    when = SKILL["extraction_config"]["when_to_use"]
    assert when == clean_when_to_use(when) and 0 < len(when) <= WHEN_TO_USE_MAX
    # The creation-text field would shadow nothing, but would go stale on an edit.
    assert "content" not in SKILL["extraction_config"]


def test_chat_reads_the_seeded_instructions_as_a_skill():
    ss = SimpleNamespace(uuid="u1", title=SKILL["title"], extraction_config=SKILL["extraction_config"])
    snapshot = skill_service._snapshot(ss, [SimpleNamespace(searchphrase=INSTRUCTIONS)])
    assert snapshot.instructions == INSTRUCTIONS.strip()
    assert snapshot.when_to_use == SKILL["extraction_config"]["when_to_use"]


@pytest.mark.parametrize("text", [INSTRUCTIONS, COMPARE["prompt"]], ids=["skill", "workflow"])
def test_both_versions_check_the_same_eleven_terms_against_the_offices_positions(text):
    positions = _positions(text)
    lines = [line for line in positions.splitlines() if line.startswith("- ")]
    assert [line[2:].split(":")[0] for line in lines] == TERMS + ["Other terms this office always checks"]
    # Every line is still a placeholder: the starter ships no position of its own.
    assert all(re.search(r"\[[^\]]+\]", line) for line in lines)
    assert "placeholders, not policy" in positions
    assert 'write "No office position on file"' in positions
    # A line with several blanks: a filled-in sentence is not lost to a later bracket.
    assert "Fill in or delete every bracket on a line you use." in positions
    assert "A sentence that still contains a bracketed placeholder states nothing: ignore it, and apply the sentences on that line that have none." in positions
    assert 'Ignore the "Other terms" line entirely while it is still a placeholder.' in positions
    # Absent terms have one place to go, which is what the answer key expects.
    assert 'does not address at all goes only under "Not found in the agreement", never in the table' in text
    assert "when the agreement addresses the term and there is no office position on file for it" in text


def test_the_skill_and_the_workflow_carry_the_same_positions_list():
    assert _positions(INSTRUCTIONS) == _positions(COMPARE["prompt"])


@pytest.mark.parametrize("text", [INSTRUCTIONS, COMPARE["prompt"]], ids=["skill", "workflow"])
def test_it_is_a_pre_review_that_supplies_no_law_and_no_fallback_of_its_own(text):
    assert "It is not legal advice" in text and "The reviewer decides." in text
    assert "never says an agreement is ready to sign" in text
    assert "Do not state from memory what a law, regulation or sponsor policy requires" in text
    assert "Do not draft fallback language of your own." in text
    assert "Do not invent a section number, a quotation or an office position." in text
    assert "do not conclude that the agreement is acceptable, unacceptable, compliant or ready to sign" in text
    for column in COLUMNS:
        assert column in text


def test_the_output_opens_with_the_pre_review_line_and_a_four_column_table():
    assert f'"{DISCLAIMER}"' in INSTRUCTIONS and f'"{DISCLAIMER}"' in FORMAT["prompt"]
    assert "| " + " | ".join(COLUMNS) + " |" in INSTRUCTIONS
    assert "exactly these four columns: " + "; ".join(COLUMNS).replace(
        "Where it appears", "Where it appears (the section number or heading and the quoted wording)") in FORMAT["prompt"]
    assert 'including "No office position on file"' in FORMAT["prompt"]


@pytest.mark.parametrize("where,text", list(_shipped_texts()), ids=[w for w, _ in _shipped_texts()])
def test_nothing_shipped_names_a_law_a_regulation_or_a_real_institution(where, text):
    assert LEGAL_CITATION.search(text) is None, LEGAL_CITATION.search(text)
    assert not re.search(r"Idaho|\bUI\b", text)
    assert "{{" not in text


@pytest.mark.parametrize("seed", [SKILL_SEED, WORKFLOW_SEED], ids=["skill", "workflow"])
def test_neither_item_claims_a_quality_it_has_not_measured(seed):
    meta = seed["_seed_meta"]
    assert not {"quality_tier", "quality_grade", "quality_score", "official_baseline", "credit"} & set(meta)
    assert "not legal advice" in meta["description"] and "placeholders, not policy" in meta["description"]
    assert "Not yet evaluated on real agreements" in meta["description"]


# --- The workflow -----------------------------------------------------------

def test_the_workflow_extracts_then_compares_then_formats():
    assert [[t["name"] for t in s["tasks"]] for s in WORKFLOW["steps"]] == [["Extraction"], ["Prompt"], ["Formatter"]]
    assert [s["is_output"] for s in WORKFLOW["steps"]] == [False, False, True]
    fields = inline_extraction_fields(EXTRACT)
    assert set(EXTRACT["field_descriptions"]) == set(fields) and len(fields) == len(set(fields))
    for term in TERMS:
        assert any(f.lower().startswith(term.lower().split(" rights")[0].split(" ownership")[0]) for f in fields), term


def test_the_compare_step_reads_the_extracted_terms_and_the_agreement_itself():
    sources = _resolve_input_sources(COMPARE, WORKFLOW["steps"][0]["name"])
    assert sources == ["step_input", "workflow_documents"]
    context = _build_combined_context(
        {**COMPARE, "doc_texts": ["AGREEMENT TEXT"]}, {"output": {"Insurance": "Not stated"}}, sources,
    )
    assert "=== Previous Step Output ===" in context and '"Insurance": "Not stated"' in context
    assert "=== Workflow Documents ===\nAGREEMENT TEXT" in context
    assert "Your input has two parts" in COMPARE["prompt"]


def test_the_workflow_ships_no_knowledge_base_lookup_it_could_not_resolve():
    """The office's policy knowledge base does not exist until the office makes
    it, and a lookup with no knowledge base stops every run. The compare step
    is written to use passages once the office adds the lookup."""
    assert not [t for s in WORKFLOW["steps"] for t in s["tasks"] if t["name"] == "KnowledgeBaseQuery"]
    assert "kb_grounding" not in json.dumps(WORKFLOW)
    assert "If your input also includes passages from a knowledge base" in COMPARE["prompt"]
    guide = GUIDE.read_text()
    assert "Knowledge Base Query" in guide and "Previous output + passages" in guide


def test_the_example_is_fictional_and_its_answer_key_matches_it():
    (example,) = WORKFLOW["validation_inputs"]
    text, key = example["text"], example["label"]
    assert text.startswith("FICTIONAL QA MATERIAL") and "Answer key" in key
    sections = dict(re.findall(r"^(\d+)\. (.+)$", text, re.M))
    expected = {
        "2": ("payment", "within ninety (90) days after Sponsor accepts", "sole discretion"),
        "3": ("publication", "only after Sponsor has approved the proposed publication in writing", "for any reason"),
        "4": ("intellectual property", "owned solely by Sponsor", "University assigns all of its rights"),
        "5": ("confidentiality", "ten (10) years after this Agreement ends", "disclosed orally"),
        "6": ("indemnification", "University will indemnify, defend and hold harmless Sponsor", "no obligation to indemnify University"),
        "7": ("limitation of liability", "will not exceed $10,000", "University's liability is not limited"),
        "8": ("termination", "five (5) days' written notice", "only for deliverables it has accepted"),
        "9": ("export control", "export-controlled technical data without prior notice"),
        "10": ("governing law and venue", "State of Exampleton", "courts of Exampleton County"),
    }
    for number, (term, *phrases) in expected.items():
        assert f"{term} (Section {number}:" in key, term
        for phrase in phrases:
            assert phrase in sections[number], (number, phrase)
    assert "nine listed terms" in key and len(expected) == 9
    # Where the key quotes a period or notice, it uses the agreement's own words.
    for quoted in ("within ninety (90) days after Sponsor accepts the deliverable it covers",
                   "ten (10) years after this Agreement ends", "five (5) days' written notice"):
        assert quoted in key and quoted in text, quoted
    # The two terms the key marks as not found really are absent.
    assert "Not found in the agreement: insurance and audit rights" in key
    assert not re.search(r"insur|audit", text, re.I)
    assert "Exhibit B" in sections["11"] and "not attached" in sections["11"] and "Exhibit B" in key
    # Run as shipped there is no position to apply, and the key says so.
    assert '"No office position on file"' in key and "no fallback language is drafted" in key
    # Only invented parties.
    for name in ("Example Polymer Works, Inc.", "Example State University", "Morgan Example"):
        assert name in text


# --- The guide --------------------------------------------------------------

def test_the_guide_explains_the_knowledge_base_and_keeps_it_a_template():
    guide = GUIDE.read_text()
    assert "It is not legal advice" in guide and "placeholders, not policy" in guide
    assert "has not been evaluated on real agreements" in guide
    template = guide.split("```text", 1)[1].split("```", 1)[0]
    for line in template.splitlines():
        if ":" in line and not line.startswith("TERM:"):
            assert "[" in line, line  # every position in the template is a blank to fill
    for step in WORKFLOW["steps"]:
        assert f"**{step['name']}**" in guide
    for term in TERMS:
        assert term.lower() in guide.lower()


# --- Catalog wiring and upgrades --------------------------------------------

def test_both_items_join_the_catalog_under_ids_nothing_else_uses():
    ids = [
        json.loads(p.read_text())["_seed_meta"]["seed_id"]
        for kind in ("workflows", "search_sets", "knowledge_bases") for p in (SEEDS / kind).glob("*.json")
    ]
    assert len(ids) == len(set(ids))
    assert {"skill-agreement-pre-review", "wf-agreement-pre-review"} <= set(ids)
    slugs = {c["slug"] for c in json.loads((SEEDS / "collections.json").read_text())["collections"]}
    for seed in (SKILL_SEED, WORKFLOW_SEED):
        assert seed["_seed_meta"]["collections"] == ["agreements"] and "agreements" in slugs
    # An install already on the previous catalog is told there is an update.
    assert seed_catalog._version_newer(seed_catalog._read_seed_version(), "1.3.15")
    assert {e["seed_id"] for e in seed_catalog._scan_seed_entries(seed_catalog.TYPE_EXTRACTIONS)} >= {"skill-agreement-pre-review"}
    assert {e["seed_id"] for e in seed_catalog._scan_seed_entries(seed_catalog.TYPE_WORKFLOWS)} >= {"wf-agreement-pre-review"}


class _Docs:
    """Stands in for a Beanie model: records what the seeder constructs."""

    def __init__(self, existing=None, items=()):
        self.made: list[SimpleNamespace] = []
        self.model = MagicMock(side_effect=self._make)
        self.model.find_one = AsyncMock(return_value=existing)
        self.model.find.return_value.to_list = AsyncMock(return_value=list(items))
        self.model.get = AsyncMock(return_value=None)

    def _make(self, **fields):
        doc = SimpleNamespace(**fields, id=f"id-{len(self.made)}", insert=AsyncMock(), save=AsyncMock())
        self.made.append(doc)
        return doc


def _catalog_stubs():
    return (
        patch.object(seed_catalog, "create_library_item", AsyncMock()),
        patch.object(seed_catalog, "ensure_library_item", AsyncMock()),
        patch.object(seed_catalog, "create_verified_metadata", AsyncMock()),
        patch.object(seed_catalog, "upsert_verified_metadata", AsyncMock()),
        patch.object(seed_catalog, "add_to_collection", AsyncMock()),
        patch.object(seed_catalog, "_seed_test_cases", AsyncMock(return_value=0)),
    )


async def _seed_skill(sets, items):
    stubs = _catalog_stubs()
    with patch.object(seed_catalog, "SearchSet", sets.model), patch.object(seed_catalog, "SearchSetItem", items.model), \
         stubs[0], stubs[1], stubs[2] as created_meta, stubs[3] as refreshed_meta, stubs[4] as joined, stubs[5]:
        result = await seed_catalog.seed_search_set(
            SKILL_SEED, SKILL_SEED["_seed_meta"], MagicMock(), {"agreements": SimpleNamespace(item_ids=[])},
        )
    return result, created_meta, refreshed_meta, joined


@pytest.mark.asyncio
async def test_an_install_without_the_skill_gains_it_as_one_catalog_skill():
    sets, items = _Docs(), _Docs()
    result, created_meta, _, joined = await _seed_skill(sets, items)
    assert result == "created"
    (ss,) = sets.made
    assert ss.set_type == "prompt" and ss.verified is True and ss.is_global is True
    assert not hasattr(ss, "user_id")  # catalog-owned, like every seeded set
    assert ss.extraction_config == {**SKILL["extraction_config"], "seed_id": "skill-agreement-pre-review"}
    (item,) = items.made
    assert item.searchphrase == INSTRUCTIONS and item.searchset == ss.uuid
    assert ss.item_order == [item.id]
    assert created_meta.await_args.args[:3] == ("search_set", ss.id, "Agreement Pre-Review")
    assert not {"quality_tier", "quality_score"} & {k for k, v in created_meta.await_args.kwargs.items() if v is not None}
    joined.assert_awaited_once()


def _installed_skill(text, **fields):
    item = SimpleNamespace(id="item-1", searchphrase=text, save=AsyncMock(), delete=AsyncMock())
    ss = SimpleNamespace(
        id="ss-1", uuid="uuid-1", title=SKILL["title"], set_type="prompt", verified=True, domain=None, user_id=None,
        extraction_config={**SKILL["extraction_config"], "seed_id": "skill-agreement-pre-review"},
        item_order=["item-1"], save=AsyncMock(), **fields,
    )
    return ss, item


@pytest.mark.asyncio
async def test_seeding_again_adds_no_second_skill_and_keeps_edited_instructions():
    edited = INSTRUCTIONS.replace("up to [N] years", "up to 5 years")
    ss, item = _installed_skill(edited)
    sets, items = _Docs(existing=ss), _Docs(items=[item])
    result, _, refreshed_meta, _ = await _seed_skill(sets, items)
    assert result == "updated"
    assert sets.made == [] and items.made == []
    assert item.searchphrase == edited
    item.save.assert_not_awaited()
    item.delete.assert_not_awaited()
    ss.save.assert_not_awaited()
    refreshed_meta.assert_awaited_once()


def _matches(raw: dict, query: dict) -> bool:
    """Evaluate the seeder's filter the way MongoDB does for these operators:
    a dotted path, equality, and ``$in`` (where None also matches a missing field)."""
    for path, want in query.items():
        value: object = raw
        for part in path.split("."):
            value = value.get(part) if isinstance(value, dict) else None
        allowed = want["$in"] if isinstance(want, dict) and "$in" in want else [want]
        if value not in allowed:
            return False
    return True


def _stored_sets(*rows):
    """A SearchSet stand-in whose ``find_one`` filters stored documents. Each
    row is the raw document; the object the seeder gets back always has a
    ``user_id`` attribute, as a loaded Beanie document does."""
    sets = _Docs()
    loaded = []
    for raw in rows:
        loaded.append((raw, SimpleNamespace(
            id=raw["_id"], uuid=f"uuid-{raw['_id']}", title=raw["title"], set_type="prompt",
            verified=raw.get("verified", False), domain=None, user_id=raw.get("user_id"),
            extraction_config=dict(raw["extraction_config"]), item_order=[], save=AsyncMock(),
        )))

    async def find_one(*args):
        if len(args) != 1 or not isinstance(args[0], dict):
            return None  # the legacy title match: none of these rows is a verified legacy template
        return next((doc for raw, doc in loaded if _matches(raw, args[0])), None)

    sets.model.find_one = AsyncMock(side_effect=find_one)
    return sets, [doc for _, doc in loaded]


SEEDED_CONFIG = {**SKILL["extraction_config"], "seed_id": "skill-agreement-pre-review"}


@pytest.mark.asyncio
async def test_an_offices_copy_of_a_catalog_set_is_never_taken_for_the_catalogs_own():
    """A copy keeps the seed id. Matching on the id alone could refresh the
    copy instead: retitle it, reset its "when to use" line and publish it."""
    copy_config = {**SEEDED_CONFIG, "when_to_use": "Our office's agreement intake."}
    sets, (copy,) = _stored_sets(
        {"_id": "copy", "title": "Our agreement pre-review", "user_id": "user-123", "extraction_config": copy_config},
    )
    items = _Docs()
    result, *_ = await _seed_skill(sets, items)
    assert sets.model.find_one.await_args_list[0].args == ({
        "extraction_config.seed_id": "skill-agreement-pre-review", "user_id": {"$in": [None, "system"]},
    },)
    # The copy is passed over and the catalog gets a row of its own.
    assert result == "created"
    (catalog_row,) = sets.made
    assert catalog_row.extraction_config == SEEDED_CONFIG and not hasattr(catalog_row, "user_id")
    assert len(items.made) == 1
    assert copy.title == "Our agreement pre-review" and copy.verified is False
    assert copy.extraction_config == copy_config
    copy.save.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", [{"user_id": None}, {}, {"user_id": "system"}], ids=["null", "missing", "system"])
async def test_the_catalogs_own_row_is_matched_however_its_owner_was_stored(owner):
    """Seeders have always created search sets with no user_id; a row with the
    field null, absent or "system" is the catalog's and must not be duplicated."""
    sets, (copy, catalog_row) = _stored_sets(
        # Stored first, so a match on the seed id alone would return the copy.
        {"_id": "copy", "title": "Mine", "user_id": "user-123", "extraction_config": SEEDED_CONFIG},
        {"_id": "catalog", "title": SKILL["title"], "verified": True, "extraction_config": SEEDED_CONFIG, **owner},
    )
    item = SimpleNamespace(id="item-1", searchphrase=INSTRUCTIONS, save=AsyncMock(), delete=AsyncMock())
    items = _Docs(items=[item])
    result, _, refreshed_meta, _ = await _seed_skill(sets, items)
    assert result == "updated"
    assert sets.made == [] and items.made == []
    assert refreshed_meta.await_args.args[:2] == ("search_set", "catalog")
    assert copy.title == "Mine" and copy.verified is False
    copy.save.assert_not_awaited()
    catalog_row.save.assert_not_awaited()


async def _seed_workflow(workflows, steps, tasks, sets, items):
    stubs = _catalog_stubs()
    with patch.object(seed_catalog, "Workflow", workflows.model), patch.object(seed_catalog, "WorkflowStep", steps.model), \
         patch.object(seed_catalog, "WorkflowStepTask", tasks.model), patch.object(seed_catalog, "SearchSet", sets.model), \
         patch.object(seed_catalog, "SearchSetItem", items.model), \
         stubs[0], stubs[1], stubs[2], stubs[3], stubs[4], stubs[5]:
        return await seed_catalog.seed_workflow(
            WORKFLOW_SEED, WORKFLOW_SEED["_seed_meta"], MagicMock(), {"agreements": SimpleNamespace(item_ids=[])},
        )


@pytest.mark.asyncio
async def test_an_install_without_the_workflow_gains_it_with_its_three_steps_and_example():
    workflows, steps, tasks, sets, items = _Docs(), _Docs(), _Docs(), _Docs(), _Docs()
    assert await _seed_workflow(workflows, steps, tasks, sets, items) == "created"
    (wf,) = workflows.made
    assert wf.user_id == "system" and wf.verified is True and wf.resource_config == {"seed_id": "wf-agreement-pre-review"}
    assert wf.validation_inputs == WORKFLOW["validation_inputs"] and wf.validation_plan == WORKFLOW["validation_plan"]
    assert [s.name for s in steps.made] == [s["name"] for s in WORKFLOW["steps"]]
    assert [t.name for t in tasks.made] == ["Extraction", "Prompt", "Formatter"]
    extraction, compare, formatter = tasks.made
    (fields_set,) = sets.made
    assert extraction.data == {"search_set_uuid": fields_set.uuid, "name": fields_set.title}
    assert {i.searchphrase: i.description for i in items.made} == EXTRACT["field_descriptions"]
    assert compare.data == COMPARE and formatter.data == FORMAT


@pytest.mark.asyncio
async def test_seeding_again_leaves_the_installed_workflows_steps_alone():
    installed = SimpleNamespace(
        id="wf-1", user_id="system", verified=True, steps=[], name=WORKFLOW["name"],
        description=WORKFLOW["description"], input_config={}, output_config={},
        validation_plan=WORKFLOW["validation_plan"], validation_inputs=WORKFLOW["validation_inputs"], save=AsyncMock(),
    )
    workflows, steps, tasks, sets, items = _Docs(existing=installed), _Docs(), _Docs(), _Docs(), _Docs()
    assert await _seed_workflow(workflows, steps, tasks, sets, items) == "updated"
    assert workflows.made == steps.made == tasks.made == sets.made == items.made == []
    installed.save.assert_not_awaited()
    # Only the catalog's own workflow: an office's copy keeps the seed id.
    assert workflows.model.find_one.await_args.args == ({"resource_config.seed_id": "wf-agreement-pre-review", "user_id": "system"},)
