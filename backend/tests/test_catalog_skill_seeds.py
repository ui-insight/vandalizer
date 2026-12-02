"""Catalog Skill seeds: a Skill is a search set (set_type "prompt") whose one
item holds its instructions, so the seeder has to treat it that way."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts import seed_catalog
from scripts.seed_catalog import skill_seed_problem

SEEDS = Path(__file__).resolve().parents[1] / "seeds"
OLD = "Summarize the award terms."
NEW = "Summarize the award terms, then list every prior-approval requirement."
META = {"superseded_prompt_sha256": [hashlib.sha256(OLD.encode()).hexdigest()]}


def _skill_seed(*instructions):
    return {"title": "Award summary", "set_type": "prompt",
            "items": [{"searchphrase": text} for text in instructions]}


def test_a_skill_seed_with_one_instructions_item_passes():
    assert skill_seed_problem(_skill_seed(NEW)) is None


@pytest.mark.parametrize("item, expected", [
    (_skill_seed(), "exactly one item"),
    (_skill_seed(OLD, NEW), "exactly one item"),
    (_skill_seed("   "), "empty"),
    (_skill_seed("x" * 32001), "exceed"),
])
def test_a_malformed_skill_seed_is_refused(item, expected):
    assert expected in skill_seed_problem(item)


def test_extraction_seeds_are_not_checked_as_skills():
    assert skill_seed_problem({"set_type": "extraction", "items": []}) is None
    assert skill_seed_problem({"items": []}) is None


def test_every_shipped_skill_seed_is_installable():
    for path in sorted((SEEDS / "search_sets").glob("*.json")):
        item = json.loads(path.read_text())["items"][0]
        assert skill_seed_problem(item) is None, path.name


def _installed(text, *, owner=None):
    item = SimpleNamespace(searchphrase=text, save=AsyncMock(), delete=AsyncMock())
    return SimpleNamespace(user_id=owner), item


async def _patch(ss, item, meta=META, seed=None):
    return await seed_catalog._patch_superseded_skill(ss, seed or _skill_seed(NEW), meta, [item])


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", [None, "system"])
async def test_superseded_catalog_instructions_are_replaced(owner):
    ss, item = _installed(OLD, owner=owner)
    assert await _patch(ss, item) == 1
    assert item.searchphrase == NEW
    item.save.assert_awaited_once()


@pytest.mark.asyncio
async def test_edited_instructions_are_left_alone():
    ss, item = _installed(OLD + " Use our local terms.")
    assert await _patch(ss, item) == 0
    item.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_users_copy_is_left_alone():
    ss, item = _installed(OLD, owner="user-123")
    assert await _patch(ss, item) == 0
    assert item.searchphrase == OLD


@pytest.mark.asyncio
async def test_nothing_changes_without_superseded_hashes():
    ss, item = _installed(OLD)
    assert await _patch(ss, item, meta={}) == 0
    item.save.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_duplicated_instructions_item_left_by_an_old_seeder_is_removed():
    ss, old = _installed(OLD)
    _, appended = _installed(NEW)
    assert await seed_catalog._patch_superseded_skill(ss, _skill_seed(NEW), META, [old, appended]) == 1
    old.delete.assert_awaited_once()
    appended.delete.assert_not_awaited()
    assert appended.searchphrase == NEW


@pytest.mark.asyncio
async def test_two_superseded_items_become_one_current_one():
    ss, first = _installed(OLD)
    _, second = _installed(OLD)
    assert await seed_catalog._patch_superseded_skill(ss, _skill_seed(NEW), META, [first, second]) == 2
    assert first.searchphrase == NEW
    first.save.assert_awaited_once()
    second.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_a_skill_with_edited_text_beside_a_superseded_item_is_left_alone():
    ss, edited = _installed(OLD + " Use our local terms.")
    _, old = _installed(OLD)
    assert await seed_catalog._patch_superseded_skill(ss, _skill_seed(NEW), META, [edited, old]) == 0
    old.save.assert_not_awaited()
    old.delete.assert_not_awaited()
    edited.delete.assert_not_awaited()
