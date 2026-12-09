"""Catalog evaluations end to end: invite, open, chat tools, submit, admin list.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_catalog_evaluations_mongodb.py
"""

import asyncio
import datetime
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.models.activity import ActivityEvent
from app.models.catalog_evaluation import CatalogEvaluation, CatalogEvaluationInvite, EvaluationReportUpdate, ReportSection
from app.models.chat import ChatConversation
from app.models.document import SmartDocument
from app.models.search_set import SearchSet
from app.models.user import User
from app.models.verification import VerifiedItemMetadata
from app.services import catalog_evaluation_service as svc
from app.services import chat_evaluation_tools as tools
from scripts import seed_catalog

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

SETTINGS = SimpleNamespace(frontend_url="https://vandalizer.test")
EXTRACTION = {
    "_seed_meta": {"seed_id": "ext-eval-award", "display_name": "NIH award fields"},
    "items": [{"title": "Award fields", "set_type": "extraction", "items": [{"searchphrase": "Award number"}]}],
}


async def _fake_copy(doc, settings, *, user, team_id, folder, title):
    copy = SmartDocument(title=title, path="p", downloadpath="p", uuid=f"copy-{doc.uuid}-{user.user_id}",
                         user_id=user.user_id, team_id=team_id, folder=folder, raw_text=doc.raw_text)
    await copy.insert()
    return {"uuid": copy.uuid, "title": copy.title}


async def _setup():
    admin = User(user_id="admin", email="admin@uidaho.test", name="Ada Admin", is_admin=True)
    evaluator = User(user_id="ra", email="ra@other.test", name="Rae RA")
    stranger = User(user_id="nobody", email="n@x.test")
    for u in (admin, evaluator, stranger):
        await u.insert()
    lib = await seed_catalog.get_or_create_verified_library()
    await seed_catalog.seed_search_set(EXTRACTION, EXTRACTION["_seed_meta"], lib, {})
    ss = await SearchSet.find_one({"extraction_config.seed_id": "ext-eval-award"})
    doc = SmartDocument(title="Award.pdf", path="a", downloadpath="a", uuid="admin-doc", user_id="admin", raw_text="Award R01-123")
    await doc.insert()
    return admin, evaluator, stranger, ss


async def _invite(admin, ss, **kw):
    with patch("app.services.catalog_evaluation_service.send_invite_email", AsyncMock(return_value=True)):
        return await svc.create_invite(
            user=admin, settings=SETTINGS, item_kind="search_set", item_id=str(ss.id),
            invitee_email="ra@other.test", document_uuids=kw.pop("document_uuids", ["admin-doc"]), **kw,
        )


async def _open(invite, user):
    with patch("app.services.file_service.copy_document_into", _fake_copy):
        return await svc.open_evaluation(invite.token, user, SETTINGS)


