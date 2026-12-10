"""Evaluations made outside this install: the fingerprint, the record, the pill's wording."""

import datetime
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.models.external_evaluation import EvaluationRecord
from app.services import catalog_provenance as provenance
from app.services import external_evaluation_service as svc
from app.services import workflow_fingerprint as fp


def _item(**task_overrides):
    return {
        "name": "RFA checklist",
        "steps": [
            {"name": "Extraction", "is_output": True, "data": {"x": 40}, "tasks": [
                {"name": "Prompt", "data": {"prompt": "List the deadlines.", **task_overrides}},
            ]},
            {"name": "Formatting", "is_output": True, "tasks": [
                {"name": "Formatter", "data": {"format_template": "# Checklist"}},
            ]},
        ],
        "output_config": {"storage": {"folder": "abc"}},
    }


FP = fp.fingerprint(_item())


def _record(**overrides):
    base = dict(
        fingerprint=FP, issuer="AI4RA", evaluated_on="2026-12-04", model="moonshotai/kimi-k3",
        sample="15 documents × 5 runs", method="CLEF judge against an answer key",
        summary="Most required fields were found",
        caveats=["The answer keys have not had RA review"],
        links=[{"label": "Results", "url": "https://evidence.ai4ra.uidaho.edu/prior-approval"}],
    )
    return EvaluationRecord.model_validate({**base, **overrides})


def _row(source="api", **overrides):
    return SimpleNamespace(uuid="e1", source=source, record=_record(**overrides))


# ── fingerprint ──────────────────────────────────────────────────────────


def test_the_fingerprint_is_the_same_for_what_an_install_assigns_and_differs_for_an_edit():
    assert fp.is_fingerprint(FP)
    # Ids an install assigns, an import's note, a rename, where results go.
    same = _item(search_set_uuid="local-1", kb_uuid="kb-9", selected_document_uuid="d", _import_note="Pick a document")
    same["name"] = "RFA checklist (Imported)"
    same["output_config"] = {}
    assert fp.fingerprint(same) == FP
    assert fp.fingerprint(_item(prompt="List every deadline.")) != FP
    renamed_step = _item()
    renamed_step["steps"][0]["name"] = "Pull fields"
    assert fp.fingerprint(renamed_step) != FP


def test_an_extraction_is_fingerprinted_by_its_fields_not_its_id_or_title():
    def with_set(name, phrase="Award number", **field):
        return _item(search_set_uuid=name, _embedded_search_set={
            "title": name, "extraction_config": {}, "items": [{"searchphrase": phrase, **field}],
        })

    assert fp.fingerprint(with_set("Prior approval")) == fp.fingerprint(with_set("Prior approval (Imported)"))
    # The defaults an import fills in are not a change.
    assert fp.fingerprint(with_set("a")) == fp.fingerprint(
        with_set("a", title="Award number", is_optional=False, enum_values=[], description=None, searchtype="extraction"),
    )
    assert fp.fingerprint(with_set("a")) != fp.fingerprint(with_set("a", phrase="Award id"))
    assert fp.fingerprint(with_set("a")) != fp.fingerprint(with_set("a", description="The sponsor's number"))


def test_what_a_step_reads_is_part_of_it_and_the_document_it_is_pinned_to_is_not():
    def reading(**data):
        item = _item()
        item["steps"][1]["data"] = data
        return fp.fingerprint(item)

    assert reading(x=10, y=20) == FP  # layout only
    assert reading(input_sources=["workflow_documents"]) != FP
    assert reading(input_sources=["workflow_documents"]) != reading(input_sources=["step_input"])
    assert reading(input_source="select_document", selected_document_uuid="a") == reading(input_source="select_document", selected_document_uuid="")
    # A form's template and a grounded step's older single base are objects on one install.
    assert fp.fingerprint(_item(template_document_uuid="doc-1")) == fp.fingerprint(_item(template_document_uuid="")) == FP
    assert fp.fingerprint(_item(kb_grounding={"enabled": True, "kb_uuid": "a"})) == fp.fingerprint(_item(kb_grounding={"enabled": True, "kb_uuid": ""}))


