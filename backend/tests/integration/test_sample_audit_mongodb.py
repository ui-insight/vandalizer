"""What the catalog team sees of a sample's use: the conversation, the changes asked for, the copies kept.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_sample_audit_mongodb.py
"""

import datetime
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.models.audit_log import AuditLog
from app.models.catalog_evaluation import (
    CatalogEvaluation, CatalogEvaluationInvite, EvaluationReportUpdate, ReportSection, SuggestedChange,
)
from app.models.chat import ChatConversation, ChatMessage
from app.models.notification import Notification
from app.models.sample_outcome import SampleOutcome
from app.models.user import User
from app.services import catalog_evaluation_service as svc
from tests.integration.test_sample_debrief_mongodb import SETTINGS, _setup

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]


async def _examiner():
    examiner = User(user_id="ex", email="ex@x.test", name="Ex Aminer", is_examiner=True)
    await examiner.insert()
    return examiner


async def _debrief(user, sample, *, verdict="needs_fixes", changes=("Read the PI from page 2", "Drop the fax field"), submit=True):
    opened = await svc.open_debrief(user, SETTINGS, item_kind="search_set", item_ref=sample.uuid, prior_run_note="Filled 9 of 12.")
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    await svc.save_progress(evaluation, EvaluationReportUpdate(
        verdict=verdict, what_was_wrong=ReportSection(text="Missed the PI", source="evaluator"),
        what_worked=ReportSection(text="Award number", source="evaluator"),
        suggested_changes=[SuggestedChange(tag="fix", text=text) for text in changes],
    ).model_dump(exclude_none=True))
    if submit:
        await svc.submit(evaluation)
    return await CatalogEvaluation.find_one({"uuid": evaluation.uuid})


async def _say(conversation_uuid, role, text, tool_calls=None, tool_results=None):
    message = ChatMessage(role=role, message=text, tool_calls=tool_calls, tool_results=tool_results)
    await message.insert()
    conversation = await ChatConversation.find_one({"uuid": conversation_uuid})
    conversation.messages.append(message.id)
    await conversation.save()


async def test_an_examiner_reads_a_debrief_conversation_and_each_open_is_recorded(mongo_client):
    rae, sam, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)
    await _say(evaluation.conversation_uuid, "user", "It missed the PI name.")
    await _say(evaluation.conversation_uuid, "assistant", "Where is the PI named in your notice?",
               tool_calls=[{"tool_name": "save_catalog_evaluation_progress", "args": {}}],
               tool_results=[{"tool_name": "save_catalog_evaluation_progress", "content": "SECRET DOCUMENT TEXT"}])

    with pytest.raises(HTTPException) as exc:  # not a peer
        await svc.transcript(evaluation.uuid, sam)
    assert exc.value.status_code == 403
    read = await svc.transcript(evaluation.uuid, examiner)
    assert read["item_name"] == "NIH award fields" and read["prior_run_note"] == "Filled 9 of 12."
    assert [(m["role"], m["text"], m["steps"]) for m in read["messages"]] == [
        ("user", "It missed the PI name.", []),
        ("assistant", "Where is the PI named in your notice?", ["save_catalog_evaluation_progress"]),
    ]
    # What a step returned is not shown: it can carry a whole document.
    assert "SECRET" not in str(read)
    await svc.transcript(evaluation.uuid, examiner)
    opens = await AuditLog.find({"action": "catalog_evaluation.transcript_opened", "resource_id": evaluation.uuid}).to_list()
    assert len(opens) == 2 and opens[0].actor_user_id == "ex"
    assert opens[0].detail["evaluator_user_id"] == "ra" and opens[0].detail["conversation_uuid"] == evaluation.conversation_uuid
    assert svc.serialize_evaluation(evaluation)["transcript_notice"] is True


async def test_a_conversation_nobody_was_warned_about_or_that_was_deleted_is_not_opened(mongo_client):
    rae, _, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)
    await CatalogEvaluation.find_one({"uuid": evaluation.uuid}).set({"transcript_notice": False})
    with pytest.raises(HTTPException) as exc:
        await svc.transcript(evaluation.uuid, examiner)
    assert exc.value.status_code == 403 and "not told beforehand" in exc.value.detail
    await CatalogEvaluation.find_one({"uuid": evaluation.uuid}).set({"transcript_notice": True})
    await ChatConversation.find_one({"uuid": evaluation.conversation_uuid}).delete()
    with pytest.raises(HTTPException) as exc:
        await svc.transcript(evaluation.uuid, examiner)
    assert exc.value.status_code == 404 and "deleted this conversation" in exc.value.detail
    # A refused open reads nothing, so it records nothing.
    assert await AuditLog.find({"action": "catalog_evaluation.transcript_opened"}).count() == 0
    with pytest.raises(HTTPException):
        await svc.transcript("no-such", examiner)