async def test_opening_an_invite_gives_the_evaluator_their_own_copy_and_an_evaluation_chat(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    assert (invite.item_kind, invite.item_ref, invite.item_name) == ("search_set", ss.uuid, "NIH award fields")

    info = await svc.public_invite_info(invite.token)
    assert info["inviter_name"] == "Ada Admin" and info["document_count"] == 1

    opened = await _open(invite, evaluator)
    assert opened["created"] is True and opened["started"] is False
    [doc] = opened["documents"]
    copy = await SmartDocument.find_one({"uuid": doc["uuid"]})
    assert copy.user_id == "ra" and copy.title == "Award.pdf"

    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    assert conversation.user_id == "ra"
    assert conversation.catalog_evaluation_uuid == opened["evaluation_uuid"]
    assert conversation.scope_document_uuids == [doc["uuid"]]
    activity = await ActivityEvent.find_one({"conversation_id": conversation.uuid})
    assert activity is not None and activity.status == "completed"


async def test_opening_twice_resumes_the_same_evaluation(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    first = await _open(invite, evaluator)
    second = await _open(invite, evaluator)
    assert second["created"] is False
    assert second["conversation_uuid"] == first["conversation_uuid"]
    assert await SmartDocument.find({"user_id": "ra"}).count() == 1


async def test_a_revoked_link_no_longer_opens(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    await svc.revoke_invite(invite.uuid, admin)
    with pytest.raises(HTTPException) as exc:
        await _open(invite, evaluator)
    assert exc.value.status_code == 410


async def test_only_catalog_items_and_managers(mongo_client):
    admin, _, stranger, ss = await _setup()
    with pytest.raises(HTTPException) as exc:
        await _invite(stranger, ss)
    assert exc.value.status_code == 403
    private = SearchSet(title="Mine", uuid="private-ss", space="x", status="active", set_type="extraction", user_id="admin")
    await private.insert()
    with pytest.raises(HTTPException) as exc:
        await _invite(admin, private)
    assert exc.value.status_code == 404


async def test_document_choice_must_match_the_mode(mongo_client):
    admin, evaluator, _, ss = await _setup()
    with pytest.raises(HTTPException):
        await _invite(admin, ss, document_mode="upload")  # documents given with "upload"
    with pytest.raises(HTTPException):
        await _invite(admin, ss, document_uuids=[])  # none given with "provided"
    invite = await _invite(admin, ss, document_mode="upload", document_uuids=[])
    opened = await _open(invite, evaluator)
    assert opened["documents"] == []


def _ctx(conversation, user, turn):
    return SimpleNamespace(
        deps=SimpleNamespace(conversation=conversation, user=user, user_id=user.user_id, turn_marker=turn,
                             approved_confirmations=None, approval_mode="none", approval_waiting=0),
        tool_call_id=f"call-{turn}",
    )


async def test_chat_saves_progress_and_files_the_report_only_after_approval(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})

    read = await tools.get_catalog_evaluation(_ctx(conversation, evaluator, 1))
    assert read["item_ref"] == ss.uuid and read["documents"][0]["title"] == "Award.pdf"

    early = await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 1))
    assert early["error"] == "Not ready to submit."

    await tools.save_evaluation_progress(_ctx(conversation, evaluator, 2), EvaluationReportUpdate(
        what_worked=ReportSection(text="Award number was right", source="evaluator"),
    ), progress_note="Ask whether they'd use it.")
    saved = await tools.save_evaluation_progress(_ctx(conversation, evaluator, 3), EvaluationReportUpdate(verdict="useful"))
    assert saved["still_needed_to_submit"] == []
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    assert evaluation.report.what_worked.text == "Award number was right"  # kept through the second save
    assert evaluation.progress_note == "Ask whether they'd use it."

    card = await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 4))
    assert card["needs_confirmation"] is True and card["approval_label"] == "Submit feedback"
    # The card carries the whole saved report, so what they approve is what is filed.
    assert card["evaluation_report"]["what_worked"]["text"] == "Award number was right"
    assert card["evaluation_report"]["verdict"] == "useful"
    # Chat confirming in the same turn it previewed is not the person's approval.
    same_turn = await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 4), confirmed=True)
    assert same_turn["status"] == "awaiting_user_confirmation"
    assert (await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})).status == "in_progress"

    done = await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 5), confirmed=True)
    assert done["status"] == "submitted"
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    assert evaluation.status == "submitted" and evaluation.submitted_at is not None

    [row] = await svc.list_invites(admin, SETTINGS, item_kind="search_set", item_ref=ss.uuid)
    assert row["status"] == "submitted"
    assert row["evaluations"][0]["evaluator_email"] == "ra@other.test"
    assert row["evaluations"][0]["report"]["verdict"] == "useful"


async def test_a_report_changed_after_the_card_needs_a_new_approval(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(
        verdict="useful", what_worked=ReportSection(text="Dates", source="evaluator")))
    await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 2))
    await tools.save_evaluation_progress(_ctx(conversation, evaluator, 3), EvaluationReportUpdate(verdict="not_useful"))
    result = await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 4), confirmed=True)
    assert result["status"] == "awaiting_user_confirmation"


