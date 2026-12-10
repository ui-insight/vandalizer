"""Evaluations made outside this install, against a real database.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_external_evaluations_mongodb.py
"""

import os

import pytest

from app.models.external_evaluation import EvaluationRecord, ExternalEvaluation
from app.models.search_set import SearchSet, SearchSetItem
from app.models.system_config import SystemConfig
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStep, WorkflowStepTask
from app.services import export_import_service as eis
from app.services import external_evaluation_service as svc
from app.services import workflow_fingerprint as fp
from app.services.catalog_provenance import provenance_for

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]


async def _workflow(owner="ra", verified=False) -> Workflow:
    """Extraction (a search set with two fields) then a formatter."""
    await SearchSet(title="Prior approval", uuid="ss-origin", status="active", set_type="extraction", user_id=owner,
                    extraction_config={"mode": "one_pass"}, domain="research").insert()
    first = SearchSetItem(searchphrase="Award number", searchset="ss-origin", searchtype="extraction",
                          title="Award number", user_id=owner, description="The sponsor's number")
    second = SearchSetItem(searchphrase="Needs prior approval", searchset="ss-origin", searchtype="extraction",
                           title="Needs prior approval", user_id=owner, enum_values=["yes", "no"], is_optional=True)
    await first.insert()
    await second.insert()
    extract = WorkflowStepTask(name="Extraction", data={"search_set_uuid": "ss-origin"})
    prompt = WorkflowStepTask(name="Prompt", data={"prompt": "Explain each requirement."})
    fmt = WorkflowStepTask(name="Formatter", data={"format_template": "# Requirements"})
    for task in (extract, prompt, fmt):
        await task.insert()
    one = WorkflowStep(name="Extraction", tasks=[extract.id, prompt.id])
    two = WorkflowStep(name="Formatting", tasks=[fmt.id], is_output=True)
    await one.insert()
    await two.insert()
    workflow = Workflow(name="Prior Approval Requirements Tracking", user_id=owner, steps=[one.id, two.id], verified=verified,
                        output_config={"storage": {"folder": "local-folder"}})
    await workflow.insert()
    return workflow


def _record(fingerprint: str, **overrides) -> EvaluationRecord:
    base = dict(
        fingerprint=fingerprint, issuer="AI4RA", evaluated_on="2026-12-04", model="moonshotai/kimi-k3",
        sample="15 documents × 5 runs", caveats=["The answer keys have not had RA review"],
        links=[{"label": "Results", "url": "https://evidence.ai4ra.uidaho.edu/prior-approval"}],
    )
    return EvaluationRecord.model_validate({**base, **overrides})


async def _edit_prompt(workflow: Workflow, text: str) -> None:
    step = await WorkflowStep.get(workflow.steps[0])
    task = await WorkflowStepTask.get(step.tasks[1])
    task.data = {**task.data, "prompt": text}
    await task.save()


async def test_the_fingerprint_survives_export_import_and_export_again(mongo_client):
    await User(user_id="ra", email="ra@x.test", name="Rae RA").insert()
    workflow = await _workflow()
    exported = await eis.export_workflow(str(workflow.id), "ra@x.test")
    item = exported["items"][0]
    assert fp.is_fingerprint(item["fingerprint"]) and "evaluations" not in item
    # What the file says is what anyone computes from the file.
    assert fp.of_export_file(exported) == item["fingerprint"]

    imported = await eis.import_workflow(exported, "someone-else")
    assert imported["id"] != str(workflow.id) and imported["name"].endswith("(Imported)")
    again = await eis.export_workflow(imported["id"], "")
    assert again["items"][0]["fingerprint"] == item["fingerprint"]
    # A copy of the copy, too.
    third = await eis.import_workflow(again, "a-third-person")
    assert await svc.workflow_fingerprint_of(third["id"]) == item["fingerprint"]

    await _edit_prompt(workflow, "Explain each requirement briefly.")
    assert await svc.workflow_fingerprint_of(str(workflow.id)) != item["fingerprint"]
    assert await svc.workflow_fingerprint_of("69c1cacb087d19fbd759ef8a") is None


