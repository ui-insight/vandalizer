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
    from app.models.team import TeamMembership

    for member in ("ra", "sam"):
        await TeamMembership(team=team.id, user_id=member).insert()
    now = datetime.datetime.now(datetime.timezone.utc)
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

    await SearchSet(title="NIH award fields (Copy)", uuid="copy-1", space="x", status="active", set_type="extraction", user_id="ra").insert()
    wf_sample = Workflow(name="Award setup", user_id="system", verified=True)
    wf_copy = Workflow(name="Award setup (Copy)", user_id="ra")
    await wf_sample.insert()
    await wf_copy.insert()
    await SampleOutcome(uuid="o1", item_kind="search_set", item_ref="copy-1", item_name="NIH award fields (Copy)", user_id="ra",
                        scope="team", team_id=str(team.id), source_kind="search_set", source_ref=sample.uuid,
                        source_name="NIH award fields", sample_kind="search_set", sample_ref=sample.uuid, works=True,
                        marked_by_user_id="ra", marked_by_name="Rae RA", marked_at=now).insert()
    await SampleOutcome(uuid="o2", item_kind="workflow", item_ref=str(wf_copy.id), item_name="Award setup (Copy)", user_id="ra",
                        source_kind="workflow", source_ref=str(wf_sample.id), source_name="Award setup",
                        sample_kind="workflow", sample_ref=str(wf_sample.id)).insert()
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


async def test_what_the_person_typed_while_chat_was_working_is_in_the_conversation(mongo_client):
    rae, _, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)
    message = ChatMessage(role="assistant", message="Noted. Page 3 it is.", segments=[
        {"kind": "text", "content": "Let me save that."},
        {"kind": "tool_call", "call": {"tool_name": "save_catalog_evaluation_progress"}},
        {"kind": "tool_result", "result": {"content": "SECRET"}},
        {"kind": "queued_user", "content": "Actually the PI is on page 3"},
        {"kind": "text", "content": "Noted. Page 3 it is."},
    ], tool_calls=[{"tool_name": "save_catalog_evaluation_progress"}])
    await message.insert()
    conversation = await ChatConversation.find_one({"uuid": evaluation.conversation_uuid})
    conversation.messages.append(message.id)
    await conversation.save()
    read = await svc.transcript(evaluation.uuid, examiner)
    assert [(m["role"], m["text"], m["steps"]) for m in read["messages"]] == [
        ("assistant", "Let me save that.", ["save_catalog_evaluation_progress"]),
        ("user", "Actually the PI is on page 3", []),
        ("assistant", "Noted. Page 3 it is.", []),
    ]
    assert "SECRET" not in str(read)


async def test_a_conversation_is_not_handed_over_when_opening_it_cannot_be_recorded(mongo_client, monkeypatch):
    rae, _, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)

    async def broken(self, *args, **kwargs):
        raise RuntimeError("write failed")

    monkeypatch.setattr(AuditLog, "insert", broken)
    with pytest.raises(HTTPException) as exc:
        await svc.transcript(evaluation.uuid, examiner)
    assert exc.value.status_code == 503 and "couldn't be recorded" in exc.value.detail


async def test_follow_ups_saved_at_the_same_moment_are_both_kept_and_a_chat_save_does_not_undo_them(mongo_client):
    import asyncio

    rae, _, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)
    held_by_chat = await CatalogEvaluation.find_one({"uuid": evaluation.uuid})
    await asyncio.gather(
        svc.set_change_followup(evaluation.uuid, examiner, 0, "done"),
        svc.set_change_followup(evaluation.uuid, examiner, 1, "declined", "Fax is still used."),
    )
    # A chat turn that loaded the record earlier saves it afterwards.
    held_by_chat.item_problem = "x"
    await svc._save(held_by_chat)
    saved = await CatalogEvaluation.find_one({"uuid": evaluation.uuid})
    assert sorted((f.index, f.status) for f in saved.followups) == [(0, "done"), (1, "declined")]
    # Changing one's answer replaces it; it does not add a second.
    await svc.set_change_followup(evaluation.uuid, examiner, 0, "declined")
    assert sorted((f.index, f.status) for f in (await CatalogEvaluation.find_one({"uuid": evaluation.uuid})).followups) == [
        (0, "declined"), (1, "declined"),
    ]


