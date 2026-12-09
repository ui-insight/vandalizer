"""The provenance pill read from real records: catalog row, evaluations, copies.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_catalog_provenance_mongodb.py
"""

import datetime
import os

import pytest

from app.models.catalog_evaluation import CatalogEvaluation, CatalogEvaluationInvite, EvaluationReport, SuggestedChange
from app.models.library import LibraryItem, LibraryItemKind
from app.models.search_set import SearchSet
from app.models.verification import VerificationRequest, VerifiedItemMetadata
from app.models.workflow import Workflow
from app.services.catalog_provenance import provenance_for

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

NOW = datetime.datetime(2026, 12, 2, tzinfo=datetime.timezone.utc)


async def _evaluation(invite, user_id, verdict, changes=0, status="submitted", submitted_at=NOW):
    await CatalogEvaluation(
        invite_uuid=invite.uuid, user_id=user_id, conversation_uuid=f"conv-{invite.uuid}-{user_id}", status=status,
        submitted_at=submitted_at if status == "submitted" else None,
        report=EvaluationReport(verdict=verdict, suggested_changes=[SuggestedChange(tag="fix", text=f"c{i}") for i in range(changes)]),
    ).insert()


async def _invite(kind, ref, audience="person", token="t"):
    invite = CatalogEvaluationInvite(token=token, item_kind=kind, item_ref=ref, item_name="x", audience=audience, created_by_user_id="admin")
    await invite.insert()
    return invite


async def test_a_sample_extraction_reads_its_measured_result_and_its_evaluations(mongo_client):
    ss = SearchSet(title="NIH award fields", uuid="ss-sample", space="x", status="active", set_type="extraction", user_id="system", verified=True)
    await ss.insert()
    # The catalog's row is keyed by ObjectId; the validation result lands on a uuid-keyed row.
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), credit_name="Jane Doe", credit_org="University of Idaho").insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=ss.uuid, quality_score=92.0, quality_tier="excellent",
                               test_case_count=6, last_validated_at=NOW).insert()
    await VerificationRequest(item_kind="search_set", item_id=ss.id, status="approved", submitter_user_id="author").insert()
    emailed = await _invite("search_set", ss.uuid, token="a")
    on_home = await _invite("search_set", ss.uuid, audience="everyone", token="b")
    await _evaluation(emailed, "ra1", "useful")
    await _evaluation(emailed, "ra2", "needs_fixes", changes=2)
    # The same person again from Home, later: one voice, by their latest report.
    await _evaluation(on_home, "ra1", "needs_fixes", changes=1, submitted_at=NOW + datetime.timedelta(days=1))
    await _evaluation(on_home, "ra3", "not_useful", status="in_progress")  # not submitted: not counted

    pill = await provenance_for("search_set", ss.uuid)
    assert pill["status"] == "evaluated" and pill["in_sample_library"] is True
    assert pill["test_cases"] == 6 and pill["tried_by"] == 2
    assert pill["lines"] == [
        "Tested on 6 examples, last on Dec 2, 2026.",
        "It scored 92 out of 100.",
        "An examiner reviewed it before it joined the sample library.",
        "2 people tried it and reported back: 2 useful once fixed.",
        "They asked for 3 changes.",
        "Written by Jane Doe, University of Idaho.",
    ]


async def test_a_skill_is_read_as_a_skill_whichever_kind_the_caller_names(mongo_client):
    skill = SearchSet(title="Plain-language summary", uuid="skill-1", space="x", status="active", set_type="prompt", user_id="system", verified=True)
    await skill.insert()
    await _evaluation(await _invite("skill", skill.uuid), "ra1", "useful")
    for kind in ("skill", "search_set"):
        pill = await provenance_for(kind, skill.uuid)
        assert pill["status"] == "tried" and pill["tried_by"] == 1
        # It came with the site: no examiner's review is on record, so none is claimed.
        assert pill["lines"] == [
            "It is in the sample library.",
            "1 person tried it and reported back: 1 useful as it is.",
        ]


async def test_a_personal_copy_of_a_sample_workflow_names_the_sample_but_is_not_evaluated(mongo_client):
    sample = Workflow(name="Award setup", user_id="system", verified=True)
    await sample.insert()
    await VerifiedItemMetadata(item_kind="workflow", item_id=str(sample.id), quality_score=90.0, quality_tier="good", test_case_count=4, last_validated_at=NOW).insert()
    copy = Workflow(name="Award setup (Copy)", user_id="ra1")
    await copy.insert()
    await LibraryItem(item_id=copy.id, kind=LibraryItemKind.WORKFLOW, added_by_user_id="ra1", cloned_from_id=sample.id).insert()

    assert (await provenance_for("workflow", str(sample.id)))["status"] == "evaluated"
    pill = await provenance_for("workflow", str(copy.id))
    assert pill["status"] == "working_copy" and pill["in_sample_library"] is False
    assert pill["lines"][0] == 'A copy of the sample "Award setup".'