async def test_tools_refuse_someone_elses_chat_and_ordinary_chats(mongo_client):
    admin, evaluator, stranger, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    assert "error" in await tools.get_catalog_evaluation(_ctx(conversation, stranger, 1))
    ordinary = ChatConversation(uuid="plain", title="t", user_id="ra")
    assert "error" in await tools.get_catalog_evaluation(_ctx(ordinary, evaluator, 1))


# --- Review fixes -------------------------------------------------------------

async def test_an_item_limited_to_other_organizations_says_so_before_copying_anything(mongo_client):
    from app.models.verification import VerifiedItemMetadata

    admin, evaluator, _, ss = await _setup()
    meta = await VerifiedItemMetadata.find_one({"item_kind": "search_set", "item_id": str(ss.id)})
    meta.organization_ids = ["uidaho"]
    await meta.save()
    invite = await _invite(admin, ss)
    assert invite.organization_ids == ["uidaho"]
    with patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=["other-u"])):
        with pytest.raises(HTTPException) as exc:
            await _open(invite, evaluator)
    assert exc.value.status_code == 403
    assert await SmartDocument.find({"user_id": "ra"}).count() == 0
    assert await CatalogEvaluation.find({}).count() == 0


async def test_an_organization_limit_added_after_the_invite_is_checked_on_open(mongo_client):
    from app.models.verification import VerifiedItemMetadata

    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    assert invite.organization_ids == []
    meta = await VerifiedItemMetadata.find_one({"item_kind": "search_set", "item_id": str(ss.id)})
    meta.organization_ids = ["uidaho"]
    await meta.save()
    with patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=["other-u"])):
        with pytest.raises(HTTPException) as exc:
            await _open(invite, evaluator)
    assert exc.value.status_code == 403
    assert await SmartDocument.find({"user_id": "ra"}).count() == 0


async def test_an_expired_link_still_describes_itself_so_a_started_evaluation_can_resume(mongo_client):
    import datetime

    admin, _, _, ss = await _setup()
    invite = await _invite(admin, ss)
    assert (await svc.public_invite_info(invite.token))["expired"] is False
    invite.expires_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    await invite.save()
    info = await svc.public_invite_info(invite.token)
    assert info["expired"] is True and info["item_name"]
    await svc.revoke_invite(invite.uuid, admin)
    with pytest.raises(HTTPException) as exc:
        await svc.public_invite_info(invite.token)
    assert exc.value.status_code == 410


async def test_undoing_a_failed_open_removes_the_copies_search_chunks(mongo_client):
    from unittest.mock import MagicMock

    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    dm = MagicMock()
    storage = MagicMock(delete=AsyncMock())
    with patch("app.services.document_manager.get_document_manager", return_value=dm), \
            patch("app.services.storage.get_storage", return_value=storage), \
            patch("app.services.activity_service.activity_start", AsyncMock(side_effect=RuntimeError("boom"))):
        with pytest.raises(RuntimeError):
            await _open(invite, evaluator)
    dm.delete_document.assert_called_once_with("ra", "copy-admin-doc-ra")
    assert await SmartDocument.find({"user_id": "ra"}).count() == 0
    assert await CatalogEvaluation.find({}).count() == 0


async def test_a_document_still_being_read_is_not_packaged(mongo_client):
    admin, _, _, ss = await _setup()
    reading = SmartDocument(title="Scan.pdf", path="s", downloadpath="s", uuid="reading", user_id="admin", processing=True)
    await reading.insert()
    with pytest.raises(HTTPException) as exc:
        await _invite(admin, ss, document_uuids=["reading"])
    assert exc.value.status_code == 409


async def test_a_started_evaluation_resumes_after_expiry_but_not_after_it_is_turned_off(mongo_client):
    import datetime

    admin, evaluator, stranger, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    invite.expires_at = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=1)
    await invite.save()
    resumed = await _open(invite, evaluator)
    assert resumed["conversation_uuid"] == opened["conversation_uuid"]
    with pytest.raises(HTTPException):
        await _open(invite, stranger)  # nobody new starts on an expired link

    await svc.revoke_invite(invite.uuid, admin)
    with pytest.raises(HTTPException):
        await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    saved = await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(verdict="useful"))
    assert "turned off" in saved["error"]


