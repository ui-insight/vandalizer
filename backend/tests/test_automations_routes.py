"""Integration tests for automation API routes."""

import datetime
import secrets
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.utils.security import create_access_token

_TEST_SETTINGS = Settings(jwt_secret_key="test-secret-key", environment="development")


def _auth(user_id: str = "testuser"):
    token = create_access_token(user_id, _TEST_SETTINGS)
    csrf = secrets.token_urlsafe(32)
    return {"access_token": token, "csrf_token": csrf}, {"X-CSRF-Token": csrf}


def _make_api_user(user_id="testuser", current_team=None):
    user = MagicMock()
    user.id = "fake-id"
    user.user_id = user_id
    user.email = f"{user_id}@example.com"
    user.name = "Test User"
    from app.utils.security import hash_api_token

    user.api_token_hash = hash_api_token("test-api-key")
    user.api_token_expires_at = None
    user.is_admin = False
    user.is_examiner = False
    user.current_team = current_team
    user.is_demo_user = False
    user.token_version = 0
    user.demo_status = None
    return user


def _make_automation(action_type="extraction", action_id="search-set-1"):
    auto = MagicMock()
    auto.id = "automation-id"
    auto.name = "My Automation"
    auto.enabled = True
    auto.action_type = action_type
    auto.action_id = action_id
    auto.output_config = {}
    auto.user_id = "testuser"  # set up by the caller in these tests
    return auto


def _response_stub(action_type):
    """Minimal payload satisfying AutomationResponse, so the route's own logic
    is what these tests exercise rather than _to_response's DB lookups."""
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return {
        "id": "automation-id",
        "name": "My Automation",
        "enabled": True,
        "trigger_type": "folder_watch",
        "trigger_config": {},
        "action_type": action_type,
        "user_id": "testuser",
        "created_at": now,
        "updated_at": now,
    }


@pytest.fixture
async def client():
    with patch("app.main.init_db", new_callable=AsyncMock):
        from app.main import app

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac


class TestResolveActionNamesBulk:
    @pytest.mark.asyncio
    async def test_batches_workflow_lookups_into_one_query(self):
        """Five workflow-backed automations should resolve in a single find()."""
        from app.routers.automations import _resolve_action_names_bulk

        oids = [
            "656f1f77bcf86cd799439011",
            "656f1f77bcf86cd799439012",
            "656f1f77bcf86cd799439013",
            "656f1f77bcf86cd799439014",
            "656f1f77bcf86cd799439015",
        ]
        autos = [_make_automation(action_type="workflow", action_id=o) for o in oids]

        workflows = []
        for i, o in enumerate(oids):
            wf = MagicMock()
            wf.id = o
            wf.name = f"Workflow {i}"
            workflows.append(wf)

        find_result = MagicMock()
        find_result.to_list = AsyncMock(return_value=workflows)

        with patch("app.models.workflow.Workflow.find", return_value=find_result) as mock_find, \
             patch("app.models.search_set.SearchSet.find") as mock_ss_find:
            names = await _resolve_action_names_bulk(autos)

        # One query for all five workflows; no extraction query since none linked.
        mock_find.assert_called_once()
        mock_ss_find.assert_not_called()
        assert names[oids[0]] == "Workflow 0"
        assert names[oids[4]] == "Workflow 4"


