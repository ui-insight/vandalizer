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
