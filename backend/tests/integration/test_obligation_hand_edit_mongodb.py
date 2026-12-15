"""Editing and deleting a deadline added by hand (#1165), on MongoDB.

Follow-up to #1199, which tested these routes only against mocks. Here the
item, its reminders, the bell and the calendar files are real documents.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_obligation_hand_edit_mongodb.py
"""

import datetime
import os

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user
from app.models.document import SmartDocument
from app.models.notification import Notification
from app.models.obligation import Obligation, ObligationReminder, ObligationSource
from app.models.project import Project, ProjectMembership
from app.models.user import User
from app.routers import obligations as obligations_router
from app.services import deadline_reminders, obligation_service

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

TODAY = datetime.date(2026, 7, 16)


def _client(user: User) -> AsyncClient:
    app = FastAPI()
    app.include_router(obligations_router.router, prefix="/api/obligations")
    app.dependency_overrides[get_current_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _setup() -> dict[str, User]:
    people = {
        "owner": User(user_id="ra-owner", email="owner@example.test", name="RA Owner"),
        "editor": User(user_id="ra-editor", email="editor@example.test", name="RA Editor"),
        "viewer": User(user_id="pi-viewer", email="pi@example.test", name="PI"),
    }
    for u in people.values():
        await u.insert()
    await Project(uuid="proj-1", title="NIH Subaward", owner_user_id="ra-owner", root_folder_uuid="root-1").insert()
    await ProjectMembership(project_uuid="proj-1", user_id="ra-editor", role="editor").insert()
    await ProjectMembership(project_uuid="proj-1", user_id="pi-viewer", role="viewer").insert()
    # The file the deadlines cite. Without it every item counts as having
    # lost its source and sends no reminders (awaiting_source_decision).
    await SmartDocument(uuid="subaward", title="Subaward.pdf", path="x", downloadpath="x",
                        user_id="ra-owner", folder="root-1", raw_text="", token_count=0).insert()
    await Obligation(
        uuid="from-doc", project_uuid="proj-1", kind="deadline", title="Annual progress report",
        deadline_type="report_due", due_at=datetime.datetime(2026, 9, 30), created_by="ra-owner",
        sources=[ObligationSource(document_uuid="subaward", document_title="Subaward.pdf", page=4,
                                  quote="The annual progress report is due September 30, 2026.")],
    ).insert()
    return people


async def _add(http: AsyncClient, title: str, due: str) -> dict:
    added = await http.post("/api/obligations/by-hand", json={
        "project_uuid": "proj-1", "title": title, "due_date": due, "source_note": "Sponsor email",
    })
    assert added.status_code == 200, added.text
    return added.json()


def _bell(user_id: str, item_id: str):
    return Notification.find({"user_id": user_id, "item_id": item_id}).to_list()


async def test_a_viewer_is_not_offered_edit_or_delete_and_is_refused(mongo_client):
    people = await _setup()
    async with _client(people["owner"]) as http:
        hand = await _add(http, "Final finacial report", "2026-07-30")
        assert hand["editable"] is True

    async with _client(people["editor"]) as http:
        rows = {r["uuid"]: r for r in (await http.get("/api/obligations", params={"project_uuid": "proj-1"})).json()["items"]}
        assert rows[hand["uuid"]]["editable"] is True
        assert rows["from-doc"]["editable"] is False

    async with _client(people["viewer"]) as http:
        # Home, the project's own list, and a reminder's link to the one item.
        home = {r["uuid"]: r for r in (await http.get("/api/obligations")).json()["items"]}
        in_project = {r["uuid"]: r for r in (await http.get("/api/obligations", params={"project_uuid": "proj-1"})).json()["items"]}
        one = (await http.get(f"/api/obligations/{hand['uuid']}")).json()
        assert home[hand["uuid"]]["editable"] is False
        assert in_project[hand["uuid"]]["editable"] is False
        assert one["editable"] is False and one["entered_by_hand"] is True
        # Dismissing is the viewer's own; the row it returns still isn't editable.
        dismissed = (await http.post(f"/api/obligations/{hand['uuid']}/dismiss", json={"dismissed": True})).json()
        assert dismissed["editable"] is False

        edit = await http.put(f"/api/obligations/{hand['uuid']}", json={"title": "Hijacked", "due_date": "2026-08-01"})
        assert edit.status_code == 403
        assert (await http.delete(f"/api/obligations/{hand['uuid']}")).status_code == 403

    saved = await Obligation.find_one(Obligation.uuid == hand["uuid"])
    assert saved is not None and saved.title == "Final finacial report"


async def test_an_edit_keeps_the_item_and_moves_its_reminders_to_the_new_date(mongo_client):
    people = await _setup()
    async with _client(people["owner"]) as http:
        hand = await _add(http, "Final finacial report", "2026-07-30")
    uuid = hand["uuid"]

    # The sweep reminds everyone 14 days out; the PI then dismisses it.
    await deadline_reminders.send_due_reminders(TODAY)
    assert [n.title for n in await _bell("ra-editor", uuid)] == ["Due in 14 days: Final finacial report"]
    async with _client(people["viewer"]) as http:
        await http.post(f"/api/obligations/{uuid}/dismiss", json={"dismissed": True})

    async with _client(people["editor"]) as http:
        edited = await http.put(f"/api/obligations/{uuid}", json={
            "title": "Final financial report", "due_date": "2026-07-19", "source_note": "Award letter",
        })
        assert edited.status_code == 200, edited.text
        row = edited.json()
        assert (row["uuid"], row["title"], row["due_at"][:10], row["source_note"]) == (
            uuid, "Final financial report", "2026-07-19", "Award letter",
        )
        assert row["editable"] is True

    saved = await Obligation.find_one(Obligation.uuid == uuid)
    assert saved.dismissed_by == ["pi-viewer"], "a dismissal carries over"
    assert saved.edited_by == "ra-editor" and saved.created_by == "ra-owner"
    assert saved.entered_by_hand is True and saved.status == "open"

    # The old date's "Due in 14 days" is no longer true: marked read for everyone.
    assert await Notification.find({"item_id": uuid, "read": False}).count() == 0
    # The new date is reminded on its own schedule; the PI who dismissed it isn't.
    await deadline_reminders.send_due_reminders(TODAY)
    titles = [n.title for n in await _bell("ra-editor", uuid)]
    assert "Due in 3 days: Final financial report" in titles
    assert [n.title for n in await _bell("pi-viewer", uuid)] == ["Due in 14 days: Final finacial report"]

    # Done carries over an edit too.
    async with _client(people["owner"]) as http:
        await http.post(f"/api/obligations/{uuid}/done", json={"done": True})
        again = await http.put(f"/api/obligations/{uuid}", json={"title": "Final financial report", "due_date": "2026-07-20"})
        assert again.status_code == 200 and again.json()["status"] == "done"


async def test_the_calendar_shows_the_edited_date_and_drops_a_deleted_deadline(mongo_client):
    people = await _setup()
    async with _client(people["owner"]) as http:
        typo = await _add(http, "Final finacial report", "2026-07-30")
        stray = await _add(http, "Kickof memo", "2026-08-15")
        await http.put(f"/api/obligations/{typo['uuid']}", json={"title": "Final financial report", "due_date": "2026-08-03"})

        await deadline_reminders.send_due_reminders(datetime.date(2026, 8, 12))
        assert await ObligationReminder.find({"obligation_uuid": stray["uuid"]}).count() > 0
        assert await Notification.find({"item_id": stray["uuid"], "read": False}).count() > 0

        deleted = await http.delete(f"/api/obligations/{stray['uuid']}")
        assert deleted.status_code == 200 and deleted.json() == {"deleted": True}

        feeds = [
            (await http.get("/api/obligations/calendar.ics", params={"project_uuid": "proj-1"})).text,
            (await http.get("/api/obligations/calendar.ics")).text,
        ]
        for feed in feeds:
            assert f"UID:{typo['uuid']}@vandalizer" in feed
            assert "DTSTART;VALUE=DATE:20260803" in feed and "DTSTART;VALUE=DATE:20260730" not in feed
            assert "Final financial report" in feed and "finacial" not in feed
            assert stray["uuid"] not in feed and "Kickof memo" not in feed
        one = await http.get(f"/api/obligations/{typo['uuid']}/calendar.ics")
        assert "DTSTART;VALUE=DATE:20260803" in one.text
        assert (await http.get(f"/api/obligations/{stray['uuid']}/calendar.ics")).status_code == 404
        assert (await http.get(f"/api/obligations/{stray['uuid']}")).status_code == 404

    # Gone for everyone: the item, its sent-reminder rows and its unread bell items.
    assert await Obligation.find_one(Obligation.uuid == stray["uuid"]) is None
    assert await ObligationReminder.find({"obligation_uuid": stray["uuid"]}).count() == 0
    assert await Notification.find({"item_id": stray["uuid"], "read": False}).count() == 0
    # And the next sweep sends nothing for it.
    await deadline_reminders.send_due_reminders(datetime.date(2026, 8, 13))
    assert await Notification.find({"item_id": stray["uuid"], "read": False}).count() == 0


async def test_document_backed_and_upgraded_items_are_refused(mongo_client):
    people = await _setup()
    async with _client(people["owner"]) as http:
        hand = await _add(http, "Final financial report", "2026-07-30")
        for path, body in ((f"/api/obligations/from-doc", {"title": "X", "due_date": "2026-09-01"}),):
            assert (await http.put(path, json=body)).status_code == 409
            assert (await http.delete(path)).status_code == 409

        # A document later confirms the hand-added deadline; it is upgraded in place.
        project = await Project.find_one(Project.uuid == "proj-1")
        upgraded = await obligation_service.save_checked(project, people["owner"], {
            "kind": "deadline", "title": "Final financial report", "deadline_type": "report_due",
            "due_at": datetime.datetime(2026, 7, 30), "due_text": None,
            "sources": [ObligationSource(document_uuid="subaward", document_title="Subaward.pdf", page=5,
                                         quote="The final financial report is due July 30, 2026.")],
        })
        assert upgraded.uuid == hand["uuid"] and upgraded.entered_by_hand is False

        row = (await http.get(f"/api/obligations/{hand['uuid']}")).json()
        assert row["editable"] is False
        assert (await http.put(f"/api/obligations/{hand['uuid']}", json={"title": "X", "due_date": "2026-09-01"})).status_code == 409
        assert (await http.delete(f"/api/obligations/{hand['uuid']}")).status_code == 409

    saved = await Obligation.find_one(Obligation.uuid == hand["uuid"])
    assert saved.title == "Final financial report" and len(saved.sources) == 1


async def test_an_upgrade_between_loading_and_saving_an_edit_or_delete_wins(mongo_client):
    """A document confirms the item while someone's edit or delete is in flight.

    The route checked the item it loaded; the write must not undo the upgrade
    (put "added by hand" back and drop the citation) or delete the now
    document-backed item.
    """
    people = await _setup()
    project = await Project.find_one(Project.uuid == "proj-1")
    ob, _ = await obligation_service.add_by_hand(project, people["owner"], title="Final financial report", due_date="2026-07-30")
    stale = await Obligation.find_one(Obligation.uuid == ob.uuid)
    other = await Obligation.find_one(Obligation.uuid == ob.uuid)

    await obligation_service.save_checked(project, people["owner"], {
        "kind": "deadline", "title": "Final financial report", "deadline_type": "report_due",
        "due_at": datetime.datetime(2026, 7, 30), "due_text": None,
        "sources": [ObligationSource(document_uuid="subaward", document_title="Subaward.pdf", page=5,
                                     quote="The final financial report is due July 30, 2026.")],
    })

    edited, reason = await obligation_service.edit_by_hand(stale, people["editor"], title="Final report", due_date="2026-08-01")
    assert edited is None and reason == obligation_service.NO_LONGER_EDITABLE
    assert not await obligation_service.delete_by_hand(other, people["editor"])

    saved = await Obligation.find_one(Obligation.uuid == ob.uuid)
    assert saved is not None
    assert (saved.entered_by_hand, saved.title, len(saved.sources)) == (False, "Final financial report", 1)
    assert saved.due_at == datetime.datetime(2026, 7, 30)


async def test_an_edit_does_not_undo_a_teammates_dismiss_or_done_made_meanwhile(mongo_client):
    people = await _setup()
    project = await Project.find_one(Project.uuid == "proj-1")
    ob, _ = await obligation_service.add_by_hand(project, people["owner"], title="Final finacial report", due_date="2026-07-30")
    stale = await Obligation.find_one(Obligation.uuid == ob.uuid)

    fresh = await Obligation.find_one(Obligation.uuid == ob.uuid)
    await obligation_service.set_dismissed(fresh, people["viewer"], True)
    fresh = await Obligation.find_one(Obligation.uuid == ob.uuid)
    await obligation_service.set_done(fresh, people["owner"], True)

    edited, reason = await obligation_service.edit_by_hand(stale, people["editor"], title="Final financial report", due_date="2026-07-30")
    assert reason is None and edited.title == "Final financial report"
    saved = await Obligation.find_one(Obligation.uuid == ob.uuid)
    assert saved.title == "Final financial report"
    assert saved.dismissed_by == ["pi-viewer"] and saved.status == "done"
