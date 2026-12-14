"""Tests for app.services.search_set_service — SearchSet and SearchSetItem CRUD.

Mocks Beanie models to test business logic without MongoDB.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from beanie import PydanticObjectId


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_search_set(uuid="ss-uuid", title="Grant Fields", user_id="user1", team_id=None, extraction_config=None, item_order=None):
    ss = MagicMock()
    ss.id = PydanticObjectId()
    ss.uuid = uuid
    ss.title = title
    ss.user_id = user_id
    ss.team_id = team_id
    ss.set_type = "extraction"
    ss.extraction_config = extraction_config or {}
    ss.item_order = item_order or []
    ss.save = AsyncMock()
    ss.insert = AsyncMock()
    ss.delete = AsyncMock()
    ss.get_items = AsyncMock(return_value=[])
    return ss


def _make_item(searchphrase="PI Name", searchset="ss-uuid", searchtype="extraction", is_optional=False, enum_values=None):
    item = MagicMock()
    item.id = PydanticObjectId()
    item.searchphrase = searchphrase
    item.searchset = searchset
    item.searchtype = searchtype
    item.title = searchphrase
    item.is_optional = is_optional
    item.enum_values = enum_values or []
    item.user_id = "user1"
    item.save = AsyncMock()
    item.insert = AsyncMock()
    item.delete = AsyncMock()
    return item


# ---------------------------------------------------------------------------
# create_search_set
# ---------------------------------------------------------------------------


class TestCreateSearchSet:
    @pytest.mark.asyncio
    async def test_creates_and_inserts(self):
        with (
            patch("app.services.search_set_service.SearchSet") as MockSS,
            patch("app.services.name_conflicts.ensure_search_set_title_available", new_callable=AsyncMock),
            patch("app.services.library_service.ensure_bookmark", new_callable=AsyncMock),
        ):
            mock_ss = _make_search_set()
            MockSS.return_value = mock_ss

            from app.services.search_set_service import create_search_set

            result = await create_search_set("My Set", "user1", "extraction")

        assert result is mock_ss
        mock_ss.insert.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_a_new_set_is_bookmarked_so_it_is_visible(self):
        """Extraction sets are listed only through library bookmarks, exactly
        like workflows, and creation left the bookmark to a second request from
        LibraryTab that only fired when a personal library was loaded."""
        from app.models.library import LibraryItemKind

        with (
            patch("app.services.search_set_service.SearchSet") as MockSS,
            patch("app.services.name_conflicts.ensure_search_set_title_available", new_callable=AsyncMock),
            patch("app.services.library_service.ensure_bookmark", new_callable=AsyncMock) as mock_bookmark,
        ):
            mock_ss = _make_search_set()
            MockSS.return_value = mock_ss

            from app.services.search_set_service import create_search_set

            await create_search_set("My Set", "user1", "extraction")

        mock_bookmark.assert_awaited_once()
        args = mock_bookmark.await_args.args
        assert args[0] is mock_ss.id
        assert args[1] == LibraryItemKind.SEARCH_SET
        assert args[2] == "user1"

    async def test_a_new_team_stamped_set_is_bookmarked_personally(self):
        """Support ticket: a new Skill, created while a team was current,
        appeared in every teammate's Team tab without being shared. It belongs
        in the creator's personal library until they share it."""
        with (
            patch("app.services.search_set_service.SearchSet") as MockSS,
            patch("app.services.name_conflicts.ensure_search_set_title_available", new_callable=AsyncMock),
            patch("app.services.library_service.ensure_bookmark", new_callable=AsyncMock) as mock_bookmark,
        ):
            MockSS.return_value = _make_search_set()

            from app.services.search_set_service import create_search_set

            await create_search_set("Visibility test", "user1", "prompt", team_id="team1")

        assert MockSS.call_args.kwargs["team_id"] == "team1"
        assert mock_bookmark.await_args.kwargs.get("team_id") is None


# ---------------------------------------------------------------------------
# list_search_sets
# ---------------------------------------------------------------------------