async def test_the_rollup_counts_only_copies_that_still_exist_and_marks_that_still_stand(mongo_client):
    from app.models.search_set import SearchSet, SearchSetItem

    rae, _, sample = await _setup()
    examiner = await _examiner()
    personal = SearchSet(title="My award fields", uuid="copy-p", space="x", status="active", set_type="extraction", user_id="ra")
    team_copy = SearchSet(title="Team award fields", uuid="copy-t", space="x", status="active", set_type="extraction", user_id="ra")
    for copy in (personal, team_copy):
        await copy.insert()
    from app.services.item_versions import content_version

    # The team copy was made from the personal copy, later: newest first, and
    # it does not know the sample's name.
    await SampleOutcome(uuid="o-p", item_kind="search_set", item_ref="copy-p", item_name="My award fields", user_id="ra",
                        source_kind="search_set", source_ref=sample.uuid, source_name="NIH award fields",
                        sample_kind="search_set", sample_ref=sample.uuid, works=True,
                        marked_version=await content_version("search_set", personal),
                        created_at=datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)).insert()
    await SampleOutcome(uuid="o-t", item_kind="search_set", item_ref="copy-t", item_name="Team award fields", user_id="ra",
                        source_kind="search_set", source_ref="copy-p", source_name="My award fields",
                        sample_kind="search_set", sample_ref=sample.uuid,
                        created_at=datetime.datetime(2026, 12, 5, tzinfo=datetime.timezone.utc)).insert()
    await SampleOutcome(uuid="o-gone", item_kind="search_set", item_ref="deleted-copy", item_name="Gone", user_id="ra",
                        source_kind="search_set", source_ref=sample.uuid, source_name="NIH award fields",
                        sample_kind="search_set", sample_ref=sample.uuid).insert()
    [row] = await svc.item_summaries(examiner)
    assert (row["item_name"], row["copies_kept"], row["copies_working"]) == ("NIH award fields", 2, 1)
    assert await SampleOutcome.find_one({"uuid": "o-gone"}) is None
    # Edited after it was marked: kept, but no longer counted as working.
    await SearchSetItem(searchphrase="PI name", searchset="copy-p", searchtype="extraction").insert()
    [row] = await svc.item_summaries(examiner)
    assert (row["copies_kept"], row["copies_working"]) == (2, 0)
    assert all(copy["works"] is False and copy["marked_at"] is None for copy in row["copies"])
    # Only a copy of a copy left: the sample is still named.
    await personal.delete()
    [row] = await svc.item_summaries(examiner)
    assert (row["item_name"], row["copies_kept"]) == ("NIH award fields", 1)


async def test_a_reminder_goes_only_to_someone_who_left_recently_and_has_not_opted_out(mongo_client, monkeypatch):
    from app.services import email_service

    sent = []

    async def fake_send(to, subject, html, **kwargs):
        sent.append(to)
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    rae, sam, sample = await _setup()
    una = User(user_id="una", email="una@x.test", name="Una", email_preferences={"nudges": False})
    await una.insert()
    now = datetime.datetime.now(datetime.timezone.utc)
    evaluations = {}
    for user in (rae, sam, una):
        evaluations[user.user_id] = await _debrief(user, sample, submit=False)
        await _say(evaluations[user.user_id].conversation_uuid, "user", "It missed the PI name.")
    # Rae's was left eight months ago; Sam was back in the conversation yesterday.
    await CatalogEvaluation.find_one({"uuid": evaluations["ra"].uuid}).set({"updated_at": now - datetime.timedelta(days=240)})
    await CatalogEvaluation.find({"user_id": {"$in": ["sam", "una"]}}).update_many({"$set": {"updated_at": now - datetime.timedelta(days=4)}})
    sams_chat = await ChatConversation.find_one({"uuid": evaluations["sam"].conversation_uuid})
    await sams_chat.set({"updated_at": datetime.datetime.now() - datetime.timedelta(days=1)})
    for uuid in (evaluations["ra"].conversation_uuid, evaluations["una"].conversation_uuid):
        await ChatConversation.find_one({"uuid": uuid}).set({"updated_at": datetime.datetime.now() - datetime.timedelta(days=5)})

    assert await svc.remind_unfinished(SETTINGS, now=now) == 0 and sent == []
    saved = {e.user_id: e.reminded_at for e in await CatalogEvaluation.find().to_list()}
    assert saved["ra"] is None  # too old to write about
    assert saved["sam"] is None  # still at it: looked at again another day
    assert saved["una"] is not None  # opted out: settled, not looked at daily
    # Sam goes quiet for three days: one reminder, with a way to turn them off.
    await sams_chat.set({"updated_at": datetime.datetime.now() - datetime.timedelta(days=4)})
    assert await svc.remind_unfinished(SETTINGS, now=now) == 1 and sent == ["sam@x.test"]
    # A chat turn saving its older copy does not clear the mark, so there is no second reminder.
    held = evaluations["sam"]
    held.item_problem = "x"
    await svc._save(held)
    assert await svc.remind_unfinished(SETTINGS, now=now + datetime.timedelta(days=5)) == 0