def test_an_optimizer_result_applied_here_is_said_and_is_not_the_evaluated_version():
    shown = svc.view(_row(), current_fingerprint=FP, overridden=True)
    assert not shown["current"] and shown["overridden"] and not shown["changed"]
    edited = svc.view(_row(), current_fingerprint="vf1:" + "1" * 64, overridden=True)
    assert edited["changed"] and not edited["overridden"]
    assert not svc.view(_row(), current_fingerprint=FP)["changed"]
    assert (
        "An optimizer result is applied to this workflow here, which changes what its steps send. "
        "Their evaluation did not include it."
    ) in shown["lines"]
    assert not any("changed since" in line for line in shown["lines"])
    pill = provenance.describe(kind="workflow", in_library=True, external=[shown])
    assert pill["status"] == "sample" and pill["evaluated_by"] is None


def test_a_posted_record_carried_back_in_by_a_file_is_shown_once():
    posted, carried, other = _row("api"), _row("import"), _row("import", issuer="Elsewhere")
    again = _row("import")
    assert svc._without_repeats([carried, posted, other, again]) == [posted, other]
    assert svc._without_repeats([carried, again]) == [carried]


def test_an_older_formatter_template_key_is_the_same_workflow():
    old = _item()
    old["steps"][1]["tasks"][0]["data"] = {"prompt": "# Checklist"}
    assert fp.fingerprint(old) == FP


def test_knowledge_base_bindings_are_left_out():
    grounded = _item(kb_grounding={"enabled": True, "knowledge_bases": [{"kb_uuid": "a", "queries": ["q"]}]})
    rebound = _item(kb_grounding={"enabled": True, "knowledge_bases": [], "_embedded_knowledge_bases": [{"title": "t", "queries": ["q"]}]})
    assert fp.fingerprint(grounded) == fp.fingerprint(rebound)
    assert fp.fingerprint(grounded) != FP  # grounding switched on is a change


def test_what_a_grounded_step_searches_for_is_covered_however_it_is_written():
    def grounded(**block):
        return fp.fingerprint(_item(kb_grounding={"enabled": True, **block}))

    per_base = grounded(knowledge_bases=[{"kb_uuid": "a", "queries": ["cost principles"]}])
    assert per_base == grounded(knowledge_bases=["a"], queries=["cost principles"])
    assert per_base == grounded(knowledge_bases=[], _embedded_knowledge_bases=[{"title": "t", "queries": ["cost principles "]}])
    assert per_base == grounded(kb_uuid="a", query="cost principles")
    assert per_base != grounded(knowledge_bases=[{"kb_uuid": "a", "queries": ["allowable costs"]}])
    assert per_base != grounded(knowledge_bases=[{"kb_uuid": "a", "queries": []}])
    # A shared list no base falls back on is not searched with, and an import drops it.
    assert per_base == grounded(knowledge_bases=[{"kb_uuid": "a", "queries": ["cost principles"]}], queries=["unused"])
    # One base has its own, one falls back on the shared list: both are searched with.
    both = grounded(knowledge_bases=[{"kb_uuid": "a", "queries": ["cost principles"]}, {"kb_uuid": "b"}], queries=["audit"])
    assert both == grounded(knowledge_bases=[{"kb_uuid": "x", "queries": ["cost principles"]}, {"kb_uuid": "y", "queries": ["audit"]}])
    assert grounded(queries=["no base named"]) == grounded()


def test_a_link_to_a_saved_prompt_is_not_in_it_the_text_is():
    assert fp.fingerprint(_item(saved_prompt_uuid="p-1")) == FP
    linked = _item()
    linked["steps"][1]["tasks"][0]["data"]["saved_formatter_uuid"] = "f-1"
    assert fp.fingerprint(linked) == FP


def test_the_models_the_extraction_settings_pin():
    pins = svc._pinned_extraction_models
    assert pins({"model": "", "mode": "two_pass", "two_pass": {"pass_1": {"model": ""}, "pass_2": {"model": "gpt-4o"}}}) == ["gpt-4o"]
    assert pins({"model": "m", "two_pass": {"pass_1": {"model": "a"}}}) == ["m", "a"]
    # One pass: the per-pass models are not used.
    assert pins({"model": "", "mode": "one_pass", "two_pass": {"pass_2": {"model": "gpt-4o"}}}) == []
    assert pins({}) == []
    # One pass with its own model: that model runs, whatever the run names.
    assert pins({"model": "", "mode": "one_pass", "one_pass": {"model": "model-a"}}) == ["model-a"]
    assert pins({"model": "m", "mode": "one_pass", "one_pass": {"model": "model-a"}}) == ["m", "model-a"]
    assert pins({"mode": "two_pass", "one_pass": {"model": "model-a"}}) == []


