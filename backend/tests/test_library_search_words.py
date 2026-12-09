"""search_libraries(by_words=True): finding an item from a description of the task."""

from unittest.mock import AsyncMock, patch

import pytest

from app.services import library_service

ITEMS = [
    {"id": "1", "name": "NIH budget review", "tags": ["budget", "nih"], "note": "", "when_to_use": "Reviewing a proposal budget", "verified": True},
    {"id": "2", "name": "Award setup", "tags": [], "note": "", "when_to_use": "A new award arrives"},
    {"id": "3", "name": "Budget justification writer", "tags": [], "note": "", "when_to_use": ""},
]


async def _search(query, **kw):
    with patch.object(library_service, "list_libraries", AsyncMock(return_value=[{"id": "lib", "scope": "personal"}])), \
            patch.object(library_service, "get_library_items", AsyncMock(return_value=ITEMS)):
        return [item["name"] for item in await library_service.search_libraries(object(), query, **kw)]


@pytest.mark.asyncio
async def test_a_phrase_in_a_name_is_found_as_before():
    assert await _search("award setup") == ["Award setup"]
    assert await _search("award setup", by_words=True) == ["Award setup"]


@pytest.mark.asyncio
async def test_a_task_description_finds_the_item_that_matches_most_of_its_words():
    assert await _search("help me review the budget for an NIH proposal") == []
    found = await _search("help me review the budget for an NIH proposal", by_words=True)
    assert found[0] == "NIH budget review" and "Award setup" not in found


@pytest.mark.asyncio
async def test_one_common_word_is_not_a_match():
    assert await _search("quarterly effort reporting certification budget", by_words=True) == []
    assert await _search("the and for", by_words=True) == []
