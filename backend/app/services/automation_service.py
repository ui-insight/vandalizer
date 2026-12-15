"""Automation CRUD service."""

import datetime

from beanie import PydanticObjectId

from app.models.automation import Automation
from app.models.user import User
from app.services.access_control import get_authorized_automation


async def create_automation(
    name: str,
    user_id: str,
    description: str | None = None,
    trigger_type: str | None = None,
    trigger_config: dict | None = None,
    action_type: str | None = None,
    action_id: str | None = None,
    team_id: str | None = None,
    shared_with_team: bool = False,
    output_config: dict | None = None,
) -> Automation:
    auto = Automation(
        name=name,
        user_id=user_id,
        description=description,
        trigger_type=trigger_type or "folder_watch",
        trigger_config=trigger_config or {},
        action_type=action_type or "workflow",
        action_id=action_id,
        team_id=team_id,
        shared_with_team=shared_with_team,
        output_config=output_config or {},
    )
    await auto.insert()
    return auto


async def list_automations(
    user_id: str,
    team_id: str | None = None,
) -> list[Automation]:
    # Return user's own automations OR team-shared ones
    user_query: dict = {"user_id": user_id}

    if team_id:
        team_query: dict = {"shared_with_team": True, "team_id": team_id}
        return await Automation.find({"$or": [user_query, team_query]}).to_list()

    return await Automation.find(user_query).to_list()


async def get_automation(
    automation_id: str,
    user: User | None = None,
    *,
    manage: bool = False,
) -> Automation | None:
    if user is not None:
        return await get_authorized_automation(automation_id, user, manage=manage)
    return await Automation.get(PydanticObjectId(automation_id))


async def apply_automation_update(
    auto: Automation,
    name: str | None = None,
    description: str | None = None,
    enabled: bool | None = None,
    trigger_type: str | None = None,
    trigger_config: dict | None = None,
    action_type: str | None = None,
    action_id: str | None = None,
    shared_with_team: bool | None = None,
    output_config: dict | None = None,
    clear_action_id: bool = False,
) -> Automation:
    was_enabled = auto.enabled
    if name is not None:
        auto.name = name
    if description is not None:
        auto.description = description
    if enabled is not None:
        auto.enabled = enabled
    if trigger_type is not None:
        auto.trigger_type = trigger_type
    if trigger_config is not None:
        auto.trigger_config = trigger_config
    # A schedule switched on, switched to, or changed counts from now: a slot
    # missed while paused, or one computed from the old time, never fires.
    if auto.trigger_type == "schedule" and (
        (auto.enabled and not was_enabled) or trigger_type is not None or trigger_config is not None
    ):
        auto.schedule_armed_at = datetime.datetime.now(tz=datetime.timezone.utc)
    if action_type is not None:
        auto.action_type = action_type
    # None means "not supplied" for every other field here, so clearing the
    # link needs its own flag.
    if clear_action_id:
        auto.action_id = None
    elif action_id is not None:
        auto.action_id = action_id
    if shared_with_team is not None:
        auto.shared_with_team = shared_with_team
    if output_config is not None:
        auto.output_config = output_config
    auto.updated_at = datetime.datetime.now(tz=datetime.timezone.utc)
    await auto.save()
    return auto


TARGET_ACCESS_LOST_MESSAGE = (
    "This automation's owner can no longer open the {kind} it runs, so it was "
    "skipped. Share the {kind} with the owner again, or point the automation "
    "at one they can open."
)


async def owner_can_open_target(owner_user_id: str | None, action_type: str | None, action_id: str | None) -> bool:
    """Whether the automation's owner may still open the workflow or extraction it runs.

    The same rule as Run now and the API trigger
    (``routers.automations._authorize_target_for_owner``), for runs that
    start with no person attached: a schedule, a folder watch, a chain. An
    owner keeps their own items and their team's legacy ones; an item the
    owner lost access to (unshared, or they left its team) stops running
    (#1164).
    """
    from app.services.access_control import get_authorized_search_set, get_authorized_workflow

    if not owner_user_id or not action_id:
        return False
    owner = await User.find_one(User.user_id == owner_user_id)
    if owner is None:
        return False
    if action_type == "extraction":
        return await get_authorized_search_set(action_id, owner) is not None
    return await get_authorized_workflow(action_id, owner) is not None


def owner_can_open_target_sync(owner_user_id: str | None, action_type: str | None, action_id: str | None) -> bool:
    """``owner_can_open_target`` for the synchronous Celery worker."""
    async def _check() -> bool:
        from app.config import Settings
        from app.database import init_db

        await init_db(Settings(), skip_indexes=True)
        return await owner_can_open_target(owner_user_id, action_type, action_id)

    from app.tasks import run_task_async

    return bool(run_task_async(_check()))