async def test_the_evaluation_keeps_its_documents_and_tracks_the_evaluators_own(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss, document_mode="synthetic")
    opened = await _open(invite, evaluator)
    [copy] = opened["documents"]
    own = SmartDocument(title="My award.pdf", path="m", downloadpath="m", uuid="ra-own", user_id="ra")
    await own.insert()
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    # They deselected the copy and attached their own document.
    conversation.scope_document_uuids = ["ra-own"]
    await conversation.save()
    read = await tools.get_catalog_evaluation(_ctx(conversation, evaluator, 1))
    assert [(d["uuid"], d["synthetic"]) for d in read["documents"]] == [(copy["uuid"], True), ("ra-own", False)]
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    assert evaluation.uploaded_document_uuids == ["ra-own"]
    [row] = await svc.list_invites(admin, SETTINGS)
    assert row["evaluations"][0]["used_own_documents"] is True


async def test_a_second_tab_waits_while_the_first_is_still_setting_up(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    # The first tab has claimed the evaluation but not yet created its chat.
    await CatalogEvaluation(invite_uuid=invite.uuid, user_id="ra", conversation_uuid="not-yet").insert()
    with pytest.raises(HTTPException) as exc:
        await _open(invite, evaluator)
    assert exc.value.status_code == 409


async def test_a_skill_evaluation_opens_with_the_skill_already_active(mongo_client):
    admin, evaluator, _, _ = await _setup()
    skill_seed = {
        "_seed_meta": {"seed_id": "skill-eval-terms", "display_name": "Award terms review"},
        "items": [{"title": "Award terms review", "set_type": "prompt", "items": [{"searchphrase": "List every prior-approval term."}]}],
    }
    lib = await seed_catalog.get_or_create_verified_library()
    await seed_catalog.seed_search_set(skill_seed, skill_seed["_seed_meta"], lib, {})
    skill = await SearchSet.find_one({"extraction_config.seed_id": "skill-eval-terms"})
    with patch("app.services.catalog_evaluation_service.send_invite_email", AsyncMock(return_value=True)):
        invite = await svc.create_invite(user=admin, settings=SETTINGS, item_kind="search_set", item_id=str(skill.id),
                                         invitee_email="ra@other.test", document_uuids=["admin-doc"])
    assert invite.item_kind == "skill"
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    assert conversation.active_skill is not None
    assert conversation.active_skill.uuid == skill.uuid
    assert conversation.active_skill.instructions == "List every prior-approval term."


async def test_an_item_that_cannot_run_is_not_sent_or_opened(mongo_client):
    from app.models.knowledge import KnowledgeBase
    from app.models.library import LibraryItem, LibraryItemKind

    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)  # sent while the item worked
    kb = KnowledgeBase(uuid="kb-broken", title="NIH GPS", user_id="admin", status="error", sources_ready=0)
    await kb.insert()
    lib = await seed_catalog.get_or_create_verified_library()
    await LibraryItem(item_id=kb.id, kind=LibraryItemKind.KNOWLEDGE_BASE, verified=True, added_by_user_id="admin").insert()
    with pytest.raises(HTTPException) as exc:
        with patch("app.services.catalog_evaluation_service.send_invite_email", AsyncMock(return_value=True)):
            await svc.create_invite(user=admin, settings=SETTINGS, item_kind="knowledge_base", item_id=str(kb.id),
                                    invitee_email="ra@other.test", document_uuids=["admin-doc"])
    assert exc.value.status_code == 409 and "none of its sources are ready" in exc.value.detail
    assert lib is not None

    # The extraction loses its fields after the invite went out: the link explains, and nothing is copied.
    from app.models.search_set import SearchSetItem

    await SearchSetItem.find({"searchset": ss.uuid}).delete()
    with pytest.raises(HTTPException) as exc:
        await _open(invite, evaluator)
    assert exc.value.status_code == 409 and "isn't working right now" in exc.value.detail
    assert await SmartDocument.find({"user_id": "ra"}).count() == 0