async def test_a_posted_evaluation_shows_on_every_copy_until_it_is_edited(mongo_client):
    workflow = await _workflow(verified=True)
    fingerprint = await svc.workflow_fingerprint_of(str(workflow.id))
    assert (await provenance_for("workflow", str(workflow.id)))["status"] == "sample"

    row, created = await svc.post(_record(fingerprint), workflow_id=str(workflow.id), user_id="admin", key_name="evals")
    assert created
    pill = await provenance_for("workflow", str(workflow.id))
    assert pill["status"] == "evaluated_elsewhere" and pill["evaluated_by"] == "AI4RA"
    assert pill["evaluations"][0]["links"] == [{"label": "Results", "url": "https://evidence.ai4ra.uidaho.edu/prior-approval"}]
    assert pill["evaluations"][0]["lines"][0] == (
        "AI4RA evaluated outside this site on Dec 4, 2026: 15 documents × 5 runs, with moonshotai/kimi-k3."
    )

    # This workflow has an extraction step, which runs on what the extraction
    # settings pin: the card cannot say what "this run will use", so it does not.
    assert "model_differs" not in (await provenance_for("workflow", str(workflow.id), run_model="Qwen3.8-27B", run_model_forced=True))["evaluations"][0]

    # Posting it again with a corrected caveat replaces it.
    same, created = await svc.post(_record(fingerprint, caveats=["Answer keys now RA-reviewed"]), user_id="admin")
    assert not created and same.uuid == row.uuid and await ExternalEvaluation.count() == 1
    assert "They caution: Answer keys now RA-reviewed." in (await provenance_for("workflow", str(workflow.id)))["evaluations"][0]["lines"]

    # A copy on another account has the same fingerprint, so it shows there too,
    # and the export carries it.
    exported = await eis.export_workflow(str(workflow.id), "")
    assert exported["items"][0]["evaluations"][0]["issuer"] == "AI4RA"
    copy = await eis.import_workflow({**exported, "items": [{k: v for k, v in exported["items"][0].items() if k != "evaluations"}]}, "tam")
    assert (await provenance_for("workflow", copy["id"]))["status"] == "evaluated_elsewhere"
    # Imported here with the record still in the file: shown once, as the posted one, and exported once.
    carried = await eis.import_workflow(exported, "sam")
    assert await ExternalEvaluation.count() == 2
    shown = (await provenance_for("workflow", carried["id"]))["evaluations"]
    assert len(shown) == 1 and shown[0]["confirmed"] and shown[0]["links"]
    assert len((await eis.export_workflow(carried["id"], ""))["items"][0]["evaluations"]) == 1

    # The same office on another model is a second evaluation, not a replacement.
    _, created = await svc.post(_record(fingerprint, model="Qwen3.8-27B"), user_id="admin")
    assert created and len((await provenance_for("workflow", str(workflow.id)))["evaluations"]) == 2

    # An optimizer result applied here is not in what they evaluated.
    workflow.config_override = {"prompt_rewrite": {"Extraction": "Shorter."}}
    await workflow.save()
    overridden = await provenance_for("workflow", str(workflow.id))
    assert overridden["status"] == "sample" and not overridden["evaluations"][0]["current"]
    assert any("optimizer result is applied" in line for line in overridden["evaluations"][0]["lines"])
    assert overridden["evaluations"][0]["overridden"] and not overridden["evaluations"][0]["changed"]
    # One applied to its extraction template is that template's own: workflow runs do not use it.
    workflow.config_override = None
    await workflow.save()
    template = await SearchSet.find_one({"uuid": "ss-origin"})
    template.extraction_config_override = {"model": "other"}
    await template.save()
    assert not await svc.overrides_applied(str(workflow.id))
    assert (await provenance_for("workflow", str(workflow.id)))["status"] == "evaluated_elsewhere"
    workflow.config_override = None
    await workflow.save()

    # Edited: the workflow it was posted for says it is about an earlier version.
    await _edit_prompt(workflow, "Explain each requirement in one line.")
    edited = await provenance_for("workflow", str(workflow.id))
    assert edited["status"] == "sample" and edited["evaluated_by"] is None
    assert not edited["evaluations"][0]["current"]
    assert "This workflow has been changed since, so that evaluation is about an earlier version." in edited["evaluations"][0]["lines"]
    # And its export no longer carries an evaluation of a different version.
    assert "evaluations" not in (await eis.export_workflow(str(workflow.id), ""))["items"][0]


