"""Skills in the verified catalog: seeding, re-seeding, and the Skills filter.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_catalog_skills_mongodb.py
"""

import hashlib
import os

import pytest

from app.models.search_set import SearchSet, SearchSetItem
from app.services import skill_service
from app.services.verification_service import list_verified_items
from scripts import seed_catalog

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]

OLD = "Summarize the award terms."
NEW = "Summarize the award terms, then list every prior-approval requirement."


def _skill(instructions, **meta):
    return {
        "_seed_meta": {"seed_id": "skill-award-summary", "display_name": "Award summary", **meta},
        "items": [{
            "title": "Award summary", "set_type": "prompt",
            "extraction_config": {"when_to_use": "When reading a new award."},
            "items": [{"searchphrase": instructions}],
        }],
    }


EXTRACTION = {
    "_seed_meta": {"seed_id": "ext-award-fields", "display_name": "Award fields"},
    "items": [{"title": "Award fields", "set_type": "extraction", "items": [{"searchphrase": "Award number"}]}],
}


async def _seed(data):
    lib = await seed_catalog.get_or_create_verified_library()
    return await seed_catalog.seed_search_set(data, data["_seed_meta"], lib, {})


async def _instructions() -> list[str]:
    ss = await SearchSet.find_one({"extraction_config.seed_id": "skill-award-summary"})
    return [i.searchphrase for i in await SearchSetItem.find(SearchSetItem.searchset == ss.uuid).to_list()]


async def test_a_seeded_skill_is_usable_in_chat(mongo_client):
    assert await _seed(_skill(OLD)) == "created"
    ss = await SearchSet.find_one({"extraction_config.seed_id": "skill-award-summary"})
    snapshot = skill_service._snapshot(ss, await ss.get_items())
    assert snapshot.instructions == OLD
    assert snapshot.when_to_use == "When reading a new award."


async def test_reseeding_revised_instructions_replaces_them(mongo_client):
    await _seed(_skill(OLD))
    superseded = {"superseded_prompt_sha256": [hashlib.sha256(OLD.encode()).hexdigest()]}
    assert await _seed(_skill(NEW, **superseded)) == "updated"
    assert await _instructions() == [NEW]


async def test_reseeding_never_appends_a_second_instructions_item(mongo_client):
    await _seed(_skill(OLD))
    await _seed(_skill(NEW))  # revised, but OLD isn't listed as superseded
    assert await _instructions() == [OLD]


async def test_a_malformed_skill_seed_is_skipped(mongo_client):
    data = _skill(OLD)
    data["items"][0]["items"] = []
    assert await _seed(data) == "skipped"
    assert await SearchSet.find_one({"extraction_config.seed_id": "skill-award-summary"}) is None


async def test_skills_and_extractions_filter_separately(mongo_client):
    await _seed(_skill(OLD))
    await _seed(EXTRACTION)

    async def names(kind):
        return sorted(e["name"] for e in (await list_verified_items(kind_filter=kind))["items"])

    assert await names("skill") == ["Award summary"]
    assert await names("search_set") == ["Award fields"]
    assert await names(None) == ["Award fields", "Award summary"]