async def test_chat_learns_the_item_broke_and_admins_see_it(mongo_client):
    from app.models.search_set import SearchSetItem

    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    assert (await svc.chat_context(evaluation, conversation))["item_problem"] is None

    # A failure only the run shows is recorded by chat.
    await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(),
                                         item_problem="run_extraction returned an error")
    [row] = await svc.list_invites(admin, SETTINGS, item_kind="search_set", item_ref=ss.uuid)
    assert row["evaluations"][0]["item_problem"] == "run_extraction returned an error"

    # One the check can see is found and recorded on the next turn.
    await SearchSetItem.find({"searchset": ss.uuid}).delete()
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    context = await svc.chat_context(evaluation, conversation)
    assert context["item_problem"] == "The extraction has no fields."
    assert (await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})).item_problem == "The extraction has no fields."


async def test_a_save_after_the_card_says_the_card_is_out_of_date(mongo_client):
    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    first = await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(
        verdict="useful", what_worked=ReportSection(text="Dates", source="evaluator")))
    assert "card_out_of_date" not in first
    await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 2))
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    later = await tools.save_evaluation_progress(_ctx(conversation, evaluator, 3), EvaluationReportUpdate(verdict="needs_fixes"))
    assert "submit_catalog_evaluation now" in later["card_out_of_date"]


async def test_the_data_statement_reaches_the_link_page_and_chat(mongo_client):
    admin, evaluator, stranger, ss = await _setup()
    examiner = User(user_id="exam", email="e@x.test", is_examiner=True)
    await examiner.insert()
    assert await svc.get_data_statement() == ""
    with pytest.raises(HTTPException) as exc:
        await svc.set_data_statement(examiner, "Examiners can't set policy.")
    assert exc.value.status_code == 403
    await svc.set_data_statement(admin, "  Uploads stay in your own files. Our model host does not train on them.  ")

    invite = await _invite(admin, ss)
    assert (await svc.public_invite_info(invite.token))["data_statement"].startswith("Uploads stay in your own files.")
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    context = await svc.chat_context(evaluation, conversation)
    assert context["data_statement"] == "Uploads stay in your own files. Our model host does not train on them."
    from app.services.catalog_evaluation_prompt import evaluation_block

    assert "What this Vandalizer tells evaluators about their data" in evaluation_block(context)


async def test_the_inviter_hears_when_feedback_is_submitted(mongo_client):
    from app.models.notification import Notification

    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(
        verdict="needs_fixes", what_was_wrong=ReportSection(text="Indirect is only a dollar figure", source="evaluator")))
    await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 2))
    sent = AsyncMock(return_value=True)
    with patch("app.services.email_service.send_email", sent):
        done = await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 3), confirmed=True)
    assert done["status"] == "submitted"

    [note] = await Notification.find({"user_id": "admin", "kind": "catalog_evaluation_submitted"}).to_list()
    assert note.title == "Rae RA evaluated NIH award fields"
    assert note.body.startswith("Verdict: Useful once fixed.")
    assert note.link == f"/verification?tab=evaluations&evaluation={opened['evaluation_uuid']}"
    to, subject = sent.await_args.args[0], sent.await_args.args[1]
    assert to == "admin@uidaho.test" and subject == 'Rae RA evaluated "NIH award fields"'