async def test_a_files_evaluation_is_a_claim_about_that_import_only(mongo_client):
    workflow = await _workflow()
    exported = await eis.export_workflow(str(workflow.id), "")
    exported["items"][0]["evaluations"] = [
        {"issuer": "AI4RA", "summary": "Found most fields", "links": [{"label": "Results", "url": "https://evidence.ai4ra.uidaho.edu/x"}]},
        {"issuer": "", "summary": "malformed, skipped"},
    ]
    imported = await eis.import_workflow(exported, "tam")
    assert await ExternalEvaluation.count() == 1

    pill = await provenance_for("workflow", imported["id"])
    shown = pill["evaluations"][0]
    # Anyone can write anything in a file: no headline, no links.
    assert pill["status"] == "unreviewed" and not shown["confirmed"] and shown["links"] == []
    assert shown["lines"][0] == "Its file says AI4RA evaluated it."
    # The original, with the same fingerprint, shows nothing: nobody attached that file to it.
    assert (await provenance_for("workflow", str(workflow.id)))["evaluations"] == []

    # The admins list the site: the links show. It is still the file's claim.
    config = await SystemConfig.get_config()
    config.evaluation_link_hosts = ["ai4ra.uidaho.edu"]
    await config.save()
    listed = await provenance_for("workflow", imported["id"])
    assert listed["status"] == "unreviewed" and listed["evaluations"][0]["links"][0]["url"].endswith("/x")
    assert not listed["evaluations"][0]["confirmed"]
    assert (await provenance_for("workflow", str(workflow.id)))["evaluations"] == []

    # The same file imported by someone else is the same record, on both.
    second = await eis.import_workflow(exported, "sam")
    assert await ExternalEvaluation.count() == 1
    assert len((await provenance_for("workflow", second["id"]))["evaluations"]) == 1

    # Switched off: nothing is shown anywhere.
    config.external_evaluations_off = True
    await config.save()
    off = await provenance_for("workflow", imported["id"])
    assert off["status"] == "unreviewed" and off["evaluations"] == []


async def test_importing_into_an_existing_workflow_keeps_the_files_evaluations(mongo_client):
    workflow = await _workflow()
    exported = await eis.export_workflow(str(workflow.id), "")
    exported["items"][0]["evaluations"] = [{"issuer": "AI4RA"}]
    target = Workflow(name="Mine", user_id="tam")
    await target.insert()
    await eis.import_into_workflow(str(target.id), exported, "tam")
    assert [e["issuer"] for e in (await provenance_for("workflow", str(target.id)))["evaluations"]] == ["AI4RA"]


# ── the management API ───────────────────────────────────────────────────


async def _api(scopes):
    from unittest.mock import AsyncMock, patch

    from httpx import ASGITransport, AsyncClient

    from app.models.api_key import ApiKey
    from app.utils.security import hash_api_token

    await ApiKey(key_hash=hash_api_token("vk_live_test"), prefix="vk_live_te", name="evals", created_by="ra", scopes=scopes).insert()
    with patch("app.main.init_db", new_callable=AsyncMock):
        from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers={"X-API-Key": "vk_live_test"})