def test_the_reminder_email_has_a_way_off_and_runs_in_the_morning():
    from app.celery_app import celery
    from app.services.email_service import catalog_evaluation_reminder_email

    _, html = catalog_evaluation_reminder_email("Rae", "NIH award fields", "", "https://v.test/?c=1", frontend_url="https://v.test")
    assert "https://v.test/account" in html and "Manage email preferences" in html
    schedule = celery.conf.beat_schedule["catalog-evaluation-reminders"]["schedule"]
    assert schedule.hour == {8} and schedule.minute == {30}


async def test_two_saves_for_one_change_leave_one_follow_up_and_a_bad_save_removes_nothing(mongo_client):
    import asyncio

    rae, _, sample = await _setup()
    examiner = await _examiner()
    evaluation = await _debrief(rae, sample)
    await asyncio.gather(
        svc.set_change_followup(evaluation.uuid, examiner, 0, "done"),
        svc.set_change_followup(evaluation.uuid, examiner, 0, "declined"),
    )
    saved = await CatalogEvaluation.find_one({"uuid": evaluation.uuid})
    assert [f.index for f in saved.followups] == [0]
    # A very long name is cut, not a failure that leaves the change with no answer.
    wordy = User(user_id="wordy", email="w@x.test", name="W" * 400, is_examiner=True)
    await svc.set_change_followup(evaluation.uuid, wordy, 0, "done")
    saved = await CatalogEvaluation.find_one({"uuid": evaluation.uuid})
    assert [(f.index, f.status, len(f.by_name)) for f in saved.followups] == [(0, "done", 200)]
    await svc.set_change_followup(evaluation.uuid, examiner, 0, "open")
    assert (await CatalogEvaluation.find_one({"uuid": evaluation.uuid})).followups == []


async def test_a_team_of_one_is_not_named_and_a_copy_that_could_not_be_checked_is_kept(mongo_client, monkeypatch):
    from app.models.search_set import SearchSet
    from app.models.team import Team, TeamMembership
    from app.services import sample_outcome_service

    rae, sam, sample = await _setup()
    examiner = await _examiner()
    solo = Team(uuid="t-solo", name="Rae RA's Team", owner_user_id="ra")
    office = Team(uuid="t-office", name="Sponsored Programs", owner_user_id="ra")
    await solo.insert()
    await office.insert()
    await TeamMembership(team=solo.id, user_id="ra", role="owner").insert()
    await TeamMembership(team=office.id, user_id="ra", role="owner").insert()
    await TeamMembership(team=office.id, user_id="sam").insert()
    for n, team in enumerate((solo, office)):
        await SearchSet(title=f"Copy {n}", uuid=f"copy-{n}", space="x", status="active", set_type="extraction", user_id="ra").insert()
        await SampleOutcome(uuid=f"o-{n}", item_kind="search_set", item_ref=f"copy-{n}", item_name=f"Copy {n}", user_id="ra",
                            scope="team", team_id=str(team.id), source_kind="search_set", source_ref=sample.uuid,
                            source_name="NIH award fields", sample_kind="search_set", sample_ref=sample.uuid).insert()
    [row] = await svc.item_summaries(examiner)
    assert sorted(copy["team_name"] for copy in row["copies"]) == ["", "Sponsored Programs"]
    assert "Rae" not in str(row["copies"])

    async def down(kind, ref):
        raise RuntimeError("read timed out")

    monkeypatch.setattr(sample_outcome_service, "_lookup", down)
    [row] = await svc.item_summaries(examiner)
    assert row["copies_kept"] == 2 and await SampleOutcome.find().count() == 2


