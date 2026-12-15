"""Tier 2: a plain teammate cannot edit or delete a teammate's extraction.

Real MongoDB and the real routers. The team membership, the extraction and the
member's own library bookmark are stored documents; only authentication is
replaced, by overriding ``get_current_user``. Plain members can still open,
read test cases of, and clone the extraction; its creator and the team's
owners/admins can still change it.
"""

import os
import secrets
import uuid
from unittest.mock import AsyncMock, patch

import pytest

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("INTEGRATION_MONGODB"),
        reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests",
    ),
    pytest.mark.integration_tier2,
    pytest.mark.asyncio(loop_scope="session"),
]

CSRF = secrets.token_urlsafe(16)
COOKIES = {"csrf_token": CSRF}
HEADERS = {"X-CSRF-Token": CSRF}


@pytest.fixture
async def as_user(mongo_client):
    """An HTTP client plus a setter for who the request is authenticated as."""
    from httpx import ASGITransport, AsyncClient

    from app.dependencies import get_current_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        from app.main import app

        current = {}
        app.dependency_overrides[get_current_user] = lambda: current["user"]
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test", cookies=COOKIES,
            ) as client:
                def login(user):
                    current["user"] = user
                    return client
                yield login
        finally:
            app.dependency_overrides.pop(get_current_user, None)


async def _seed():
    """A team with a creator, a plain member, an admin and an owner; one
    extraction by the creator; the member has bookmarked it personally."""
    from app.models.library import Library, LibraryItem, LibraryItemKind, LibraryScope
    from app.models.search_set import SearchSet, SearchSetItem
    from app.models.team import Team, TeamMembership
    from app.models.user import User

    tag = uuid.uuid4().hex[:8]
    users = {}
    for name in ("creator", "member", "admin", "owner", "site_admin"):
        u = User(user_id=f"{name}-{tag}", email=f"{name}-{tag}@example.com", name=name,
                 is_admin=(name == "site_admin"))
        await u.insert()
        users[name] = u

    team = Team(uuid=f"team-{tag}", name="Grants", owner_user_id=users["owner"].user_id)
    await team.insert()
    for name, role in (("creator", "member"), ("member", "member"), ("admin", "admin"), ("owner", "owner")):
        await TeamMembership(team=team.id, user_id=users[name].user_id, role=role).insert()

    ss = SearchSet(
        title=f"Award terms {tag}", uuid=f"ss-{tag}", status="active", set_type="extraction",
        user_id=users["creator"].user_id, team_id=team.uuid,
    )
    await ss.insert()
    item = SearchSetItem(searchphrase="Award amount", searchset=ss.uuid, searchtype="extraction")
    await item.insert()

    bookmark = LibraryItem(item_id=ss.id, kind=LibraryItemKind.SEARCH_SET,
                           added_by_user_id=users["member"].user_id)
    await bookmark.insert()
    personal = Library(scope=LibraryScope.PERSONAL, title="Mine",
                       owner_user_id=users["member"].user_id, items=[bookmark.id])
    await personal.insert()
    return users, ss, item, personal, bookmark


async def _still_there(ss):
    from app.models.search_set import SearchSet

    return await SearchSet.find_one(SearchSet.uuid == ss.uuid)


async def test_a_plain_teammate_cannot_edit_or_delete_it_even_after_bookmarking(as_user):
    users, ss, item, personal, bookmark = await _seed()
    client = as_user(users["member"])
    base = f"/api/extractions/search-sets/{ss.uuid}"

    r = await client.patch(base, json={"title": "Renamed"}, headers=HEADERS)
    assert r.status_code == 404, r.text
    r = await client.post(f"{base}/items", json={"searchphrase": "PI", "searchtype": "extraction"}, headers=HEADERS)
    assert r.status_code == 404, r.text
    r = await client.patch(f"/api/extractions/items/{item.id}", json={"title": "x"}, headers=HEADERS)
    assert r.status_code == 404, r.text
    r = await client.delete(f"/api/extractions/items/{item.id}", headers=HEADERS)
    assert r.status_code == 404, r.text
    r = await client.delete(base, headers=HEADERS)
    assert r.status_code == 404, r.text
    # Deleting through the personal bookmark is refused too.
    r = await client.delete(
        f"/api/library/{personal.id}/items/{bookmark.id}?delete_underlying=true", headers=HEADERS,
    )
    assert r.status_code == 403, r.text

    kept = await _still_there(ss)
    assert kept is not None and kept.title == ss.title


async def test_a_plain_teammate_can_still_open_read_test_cases_and_clone(as_user):
    users, ss, *_ = await _seed()
    client = as_user(users["member"])
    base = f"/api/extractions/search-sets/{ss.uuid}"

    r = await client.get(base)
    assert r.status_code == 200, r.text
    assert r.json()["can_manage"] is False
    r = await client.get("/api/extractions/test-cases", params={"search_set_uuid": ss.uuid})
    assert r.status_code == 200, r.text
    r = await client.post(f"{base}/clone", headers=HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["user_id"] == users["member"].user_id


async def test_library_rows_offer_edit_only_to_who_can_change_it(as_user):
    users, ss, _item, personal, _bookmark = await _seed()
    r = await as_user(users["member"]).get(f"/api/library/{personal.id}/items")
    assert r.status_code == 200, r.text
    rows = [i for i in r.json() if i["item_uuid"] == ss.uuid]
    assert rows and rows[0]["can_edit_underlying"] is False
    assert rows[0]["can_delete_underlying"] is False


@pytest.mark.parametrize("who", ["creator", "admin", "owner", "site_admin"])
async def test_the_creator_team_admins_and_site_admins_can_edit_and_delete(as_user, who):
    users, ss, *_ = await _seed()
    client = as_user(users[who])
    base = f"/api/extractions/search-sets/{ss.uuid}"

    r = await client.get(base)
    assert r.status_code == 200, r.text
    assert r.json()["can_manage"] is True
    r = await client.patch(base, json={"title": f"Renamed by {who}"}, headers=HEADERS)
    assert r.status_code == 200, r.text
    r = await client.delete(base, headers=HEADERS)
    assert r.status_code == 200, r.text
    assert await _still_there(ss) is None