async def test_each_change_asked_for_is_followed_through_and_the_rollup_shows_what_is_open(mongo_client):
    rae, sam, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)
    await _debrief(sam, sample, verdict="useful", changes=())
    unfinished = User(user_id="una", email="una@x.test", name="Una")
    await unfinished.insert()
    await _debrief(unfinished, sample, submit=False)

    with pytest.raises(HTTPException) as exc:
        await svc.set_change_followup(evaluation.uuid, rae, 0, "done")
    assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        await svc.set_change_followup(evaluation.uuid, examiner, 5, "done")
    assert exc.value.status_code == 404
    done = await svc.set_change_followup(evaluation.uuid, examiner, 0, "done", "Field now reads page 2.")
    assert done["followups"] == [{
        "index": 0, "change_text": "Read the PI from page 2", "status": "done", "note": "Field now reads page 2.",
        "by_name": "Ex Aminer", "at": done["followups"][0]["at"],
    }]
    await svc.set_change_followup(evaluation.uuid, examiner, 1, "declined", "Some sponsors still use fax.")
    saved = await CatalogEvaluation.find_one({"uuid": evaluation.uuid})
    assert [(f.index, f.status) for f in saved.followups] == [(0, "done"), (1, "declined")]
    assert saved.status == "submitted" and saved.report.verdict == "needs_fixes"  # nothing else touched
    assert await AuditLog.find({"action": "catalog_evaluation.change_followup", "resource_id": evaluation.uuid}).count() == 2

    with pytest.raises(HTTPException) as exc:
        await svc.item_summaries(rae)
    assert exc.value.status_code == 403
    [row] = await svc.item_summaries(examiner)
    assert (row["item_name"], row["submitted"], row["in_progress"]) == ("NIH award fields", 2, 1)
    assert row["verdicts"] == {"useful": 1, "needs_fixes": 1, "not_useful": 0}
    assert row["changes"] == {"asked": 2, "done": 1, "declined": 1, "open": 0}
    # Reopening one puts it back on the list of work.
    reopened = await svc.set_change_followup(evaluation.uuid, examiner, 1, "open")
    assert [f["index"] for f in reopened["followups"]] == [0]
    assert (await svc.item_summaries(examiner))[0]["changes"]["open"] == 1


async def test_the_rollup_puts_unanswered_changes_first_and_shows_copies_without_naming_people(mongo_client):
    rae, _, sample = await _setup()
    examiner = await _examiner()
    from app.models.team import Team

    team = Team(uuid="team-osp", name="Sponsored Programs", owner_user_id="ra")
    await team.insert()
    now = datetime.datetime.now(datetime.timezone.utc)
    await SampleOutcome(uuid="o1", item_kind="search_set", item_ref="copy-1", item_name="NIH award fields (Copy)", user_id="ra",
                        scope="team", team_id=str(team.id), source_kind="search_set", source_ref=sample.uuid,
                        source_name="NIH award fields", sample_kind="search_set", sample_ref=sample.uuid, works=True,
                        marked_by_user_id="ra", marked_by_name="Rae RA", marked_at=now).insert()
    await SampleOutcome(uuid="o2", item_kind="workflow", item_ref="wf-copy", item_name="Award setup (Copy)", user_id="ra",
                        source_kind="workflow", source_ref="wf-sample", source_name="Award setup",
                        sample_kind="workflow", sample_ref="wf-sample").insert()
    await _debrief(rae, sample)

    rows = await svc.item_summaries(examiner)
    assert [r["item_name"] for r in rows] == ["NIH award fields", "Award setup"]  # two open changes first
    first, second = rows
    assert (first["copies_kept"], first["copies_working"]) == (1, 1)
    assert first["copies"] == [{
        "name": "NIH award fields (Copy)", "scope": "team", "team_name": "Sponsored Programs", "works": True,
        "marked_at": first["copies"][0]["marked_at"], "created_at": first["copies"][0]["created_at"], "from_evaluation": False,
    }]
    assert "Rae" not in str(rows) and "'ra'" not in str(rows)
    # Kept, never reported on: still a row, so the catalog team sees the sample is in use.
    assert (second["submitted"], second["copies_kept"], second["copies_working"]) == (0, 1, 0)
    assert second["copies"][0]["scope"] == "personal" and second["copies"][0]["team_name"] == ""


async def test_an_unfinished_debrief_gets_one_reminder_after_three_days(mongo_client, monkeypatch):
    from app.services import email_service

    sent = []

    async def fake_send(to, subject, html, **kwargs):
        sent.append((to, subject, html, kwargs.get("email_type")))
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    rae, sam, sample = await _setup()
    started = await _debrief(rae, sample, submit=False)
    await _say(started.conversation_uuid, "user", "It missed the PI name.")
    await svc.save_progress(started, {}, progress_note="Ask what is missing")
    never_began = await _debrief(sam, sample, submit=False)  # opened, said nothing
    now = datetime.datetime.now(datetime.timezone.utc)

    assert await svc.remind_unfinished(SETTINGS, now=now + datetime.timedelta(days=2)) == 0
    assert await svc.remind_unfinished(SETTINGS, now=now + datetime.timedelta(days=4)) == 1
    [(to, subject, html, kind)] = sent
    assert to == "ra@other.test" and kind == "catalog_evaluation_reminder"
    assert subject == 'Your feedback on "NIH award fields" is saved where you left it'
    assert f"https://vandalizer.test/?mode=chat&amp;conversation={started.conversation_uuid}" in html
    assert "Next up: Ask what is missing" in html and "only reminder" in html
    # Once only, and the one who never began is not chased either.
    assert await svc.remind_unfinished(SETTINGS, now=now + datetime.timedelta(days=9)) == 0
    assert (await CatalogEvaluation.find_one({"uuid": never_began.uuid})).reminded_at is not None
    assert (await CatalogEvaluation.find_one({"uuid": started.uuid})).report.verdict == "needs_fixes"


async def test_examiners_hear_of_a_debrief_in_the_app(mongo_client):
    rae, _, sample = await _setup()
    await _examiner()
    evaluation = await _debrief(rae, sample)
    [note] = await Notification.find({"kind": "catalog_evaluation_submitted"}).to_list()
    assert note.user_id == "ex" and note.title == "Rae RA reported back on NIH award fields"
    assert note.link == f"/verification?tab=evaluations&evaluation={evaluation.uuid}"
    assert await CatalogEvaluationInvite.find({"audience": "debrief"}).count() == 1