async def test_a_reminder_is_not_sent_to_someone_who_finished_meanwhile_and_goes_to_their_current_address(mongo_client, monkeypatch):
    from app.services import email_service

    sent = []
    rae, sam, sample = await _setup()
    now = datetime.datetime.now(datetime.timezone.utc)
    evaluations = {}
    for user in (rae, sam):
        evaluations[user.user_id] = await _debrief(user, sample, submit=False)
        await _say(evaluations[user.user_id].conversation_uuid, "user", "It missed the PI name.")
        await ChatConversation.find_one({"uuid": evaluations[user.user_id].conversation_uuid}).set(
            {"updated_at": datetime.datetime.now() - datetime.timedelta(days=5)})
    await CatalogEvaluation.find().update_many({"$set": {"updated_at": now - datetime.timedelta(days=4)}})
    await User.find_one({"user_id": "sam"}).set({"email": "sam.new@x.test"})

    async def fake_send(to, subject, html, **kwargs):
        sent.append(to)
        # While the first email is going out, the other person files theirs.
        await CatalogEvaluation.find({"reminded_at": None}).update_many({"$set": {"status": "submitted"}})
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    assert await svc.remind_unfinished(SETTINGS, now=now) == 1 and len(sent) == 1
    assert sent[0] in ("ra@other.test", "sam.new@x.test") and "sam@x.test" not in sent


async def test_the_reminder_obeys_the_controls_on_scheduled_nudges(mongo_client, monkeypatch):
    from types import SimpleNamespace

    from app.services import email_service

    sent = []

    async def fake_send(to, subject, html, **kwargs):
        sent.append(to)
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    rae, sam, sample = await _setup()
    now = datetime.datetime.now(datetime.timezone.utc)
    for user in (rae, sam):
        evaluation = await _debrief(user, sample, submit=False)
        await _say(evaluation.conversation_uuid, "user", "It missed the PI name.")
        await ChatConversation.find_one({"uuid": evaluation.conversation_uuid}).set(
            {"updated_at": datetime.datetime.now() - datetime.timedelta(days=5)})
    await CatalogEvaluation.find().update_many({"$set": {"updated_at": now - datetime.timedelta(days=4)}})

    # Promotional email is off for the site: nothing goes, nothing is used up.
    off = SimpleNamespace(frontend_url=SETTINGS.frontend_url, promotional_emails_enabled=False)
    assert await svc.remind_unfinished(off, now=now) == 0 and sent == []
    # Sam already had a marketing email today: his waits. The item cannot run
    # for Rae's... it can, so she is written to, and the day's cap sees it.
    await User.find_one({"user_id": "sam"}).set({"last_marketing_email_at": now - datetime.timedelta(hours=1)})
    assert await svc.remind_unfinished(SETTINGS, now=now) == 1 and sent == ["ra@other.test"]
    assert (await User.find_one({"user_id": "ra"})).last_marketing_email_at is not None
    saved = {e.user_id: e.reminded_at for e in await CatalogEvaluation.find().to_list()}
    assert saved["sam"] is None

    # The item is broken: no reminder, and the one reminder is not spent.
    async def broken(kind, ref):
        return "It has no fields."

    monkeypatch.setattr(svc, "item_problem", broken)
    later = now + datetime.timedelta(days=1)
    assert await svc.remind_unfinished(SETTINGS, now=later) == 0
    assert (await CatalogEvaluation.find_one({"user_id": "sam"})).reminded_at is None
    monkeypatch.undo()
    monkeypatch.setattr(email_service, "send_email", fake_send)
    assert await svc.remind_unfinished(SETTINGS, now=later) == 1 and sent[-1] == "sam@x.test"


async def test_the_reminder_run_takes_the_oldest_first_and_stops_after_its_share(mongo_client, monkeypatch):
    from app.services import email_service

    sent = []

    async def fake_send(to, subject, html, **kwargs):
        sent.append(to)
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    monkeypatch.setattr(svc, "_REMIND_SENDS", 1)
    rae, sam, sample = await _setup()
    now = datetime.datetime.now(datetime.timezone.utc)
    for user, days in ((rae, 4), (sam, 9)):
        evaluation = await _debrief(user, sample, submit=False)
        await _say(evaluation.conversation_uuid, "user", "It missed the PI name.")
        await ChatConversation.find_one({"uuid": evaluation.conversation_uuid}).set(
            {"updated_at": datetime.datetime.now() - datetime.timedelta(days=days)})
        await CatalogEvaluation.find_one({"uuid": evaluation.uuid}).set({"updated_at": now - datetime.timedelta(days=days)})
    assert await svc.remind_unfinished(SETTINGS, now=now) == 1 and sent == ["sam@x.test"]
    assert await svc.remind_unfinished(SETTINGS, now=now) == 1 and sent == ["sam@x.test", "ra@other.test"]