class TestListSearchSets:
    @pytest.mark.asyncio
    async def test_returns_all_when_no_user(self):
        mock_find = MagicMock()
        mock_find.skip.return_value.limit.return_value.to_list = AsyncMock(return_value=[])

        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find.return_value = mock_find

            from app.services.search_set_service import list_search_sets

            result = await list_search_sets(user=None)

        assert result == []

    @pytest.mark.asyncio
    async def test_scopes_to_user_own_when_mine(self):
        user = MagicMock()
        user.user_id = "alice"
        user.current_team = PydanticObjectId()

        mock_find = MagicMock()
        mock_find.skip.return_value.limit.return_value.to_list = AsyncMock(return_value=[])

        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find.return_value = mock_find

            from app.services.search_set_service import list_search_sets

            result = await list_search_sets(user=user, scope="mine")

        assert result == []
        call_args = MockSS.find.call_args[0][0]
        assert call_args["user_id"] == "alice"

    @pytest.mark.asyncio
    async def test_team_scope_returns_empty_without_team(self):
        user = MagicMock()
        user.user_id = "alice"
        user.current_team = None

        from app.services.search_set_service import list_search_sets

        result = await list_search_sets(user=user, scope="team")
        assert result == []


# ---------------------------------------------------------------------------
# get_search_set / update / delete
# ---------------------------------------------------------------------------


class TestSearchSetCRUD:
    @pytest.mark.asyncio
    async def test_get_search_set_found(self):
        ss = _make_search_set()
        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=ss)

            from app.services.search_set_service import get_search_set

            result = await get_search_set("ss-uuid")
        assert result is ss

    @pytest.mark.asyncio
    async def test_get_search_set_not_found(self):
        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)

            from app.services.search_set_service import get_search_set

            result = await get_search_set("missing")
        assert result is None

    @pytest.mark.asyncio
    async def test_update_search_set_title(self):
        ss = _make_search_set(title="Old Title")
        with (
            patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=ss),
            patch("app.services.name_conflicts.ensure_search_set_title_available", new_callable=AsyncMock),
        ):
            from app.services.search_set_service import update_search_set

            result = await update_search_set("ss-uuid", title="New Title")

        assert result.title == "New Title"
        ss.save.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_returns_none_when_not_found(self):
        with patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=None):
            from app.services.search_set_service import update_search_set

            result = await update_search_set("missing", title="X")
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_search_set(self):
        ss = _make_search_set()
        mock_find = MagicMock()
        mock_find.delete = AsyncMock()

        cases = MagicMock()
        cases.delete = AsyncMock()

        with (
            patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=ss),
            patch("app.services.search_set_service.SearchSetItem") as MockItem,
            patch("app.models.extraction_test_case.ExtractionTestCase") as MockCase,
        ):
            MockItem.find.return_value = mock_find
            MockCase.find.return_value = cases

            from app.services.search_set_service import delete_search_set

            result = await delete_search_set("ss-uuid")

        assert result is True
        ss.delete.assert_awaited_once()
        # Its test cases go with it, rather than being left behind unrunnable.
        cases.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_delete_returns_false_when_not_found(self):
        with patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=None):
            from app.services.search_set_service import delete_search_set

            result = await delete_search_set("missing")
        assert result is False


# ---------------------------------------------------------------------------
# clone_search_set
# ---------------------------------------------------------------------------