def test_an_export_file_names_its_workflow_or_is_refused():
    assert fp.of_export_file({"export_type": "workflow", "items": [_item()]}) == FP
    for bad in ({}, [], {"export_type": "search_set", "items": [{}]}, {"export_type": "workflow", "items": []}):
        with pytest.raises(ValueError):
            fp.of_export_file(bad)
    assert not fp.is_fingerprint("vf1:xyz") and not fp.is_fingerprint(FP.upper()) and not fp.is_fingerprint(None)


# ── the record ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("url", [
    "http://evidence.example.edu/x", "javascript:alert(1)", "https://user:pw@example.edu/", "https:///nohost",
    "https://example.edu/a b", "ftp://example.edu/x",
    # A browser reads the backslash as a slash and opens evil.example.
    "https://evil.example\\.ai4ra.uidaho.edu/x", "https://evil.example\\@ai4ra.uidaho.edu/x", "https:evil.example/x",
])
def test_a_link_must_be_a_plain_https_address(url):
    with pytest.raises(ValidationError):
        _record(links=[{"label": "Results", "url": url}])


def test_a_record_is_short_plain_lines_about_one_fingerprint():
    record = _record(summary="  Good\non  most\tfields ", caveats=["  one  ", "", "two"])
    assert record.summary == "Good on most fields" and record.caveats == ["one", "two"]
    # Text that is only spaces is no text: saved as "", such a row could never be loaded again.
    for blank in (dict(issuer="  \n "), dict(links=[{"label": " \t", "url": "https://e.edu/"}])):
        with pytest.raises(ValidationError):
            _record(**blank)
    assert EvaluationRecord.model_validate(_record(issuer="  AI4RA  ").model_dump(mode="json")).issuer == "AI4RA"
    for bad in (dict(fingerprint="abc"), dict(issuer=""), dict(summary="x" * 401), dict(caveats=["x" * 301]),
                dict(caveats=["c"] * 7), dict(links=[{"label": "L", "url": "https://e.edu/"}] * 6)):
        with pytest.raises(ValidationError):
            _record(**bad)


def test_a_malformed_record_in_a_file_is_skipped_and_a_missing_fingerprint_is_the_files():
    raw = [
        {"issuer": "AI4RA", "summary": "ok"},
        {"issuer": "", "summary": "no issuer"},
        "not a record",
        {"issuer": "Elsewhere", "fingerprint": "vf1:" + "0" * 64},
    ]
    records = svc.parse_records(raw, fingerprint=FP)
    assert [(r.issuer, r.fingerprint == FP) for r in records] == [("AI4RA", True), ("Elsewhere", False)]
    assert svc.parse_records({"issuer": "x"}) == [] and svc.parse_records(None) == []
    assert len(svc.parse_records([{"issuer": f"i{n}"} for n in range(30)], fingerprint=FP)) == svc.MAX_PER_FILE


def test_posting_the_same_evaluation_again_is_the_same_one_but_a_files_content_is_exact():
    assert svc.identity(_record()) == svc.identity(_record(caveats=["Corrected caveat"], issuer="ai4ra"))
    # The same office evaluating it again, on another model, date or version, is another evaluation.
    for other in (dict(model="Qwen3.8-27B"), dict(evaluated_on="2027-01-10"), dict(version="v2")):
        assert svc.identity(_record()) != svc.identity(_record(**other))
    assert svc.identity(_record(links=[], summary="")) != svc.identity(_record(links=[], summary="", model="Qwen3.8-27B"))
    # With no link, a corrected summary still replaces the first post.
    assert svc.identity(_record(links=[], summary="Works on 18/20")) == svc.identity(_record(links=[], summary="Works on 17/20"))
    assert svc.identity(_record()) != svc.identity(_record(links=[{"label": "Results", "url": "https://e.edu/other"}]))
    assert svc.identity(_record(), exact=True) != svc.identity(_record(caveats=["Corrected caveat"]), exact=True)


# ── the pill ─────────────────────────────────────────────────────────────


