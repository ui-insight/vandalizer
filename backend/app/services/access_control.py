from __future__ import annotations

import datetime
from types import SimpleNamespace
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from beanie import PydanticObjectId

if TYPE_CHECKING:
    from app.models.search_set import SearchSet
    from app.models.workflow import Workflow

from app.models.automation import Automation
from app.models.document import SmartDocument
from app.models.folder import SmartFolder
from app.models.knowledge import KnowledgeBase
from app.models.library import Library, LibraryFolder, LibraryItem, LibraryItemKind, LibraryScope
from app.models.project import Project, ProjectMembership
from app.models.team import Team, TeamMembership
from app.models.user import User
from app.models.verification import VerificationRequest, VerificationStatus, VerifiedItemMetadata

TEAM_MANAGE_ROLES = frozenset({"owner", "admin"})

# Verification statuses where a submission is still open for review. Reviewer
# access is granted only while the request sits in one of these — it ends once
# the request reaches a terminal state (approved items become reachable through
# the verified library instead; rejected ones go back to being private).
OPEN_VERIFICATION_STATUSES = frozenset(
    {
        VerificationStatus.SUBMITTED.value,
        VerificationStatus.IN_REVIEW.value,
        VerificationStatus.RETURNED.value,
    }
)


@dataclass(slots=True)
class TeamAccessContext:
    team_uuids: set[str] = field(default_factory=set)
    team_object_ids: set[str] = field(default_factory=set)
    roles_by_uuid: dict[str, str] = field(default_factory=dict)
    roles_by_object_id: dict[str, str] = field(default_factory=dict)
    # When the #1164 sharing rule began (team_visibility.get_cutoff). A
    # team-stamped item made before it stays visible to its whole team. None
    # (unknown, or a context built by hand) means no item counts as legacy.
    legacy_cutoff: datetime.datetime | None = None


def _has_team_membership(team_id: str | None, team_access: TeamAccessContext) -> bool:
    if not team_id:
        return False
    return team_id in team_access.team_uuids or team_id in team_access.team_object_ids


def _team_role(team_id: str | None, team_access: TeamAccessContext) -> str | None:
    if not team_id:
        return None
    return (
        team_access.roles_by_uuid.get(team_id)
        or team_access.roles_by_object_id.get(team_id)
    )


def _team_stamp_grants_view(item: object, team_access: TeamAccessContext | None) -> bool:
    """Whether an item's team stamp alone lets *team_access* view it.

    An owner or admin of the stamped team always may. A plain member may only
    when the item is legacy, i.e. made before the #1164 cutoff; a newer one
    must be shared to the team library first (``team_visibility``).
    """
    from app.services import team_visibility

    team_id = getattr(item, "team_id", None)
    if not team_id or team_access is None or not _has_team_membership(team_id, team_access):
        return False
    if _team_role(team_id, team_access) in TEAM_MANAGE_ROLES:
        return True
    return team_visibility.is_legacy(item, team_access.legacy_cutoff)


def _org_scope_allows(
    organization_ids: list[str] | None,
    user_org_ancestry: list[str] | None,
) -> bool:
    if not organization_ids:
        return True
    # None follows the get_user_org_ancestry contract: bypass org filtering
    # (admins/examiners, or a deployment with no orgs configured). An org-less
    # user in an org-enabled deployment gets [] and is denied.
    if user_org_ancestry is None:
        return True
    return bool(set(organization_ids) & set(user_org_ancestry))


async def _load_user_org_ancestry(
    user: User,
    user_org_ancestry: list[str] | None,
    organization_ids: list[str] | None,
) -> list[str] | None:
    if user_org_ancestry is not None or not organization_ids:
        return user_org_ancestry
    from app.services import organization_service

    return await organization_service.get_user_org_ancestry(user)


