"""Read-only KB collection lookup must not turn an outage into an empty KB."""
from unittest.mock import MagicMock

import pytest

from app.services.document_manager import DocumentManager


def test_missing_collection_is_the_only_none_result():
    dm = DocumentManager()
    dm.client = MagicMock()
    dm.client.get_collection.side_effect = Exception("Collection missing-kb does not exist.")
    assert dm.get_kb_collection_readonly("missing-kb") is None


def test_transport_failure_is_not_silently_treated_as_missing():
    dm = DocumentManager()
    dm.client = MagicMock()
    dm.client.get_collection.side_effect = RuntimeError("connection refused")
    with pytest.raises(RuntimeError, match="connection refused"):
        dm.get_kb_collection_readonly("kb-1")


def test_plain_http_404_is_not_silently_treated_as_missing():
    dm = DocumentManager()
    dm.client = MagicMock()
    dm.client.get_collection.side_effect = Exception("status_code: 404, body: {'detail': 'Not Found'}")
    with pytest.raises(Exception, match="404"):
        dm.get_kb_collection_readonly("kb-1")


def test_query_failure_propagates_instead_of_returning_an_empty_answer():
    dm = DocumentManager()
    dm.client = MagicMock()
    dm.client.get_collection.side_effect = RuntimeError("chroma unavailable")
    with pytest.raises(RuntimeError, match="chroma unavailable"):
        dm.query_kb("kb-1", "deadline")


@pytest.mark.parametrize("read", [
    lambda dm: dm.get_kb_chunks_containing("kb-1", "200.308"),
    lambda dm: dm.get_kb_chunks_by_ids("kb-1", ["s_chunk_1"]),
    lambda dm: dm.get_kb_all_chunks("kb-1"),
])
def test_helper_reads_return_empty_when_the_store_is_unavailable(read):
    # Their documented contract: a failed read returns [] (the main query
    # above is the one that propagates).
    dm = DocumentManager()
    dm.client = MagicMock()
    dm.client.get_collection.side_effect = RuntimeError("chroma unavailable")
    assert read(dm) == []


def test_rechunk_skips_a_source_whose_index_cannot_be_read():
    from app.services import kb_rechunk

    dm = DocumentManager()
    dm.client = MagicMock()
    dm.client.get_collection.side_effect = RuntimeError("chroma unavailable")
    assert kb_rechunk._indexed(dm, "kb-1", "source-1") == []