class TestCloneSearchSet:
    @pytest.mark.asyncio
    async def test_clone_creates_copy(self):
        original = _make_search_set(uuid="orig", title="Original", team_id="team1")
        original.get_items = AsyncMock(return_value=[_make_item(searchphrase="PI Name")])

        clone_ss = _make_search_set(uuid="clone-uuid", title="Original (Copy)")

        with (
            patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=original),
            patch("app.services.search_set_service.SearchSet") as MockSS,
            patch("app.services.search_set_service.SearchSetItem") as MockItem,
            patch("app.services.name_conflicts.search_set_title_taken", new_callable=AsyncMock, return_value=False),
            patch(
                "app.services.library_service.in_team_library", new_callable=AsyncMock, return_value=True,
            ) as mock_in_team,
            patch(
                "app.services.library_service.ensure_bookmark", new_callable=AsyncMock
            ) as mock_bookmark,
        ):
            MockSS.return_value = clone_ss
            mock_item = _make_item()
            MockItem.return_value = mock_item

            from app.models.library import LibraryItemKind
            from app.services.search_set_service import clone_search_set

            result = await clone_search_set("orig", "user2")

        assert result is clone_ss
        clone_ss.insert.assert_awaited_once()
        mock_item.insert.assert_awaited_once()
        # A copy of a set in its team's library lands in the team library
        # too, not the copier's personal one (#673).
        mock_in_team.assert_awaited_once_with(original.id, LibraryItemKind.SEARCH_SET, "team1")
        mock_bookmark.assert_awaited_once_with(
            clone_ss.id,
            LibraryItemKind.SEARCH_SET,
            "user2",
            team_id="team1",
        )

    @pytest.mark.asyncio
    async def test_a_clone_of_an_unshared_set_is_bookmarked_personally(self):
        """Support ticket: a new Skill sits in Mine until shared, but Clone
        filed its copy in the team library from the original's team stamp,
        which every set carries, so the copy showed in teammates' Team tab."""
        original = _make_search_set(uuid="orig", title="Visibility test", team_id="team1")
        clone_ss = _make_search_set(uuid="clone-uuid", title="Visibility test (Copy)")

        with (
            patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=original),
            patch("app.services.search_set_service.SearchSet") as MockSS,
            patch("app.services.search_set_service.SearchSetItem"),
            patch("app.services.name_conflicts.search_set_title_taken", new_callable=AsyncMock, return_value=False),
            patch("app.services.library_service.in_team_library", new_callable=AsyncMock, return_value=False),
            patch(
                "app.services.library_service.ensure_bookmark", new_callable=AsyncMock
            ) as mock_bookmark,
        ):
            MockSS.return_value = clone_ss

            from app.services.search_set_service import clone_search_set

            await clone_search_set("orig", "user1")

        # Still stamped with the team, but filed in the copier's Mine.
        assert MockSS.call_args.kwargs["team_id"] == "team1"
        assert mock_bookmark.await_args.kwargs.get("team_id") is None

    @pytest.mark.asyncio
    async def test_clone_returns_none_when_not_found(self):
        with patch("app.services.search_set_service.get_search_set", new_callable=AsyncMock, return_value=None):
            from app.services.search_set_service import clone_search_set

            result = await clone_search_set("missing", "user1")
        assert result is None


# ---------------------------------------------------------------------------
# Item CRUD
# ---------------------------------------------------------------------------


class TestSearchSetItemCRUD:
    @pytest.mark.asyncio
    async def test_add_item(self):
        with patch("app.services.search_set_service.SearchSetItem") as MockItem:
            mock_item = _make_item()
            MockItem.return_value = mock_item

            from app.services.search_set_service import add_item

            result = await add_item("ss-uuid", "PI Name")

        assert result is mock_item
        mock_item.insert.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_item(self):
        item = _make_item(searchphrase="Old")

        with patch("app.services.search_set_service.SearchSetItem") as MockItem:
            MockItem.get = AsyncMock(return_value=item)

            from app.services.search_set_service import update_item

            result = await update_item(str(PydanticObjectId()), searchphrase="New", is_optional=True)

        assert result.searchphrase == "New"
        assert result.is_optional is True
        item.save.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_item_not_found(self):
        with patch("app.services.search_set_service.SearchSetItem") as MockItem:
            MockItem.get = AsyncMock(return_value=None)

            from app.services.search_set_service import update_item

            result = await update_item(str(PydanticObjectId()), searchphrase="X")
        assert result is None

    @pytest.mark.asyncio
    async def test_delete_item(self):
        item = _make_item()

        with patch("app.services.search_set_service.get_search_set_item", new_callable=AsyncMock, return_value=item):
            from app.services.search_set_service import delete_item

            result = await delete_item(str(PydanticObjectId()))

        assert result is True
        item.delete.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_delete_item_not_found(self):
        with patch("app.services.search_set_service.get_search_set_item", new_callable=AsyncMock, return_value=None):
            from app.services.search_set_service import delete_item

            result = await delete_item(str(PydanticObjectId()))
        assert result is False

    @pytest.mark.asyncio
    async def test_reorder_items(self):
        ss = _make_search_set()

        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=ss)

            from app.services.search_set_service import reorder_items

            result = await reorder_items("ss-uuid", ["id1", "id2", "id3"])

        assert result is True
        assert ss.item_order == ["id1", "id2", "id3"]
        ss.save.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_reorder_returns_false_when_not_found(self):
        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)

            from app.services.search_set_service import reorder_items

            result = await reorder_items("missing", ["id1"])
        assert result is False

    @pytest.mark.asyncio
    async def test_get_extraction_keys(self):
        items = [_make_item(searchphrase="PI Name"), _make_item(searchphrase="Award Amount")]

        with patch("app.services.search_set_service.SearchSetItem") as MockItem:
            mock_find = MagicMock()
            mock_find.to_list = AsyncMock(return_value=items)
            MockItem.find.return_value = mock_find

            from app.services.search_set_service import get_extraction_keys

            result = await get_extraction_keys("ss-uuid")

        assert result == ["PI Name", "Award Amount"]