class TestAutomationTriggerAuth:
    @pytest.mark.asyncio
    async def test_trigger_rejects_foreign_existing_document_uuid(self, client):
        user = _make_api_user()
        auto = _make_automation()

        with patch("app.dependencies.User") as MockUser, \
             patch("app.routers.automations.svc.get_automation", new_callable=AsyncMock) as mock_get_automation, \
             patch("app.routers.automations.access_control.get_team_access_context", new_callable=AsyncMock) as mock_team_access, \
             patch("app.routers.automations.access_control.get_authorized_document", new_callable=AsyncMock) as mock_get_doc, \
             patch("app.routers.automations.get_authorized_search_set", new_callable=AsyncMock) as mock_get_search_set:
            MockUser.find_one = AsyncMock(return_value=user)
            mock_get_automation.return_value = auto
            mock_team_access.return_value = MagicMock()
            mock_get_doc.return_value = None

            resp = await client.post(
                "/api/automations/automation-id/trigger",
                data={"document_uuids": "foreign-doc"},
                headers={"x-api-key": "test-api-key"},
            )

        assert resp.status_code == 404
        assert resp.json()["detail"] == "Document not found: foreign-doc"
        # Only the target check, which now comes before any input is
        # handled (#1164); the extraction itself never ran.
        assert mock_get_search_set.await_count == 1

    @pytest.mark.asyncio
    async def test_trigger_authorizes_existing_documents_before_extraction(self, client):
        user = _make_api_user()
        auto = _make_automation()
        doc = MagicMock()
        doc.uuid = "doc-1"
        activity = MagicMock()
        activity.id = "activity-1"
        activity.started_at = datetime.datetime.now(datetime.timezone.utc)

        mock_ext_event = MagicMock()
        mock_ext_event.id = "ext-event-1"

        with patch("app.dependencies.User") as MockUser, \
             patch("app.routers.automations.svc.get_automation", new_callable=AsyncMock) as mock_get_automation, \
             patch("app.routers.automations.access_control.get_team_access_context", new_callable=AsyncMock) as mock_team_access, \
             patch("app.routers.automations.access_control.get_authorized_document", new_callable=AsyncMock) as mock_get_doc, \
             patch("app.routers.automations.get_authorized_search_set", new_callable=AsyncMock) as mock_get_search_set, \
             patch("app.services.activity_service.activity_start", new_callable=AsyncMock) as mock_activity_start, \
             patch("app.routers.automations.ExtractionTriggerEvent", return_value=mock_ext_event) as MockExtEvent, \
             patch("app.tasks.passive_tasks.process_extraction_outputs.delay") as mock_delay:
            MockUser.find_one = AsyncMock(return_value=user)
            mock_get_automation.return_value = auto
            mock_team_access.return_value = MagicMock()
            mock_get_doc.return_value = doc
            mock_get_search_set.return_value = MagicMock()
            mock_activity_start.return_value = activity
            mock_ext_event.insert = AsyncMock()

            resp = await client.post(
                "/api/automations/automation-id/trigger",
                data={"document_uuids": "doc-1"},
                headers={"x-api-key": "test-api-key"},
            )

        assert resp.status_code == 200
        assert resp.json()["status"] == "queued"
        assert resp.json()["documents"] == ["doc-1"]
        assert "trigger_event_id" in resp.json()
        mock_delay.assert_called_once_with(
            automation_id="automation-id",
            search_set_uuid="search-set-1",
            document_uuids=["doc-1"],
            user_id="testuser",
            extraction_event_id="ext-event-1",
        )


class TestUpdateActionType:
    """Switching action type has to drop an action_id that named the other kind
    of resource — validating the stale id against the new type 404'd the PATCH,
    which the UI showed as the click doing nothing."""

    async def _patch_action_type(self, client, *, current_type, current_id, new_type):
        user = _make_api_user()
        auto = _make_automation(action_type=current_type, action_id=current_id)
        cookies, headers = _auth()

        with patch("app.dependencies.decode_token", return_value={"sub": user.user_id, "type": "access"}), \
             patch("app.dependencies.User") as MockUser, \
             patch("app.routers.automations._load_authorized_automation",
                   new=AsyncMock(return_value=(auto, MagicMock()))), \
             patch("app.routers.automations.svc.apply_automation_update",
                   new_callable=AsyncMock) as mock_apply, \
             patch("app.routers.automations._to_response",
                   new=AsyncMock(return_value=_response_stub(new_type))):
            MockUser.find_one = AsyncMock(return_value=user)
            mock_apply.return_value = auto

            resp = await client.patch(
                "/api/automations/automation-id",
                json={"action_type": new_type},
                cookies=cookies,
                headers=headers,
            )

        return resp, mock_apply

    @pytest.mark.asyncio
    async def test_workflow_to_extraction_clears_stale_workflow_link(self, client):
        resp, mock_apply = await self._patch_action_type(
            client, current_type="workflow", current_id="wf-1", new_type="extraction"
        )

        assert resp.status_code == 200
        assert mock_apply.await_args.kwargs["clear_action_id"] is True

    @pytest.mark.asyncio
    async def test_extraction_to_workflow_clears_stale_extraction_link(self, client):
        resp, mock_apply = await self._patch_action_type(
            client, current_type="extraction", current_id="search-set-1", new_type="workflow"
        )

        assert resp.status_code == 200
        assert mock_apply.await_args.kwargs["clear_action_id"] is True

    @pytest.mark.asyncio
    async def test_workflow_to_task_keeps_the_link(self, client):
        """Both execute the same Workflow, so the selection stays valid."""
        with patch("app.routers.automations.get_authorized_workflow",
                   new=AsyncMock(return_value=MagicMock())):
            resp, mock_apply = await self._patch_action_type(
                client, current_type="workflow", current_id="wf-1", new_type="task"
            )

        assert resp.status_code == 200
        assert mock_apply.await_args.kwargs["clear_action_id"] is False