async def test_an_agent_can_export_evaluate_and_attach_through_the_api(mongo_client):
    await User(user_id="ra", email="ra@x.test", name="Rae RA").insert()
    workflow = await _workflow()
    wf_id = str(workflow.id)
    async with await _api(["workflows:export", "evaluations:read", "evaluations:write"]) as api:
        exported = (await api.get(f"/api/mgmt/v1/workflows/{wf_id}/export")).json()
        fingerprint = exported["items"][0]["fingerprint"]
        # Every prompt is in the export, with the hash each run here records.
        assert exported["items"][0]["steps"][0]["tasks"][1]["data"]["prompt"] == "Explain each requirement."
        assert len(exported["definition_hash"]) == 64
        # A file's fingerprint without importing it.
        assert (await api.post("/api/mgmt/v1/evaluations/fingerprint", json=exported)).json() == {"fingerprint": fingerprint}
        assert (await api.post("/api/mgmt/v1/evaluations/fingerprint", json={"export_type": "search_set"})).status_code == 400

        body = {
            "workflow_id": wf_id, "fingerprint": fingerprint, "issuer": "AI4RA", "evaluated_on": "2026-12-04",
            "model": "moonshotai/kimi-k3", "sample": "15 documents × 5 runs",
            "caveats": ["The answer keys have not had RA review"],
            "links": [{"label": "Results", "url": "https://evidence.ai4ra.uidaho.edu/prior-approval"}],
        }
        posted = await api.post("/api/mgmt/v1/evaluations", json=body)
        assert posted.status_code == 200 and posted.json()["created"] and posted.json()["added_by_key"] == "evals"
        assert not (await api.post("/api/mgmt/v1/evaluations", json=body)).json()["created"]
        assert (await provenance_for("workflow", wf_id))["status"] == "evaluated_elsewhere"

        listed = (await api.get(f"/api/mgmt/v1/evaluations?fingerprint={fingerprint}")).json()
        assert listed["page"]["total"] == 1 and listed["items"][0]["workflow_ids"] == [wf_id]

        # What is refused, and why.
        assert (await api.post("/api/mgmt/v1/evaluations", json={"issuer": "AI4RA"})).status_code == 400
        bad_link = await api.post("/api/mgmt/v1/evaluations", json={**body, "links": [{"label": "R", "url": "http://x.example/"}]})
        assert bad_link.status_code == 422 and bad_link.json()["detail"][0]["field"] == "links.0.url"
        assert (await api.post("/api/mgmt/v1/evaluations", json={**body, "score": 97})).status_code == 422
        assert (await api.post("/api/mgmt/v1/evaluations", json={**body, "workflow_id": "69c1cacb087d19fbd759ef8a"})).status_code == 404
        # An optimizer result applied to it: its runs are not runs of the export.
        assert exported["overrides_applied"] is False
        workflow.config_override = {"model": "other"}
        await workflow.save()
        assert (await api.get(f"/api/mgmt/v1/workflows/{wf_id}/export")).json()["overrides_applied"] is True
        refused = await api.post("/api/mgmt/v1/evaluations", json=body)
        assert refused.status_code == 409 and refused.json()["detail"]["error"] == "overrides_applied"
        workflow.config_override = None
        await workflow.save()
        # A link a browser would open somewhere else is refused.
        sly = await api.post("/api/mgmt/v1/evaluations", json={**body, "links": [{"label": "R", "url": "https://evil.example\\.ai4ra.uidaho.edu/x"}]})
        assert sly.status_code == 422
        # Edited after it was evaluated: the stale fingerprint is not attached to the new text.
        await _edit_prompt(workflow, "Explain each requirement briefly.")
        mismatch = await api.post("/api/mgmt/v1/evaluations", json=body)
        assert mismatch.status_code == 409 and mismatch.json()["detail"]["error"] == "fingerprint_mismatch"

        uuid = listed["items"][0]["uuid"]
        assert (await api.delete(f"/api/mgmt/v1/evaluations/{uuid}")).json() == {"deleted": True, "uuid": uuid}
        assert (await api.delete(f"/api/mgmt/v1/evaluations/{uuid}")).status_code == 404
        assert (await provenance_for("workflow", wf_id))["evaluations"] == []


async def test_each_evaluation_endpoint_needs_its_own_scope(mongo_client):
    await User(user_id="ra", email="ra@x.test", name="Rae RA").insert()
    workflow = await _workflow()
    async with await _api(["workflows:read", "validation:write", "workflows:run"]) as api:
        # Refused before anything is recorded as started.
        run = f"/api/mgmt/v1/workflows/{workflow.id}/run"
        assert (await api.post(run, json={"document_uuids": ["d"], "force_model": True})).status_code == 400
        assert (await api.post(run, json={"document_uuids": ["a", "b"], "model": "m", "force_model": True, "batch_mode": True})).status_code == 400
        from app.models.activity import ActivityEvent

        assert await ActivityEvent.count() == 0
        assert (await api.get(f"/api/mgmt/v1/workflows/{workflow.id}/export")).status_code == 403
        assert (await api.get("/api/mgmt/v1/evaluations")).status_code == 403
        assert (await api.post("/api/mgmt/v1/evaluations", json={"issuer": "x", "fingerprint": "vf1:" + "0" * 64})).status_code == 403
        assert (await api.delete("/api/mgmt/v1/evaluations/abc")).status_code == 403
    assert await ExternalEvaluation.count() == 0


async def _prompt_only(own_model=None) -> Workflow:
    task = WorkflowStepTask(name="Prompt", data={"prompt": "List the deadlines.", **({"model": own_model} if own_model else {})})
    await task.insert()
    step = WorkflowStep(name="Checklist", tasks=[task.id], is_output=True)
    await step.insert()
    workflow = Workflow(name="RFA checklist", user_id="ra", steps=[step.id])
    await workflow.insert()
    return workflow