def test_a_posted_evaluation_reads_as_the_evaluators_own_result_with_its_cautions_and_links():
    shown = svc.view(_row(version="v3.1.0", requirements=["A model with more than 8,192 tokens of context"]),
                     current_fingerprint=FP)
    assert shown["current"] and shown["confirmed"]
    assert shown["lines"] == [
        "AI4RA evaluated version v3.1.0 outside this site on Dec 4, 2026: 15 documents × 5 runs, with moonshotai/kimi-k3.",
        "How it was scored: CLEF judge against an answer key.",
        "What they report: Most required fields were found.",
        "They caution: The answer keys have not had RA review.",
        "To run as evaluated: A model with more than 8,192 tokens of context.",
        "That is their result on their own documents. It was not measured here.",
    ]
    assert shown["links"] == [{"label": "Results", "url": "https://evidence.ai4ra.uidaho.edu/prior-approval"}]


def test_an_evaluation_of_an_earlier_version_says_so():
    shown = svc.view(_row(), current_fingerprint="vf1:" + "1" * 64)
    assert not shown["current"]
    assert "This workflow has been changed since, so that evaluation is about an earlier version." in shown["lines"]


def test_a_files_record_is_the_files_claim_and_shows_links_only_on_a_listed_site():
    claimed = svc.view(_row("import"), current_fingerprint=FP)
    assert not claimed["confirmed"] and claimed["links"] == []
    assert claimed["lines"][0].startswith("Its file says AI4RA evaluated it on Dec 4, 2026")
    assert claimed["lines"][-1] == (
        "Nobody here has confirmed that, and its links are not shown because they are not on a site your administrators listed."
    )
    # On a listed site the links show. It is still the file's claim: a page
    # on a listed site does not make what the file says the site's own word.
    listed = svc.view(_row("import"), current_fingerprint=FP, hosts=("ai4ra.uidaho.edu",))
    assert not listed["confirmed"] and len(listed["links"]) == 1
    assert listed["lines"][0].startswith("Its file says") and listed["lines"][-1] == "Nobody here has confirmed that."
    assert provenance.describe(kind="workflow", in_library=False, external=[listed])["status"] == "unreviewed"
    # A look-alike host, and a record with one link elsewhere, are not listed.
    assert svc.view(_row("import"), current_fingerprint=FP, hosts=("uidaho.edu.evil.example",))["links"] == []
    assert svc.view(_row("import", links=[{"label": "R", "url": "https://notai4ra.uidaho.edu.example/x"}]),
                    current_fingerprint=FP, hosts=("ai4ra.uidaho.edu",))["links"] == []
    mixed = _row("import", links=[{"label": "R", "url": "https://evidence.ai4ra.uidaho.edu/x"}, {"label": "S", "url": "https://other.example/x"}])
    assert svc.view(mixed, current_fingerprint=FP, hosts=("ai4ra.uidaho.edu",))["links"] == []
    # No links at all: nothing to check it against.
    assert svc.view(_row("import", links=[]), current_fingerprint=FP, hosts=("ai4ra.uidaho.edu",))["lines"][-1] == "Nobody here has confirmed that."


def _meta(**overrides):
    base = dict(
        quality_score=None, quality_tier=None, test_case_count=0, last_validated_at=None, official_baseline_pinned_at=None,
        regression_pending_review=False, credit_name=None, credit_org=None,
    )
    return SimpleNamespace(**{**base, **overrides})


def test_an_outside_evaluation_names_an_item_nothing_here_has_measured():
    current = svc.view(_row(), current_fingerprint=FP)
    pill = provenance.describe(kind="workflow", in_library=True, external=[current])
    assert pill["status"] == "evaluated_elsewhere" and pill["headline"] == "Evaluated elsewhere"
    assert pill["evaluated_by"] == "AI4RA" and pill["evaluations"] == [current]
    # The invitation to be first is left out; that nothing was measured here is still said.
    assert pill["lines"] == ["It is in the sample library.", "It has not been tested on examples on this site."]
    for facts in ({"in_library": False}, {"in_library": False, "based_on": {"name": "Original"}}):
        other = provenance.describe(kind="workflow", external=[current], **facts)
        assert other["status"] == "evaluated_elsewhere"
        assert other["lines"][-1] == "It has not been tested on examples on this site."