async def get_team_access_context(user: User) -> TeamAccessContext:
    memberships = await TeamMembership.find(
        TeamMembership.user_id == user.user_id
    ).to_list()
    if not memberships:
        return TeamAccessContext()

    team_ids = [m.team for m in memberships]
    teams = await Team.find({"_id": {"$in": team_ids}}).to_list()
    role_by_team_id = {m.team: m.role for m in memberships}

    roles_by_uuid: dict[str, str] = {}
    roles_by_object_id: dict[str, str] = {}
    for team in teams:
        if team.id is None:
            continue
        role = role_by_team_id.get(team.id)
        if role:
            roles_by_uuid[team.uuid] = role
            roles_by_object_id[str(team.id)] = role

    from app.services import team_visibility

    return TeamAccessContext(
        team_uuids=set(roles_by_uuid.keys()),
        team_object_ids=set(roles_by_object_id.keys()),
        roles_by_uuid=roles_by_uuid,
        roles_by_object_id=roles_by_object_id,
        # Only a member of some team can be let in by a team stamp, so a
        # person with no team never needs it.
        legacy_cutoff=await team_visibility.get_cutoff(),
    )


def can_view_team(team_id: str | None, team_access: TeamAccessContext) -> bool:
    return _has_team_membership(team_id, team_access)


def can_manage_team(team_id: str | None, team_access: TeamAccessContext) -> bool:
    return _team_role(team_id, team_access) in TEAM_MANAGE_ROLES