async def test_a_missing_item_or_a_bad_id_gives_no_pill(mongo_client):
    assert await provenance_for("workflow", "not-an-object-id") is None
    assert await provenance_for("knowledge_base", "no-such-kb") is None


async def test_a_drop_flagged_on_the_results_row_shows_as_under_review(mongo_client):
    ss = SearchSet(title="NIH award fields", uuid="ss-drop", space="x", status="active", set_type="extraction", user_id="system", verified=True)
    await ss.insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), credit_name="Jane Doe").insert()
    # Monitoring flags the uuid-keyed row, where an extraction's results are recorded.
    await VerifiedItemMetadata(item_kind="search_set", item_id=ss.uuid, quality_score=82.0, quality_tier="good",
                               test_case_count=6, last_validated_at=NOW, regression_pending_review=True).insert()
    pill = await provenance_for("search_set", ss.uuid)
    assert pill["status"] == "under_review"


async def test_a_copy_names_its_source_only_to_someone_who_can_see_the_source(mongo_client):
    from app.models.user import User

    author = User(user_id="author", email="a@x.test", name="A")
    teammate = User(user_id="mate", email="m@x.test", name="M")
    await author.insert()
    await teammate.insert()
    private = Workflow(name="Confidential audit prep", user_id="author")
    await private.insert()
    team_copy = Workflow(name="Award setup (Copy)", user_id="author")
    await team_copy.insert()
    await LibraryItem(item_id=team_copy.id, kind=LibraryItemKind.WORKFLOW, added_by_user_id="author", cloned_from_id=private.id).insert()

    theirs = await provenance_for("workflow", str(team_copy.id), teammate)
    # Still a copy, of something they are not told the name of.
    assert not any("Confidential" in line for line in theirs["lines"]) and theirs["status"] == "working_copy"
    assert theirs["lines"][0] == "A copy of another workflow."
    assert not any("Confidential" in line for line in (await provenance_for("workflow", str(team_copy.id)))["lines"])
    own = await provenance_for("workflow", str(team_copy.id), author)
    assert own["lines"][0] == 'A copy of "Confidential audit prep".'


async def test_reports_made_before_an_item_changed_are_said_to_be_about_an_earlier_version(mongo_client):
    from app.models.search_set import SearchSetItem
    from app.services.item_versions import content_version

    ss = SearchSet(title="NIH award fields", uuid="ss-versions", space="x", status="active", set_type="extraction", user_id="system", verified=True)
    await ss.insert()
    await SearchSetItem(searchphrase="Award number", searchset=ss.uuid, searchtype="extraction").insert()
    # A Home request posted long ago: its own version says nothing about
    # what each person had in front of them.
    request = CatalogEvaluationInvite(token="v", item_kind="search_set", item_ref=ss.uuid, item_name="x", audience="everyone",
                                      created_by_user_id="admin", item_version="2026-01-01T00:00:00")
    await request.insert()
    await CatalogEvaluation(
        invite_uuid=request.uuid, user_id="ra1", conversation_uuid="c-ra1", status="submitted", submitted_at=NOW,
        report=EvaluationReport(verdict="useful"), item_version=await content_version("search_set", ss),
    ).insert()
    # A report from before versions were recorded makes no claim either way.
    await CatalogEvaluation(
        invite_uuid=request.uuid, user_id="ra2", conversation_uuid="c-ra2", status="submitted", submitted_at=NOW,
        report=EvaluationReport(verdict="useful"), item_version="2026-01-01T00:00:00",
    ).insert()
    assert (await provenance_for("search_set", ss.uuid))["lines"][-1] == "2 people tried it and reported back: 2 useful as it is."
    await SearchSetItem(searchphrase="PI name", searchset=ss.uuid, searchtype="extraction").insert()
    assert (await provenance_for("search_set", ss.uuid))["lines"][-1] == "1 of those reports was about an earlier version."


