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