async def test_the_card_says_this_run_will_use_another_model_only_when_it_will(mongo_client):
    note = "Their result is for moonshotai/kimi-k3. This run will use Qwen3.8-27B, which they did not evaluate."

    async def lines(workflow, **run):
        pill = await provenance_for("workflow", str(workflow.id), **run)
        return pill["evaluations"][0]["lines"]

    plain = await _prompt_only()
    await svc.post(_record(await svc.workflow_fingerprint_of(str(plain.id))), user_id="admin")
    # No step names its own model: the run's model is every step's.
    assert (await lines(plain, run_model="Qwen3.8-27B"))[1] == note
    assert note not in await lines(plain, run_model="Kimi K3")
    assert note not in await lines(plain)

    # A step names its own: only a run that forces its model overrides it.
    pinned = await _prompt_only(own_model="moonshotai/kimi-k3")
    await svc.post(_record(await svc.workflow_fingerprint_of(str(pinned.id))), user_id="admin")
    assert note not in await lines(pinned, run_model="Qwen3.8-27B")
    assert (await lines(pinned, run_model="Qwen3.8-27B", run_model_forced=True))[1] == note

    # Once they have also evaluated it on the run's model, that record comes first and nothing is added.
    for n in range(3):
        await svc.post(_record(await svc.workflow_fingerprint_of(str(plain.id)), issuer=f"Office {n}"), user_id="admin")
    await svc.post(_record(await svc.workflow_fingerprint_of(str(plain.id)), model="Qwen3.8-27B", evaluated_on="2026-11-01"), user_id="admin")
    pill = await provenance_for("workflow", str(plain.id), run_model="Qwen3.8-27B")
    assert pill["evaluations"][0]["model"] == "Qwen3.8-27B" and len(pill["evaluations"]) == 3
    assert not any("model_differs" in shown for shown in pill["evaluations"])


async def test_a_step_linked_to_a_saved_prompt_is_fingerprinted_by_the_text_it_runs(mongo_client):
    await SearchSet(title="Checklist prompt", uuid="saved-p", status="active", set_type="prompt", user_id="ra").insert()
    saved = SearchSetItem(searchphrase="List the deadlines.", searchset="saved-p", searchtype="prompt", title="Checklist prompt", user_id="ra")
    await saved.insert()
    task = WorkflowStepTask(name="Prompt", data={"prompt": "An older inline copy.", "saved_prompt_uuid": "saved-p"})
    await task.insert()
    step = WorkflowStep(name="Checklist", tasks=[task.id], is_output=True)
    await step.insert()
    linked = Workflow(name="Linked", user_id="ra", steps=[step.id])
    await linked.insert()

    owner = User(user_id="ra", email="ra@x.test", name="Rae RA")
    await owner.insert()
    exported = await eis.export_workflow(str(linked.id), "ra@x.test", owner)
    # The file carries what the workflow runs, and is the same workflow as one with that text typed in.
    assert exported["items"][0]["steps"][0]["tasks"][0]["data"]["prompt"] == "List the deadlines."
    # Someone who cannot open the saved item gets the copy the step already shows, not its current text.
    other = User(user_id="tam", email="tam@x.test", name="Tam")
    await other.insert()
    for exporter in (other, None):
        theirs = await eis.export_workflow(str(linked.id), "tam@x.test", exporter)
        assert theirs["items"][0]["steps"][0]["tasks"][0]["data"]["prompt"] == "An older inline copy."
        assert "List the deadlines." not in str(theirs)
    before = exported["items"][0]["fingerprint"]
    assert before == await svc.workflow_fingerprint_of(str((await _prompt_only()).id))
    # Where the saved item does not exist, the copy runs the text the file carried.
    await SearchSet.find_one({"uuid": "saved-p"}).delete()
    assert await svc.workflow_fingerprint_of((await eis.import_workflow(exported, "tam"))["id"]) == before
    # Editing the saved item changes what runs, and the fingerprint.
    await SearchSet(title="Checklist prompt", uuid="saved-p", status="active", set_type="prompt", user_id="ra").insert()
    saved.searchphrase = "List every deadline and its time zone."
    await saved.save()
    assert await svc.workflow_fingerprint_of(str(linked.id)) != before