async def test_a_workflow_is_outdated_by_the_definition_its_run_scored_not_by_its_plan(mongo_client):
    from app.models.validation_run import ValidationRun
    from app.services import workflow_service

    wf = Workflow(name="Award setup", user_id="system", verified=True)
    await wf.insert()
    await VerifiedItemMetadata(item_kind="workflow", item_id=str(wf.id), quality_score=91.0, quality_tier="excellent",
                               last_validated_at=NOW, validation_run_count=1).insert()
    current = workflow_service.compute_workflow_definition_hash(await workflow_service.get_workflow(str(wf.id)))
    run = ValidationRun(item_kind="workflow", item_id=str(wf.id), run_type="workflow", score=91.0, user_id="system",
                        definition_hash=current)
    await run.insert()
    assert (await provenance_for("workflow", str(wf.id)))["status"] == "evaluated"
    await run.set({"definition_hash": "an-earlier-definition"})
    assert (await provenance_for("workflow", str(wf.id)))["status"] == "outdated"
    # An edit to a shared workflow clears the run's date and keeps its score:
    # still a tested item that changed, not one nobody has tested.
    # Renaming a shared workflow clears the run's date and keeps its score.
    # Its steps are still the ones the run scored, so it is not outdated.
    await run.set({"definition_hash": current})
    meta = await VerifiedItemMetadata.find_one({"item_id": str(wf.id)})
    await meta.set({"last_validated_at": None})
    assert (await provenance_for("workflow", str(wf.id)))["status"] == "evaluated"
    # A run from before runs recorded their definition: the cleared date is
    # all there is to go on, and it reads as a tested item that changed.
    await run.set({"definition_hash": None})
    pill = await provenance_for("workflow", str(wf.id))
    assert pill["status"] == "outdated" and pill["lines"][0] == "Tested against its checks."
    # Showing the pill wrote nothing to the workflow.
    assert (await Workflow.get(wf.id)).validation_plan_definition_hash is None
    # The score was for executions made before the workflow was last changed.
    await run.set({"definition_hash": workflow_service.EARLIER_DEFINITION})
    await meta.set({"last_validated_at": NOW})
    assert (await provenance_for("workflow", str(wf.id)))["status"] == "outdated"


async def test_a_run_records_the_definition_the_worker_executes_and_validation_reads_it(mongo_client):
    from pymongo import MongoClient

    from app.models.workflow import WorkflowResult, WorkflowStep, WorkflowStepTask
    from app.services import workflow_service

    task = WorkflowStepTask(name="Prompt", data={"prompt": "Summarise the award."})
    await task.insert()
    step = WorkflowStep(name="Summarise", tasks=[task.id], is_output=True)
    await step.insert()
    wf = Workflow(name="Award setup", user_id="system", steps=[step.id], output_config={"format": "markdown"})
    await wf.insert()
    data = await workflow_service.get_workflow(str(wf.id))
    now_hash = workflow_service.compute_workflow_definition_hash(data)

    # The worker's own read of the workflow gives the same hash the editor's does.
    name = WorkflowResult.get_motor_collection().database.name
    db = MongoClient("mongodb://127.0.0.1:27017")[name]
    run = WorkflowResult(workflow=wf.id, status="running")
    await run.insert()
    doc = db.workflow.find_one({"_id": wf.id})
    workflow_service.record_run_definition(db, run.id, doc)
    assert (await WorkflowResult.get(run.id)).authored_definition_hash == now_hash
    # The prompt is changed while the run waits at an approval; it resumes on the new text.
    await task.set({"data": {"prompt": "Summarise the award in one line."}})
    workflow_service.record_run_definition(db, run.id, doc)
    assert (await WorkflowResult.get(run.id)).authored_definition_hash == workflow_service.MIXED_DEFINITION

    same = WorkflowResult(workflow=wf.id, status="completed", authored_definition_hash=now_hash)
    older = WorkflowResult(workflow=wf.id, status="completed", authored_definition_hash="before-the-prompt-change")
    unknown = WorkflowResult(workflow=wf.id, status="completed")
    graded = workflow_service._graded_definition_hash
    assert await graded(str(wf.id), data, [same, same]) == now_hash
    # Edited after the runs: the score is about what ran.
    assert await graded(str(wf.id), data, [older]) == "before-the-prompt-change"
    assert await graded(str(wf.id), data, [same, older]) == workflow_service.EARLIER_DEFINITION
    # A run from before runs recorded this: not known, so nothing is claimed.
    assert await graded(str(wf.id), data, [same, unknown]) == ""