def test_an_outside_evaluation_never_replaces_what_was_measured_or_said_here():
    current = svc.view(_row(), current_fingerprint=FP)
    measured = _meta(quality_score=40.0, quality_tier="poor", test_case_count=8,
                     last_validated_at=datetime.datetime(2026, 12, 2, tzinfo=datetime.timezone.utc))
    weak = provenance.describe(kind="workflow", in_library=True, meta=measured, external=[current])
    assert weak["status"] == "weak" and weak["evaluations"] == [current]
    tried = provenance.describe(kind="workflow", in_library=True, verdicts={"not_useful": 2}, external=[current])
    assert tried["status"] == "not_useful"
    review = provenance.describe(kind="workflow", in_library=True, meta=_meta(regression_pending_review=True), external=[current])
    assert review["status"] == "under_review"


def test_a_files_claim_or_an_earlier_versions_evaluation_does_not_change_the_headline():
    claim = svc.view(_row("import"), current_fingerprint=FP)
    earlier = svc.view(_row(), current_fingerprint="vf1:" + "1" * 64)
    for shown in (claim, earlier):
        pill = provenance.describe(kind="workflow", in_library=False, external=[shown])
        assert pill["status"] == "unreviewed" and pill["evaluated_by"] is None
        assert pill["evaluations"] == [shown]
    assert provenance.describe(kind="workflow", in_library=False)["evaluations"] == []


def test_the_published_schema_is_the_record_the_code_accepts():
    import json
    from pathlib import Path

    published = Path(__file__).resolve().parents[2] / "docs" / "schemas" / "external-evaluation.schema.json"
    # Regenerate with: json.dumps(svc.published_schema(), indent=2, ensure_ascii=False) + "\n"
    assert json.loads(published.read_text(encoding="utf-8")) == svc.published_schema()
    # No score to compare across evaluators who measure differently.
    assert not {"score", "grade", "accuracy"} & set(svc.published_schema()["properties"])


# ── the model a run is about to use ──────────────────────────────────────


@pytest.mark.parametrize("evaluated,running,same", [
    ("moonshotai/kimi-k3", "Kimi K3", True),
    ("Qwen3.8-27B", "qwen3.8-27b", True),
    ("Qwen3.8-27B", "mindrouter/qwen3.8-27b", True),
    ("Qwen3.8-27B", "qwen3.8-27b-instruct", False),
    ("gpt-5", "gpt-5-mini", False),
    ("moonshotai/kimi-k3", "Qwen3.8-27B", False),
    ("gpt-5", "gpt-5.5", False),
    ("", "Kimi K3", False),
])
def test_model_names_are_compared_as_people_write_them(evaluated, running, same):
    assert svc.same_model(evaluated, running) is same


def test_a_run_on_a_model_they_did_not_evaluate_says_so_under_the_first_line():
    shown = svc.view(_row(), current_fingerprint=FP)
    [noted] = svc.with_run_model([shown], "Qwen3.8-27B")
    assert noted["model_differs"] and noted["lines"][0] == shown["lines"][0]
    assert noted["lines"][1] == "Their result is for moonshotai/kimi-k3. This run will use Qwen3.8-27B, which they did not evaluate."
    assert noted["lines"][2:] == shown["lines"][1:]
    # The same model, no model known for the run, none named by the evaluator,
    # or an evaluation of an earlier version: nothing is added.
    earlier = svc.view(_row(), current_fingerprint="vf1:" + "1" * 64)
    unnamed = svc.view(_row(model=""), current_fingerprint=FP)
    for views, model in (([shown], "Kimi K3"), ([shown], None), ([shown], ""), ([earlier], "Qwen3.8-27B"), ([unnamed], "Qwen3.8-27B")):
        assert svc.with_run_model(views, model) == views
    # The same office also evaluated it on the run's model: "did not evaluate" would not be true.
    on_qwen = svc.view(_row(model="Qwen3.8-27B"), current_fingerprint=FP)
    assert svc.with_run_model([shown, on_qwen], "qwen3.8-27b") == [shown, on_qwen]
    # The run's model is only a default some steps do not use: "this run will use" would not be true.
    assert svc.with_run_model([shown], "Qwen3.8-27B", every_step=False) == [shown]


def test_a_runs_model_is_every_steps_model_only_when_no_step_has_its_own():
    plain = _item()
    assert svc._own_models(plain) == (False, False)
    assert svc._own_models(_item(model="kimi-k3")) == (True, False)
    extracting = _item()
    extracting["steps"][0]["tasks"].append({"name": "Extraction", "data": {"search_set_uuid": "s"}})
    assert svc._own_models(extracting) == (False, True)
    assert svc._own_models(None) == (False, False)