async def test_two_of_a_files_knowledge_bases_that_are_one_base_here_keep_the_fingerprint(mongo_client):
    from app.models.knowledge import KnowledgeBase

    owner = User(user_id="ra", email="ra@x.test", name="Rae RA")
    await owner.insert()
    for uuid, title in (("kb-a", "Uniform Guidance"), ("kb-b", "Uniform Guidance (2024)")):
        await KnowledgeBase(uuid=uuid, title=title, user_id="ra", resource_config={"seed_id": "uniform-guidance"}).insert()
    workflow = await _workflow()
    step = await WorkflowStep.get(workflow.steps[0])
    task = await WorkflowStepTask.get(step.tasks[1])
    task.data = {**task.data, "kb_grounding": {"enabled": True, "knowledge_bases": [
        {"kb_uuid": "kb-a", "queries": ["cost principles"]}, {"kb_uuid": "kb-b", "queries": ["audit", "cost principles"]},
    ]}}
    await task.save()
    exported = await eis.export_workflow(str(workflow.id), "ra@x.test", owner)
    embedded = exported["items"][0]["steps"][0]["tasks"][1]["data"]["kb_grounding"]["_embedded_knowledge_bases"]
    assert [e["seed_id"] for e in embedded] == ["uniform-guidance", "uniform-guidance"]

    # Both carry the same catalog seed, so both bind to the first base here.
    imported = await eis.import_workflow(exported, "ra")
    copy = await Workflow.get(imported["id"])
    kept = (await WorkflowStepTask.get((await WorkflowStep.get(copy.steps[0])).tasks[1])).data["kb_grounding"]
    assert kept["knowledge_bases"] == [{"kb_uuid": "kb-a", "queries": ["cost principles", "audit"]}]
    assert await svc.workflow_fingerprint_of(imported["id"]) == exported["items"][0]["fingerprint"]

    # A base with no match here: its queries go with it, and the copy is a different workflow.
    await KnowledgeBase.find_all().delete()
    unbound = await eis.import_workflow(exported, "ra")
    assert await svc.workflow_fingerprint_of(unbound["id"]) != exported["items"][0]["fingerprint"]


async def test_a_forced_model_is_refused_when_an_extraction_step_would_not_run_on_it(mongo_client):
    await User(user_id="ra", email="ra@x.test", name="Rae RA").insert()
    workflow = await _workflow()
    assert await svc.forced_model_gap(str(workflow.id), "kimi-k3") is None
    config = await SystemConfig.get_config()
    config.extraction_config = {"model": "pinned-model"}
    await config.save()
    assert await svc.forced_model_gap(str(workflow.id), "kimi-k3") == "pinned-model"
    assert await svc.forced_model_gap(str(workflow.id), "Pinned Model") is None
    # The same name from another provider is another deployment: the pinned one would run.
    config.extraction_config = {"model": "azure/gpt-5"}
    await config.save()
    assert await svc.forced_model_gap(str(workflow.id), "openai/gpt-5") == "azure/gpt-5"
    assert await svc.forced_model_gap(str(workflow.id), "Azure/GPT-5") is None
    assert await svc.forced_model_gap(str(workflow.id), "gpt-5") is None
    # A model pinned for one pass counts; the template's own setting does not (workflow runs do not read it).
    config.extraction_config = {"model": "", "mode": "two_pass", "two_pass": {"pass_2": {"model": "pass-two"}}}
    await config.save()
    assert await svc.forced_model_gap(str(workflow.id), "kimi-k3") == "pass-two"
    template = await SearchSet.find_one({"uuid": "ss-origin"})
    template.extraction_config = {**template.extraction_config, "model": "kimi-k3"}
    await template.save()
    assert await svc.forced_model_gap(str(workflow.id), "kimi-k3") == "pass-two"
    # One pass with a model of its own: the extraction runs on that one.
    config.extraction_config = {"model": "", "mode": "one_pass", "one_pass": {"model": "model-a"}}
    await config.save()
    assert await svc.forced_model_gap(str(workflow.id), "kimi-k3") == "model-a"
    config.extraction_config = {"model": "pinned-model"}
    await config.save()
    assert await svc.forced_model_gap(str((await _prompt_only()).id), "kimi-k3") is None
    async with await _api(["workflows:run"]) as api:
        refused = await api.post(f"/api/mgmt/v1/workflows/{workflow.id}/run", json={"document_uuids": ["d"], "model": "kimi-k3", "force_model": True})
        assert refused.status_code == 409 and refused.json()["detail"]["pinned_models"] == ["pinned-model"]
        from app.models.activity import ActivityEvent

        assert await ActivityEvent.count() == 0
