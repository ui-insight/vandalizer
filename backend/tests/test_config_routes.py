"""Route tests for config endpoints."""

import datetime
import secrets
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.routers.config import _generate_since_last_visit
from app.services.chat_service import _relative_time
from app.utils.security import create_access_token

_TEST_SETTINGS = Settings(jwt_secret_key="test-secret-key", environment="development")


def _make_user(user_id: str = "testuser"):
    user = MagicMock()
    user.id = "fake-id"
    user.user_id = user_id
    user.email = f"{user_id}@example.com"
    user.name = "Test User"
    user.is_admin = False
    user.is_examiner = False
    user.current_team = None
    user.is_demo_user = False
    user.token_version = 0
    user.demo_status = None
    return user


def _auth(user_id: str = "testuser"):
    token = create_access_token(user_id, _TEST_SETTINGS)
    csrf = secrets.token_urlsafe(32)
    return {"access_token": token, "csrf_token": csrf}, {"X-CSRF-Token": csrf}


class TestTimezoneNormalization:
    def test_since_last_visit_accepts_naive_mongo_timestamps(self):
        """A BSON round-trip drops tzinfo; onboarding must never 500 for it."""
        now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        last_login = (now - datetime.timedelta(hours=3)).replace(tzinfo=None)
        recent_activity = [
            SimpleNamespace(status="completed", last_updated_at=(now - datetime.timedelta(hours=1)).replace(tzinfo=None)),
        ]
        active_alerts = [
            SimpleNamespace(created_at=(now - datetime.timedelta(hours=2)).replace(tzinfo=None)),
        ]

        summary = _generate_since_last_visit(
            last_login_at=last_login,
            recent_activity=recent_activity,
            active_alerts=active_alerts,
        )

        assert summary is not None
        assert "1 run completed successfully" in summary
        assert "1 quality alert raised" in summary

    def test_relative_time_accepts_naive_mongo_timestamp(self):
        naive_now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

        assert _relative_time(naive_now) == "just now"


@pytest.fixture
async def client():
    with patch("app.main.init_db", new_callable=AsyncMock):
        from app.main import app

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac


class TestAutomationStatsRoute:
    @pytest.mark.asyncio
    async def test_automation_stats_are_scoped_to_visible_workflows(self, client):
        user = _make_user("viewer")
        cookies, headers = _auth("viewer")
        now = datetime.datetime.now(datetime.timezone.utc)
        visible_workflows = [
            SimpleNamespace(
                id="wf-1",
                input_config={"folder_watch": {"enabled": True, "folders": ["folder-a"]}},
            ),
            SimpleNamespace(id="wf-2", input_config={}),
        ]
        recent_results = [
            SimpleNamespace(
                id="run-1",
                workflow="wf-1",
                status="completed",
                trigger_type="manual",
                is_passive=False,
                start_time=now,
                num_steps_completed=2,
                num_steps_total=2,
            ),
            SimpleNamespace(
                id="run-2",
                workflow="wf-2",
                status="failed",
                trigger_type="manual",
                is_passive=False,
                start_time=now - datetime.timedelta(days=2),
                num_steps_completed=1,
                num_steps_total=2,
            ),
        ]
        mock_find = MagicMock()
        mock_find.limit.return_value.to_list = AsyncMock(return_value=recent_results)

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "viewer", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch(
                "app.routers.config.workflow_service.list_workflows",
                new_callable=AsyncMock,
            ) as mock_list_workflows,
            patch("app.routers.config.WorkflowResult") as MockWorkflowResult,
        ):
            MockUser.find_one = AsyncMock(return_value=user)
            mock_list_workflows.return_value = visible_workflows
            MockWorkflowResult.find.return_value = mock_find

            resp = await client.get("/api/config/automation-stats", cookies=cookies, headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["total_workflows"] == 2
        assert data["passive_workflows"] == 1
        assert data["watched_folders"] == 1
        assert data["runs_today"] == 1
        assert data["runs_today_success"] == 1
        assert data["runs_today_failed"] == 0
        assert data["runs_this_week"] == 2
        query = MockWorkflowResult.find.call_args.args[0]
        assert query["workflow"]["$in"] == ["wf-1", "wf-2"]
        assert "start_time" in query

    @pytest.mark.asyncio
    async def test_automation_stats_handles_naive_start_times(self, client):
        """MongoDB returns datetimes tz-naive, so start_time comes back without
        tzinfo. Comparing that to an aware ``now`` must not 500 (regression:
        'can't compare offset-naive and offset-aware datetimes')."""
        user = _make_user("viewer")
        cookies, headers = _auth("viewer")
        # Naive UTC, exactly as Beanie reads them back from Mongo.
        now_naive = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        visible_workflows = [SimpleNamespace(id="wf-1", input_config={})]
        recent_results = [
            SimpleNamespace(
                id="run-1", workflow="wf-1", status="completed", trigger_type="manual",
                is_passive=True, start_time=now_naive,
                num_steps_completed=1, num_steps_total=1,
            ),
            SimpleNamespace(
                id="run-2", workflow="wf-1", status="error", trigger_type="folder_watch",
                is_passive=True, start_time=now_naive - datetime.timedelta(days=3),
                num_steps_completed=0, num_steps_total=1,
            ),
        ]
        mock_find = MagicMock()
        mock_find.limit.return_value.to_list = AsyncMock(return_value=recent_results)

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "viewer", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch(
                "app.routers.config.workflow_service.list_workflows",
                new_callable=AsyncMock,
            ) as mock_list_workflows,
            patch("app.routers.config.WorkflowResult") as MockWorkflowResult,
        ):
            MockUser.find_one = AsyncMock(return_value=user)
            mock_list_workflows.return_value = visible_workflows
            MockWorkflowResult.find.return_value = mock_find

            resp = await client.get("/api/config/automation-stats", cookies=cookies, headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["runs_today"] == 1
        assert data["runs_today_failed"] == 0
        assert data["runs_this_week"] == 2
        # Sort (also naive/aware-sensitive) puts the newer run first.
        assert data["recent_runs"][0]["id"] == "run-1"

    @pytest.mark.asyncio
    async def test_automation_stats_skip_recent_run_query_without_visible_workflows(self, client):
        user = _make_user("viewer")
        cookies, headers = _auth("viewer")

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "viewer", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch(
                "app.routers.config.workflow_service.list_workflows",
                new_callable=AsyncMock,
            ) as mock_list_workflows,
            patch("app.routers.config.WorkflowResult") as MockWorkflowResult,
        ):
            MockUser.find_one = AsyncMock(return_value=user)
            mock_list_workflows.return_value = []

            resp = await client.get("/api/config/automation-stats", cookies=cookies, headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["total_workflows"] == 0
        assert data["runs_this_week"] == 0
        assert data["recent_runs"] == []
        MockWorkflowResult.find.assert_not_called()


class TestThemeRoute:
    @pytest.mark.asyncio
    async def test_get_theme_includes_icon_hide_in_nav(self, client):
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="Acme",
            app_name="",
            logo_data_url="",
            icon_data_url="data:image/png;base64,AAAA",
            icon_hide_in_nav=True,
        )
        with patch("app.routers.config.SystemConfig") as MockSC:
            MockSC.get_config = AsyncMock(return_value=cfg)
            resp = await client.get("/api/config/theme")

        assert resp.status_code == 200
        assert resp.json()["icon_hide_in_nav"] is True

    @pytest.mark.asyncio
    async def test_update_theme_persists_icon_hide_in_nav(self, client):
        admin = _make_user("admin")
        admin.is_admin = True
        cookies, headers = _auth("admin")
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="",
            app_name="",
            logo_data_url="",
            icon_data_url="",
            icon_hide_in_nav=False,
            updated_at=None,
            updated_by=None,
        )
        cfg.save = AsyncMock()

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "admin", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch("app.routers.config.SystemConfig") as MockSC,
        ):
            MockUser.find_one = AsyncMock(return_value=admin)
            MockSC.get_config = AsyncMock(return_value=cfg)

            resp = await client.put(
                "/api/config/theme",
                json={"icon_hide_in_nav": True},
                cookies=cookies,
                headers=headers,
            )

        assert resp.status_code == 200
        assert resp.json()["icon_hide_in_nav"] is True
        assert cfg.icon_hide_in_nav is True
        cfg.save.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_theme_returns_app_name(self, client):
        """The tool's own name rides alongside the institution's name."""
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="Roger Williams University",
            app_name="Vandalizer",
            logo_data_url="",
            icon_data_url="",
            icon_hide_in_nav=False,
        )
        with patch("app.routers.config.SystemConfig") as MockSC:
            MockSC.get_config = AsyncMock(return_value=cfg)
            resp = await client.get("/api/config/theme")

        assert resp.status_code == 200
        assert resp.json()["app_name"] == "Vandalizer"
        assert resp.json()["org_name"] == "Roger Williams University"

    @pytest.mark.asyncio
    async def test_get_theme_app_name_defaults_to_empty(self, client):
        """An install that never set app_name reads it back empty, not as org_name.

        The fallback belongs to the client (app_name or org_name or "Vandalizer");
        the endpoint reports what is actually stored.
        """
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="Roger Williams University",
            app_name="",
            logo_data_url="",
            icon_data_url="",
            icon_hide_in_nav=False,
        )
        with patch("app.routers.config.SystemConfig") as MockSC:
            MockSC.get_config = AsyncMock(return_value=cfg)
            resp = await client.get("/api/config/theme")

        assert resp.status_code == 200
        assert resp.json()["app_name"] == ""
        assert resp.json()["org_name"] == "Roger Williams University"

    @pytest.mark.asyncio
    async def test_update_theme_round_trips_app_name(self, client):
        """Set it, read it back — and stripped, like org_name."""
        admin = _make_user("admin")
        admin.is_admin = True
        cookies, headers = _auth("admin")
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="Roger Williams University",
            app_name="",
            logo_data_url="",
            icon_data_url="",
            icon_hide_in_nav=False,
            updated_at=None,
            updated_by=None,
        )
        cfg.save = AsyncMock()

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "admin", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch("app.routers.config.SystemConfig") as MockSC,
        ):
            MockUser.find_one = AsyncMock(return_value=admin)
            MockSC.get_config = AsyncMock(return_value=cfg)

            resp = await client.put(
                "/api/config/theme",
                json={"app_name": "  Vandalizer  "},
                cookies=cookies,
                headers=headers,
            )

        assert resp.status_code == 200
        assert resp.json()["app_name"] == "Vandalizer"
        assert cfg.app_name == "Vandalizer"
        # The institution's name is untouched by naming the tool.
        assert cfg.org_name == "Roger Williams University"
        cfg.save.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_update_theme_omitting_app_name_leaves_it_alone(self, client):
        """A field left out of the request must stay distinct from one cleared."""
        admin = _make_user("admin")
        admin.is_admin = True
        cookies, headers = _auth("admin")
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="Roger Williams University",
            app_name="Vandalizer",
            logo_data_url="",
            icon_data_url="",
            icon_hide_in_nav=False,
            updated_at=None,
            updated_by=None,
        )
        cfg.save = AsyncMock()

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "admin", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch("app.routers.config.SystemConfig") as MockSC,
        ):
            MockUser.find_one = AsyncMock(return_value=admin)
            MockSC.get_config = AsyncMock(return_value=cfg)

            resp = await client.put(
                "/api/config/theme",
                json={"highlight_color": "#123456"},
                cookies=cookies,
                headers=headers,
            )

        assert resp.status_code == 200
        assert cfg.app_name == "Vandalizer"
        assert resp.json()["app_name"] == "Vandalizer"

    @pytest.mark.asyncio
    async def test_update_theme_can_clear_app_name(self, client):
        """An explicit empty string clears it, restoring the org_name fallback."""
        admin = _make_user("admin")
        admin.is_admin = True
        cookies, headers = _auth("admin")
        cfg = SimpleNamespace(
            highlight_color="#eab308",
            ui_radius="12px",
            org_name="Roger Williams University",
            app_name="Vandalizer",
            logo_data_url="",
            icon_data_url="",
            icon_hide_in_nav=False,
            updated_at=None,
            updated_by=None,
        )
        cfg.save = AsyncMock()

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "admin", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch("app.routers.config.SystemConfig") as MockSC,
        ):
            MockUser.find_one = AsyncMock(return_value=admin)
            MockSC.get_config = AsyncMock(return_value=cfg)

            resp = await client.put(
                "/api/config/theme",
                json={"app_name": ""},
                cookies=cookies,
                headers=headers,
            )

        assert resp.status_code == 200
        assert cfg.app_name == ""

    @pytest.mark.asyncio
    async def test_update_theme_requires_admin(self, client):
        user = _make_user("viewer")  # is_admin defaults to False
        cookies, headers = _auth("viewer")

        with (
            patch("app.dependencies.decode_token", return_value={"sub": "viewer", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
        ):
            MockUser.find_one = AsyncMock(return_value=user)

            resp = await client.put(
                "/api/config/theme",
                json={"icon_hide_in_nav": True},
                cookies=cookies,
                headers=headers,
            )

        assert resp.status_code == 403


class TestFeatureFlags:
    """GET /api/config/features says whether web search is set up, so the
    workflow editor can warn on a Web Search step that would stop its run."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("provider,enabled", [("tavily", True), ("", False)])
    async def test_web_search_enabled_follows_the_provider(self, client, provider, enabled):
        user = _make_user()
        cookies, headers = _auth()
        cfg = MagicMock()
        cfg.is_compliance_enabled.return_value = False
        cfg.model_dump.return_value = {"web_search_provider": provider}
        with (
            patch("app.dependencies.decode_token", return_value={"sub": "testuser", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch("app.routers.config.SystemConfig") as MockCfg,
        ):
            MockUser.find_one = AsyncMock(return_value=user)
            MockCfg.get_config = AsyncMock(return_value=cfg)
            resp = await client.get("/api/config/features", cookies=cookies, headers=headers)
        assert resp.status_code == 200
        assert resp.json()["web_search_enabled"] is enabled


class TestHomeIdeasRoutes:
    """The admin-edited "Ideas to try" list for the chat home."""

    IDEA = {"id": "nsf-budget", "category": "Documents", "title": "Check an NSF budget", "teaser": "", "prompt": "Check the budget I attach."}

    def _config(self, home_ideas=None):
        cfg = SimpleNamespace(home_ideas=home_ideas, updated_at=None, updated_by=None)
        cfg.save = AsyncMock()
        return cfg

    async def _call(self, client, method, cfg, *, admin: bool, body=None):
        user = _make_user("someone")
        user.is_admin = admin
        cookies, headers = _auth("someone")
        with (
            patch("app.dependencies.decode_token", return_value={"sub": "someone", "type": "access"}),
            patch("app.dependencies.User") as MockUser,
            patch("app.routers.config.SystemConfig") as MockSC,
        ):
            MockUser.find_one = AsyncMock(return_value=user)
            MockSC.get_config = AsyncMock(return_value=cfg)
            if method == "get":
                return await client.get("/api/config/home-ideas", cookies=cookies, headers=headers)
            return await client.put("/api/config/home-ideas", json=body, cookies=cookies, headers=headers)

    @pytest.mark.asyncio
    async def test_reports_null_until_an_admin_edits_the_list(self, client):
        resp = await self._call(client, "get", self._config(None), admin=False)
        assert resp.status_code == 200
        assert resp.json() == {"ideas": None}

    @pytest.mark.asyncio
    async def test_any_signed_in_user_reads_the_edited_list(self, client):
        resp = await self._call(client, "get", self._config([self.IDEA, {"id": "broken"}]), admin=False)
        assert resp.status_code == 200
        # The row that no longer validates is left out; the rest still load.
        assert resp.json() == {"ideas": [self.IDEA]}

    @pytest.mark.asyncio
    async def test_requires_sign_in(self, client):
        resp = await client.get("/api/config/home-ideas")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_only_admins_save(self, client):
        cfg = self._config(None)
        resp = await self._call(client, "put", cfg, admin=False, body={"ideas": [self.IDEA]})
        assert resp.status_code == 403
        cfg.save.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_admin_saves_trimmed_ideas_and_an_empty_list(self, client):
        cfg = self._config(None)
        padded = {**self.IDEA, "title": "  Check an NSF budget  ", "prompt": "Check the budget I attach.\n"}
        resp = await self._call(client, "put", cfg, admin=True, body={"ideas": [padded]})
        assert resp.status_code == 200
        assert resp.json() == {"ideas": [self.IDEA]}
        assert cfg.home_ideas == [self.IDEA]
        assert cfg.updated_by == "someone"
        cfg.save.assert_awaited_once()

        resp = await self._call(client, "put", cfg, admin=True, body={"ideas": []})
        assert resp.json() == {"ideas": []}
        assert cfg.home_ideas == []

    @pytest.mark.asyncio
    async def test_saving_null_restores_the_built_in_list(self, client):
        cfg = self._config([self.IDEA])
        resp = await self._call(client, "put", cfg, admin=True, body={"ideas": None})
        assert resp.status_code == 200
        assert resp.json() == {"ideas": None}
        assert cfg.home_ideas is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("change", [
        {"title": "   "},
        {"prompt": ""},
        {"title": "x" * 61},
        {"category": "Gossip"},
        {"id": "has spaces"},
    ])
    async def test_refuses_an_incomplete_or_malformed_idea(self, client, change):
        cfg = self._config(None)
        resp = await self._call(client, "put", cfg, admin=True, body={"ideas": [{**self.IDEA, **change}]})
        assert resp.status_code == 422
        cfg.save.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_refuses_two_ideas_with_one_id(self, client):
        cfg = self._config(None)
        resp = await self._call(client, "put", cfg, admin=True, body={"ideas": [self.IDEA, self.IDEA]})
        assert resp.status_code == 422
        cfg.save.assert_not_awaited()