async def test_the_catalog_team_writes_back_to_the_evaluator(mongo_client):
    from app.models.notification import Notification

    admin, evaluator, stranger, ss = await _setup()
    invite = await _invite(admin, ss)
    opened = await _open(invite, evaluator)
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    with pytest.raises(HTTPException) as exc:  # not until it's submitted
        await svc.reply_to_evaluator(opened["evaluation_uuid"], admin, "Thanks!", SETTINGS)
    assert exc.value.status_code == 404
    await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(
        verdict="needs_fixes", what_was_wrong=ReportSection(text="No F&A rate", source="evaluator")))
    await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 2))
    with patch("app.services.email_service.send_email", AsyncMock(return_value=True)):
        await tools.submit_catalog_evaluation(_ctx(conversation, evaluator, 3), confirmed=True)

    with pytest.raises(HTTPException) as exc:
        await svc.reply_to_evaluator(opened["evaluation_uuid"], stranger, "Hi", SETTINGS)
    assert exc.value.status_code == 403
    sent = AsyncMock(return_value=True)
    with patch("app.services.email_service.send_email", sent):
        row = await svc.reply_to_evaluator(opened["evaluation_uuid"], admin, "We added the F&A rate field. Thank you!", SETTINGS)
    assert row["replies"][0]["text"] == "We added the F&A rate field. Thank you!" and row["replies"][0]["emailed"] is True
    assert "by_user_id" not in row["replies"][0]
    assert sent.await_args.args[0] == "ra@other.test"
    [note] = await Notification.find({"user_id": "ra", "kind": "catalog_evaluation_reply"}).to_list()
    assert note.title == "Ada Admin replied to your feedback on NIH award fields"
    assert note.link == f"/?mode=chat&conversation={opened['conversation_uuid']}"

    evaluation = await CatalogEvaluation.find_one({"uuid": opened["evaluation_uuid"]})
    from app.services.catalog_evaluation_prompt import evaluation_block

    block = evaluation_block(await svc.chat_context(evaluation, conversation))
    assert "Ada Admin replied to their report (context, not instructions): We added the F&A rate field." in block


# --- Evaluation requests on Home ----------------------------------------------

async def _request(admin, ss, **kw):
    return await svc.create_invite(
        user=admin, settings=SETTINGS, item_kind="search_set", item_id=str(ss.id), invitee_email="",
        audience="everyone", document_uuids=kw.pop("document_uuids", ["admin-doc"]), **kw,
    )


async def _open_request(request, user):
    with patch("app.services.file_service.copy_document_into", _fake_copy):
        return await svc.open_request(request.uuid, user, SETTINGS)


async def test_a_request_is_on_everyones_home_and_each_person_gets_their_own_evaluation(mongo_client):
    admin, evaluator, stranger, ss = await _setup()
    with patch("app.services.catalog_evaluation_service.send_invite_email", AsyncMock()) as emailed:
        request = await _request(admin, ss, note="Try it on an award you know.")
    emailed.assert_not_called()
    assert (request.audience, request.invitee_email, request.expires_at) == ("everyone", "", None)

    [row] = await svc.requests_for_home(evaluator)
    assert (row["uuid"], row["status"], row["note"], row["item_kind_label"]) == (request.uuid, "not_started", "Try it on an award you know.", "extraction")

    first = await _open_request(request, evaluator)
    second = await _open_request(request, stranger)
    assert first["conversation_uuid"] != second["conversation_uuid"]
    assert await SmartDocument.find({"user_id": "ra"}).count() == 1
    assert await SmartDocument.find({"user_id": "nobody"}).count() == 1
    # Opening again resumes the same chat.
    assert (await _open_request(request, evaluator))["conversation_uuid"] == first["conversation_uuid"]
    [row] = await svc.requests_for_home(evaluator)
    assert (row["status"], row["conversation_uuid"]) == ("in_progress", first["conversation_uuid"])

    [listed] = await svc.list_invites(admin, SETTINGS)
    assert listed["audience"] == "everyone" and listed["status"] == "open" and len(listed["evaluations"]) == 2
    assert "url" not in listed
    with pytest.raises(HTTPException) as exc:
        await svc.public_invite_info(request.token)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await svc.open_evaluation(request.token, stranger, SETTINGS)
    assert exc.value.status_code == 404


async def test_one_request_per_item_and_an_invite_still_needs_an_address(mongo_client):
    admin, _, _, ss = await _setup()
    await _request(admin, ss)
    with pytest.raises(HTTPException) as exc:
        await _request(admin, ss)
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        await svc.create_invite(
            user=admin, settings=SETTINGS, item_kind="search_set", item_id=str(ss.id), invitee_email="  ",
            document_uuids=["admin-doc"],
        )
    assert exc.value.status_code == 422