async def test_a_knowledge_base_is_outdated_when_its_sources_changed_and_an_optimizer_apply_is_not_a_test(mongo_client):
    from app.models.knowledge import KnowledgeBase, KnowledgeBaseSource
    from app.models.validation_run import ValidationRun
    from app.services.item_versions import content_version

    kb = KnowledgeBase(uuid="kb-1", title="NIH policy", user_id="system", verified=True)
    await kb.insert()
    await KnowledgeBaseSource(uuid="s1", knowledge_base_uuid="kb-1", source_type="url", url="https://a.test", status="ready").insert()
    await VerifiedItemMetadata(item_kind="knowledge_base", item_id="kb-1", quality_score=88.0, quality_tier="good",
                               last_validated_at=NOW, validation_run_count=1).insert()
    tested = await content_version("knowledge_base", kb)
    await ValidationRun(item_kind="knowledge_base", item_id="kb-1", run_type="kb_validation", score=88.0, user_id="system",
                        definition_hash=tested, created_at=NOW).insert()
    assert (await provenance_for("knowledge_base", "kb-1"))["status"] == "evaluated"
    # A page still being fetched, or one the crawler will drop, is not a change.
    await KnowledgeBaseSource(uuid="s2", knowledge_base_uuid="kb-1", source_type="url", url="https://nav.test", status="skipped").insert()
    assert await content_version("knowledge_base", kb) == tested
    await KnowledgeBaseSource(uuid="s3", knowledge_base_uuid="kb-1", source_type="url", url="https://b.test", status="ready").insert()
    assert (await provenance_for("knowledge_base", "kb-1"))["status"] == "outdated"
    # A source being refetched is still part of it.
    before = await content_version("knowledge_base", kb)
    await KnowledgeBaseSource.find_one({"uuid": "s3"}).set({"status": "pending", "chunk_count": 12})
    assert await content_version("knowledge_base", kb) == before

    # An extraction: applying an optimizer result is recorded as a run, but
    # the run that measured it is the one before.
    ss = SearchSet(title="Award fields", uuid="ss-opt", space="x", status="active", set_type="extraction", user_id="system", verified=True)
    await ss.insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=92.0, quality_tier="excellent",
                               last_validated_at=NOW, validation_run_count=1).insert()
    await ValidationRun(item_kind="search_set", item_id="ss-opt", run_type="extraction", score=92.0, user_id="system",
                        config_hash="what-was-tested", created_at=NOW).insert()
    await ValidationRun(item_kind="search_set", item_id="ss-opt", run_type="extraction", score=92.0, user_id="system",
                        source="optimizer_apply", created_at=NOW + datetime.timedelta(days=1)).insert()
    assert (await provenance_for("search_set", "ss-opt"))["status"] == "outdated"


async def test_a_copy_of_a_sample_limited_to_other_organizations_does_not_name_it(mongo_client):
    from app.models.user import User

    sample = SearchSet(title="NIH internal audit prep", uuid="ss-limited", space="x", status="active", set_type="extraction",
                       user_id="system", verified=True)
    copy_ = SearchSet(title="Audit prep (Copy)", uuid="ss-copy", space="x", status="active", set_type="extraction", user_id="u1")
    await sample.insert()
    await copy_.insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(sample.id), organization_ids=["org-a"]).insert()
    await LibraryItem(item_id=copy_.id, kind=LibraryItemKind.SEARCH_SET, added_by_user_id="u1", cloned_from_id=sample.id).insert()
    from app.models.organization import Organization

    for org in ("org-a", "org-b"):
        await Organization(uuid=org, name=org, org_type="university").insert()
    outsider = User(user_id="u2", email="u2@x.test", name="Out Sider", organization_id="org-b")
    await outsider.insert()
    pill = await provenance_for("search_set", "ss-copy", outsider)
    assert "NIH internal audit prep" not in str(pill)
    await VerifiedItemMetadata.find_one({"item_id": str(sample.id)}).set({"organization_ids": []})
    assert "NIH internal audit prep" in str(await provenance_for("search_set", "ss-copy", outsider))


async def test_an_extraction_tested_with_a_chosen_model_is_not_read_as_changed(mongo_client):
    from app.models.validation_run import ValidationRun
    from app.services.quality_service import compute_config_hash

    ss = SearchSet(title="Award fields", uuid="ss-model", space="x", status="active", set_type="extraction", user_id="system",
                   verified=True, extraction_config={"mode": "two_pass"})
    await ss.insert()
    await VerifiedItemMetadata(item_kind="search_set", item_id=str(ss.id), quality_score=92.0, quality_tier="excellent",
                               last_validated_at=NOW, validation_run_count=1).insert()
    forced = {"mode": "two_pass", "model": "m-1", "two_pass": {"pass_1": {"model": "m-1"}, "pass_2": {"model": "m-1"}}}
    run = ValidationRun(item_kind="search_set", item_id="ss-model", run_type="extraction", score=92.0, user_id="system",
                        model="m-1", extraction_config=forced, config_hash=compute_config_hash(forced), created_at=NOW)
    await run.insert()
    assert (await provenance_for("search_set", "ss-model"))["status"] == "evaluated"
    await ss.set({"extraction_config": {"mode": "one_pass"}})
    assert (await provenance_for("search_set", "ss-model"))["status"] == "outdated"
    # Tested as configured, then given another model: that is a change.
    plain = {"mode": "two_pass", "model": "big-model"}
    await ss.set({"extraction_config": plain})
    await run.set({"model": "big-model", "extraction_config": plain, "config_hash": compute_config_hash(plain)})
    assert (await provenance_for("search_set", "ss-model"))["status"] == "evaluated"
    await ss.set({"extraction_config": {"mode": "two_pass", "model": "small-model"}})
    assert (await provenance_for("search_set", "ss-model"))["status"] == "outdated"