def can_view_folder(
    folder: SmartFolder,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if folder.team_id:
        return _has_team_membership(folder.team_id, team_access)
    return folder.user_id == user.user_id


def can_manage_folder(
    folder: SmartFolder,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if folder.team_id:
        if folder.is_shared_team_root:
            return _team_role(folder.team_id, team_access) in TEAM_MANAGE_ROLES
        if folder.created_by and folder.created_by == user.user_id:
            return _has_team_membership(folder.team_id, team_access)
        return _team_role(folder.team_id, team_access) in TEAM_MANAGE_ROLES
    return folder.user_id == user.user_id


def can_view_document(
    document: SmartDocument,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if document.user_id == user.user_id:
        return True
    return _has_team_membership(document.team_id, team_access)


def can_manage_document(
    document: SmartDocument,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if document.user_id == user.user_id:
        return True
    return bool(
        document.team_id
        and _team_role(document.team_id, team_access) in TEAM_MANAGE_ROLES
    )


async def find_folder_project(folder_uuid: str | None) -> Project | None:
    """Find the nearest project root without walking beyond malformed cycles."""
    ancestors: list[str] = []
    cursor = folder_uuid
    while isinstance(cursor, str) and cursor and cursor != "0" and cursor not in ancestors:
        folder = await SmartFolder.find_one({"uuid": cursor})
        if not folder:
            break
        ancestors.append(cursor)
        cursor = folder.parent_id
    if not ancestors:
        return None
    projects = await Project.find({"root_folder_uuid": {"$in": ancestors}}).to_list()
    return min(projects, key=lambda project: ancestors.index(project.root_folder_uuid)) if projects else None


async def project_root_folder_uuids(folder_uuids: list[str]) -> set[str]:
    """Which of these folders are a project's root folder."""
    if not folder_uuids:
        return set()
    projects = await Project.find({"root_folder_uuid": {"$in": folder_uuids}}).to_list()
    return {project.root_folder_uuid for project in projects}


async def _can_access_project_files(project: Project, user: User, access: TeamAccessContext, *, write: bool, allow_admin: bool) -> bool:
    if project.owner_user_id == user.user_id or (allow_admin and user.is_admin):
        return True
    if project.team_id and _has_team_membership(project.team_id, access):
        return True
    membership = await ProjectMembership.find_one({"project_uuid": project.uuid, "user_id": user.user_id})
    return bool(membership and membership.role in (("owner", "editor") if write else ("owner", "editor", "viewer")))


async def get_authorized_folder(
    folder_uuid: str,
    user: User,
    *,
    manage: bool = False,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
    contribute: bool = False,
) -> SmartFolder | None:
    folder = await SmartFolder.find_one(SmartFolder.uuid == folder_uuid)
    if not folder:
        return None

    access = team_access or await get_team_access_context(user)
    project = await find_folder_project(folder.uuid)
    if project:
        return folder if await _can_access_project_files(project, user, access, write=manage or contribute, allow_admin=allow_admin) else None
    allowed = (
        can_manage_folder(folder, user, access, allow_admin=allow_admin)
        if manage
        else can_view_folder(folder, user, access, allow_admin=allow_admin)
    )
    return folder if allowed else None


async def get_authorized_document(
    document_uuid: str,
    user: User,
    *,
    manage: bool = False,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> SmartDocument | None:
    document = await SmartDocument.find_one(SmartDocument.uuid == document_uuid)
    if not document:
        return None

    access = team_access or await get_team_access_context(user)
    project = await find_folder_project(document.folder)
    if project:
        return document if await _can_access_project_files(project, user, access, write=manage, allow_admin=allow_admin) else None
    allowed = (
        can_manage_document(document, user, access, allow_admin=allow_admin)
        if manage
        else can_view_document(document, user, access, allow_admin=allow_admin)
    )
    return document if allowed else None


# ---------------------------------------------------------------------------
# Library helpers
# ---------------------------------------------------------------------------


def can_view_library(
    library: Library,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if library.scope == LibraryScope.PERSONAL:
        return library.owner_user_id == user.user_id
    if library.scope == LibraryScope.TEAM:
        return _has_team_membership(str(library.team) if library.team else None, team_access)
    return True


def can_manage_library(
    library: Library,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if library.scope == LibraryScope.PERSONAL:
        return library.owner_user_id == user.user_id
    if library.scope == LibraryScope.TEAM:
        return _team_role(str(library.team) if library.team else None, team_access) in TEAM_MANAGE_ROLES
    return False


def can_contribute_library(
    library: Library,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    """Can the user add items to this library?

    Looser than ``can_manage_library``: any team member can contribute to a
    team library, while library-level operations (rename/delete) stay
    admin-only. Verified library still requires admin.
    """
    if user.is_admin:
        return True
    if library.scope == LibraryScope.PERSONAL:
        return library.owner_user_id == user.user_id
    if library.scope == LibraryScope.TEAM:
        return _has_team_membership(str(library.team) if library.team else None, team_access)
    return False


def can_view_library_folder(
    folder: LibraryFolder,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if folder.scope == LibraryScope.PERSONAL:
        return folder.owner_user_id == user.user_id
    if folder.scope == LibraryScope.TEAM:
        return _has_team_membership(str(folder.team) if folder.team else None, team_access)
    return True


def can_manage_library_folder(
    folder: LibraryFolder,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if folder.scope == LibraryScope.PERSONAL:
        return folder.owner_user_id == user.user_id
    if folder.scope == LibraryScope.TEAM:
        return (
            folder.owner_user_id == user.user_id
            or _team_role(str(folder.team) if folder.team else None, team_access) in TEAM_MANAGE_ROLES
        )
    return False


async def get_authorized_library(
    library_id: str,
    user: User,
    *,
    manage: bool = False,
    contribute: bool = False,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> Library | None:
    try:
        library = await Library.get(PydanticObjectId(library_id))
    except Exception:
        return None
    if not library:
        return None

    access = team_access or await get_team_access_context(user)
    if manage:
        allowed = can_manage_library(library, user, access, allow_admin=allow_admin)
    elif contribute:
        allowed = can_contribute_library(library, user, access, allow_admin=allow_admin)
    else:
        allowed = can_view_library(library, user, access, allow_admin=allow_admin)
    return library if allowed else None


async def get_authorized_library_folder(
    folder_uuid: str,
    user: User,
    *,
    manage: bool = False,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> LibraryFolder | None:
    folder = await LibraryFolder.find_one(LibraryFolder.uuid == folder_uuid)
    if not folder:
        return None

    access = team_access or await get_team_access_context(user)
    allowed = (
        can_manage_library_folder(folder, user, access, allow_admin=allow_admin)
        if manage
        else can_view_library_folder(folder, user, access, allow_admin=allow_admin)
    )
    return folder if allowed else None


async def _verified_library_item_visible(
    item: LibraryItem,
    user: User,
    *,
    user_org_ancestry: list[str] | None = None,
) -> bool:
    meta = await VerifiedItemMetadata.find_one(
        VerifiedItemMetadata.item_kind == item.kind.value,
        VerifiedItemMetadata.item_id == str(item.item_id),
    )
    org_ancestry = await _load_user_org_ancestry(
        user,
        user_org_ancestry,
        meta.organization_ids if meta else None,
    )
    return _org_scope_allows(meta.organization_ids if meta else None, org_ancestry)


async def _is_library_of_team(library: Library, team_id: str | None) -> bool:
    """Whether *library* is the team library of the team *team_id* names.

    Items carry their team as a uuid or an ObjectId string; a library carries
    the team's ObjectId.
    """
    if library.scope != LibraryScope.TEAM or not library.team or not team_id:
        return False
    if str(library.team) == team_id:
        return True
    team = await Team.get(library.team)
    return bool(team and team.uuid == team_id)


async def has_library_backed_object_access(
    item_kind: str,
    object_id: str,
    user: User,
    team_access: TeamAccessContext,
    *,
    manage: bool = False,
    user_org_ancestry: list[str] | None = None,
    allow_admin: bool = False,
    object_team_id: str | None = None,
) -> bool:
    """Whether a library entry for the object lets *user* in.

    Viewing follows the library: whoever can see a library can open what is
    filed in it. Managing does not. Any team member can file an item they can
    see into any team library they belong to, so an entry only counts toward
    manage when the library belongs to the item's own team
    (``object_team_id``). Otherwise the owner of one team could edit or delete
    another team's item by filing it in their own team's library (#1164).
    """
    if allow_admin and user.is_admin:
        return True

    try:
        object_oid = PydanticObjectId(object_id)
    except Exception:
        return False

    try:
        kind = LibraryItemKind(item_kind)
    except ValueError:
        return False

    library_items = await LibraryItem.find(
        LibraryItem.item_id == object_oid,
        LibraryItem.kind == kind,
    ).to_list()
    if not library_items:
        return False

    # A bookmark in someone's personal library records that they could open
    # the item once; it is not a grant. For a new team-stamped item, whether
    # a teammate may open it is decided by the team library (Share files it
    # there, unsharing removes it), so a bookmark taken while it was shared
    # must not outlive the unshare (#1164). Legacy items keep the old rule.
    personal_counts = True
    if object_team_id:
        from app.services import team_visibility

        stamped = SimpleNamespace(id=object_oid, team_id=object_team_id)
        personal_counts = team_visibility.is_legacy(stamped, await team_visibility.get_cutoff())

    for item in library_items:
        parent_libraries = await Library.find({"items": item.id}).to_list()
        for library in parent_libraries:
            if library.scope == LibraryScope.PERSONAL and not personal_counts:
                continue
            # A bookmark is not ownership: anyone who can see an item can
            # file it in their own library or in a team library they belong
            # to, which used to let them edit or delete it (#1164). Only the
            # library of the item's own team counts; its creator passes the
            # direct check instead.
            if manage and not await _is_library_of_team(library, object_team_id):
                continue
            allowed = (
                can_manage_library(library, user, team_access, allow_admin=allow_admin)
                if manage
                else can_view_library(library, user, team_access, allow_admin=allow_admin)
            )
            if not allowed:
                continue
            if library.scope == LibraryScope.VERIFIED and not await _verified_library_item_visible(
                item,
                user,
                user_org_ancestry=user_org_ancestry,
            ):
                continue
            return True

    return False


async def has_open_verification_review_access(
    item_kind: str,
    object_id: "PydanticObjectId | str | None",
    user: User,
) -> bool:
    """View access for examiners while an item's verification request is open.

    Reviewer eligibility for the verification queue is a *global* user flag
    (``User.is_examiner``), and the queue notifies every examiner org-wide — but
    item access is *team-scoped*. That mismatch meant an examiner outside the
    submitter's team was mailed a review request for an item they structurally
    could not open, and got "not found" on every cross-team submission.

    This closes the gap for exactly as long as the review is open, and grants
    view only — reviewers need to read and test-run a submission, never edit it.
    """
    if object_id is None or not (user.is_examiner or user.is_admin):
        return False

    try:
        object_oid = PydanticObjectId(object_id)
    except Exception:
        return False

    req = await VerificationRequest.find_one(
        {
            "item_kind": item_kind,
            "item_id": object_oid,
            "status": {"$in": sorted(OPEN_VERIFICATION_STATUSES)},
        }
    )
    return req is not None


async def get_authorized_library_item(
    item_id: str,
    user: User,
    *,
    manage: bool = False,
    user_org_ancestry: list[str] | None = None,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> LibraryItem | None:
    try:
        item = await LibraryItem.get(PydanticObjectId(item_id))
    except Exception:
        return None
    if not item:
        return None

    access = team_access or await get_team_access_context(user)
    parent_libraries = await Library.find({"items": item.id}).to_list()
    for library in parent_libraries:
        allowed = (
            can_manage_library(library, user, access, allow_admin=allow_admin)
            if manage
            else can_view_library(library, user, access, allow_admin=allow_admin)
        )
        if not allowed:
            continue
        if library.scope == LibraryScope.VERIFIED and not await _verified_library_item_visible(
            item,
            user,
            user_org_ancestry=user_org_ancestry,
        ):
            continue
        # A personal entry is a bookmark, not a grant (as in
        # has_library_backed_object_access): using it to open, copy or share
        # a workflow or extraction needs access to the object itself, so a
        # bookmark taken while an item was shared stops working when it is
        # unshared (#1164). Tidying one's own entry (notes, tags, folders,
        # ``manage``) is still allowed.
        if (
            library.scope == LibraryScope.PERSONAL and not manage
            and not await _personal_entry_object_viewable(item, user, access)
        ):
            continue
        return item
    return None


async def _personal_entry_object_viewable(item: LibraryItem, user: User, access: TeamAccessContext) -> bool:
    if item.kind == LibraryItemKind.WORKFLOW:
        return await get_authorized_workflow(str(item.item_id), user, team_access=access) is not None
    if item.kind == LibraryItemKind.SEARCH_SET:
        return await get_authorized_search_set_by_id(str(item.item_id), user) is not None
    return True  # knowledge bases keep their own sharing rule


# ---------------------------------------------------------------------------
# Workflow helpers
# ---------------------------------------------------------------------------


def can_view_workflow(
    workflow: "Workflow",
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    """Open and run: the creator, an owner/admin of its team, or any member
    of its team when the workflow is legacy (see ``team_visibility``).

    A newer workflow reaches its other teammates only once it is shared to the
    team library; ``get_authorized_workflow`` lets them in through that
    bookmark (``has_library_backed_object_access``). The team stamp alone used
    to be enough, so teammates could open a workflow never shared (#1164).
    """
    if allow_admin and user.is_admin:
        return True
    if workflow.user_id == user.user_id:
        return True
    return _team_stamp_grants_view(workflow, team_access)


def can_manage_workflow(
    workflow: "Workflow",
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if workflow.user_id == user.user_id:
        return True
    return bool(
        workflow.team_id
        and _team_role(workflow.team_id, team_access) in TEAM_MANAGE_ROLES
    )


async def get_authorized_workflow(
    workflow_id: str,
    user: User,
    *,
    manage: bool = False,
    validate: bool = False,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
    share_token: str | None = None,
) -> "Workflow | None":
    """Resolve *workflow_id* if *user* may access it at the requested level.

    ``manage`` gates edits to the workflow itself (steps, config, deletion).
    ``validate`` gates the validation artifacts hung off it — the plan, test
    inputs, expected outputs, and starting a validation run. Everyone who can
    manage can validate; additionally, an examiner may validate a workflow
    while its verification request is open, because reviewing a submission
    means grading it, and grading needs a plan and test data on the item.
    Reviewers still cannot change the workflow they are reviewing.
    """
    from app.models.workflow import Workflow
    from beanie import PydanticObjectId

    try:
        wf = await Workflow.get(PydanticObjectId(workflow_id))
    except Exception:
        return None
    if not wf:
        return None

    access = team_access or await get_team_access_context(user)
    allowed = (
        can_manage_workflow(wf, user, access, allow_admin=allow_admin)
        if (manage or validate)
        else can_view_workflow(wf, user, access, allow_admin=allow_admin)
    )
    if not allowed:
        allowed = await has_library_backed_object_access(
            "workflow",
            str(wf.id),
            user,
            access,
            manage=(manage or validate),
            allow_admin=allow_admin,
            object_team_id=wf.team_id,
        )
    if not allowed and not manage:
        allowed = await has_open_verification_review_access("workflow", wf.id, user)
    # A valid share token grants view-level access (run + poll status) only —
    # never manage rights. This lets share-link recipients run the workflow
    # against their own documents, mirroring the metadata-load path that
    # already honors the token. Editing still requires duplicating the workflow.
    if (
        not allowed
        and not manage
        and not validate
        and share_token
        and wf.share_token
        and share_token == wf.share_token
    ):
        allowed = True
    return wf if allowed else None


# ---------------------------------------------------------------------------
# Automation helpers
# ---------------------------------------------------------------------------


def can_view_automation(
    automation: Automation,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if automation.user_id == user.user_id:
        return True
    return bool(
        automation.shared_with_team
        and _has_team_membership(automation.team_id, team_access)
    )


def can_manage_automation(
    automation: Automation,
    user: User,
    team_access: TeamAccessContext,
    *,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if automation.user_id == user.user_id:
        return True
    return bool(
        automation.shared_with_team
        and _team_role(automation.team_id, team_access) in TEAM_MANAGE_ROLES
    )


async def get_authorized_automation(
    automation_id: str,
    user: User,
    *,
    manage: bool = False,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> Automation | None:
    from beanie import PydanticObjectId

    try:
        automation = await Automation.get(PydanticObjectId(automation_id))
    except Exception:
        return None
    if not automation:
        return None

    access = team_access or await get_team_access_context(user)
    allowed = (
        can_manage_automation(automation, user, access, allow_admin=allow_admin)
        if manage
        else can_view_automation(automation, user, access, allow_admin=allow_admin)
    )
    return automation if allowed else None


# ---------------------------------------------------------------------------
# Knowledge base helpers
# ---------------------------------------------------------------------------


def can_view_knowledge_base(
    knowledge_base: KnowledgeBase,
    user: User,
    team_access: TeamAccessContext,
    *,
    user_org_ancestry: list[str] | None = None,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if knowledge_base.user_id == user.user_id:
        return True
    if not _org_scope_allows(knowledge_base.organization_ids, user_org_ancestry):
        return False
    if knowledge_base.verified:
        return True
    return bool(
        knowledge_base.shared_with_team
        and _has_team_membership(knowledge_base.team_id, team_access)
    )


def can_manage_knowledge_base(
    knowledge_base: KnowledgeBase,
    user: User,
    team_access: TeamAccessContext,
    *,
    user_org_ancestry: list[str] | None = None,
    allow_admin: bool = False,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if knowledge_base.user_id == user.user_id:
        return True
    if not _org_scope_allows(knowledge_base.organization_ids, user_org_ancestry):
        return False
    # Examiners are the catalog-governance role: they curate verified KBs
    # (validate & improve, tags, org-visibility) even when they don't own them.
    # Mirrors can_view_knowledge_base's verified branch and the frontend's
    # `verified && isExaminerOrAdmin` manage gate. Scoped to verified only, so
    # examiners gain no manage rights over private/team KBs they don't own.
    if user.is_examiner and knowledge_base.verified:
        return True
    return bool(
        knowledge_base.shared_with_team
        and _team_role(knowledge_base.team_id, team_access) in TEAM_MANAGE_ROLES
    )


async def get_authorized_knowledge_base(
    knowledge_base_uuid: str,
    user: User,
    *,
    manage: bool = False,
    user_org_ancestry: list[str] | None = None,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> KnowledgeBase | None:
    kb = await KnowledgeBase.find_one(KnowledgeBase.uuid == knowledge_base_uuid)
    if not kb:
        return None

    access = team_access or await get_team_access_context(user)
    ancestry = await _load_user_org_ancestry(user, user_org_ancestry, kb.organization_ids)
    allowed = (
        can_manage_knowledge_base(
            kb,
            user,
            access,
            user_org_ancestry=ancestry,
            allow_admin=allow_admin,
        )
        if manage
        else can_view_knowledge_base(
            kb,
            user,
            access,
            user_org_ancestry=ancestry,
            allow_admin=allow_admin,
        )
    )
    if not allowed and not manage:
        allowed = await has_open_verification_review_access("knowledge_base", kb.id, user)
    return kb if allowed else None


async def get_authorized_knowledge_base_by_id(
    knowledge_base_id: str,
    user: User,
    *,
    manage: bool = False,
    user_org_ancestry: list[str] | None = None,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> KnowledgeBase | None:
    try:
        kb = await KnowledgeBase.get(PydanticObjectId(knowledge_base_id))
    except Exception:
        return None
    if not kb:
        return None

    access = team_access or await get_team_access_context(user)
    ancestry = await _load_user_org_ancestry(user, user_org_ancestry, kb.organization_ids)
    allowed = (
        can_manage_knowledge_base(
            kb,
            user,
            access,
            user_org_ancestry=ancestry,
            allow_admin=allow_admin,
        )
        if manage
        else can_view_knowledge_base(
            kb,
            user,
            access,
            user_org_ancestry=ancestry,
            allow_admin=allow_admin,
        )
    )
    if not allowed and not manage:
        allowed = await has_open_verification_review_access("knowledge_base", kb.id, user)
    return kb if allowed else None


# ---------------------------------------------------------------------------
# SearchSet helpers
# ---------------------------------------------------------------------------


def can_view_search_set(
    search_set: "SearchSet",
    user: User,
    *,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> bool:
    if allow_admin and user.is_admin:
        return True
    if search_set.user_id == user.user_id:
        return True
    if search_set.is_global:
        return True
    # Same rule as can_view_workflow: a newer item reaches plain members only
    # once it is shared to the team library (#1164).
    return _team_stamp_grants_view(search_set, team_access)


def can_manage_search_set(
    search_set: "SearchSet",
    user: User,
    *,
    allow_admin: bool = False,
    team_access: TeamAccessContext | None = None,
) -> bool:
    """Edit or delete: the creator, or an owner/admin of the item's team.

    Same rule as ``can_manage_workflow``. Team membership alone used to be
    enough, so any teammate could change or delete a Skill or extraction
    that its creator had never shared (#1164). Members can still open and
    run a teammate's item (``can_view_search_set``).
    """
    if allow_admin and user.is_admin:
        return True
    if search_set.user_id == user.user_id:
        return True
    return bool(
        search_set.team_id
        and team_access
        and _team_role(search_set.team_id, team_access) in TEAM_MANAGE_ROLES
    )


async def can_share_search_set_outside_team(search_set: "SearchSet", user: User) -> bool:
    """Whether *user* may make a link that opens the item to people outside
    its team: its creator, or an owner or admin of its team. Narrower than
    manage on purpose — a site admin or an ordinary team member should not be
    able to open someone else's work to everyone signed in."""
    if search_set.user_id == user.user_id:
        return True
    if not search_set.team_id:
        return False
    team_access = await get_team_access_context(user)
    return _team_role(search_set.team_id, team_access) in TEAM_MANAGE_ROLES


async def get_authorized_search_set(
    search_set_uuid: str,
    user: User,
    *,
    manage: bool = False,
    allow_admin: bool = False,
    allow_shared: bool = False,
) -> "SearchSet | None":
    """Resolve *search_set_uuid* if *user* may access it at the requested level.

    ``allow_shared`` also lets in someone who opened the item's share link.
    It is off unless a caller asks, and only the paths that read a Skill for
    chat ask: a link is for reading and using a Skill, so its holders must
    not pass the many other view-level checks (validation data, exports,
    filing in a library, submitting for verification). It never grants manage.
    """
    from app.models.search_set import SearchSet

    ss = await SearchSet.find_one(SearchSet.uuid == search_set_uuid)
    if not ss:
        return None

    team_access = await get_team_access_context(user)
    allowed = (
        can_manage_search_set(ss, user, allow_admin=allow_admin, team_access=team_access)
        if manage
        else can_view_search_set(ss, user, allow_admin=allow_admin, team_access=team_access)
    )
    if not allowed:
        allowed = await has_library_backed_object_access(
            "search_set",
            str(ss.id),
            user,
            team_access,
            manage=manage,
            allow_admin=allow_admin,
            object_team_id=ss.team_id,
        )
    if not allowed and not manage:
        allowed = await has_open_verification_review_access("search_set", ss.id, user)
    if not allowed and not manage and allow_shared and ss.set_type == "prompt":
        from app.services import skill_share_service

        allowed = await skill_share_service.is_recipient(ss.uuid, user.user_id)
    return ss if allowed else None


async def get_authorized_search_set_by_id(
    search_set_id: str,
    user: User,
    *,
    manage: bool = False,
    allow_admin: bool = False,
) -> "SearchSet | None":
    from app.models.search_set import SearchSet

    try:
        ss = await SearchSet.get(PydanticObjectId(search_set_id))
    except Exception:
        return None
    if not ss:
        return None

    team_access = await get_team_access_context(user)
    allowed = (
        can_manage_search_set(ss, user, allow_admin=allow_admin, team_access=team_access)
        if manage
        else can_view_search_set(ss, user, allow_admin=allow_admin, team_access=team_access)
    )
    if not allowed:
        allowed = await has_library_backed_object_access(
            "search_set",
            str(ss.id),
            user,
            team_access,
            manage=manage,
            allow_admin=allow_admin,
            object_team_id=ss.team_id,
        )
    if not allowed and not manage:
        allowed = await has_open_verification_review_access("search_set", ss.id, user)
    return ss if allowed else None


# Task settings in a workflow step that link a SearchSet (an extraction, or a
# saved Library prompt or formatter).
LINKED_SEARCH_SET_KEYS = ("search_set_uuid", "saved_prompt_uuid", "saved_formatter_uuid")


def linked_search_set_uuids(task_data: object) -> set[str]:
    """The extraction, prompt and formatter uuids one task's settings link."""
    data = task_data if isinstance(task_data, dict) else {}
    return {v for key in LINKED_SEARCH_SET_KEYS if isinstance(v := data.get(key), str) and v}


async def workflow_linked_search_set_uuids(workflow: "Workflow") -> set[str]:
    """Every SearchSet uuid the steps of *workflow* link."""
    from app.models.workflow import WorkflowStep, WorkflowStepTask

    if not workflow.steps:
        return set()
    steps = await WorkflowStep.find({"_id": {"$in": list(workflow.steps)}}).to_list()
    task_ids = [t for step in steps for t in (step.tasks or [])]
    if not task_ids:
        return set()
    linked: set[str] = set()
    for task in await WorkflowStepTask.find({"_id": {"$in": task_ids}}).to_list():
        linked |= linked_search_set_uuids(task.data)
    return linked


async def workflow_links_search_set(workflow: "Workflow", search_set_uuid: str) -> bool:
    """Whether a step of *workflow* links the SearchSet *search_set_uuid*."""
    return search_set_uuid in await workflow_linked_search_set_uuids(workflow)


def shared_link_allowed(key: str) -> bool:
    """Whether a step's *key* link may use a Skill's share link.

    Only the saved prompt: a Skill shared by link is usable wherever chat
    uses a Skill, and a step's prompt is that. ``get_authorized_search_set``
    still admits only prompt-type items through it, never an extraction or
    formatter.
    """
    return key == "saved_prompt_uuid"


async def linked_item_refused(
    search_set_uuid: str, user: User, workflow_id: str | None = None, *, allow_shared: bool = False,
) -> bool:
    """Whether a step's link to *search_set_uuid* must be refused for *user*.

    Only an item that exists and that *user* can't open (directly, or
    through *workflow_id* when given) is refused. A link to an item that no
    longer exists is not: a run falls back to the step's inline text, so
    saving or testing it reads nothing. Uuids are always generated by the
    server, so such a link can't later come to name someone else's item.
    """
    from app.models.search_set import SearchSet

    if await get_search_set_linked_by_workflow(
        search_set_uuid, user, workflow_id, allow_shared=allow_shared,
    ) is not None:
        return False
    return await SearchSet.find_one(SearchSet.uuid == search_set_uuid) is not None


async def get_search_set_linked_by_workflow(
    search_set_uuid: str,
    user: User,
    workflow_id: str | None,
    *,
    allow_shared: bool = False,
) -> "SearchSet | None":
    """View-only access to *search_set_uuid* for someone who can open a workflow linking it.

    A workflow shared to the team is a copy whose steps still name the
    sharer's own extraction, prompt or formatter. Its runs read that item
    directly, so anyone who may run the workflow must also be able to see
    and test what its steps use, or the editor and Test step fail on a
    workflow that runs (#1164). This never grants manage, and only for an
    item the workflow actually links.

    A step's link is only as good as its author's access: anyone can write
    any uuid into a step of their own workflow, so the item must be one the
    workflow's creator can open. Otherwise a workflow would be a key to
    every other team's extractions. (``workflow_service.ensure_linked_items_readable``
    also refuses such links when a step is saved.)

    ``allow_shared`` (pass it for a step's ``saved_prompt_uuid`` only, see
    ``shared_link_allowed``) also admits a Skill's share-link recipient, as
    chat's Skill tools do.
    """
    ss = await get_authorized_search_set(search_set_uuid, user, allow_admin=True, allow_shared=allow_shared)
    if ss is not None or not workflow_id:
        return ss
    wf = await get_authorized_workflow(workflow_id, user, allow_admin=True)
    if wf is None or wf.user_id == user.user_id:
        return None  # no workflow, or their own: their own access already said no
    if not await workflow_links_search_set(wf, search_set_uuid):
        return None
    owner = await User.find_one(User.user_id == wf.user_id)
    if owner is None:
        return None
    return await get_authorized_search_set(search_set_uuid, owner, allow_shared=allow_shared)