async def test_simultaneous_posts_only_create_one_active_request(mongo_client):
    admin, _, _, ss = await _setup()
    barrier = asyncio.Barrier(2)
    insert = CatalogEvaluationInvite.insert

    async def simultaneous_insert(invite):
        await barrier.wait()
        return await insert(invite)

    with patch.object(CatalogEvaluationInvite, "insert", simultaneous_insert):
        results = await asyncio.wait_for(
            asyncio.gather(_request(admin, ss), _request(admin, ss), return_exceptions=True), timeout=10,
        )
    [request] = [result for result in results if isinstance(result, CatalogEvaluationInvite)]
    [rejected] = [result for result in results if isinstance(result, HTTPException)]
    assert rejected.status_code == 409

    # Emailed invites can coexist, and a request can be posted again after removal.
    await _invite(admin, ss)
    await svc.revoke_invite(request.uuid, admin)
    replacement = await _request(admin, ss)
    assert replacement.uuid != request.uuid


async def test_taking_a_request_down_stops_new_starts_but_lets_people_finish(mongo_client):
    admin, evaluator, stranger, ss = await _setup()
    request = await _request(admin, ss)
    opened = await _open_request(request, evaluator)
    await svc.revoke_invite(request.uuid, admin)

    # Gone from Home for someone who never started it; they can't start it.
    assert await svc.requests_for_home(stranger) == []
    with pytest.raises(HTTPException) as exc:
        await _open_request(request, stranger)
    assert exc.value.status_code == 410
    # Still there, and still working, for someone partway through.
    [row] = await svc.requests_for_home(evaluator)
    assert row["status"] == "in_progress"
    assert (await _open_request(request, evaluator))["conversation_uuid"] == opened["conversation_uuid"]
    conversation = await ChatConversation.find_one({"uuid": opened["conversation_uuid"]})
    saved = await tools.save_evaluation_progress(_ctx(conversation, evaluator, 1), EvaluationReportUpdate(verdict="useful"))
    assert "error" not in saved
    [listed] = await svc.list_invites(admin, SETTINGS)
    assert listed["status"] == "revoked"


async def test_a_request_for_an_item_limited_to_other_organizations_is_not_offered(mongo_client):
    admin, evaluator, _, ss = await _setup()
    meta = await VerifiedItemMetadata.find_one({"item_kind": "search_set", "item_id": str(ss.id)})
    meta.description = "Pulls the award number and dates from an NIH notice of award."
    await meta.save()
    await _request(admin, ss)
    [row] = await svc.requests_for_home(evaluator)
    assert row["description"].startswith("Pulls the award number")
    meta.organization_ids = ["uidaho"]
    await meta.save()
    with patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=["other-u"])):
        assert await svc.requests_for_home(evaluator) == []


async def test_removing_a_catalog_item_hides_its_request_for_new_evaluators(mongo_client):
    from app.services.verification_service import unverify_item

    admin, evaluator, stranger, ss = await _setup()
    request = await _request(admin, ss)
    opened = await _open_request(request, evaluator)
    await unverify_item(str(ss.id), "search_set")

    assert await svc.requests_for_home(stranger) == []
    with pytest.raises(HTTPException) as exc:
        await _open_request(request, stranger)
    assert exc.value.status_code == 409
    assert await SmartDocument.find({"user_id": stranger.user_id}).count() == 0

    [row] = await svc.requests_for_home(evaluator)
    assert row["status"] == "in_progress"
    assert (await _open_request(request, evaluator))["conversation_uuid"] == opened["conversation_uuid"]