class TestEffectiveExtractionConfig:
    """Optimizer apply-back: override wins over authored config when set."""

    def test_returns_empty_dict_when_ss_is_none(self):
        from app.services.search_set_service import effective_extraction_config
        assert effective_extraction_config(None) == {}

    def test_returns_extraction_config_when_no_override(self):
        from app.services.search_set_service import effective_extraction_config
        ss = _make_search_set(extraction_config={"model": "claude-haiku"})
        ss.extraction_config_override = None
        assert effective_extraction_config(ss) == {"model": "claude-haiku"}

    def test_override_wins_when_set(self):
        from app.services.search_set_service import effective_extraction_config
        ss = _make_search_set(extraction_config={"model": "claude-haiku"})
        ss.extraction_config_override = {"model": "claude-sonnet", "strategy": "two-pass"}
        assert effective_extraction_config(ss) == {"model": "claude-sonnet", "strategy": "two-pass"}

    def test_empty_override_falls_back_to_config(self):
        # An empty dict shouldn't masquerade as an applied override
        from app.services.search_set_service import effective_extraction_config
        ss = _make_search_set(extraction_config={"model": "claude-haiku"})
        ss.extraction_config_override = {}
        assert effective_extraction_config(ss) == {"model": "claude-haiku"}

    def test_accepts_pymongo_dict(self):
        # Celery tasks read raw dicts via db.search_set.find_one
        from app.services.search_set_service import effective_extraction_config
        ss_dict = {
            "extraction_config": {"model": "claude-haiku"},
            "extraction_config_override": {"model": "claude-sonnet"},
        }
        assert effective_extraction_config(ss_dict) == {"model": "claude-sonnet"}

    def test_dict_without_override_returns_extraction_config(self):
        from app.services.search_set_service import effective_extraction_config
        ss_dict = {"extraction_config": {"model": "claude-haiku"}}
        assert effective_extraction_config(ss_dict) == {"model": "claude-haiku"}

    def test_dict_with_empty_extraction_config(self):
        from app.services.search_set_service import effective_extraction_config
        assert effective_extraction_config({}) == {}


class TestSearchSetSearchEscaping:
    @pytest.mark.asyncio
    async def test_a_title_with_regex_characters_is_matched_literally(self):
        """The search term is a title, not a pattern. Unescaped, "C++ (v2)"
        reaches $regex as an invalid pattern and the search errors or silently
        matches nothing — the same defect that was fixed for workflows.
        """
        import re

        captured = {}

        class _Find:
            def skip(self, n): return self
            def limit(self, n): return self
            async def to_list(self): return []

        def fake_find(query):
            captured["query"] = query
            return _Find()

        user = MagicMock()
        user.user_id = "user1"
        user.current_team = None
        user.is_admin = False

        with patch("app.services.search_set_service.SearchSet") as MockSS:
            MockSS.find = fake_find
            from app.services.search_set_service import list_search_sets

            await list_search_sets(user, search="C++ (v2)")

        pattern = captured["query"]["title"]["$regex"]
        # Compiles, and matches the literal title rather than treating + and ( )
        # as operators.
        assert re.search(pattern, "Budget C++ (v2) fields", re.I)
        assert pattern != "C++ (v2)"