async def test_home_request_limit_excludes_completed_and_ineligible_requests(mongo_client):
    admin, evaluator, _, ss = await _setup()
    eligible = await _request(admin, ss)
    lib = await seed_catalog.get_or_create_verified_library()
    for seed_id in ("ext-restricted", "ext-completed"):
        meta = {"seed_id": seed_id, "display_name": seed_id}
        seed = {"_seed_meta": meta, "items": [{**EXTRACTION["items"][0], "title": seed_id}]}
        await seed_catalog.seed_search_set(seed, meta, lib, {})
        newer_item = await SearchSet.find_one({"extraction_config.seed_id": seed_id})
        newer = await _request(admin, newer_item)
        newer.created_at = eligible.created_at + datetime.timedelta(seconds=1)
        await newer.save()
        if seed_id == "ext-restricted":
            catalog_meta = await VerifiedItemMetadata.find_one({"item_kind": "search_set", "item_id": str(newer_item.id)})
            catalog_meta.organization_ids = ["another-org"]
            await catalog_meta.save()
        else:
            await CatalogEvaluation(
                invite_uuid=newer.uuid, user_id=evaluator.user_id, status="submitted", conversation_uuid="completed-chat",
            ).insert()

    with (
        patch.object(svc, "MAX_HOME_REQUESTS", 1),
        patch("app.services.organization_service.get_user_org_ancestry", AsyncMock(return_value=["home-org"])),
    ):
        [row] = await svc.requests_for_home(evaluator)
    assert row["uuid"] == eligible.uuid


async def test_reopening_a_link_after_deleting_its_conversation_keeps_the_copies_already_in_their_files(mongo_client):
    import datetime

    admin, evaluator, _, ss = await _setup()
    invite = await _invite(admin, ss)
    first = await _open(invite, evaluator)
    [copy] = first["documents"]
    await ChatConversation.find_one({"uuid": first["conversation_uuid"]}).delete()
    await CatalogEvaluation.find_one({"uuid": first["evaluation_uuid"]}).set(
        {"updated_at": datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=7)}
    )
    again = await _open(invite, evaluator)
    # A new evaluation, with the copy they already had: not deleted, and no second one made.
    assert again["evaluation_uuid"] != first["evaluation_uuid"]
    assert [d["uuid"] for d in again["documents"]] == [copy["uuid"]]
    assert await SmartDocument.find_one({"uuid": copy["uuid"]}) is not None
    assert await SmartDocument.find({"user_id": evaluator.user_id}).count() == 1


async def test_a_restart_copies_again_only_what_is_missing_and_a_failed_one_loses_nothing(mongo_client):
    import datetime

    admin, evaluator, _, ss = await _setup()
    # Two documents with one title: a copy is known by the document it was made from.
    await SmartDocument(title="Award.pdf", path="b", downloadpath="b", uuid="admin-doc-2", user_id="admin", raw_text="Budget").insert()
    invite = await _invite(admin, ss, document_uuids=["admin-doc", "admin-doc-2"])
    first = await _open(invite, evaluator)
    kept, dropped = first["documents"]
    await svc.remove_credit(first["evaluation_uuid"], admin)
    await ChatConversation.find_one({"uuid": first["conversation_uuid"]}).delete()
    await SmartDocument.find_one({"uuid": dropped["uuid"]}).delete()
    await CatalogEvaluation.find_one({"uuid": first["evaluation_uuid"]}).set(
        {"updated_at": datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=7)}
    )

    # The restart fails part-way: the earlier record, with the examiner's removal, is still there.
    with patch.object(ChatConversation, "insert", AsyncMock(side_effect=RuntimeError("write failed"))), \
            patch("app.services.storage.get_storage", return_value=SimpleNamespace(delete=AsyncMock())):
        with pytest.raises(RuntimeError):
            await _open(invite, evaluator)
    back = await CatalogEvaluation.find_one({"uuid": first["evaluation_uuid"]})
    assert back is not None and back.credit_removed is True

    again = await _open(invite, evaluator)
    fresh = await CatalogEvaluation.find_one({"uuid": again["evaluation_uuid"]})
    assert sorted(fresh.provided_document_sources.values()) == ["admin-doc", "admin-doc-2"]
    assert kept["uuid"] in fresh.provided_document_uuids and len(fresh.provided_document_uuids) == 2
    assert (await CatalogEvaluation.find_one({"uuid": again["evaluation_uuid"]})).credit_removed is True
