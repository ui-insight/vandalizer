"""Tests for app.services.access_control."""

import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from bson import ObjectId

from app.models.library import LibraryScope
from app.services.access_control import (
    TeamAccessContext,
    can_contribute_library,
    can_manage_automation,
    can_manage_document,
    can_manage_folder,
    can_manage_knowledge_base,
    can_manage_library,
    can_manage_library_folder,
    can_manage_search_set,
    can_manage_workflow,
    can_view_automation,
    can_view_document,
    can_view_folder,
    can_view_knowledge_base,
    can_view_library,
    can_view_library_folder,
    can_view_search_set,
    can_view_workflow,
    get_authorized_document,
    get_authorized_folder,
    get_authorized_search_set,
    get_authorized_workflow,
    get_team_access_context,
    has_open_verification_review_access,
)

# ---------------------------------------------------------------------------
# Helper factories
# ---------------------------------------------------------------------------


def _make_user(user_id="user1", is_admin=False, is_examiner=False):
    u = MagicMock()
    u.user_id = user_id
    u.is_admin = is_admin
    u.is_examiner = is_examiner
    return u


def _make_folder(user_id="user1", team_id=None, created_by=None, is_shared_team_root=False):
    f = MagicMock()
    f.user_id = user_id
    f.team_id = team_id
    f.created_by = created_by
    f.is_shared_team_root = is_shared_team_root
    f.uuid = "folder-uuid"
    return f


def _make_document(user_id="user1", team_id=None):
    d = MagicMock()
    d.user_id = user_id
    d.team_id = team_id
    d.uuid = "doc-uuid"
    return d


def _make_workflow(user_id="user1", team_id=None):
    w = MagicMock()
    w.user_id = user_id
    w.team_id = team_id
    return w


def _make_search_set(user_id="user1", is_global=False):
    ss = MagicMock()
    ss.user_id = user_id
    ss.is_global = is_global
    ss.uuid = "ss-uuid"
    return ss


def _make_automation(user_id="user1", team_id=None, shared_with_team=False):
    auto = MagicMock()
    auto.user_id = user_id
    auto.team_id = team_id
    auto.shared_with_team = shared_with_team
    return auto


def _make_knowledge_base(
    user_id="user1",
    team_id=None,
    shared_with_team=False,
    verified=False,
    organization_ids=None,
):
    kb = MagicMock()
    kb.user_id = user_id
    kb.team_id = team_id
    kb.shared_with_team = shared_with_team
    kb.verified = verified
    kb.organization_ids = organization_ids or []
    return kb


def _make_library(scope=LibraryScope.PERSONAL, owner_user_id="user1", team=None):
    lib = MagicMock()
    lib.scope = scope
    lib.owner_user_id = owner_user_id
    lib.team = team
    return lib


def _make_library_folder(
    scope=LibraryScope.PERSONAL,
    owner_user_id="user1",
    team=None,
):
    folder = MagicMock()
    folder.scope = scope
    folder.owner_user_id = owner_user_id
    folder.team = team
    folder.uuid = "library-folder-uuid"
    return folder


# Items made before the #1164 cutoff stay visible to their whole team; their
# ObjectId says when they were made (team_visibility).
CUTOFF = datetime.datetime(2026, 12, 1, tzinfo=datetime.timezone.utc)
LEGACY_ID = ObjectId.from_datetime(CUTOFF - datetime.timedelta(days=30))
NEW_ID = ObjectId.from_datetime(CUTOFF + datetime.timedelta(days=1))


def _team_access(team_uuids=None, roles=None, team_object_ids=None, object_roles=None):
    return TeamAccessContext(
        team_uuids=team_uuids or set(),
        team_object_ids=team_object_ids or set(),
        roles_by_uuid=roles or {},
        roles_by_object_id=object_roles or {},
        legacy_cutoff=CUTOFF,
    )


# ---------------------------------------------------------------------------
# TestCanViewFolder
# ---------------------------------------------------------------------------


class TestCanViewFolder:
    def test_owner_can_view_personal_folder(self):
        user = _make_user("owner1")
        folder = _make_folder("owner1", team_id=None)
        access = _team_access()
        assert can_view_folder(folder, user, access) is True

    def test_non_owner_cannot_view_personal_folder(self):
        user = _make_user("other")
        folder = _make_folder("owner1", team_id=None)
        access = _team_access()
        assert can_view_folder(folder, user, access) is False

    def test_team_member_can_view_team_folder(self):
        user = _make_user("member1")
        folder = _make_folder("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_view_folder(folder, user, access) is True

    def test_non_member_cannot_view_team_folder(self):
        user = _make_user("outsider")
        folder = _make_folder("owner1", team_id="team-abc")
        access = _team_access()  # no teams
        assert can_view_folder(folder, user, access) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        folder = _make_folder("someone_else", team_id="team-xyz")
        access = _team_access()  # not a member of team-xyz
        # Without allow_admin, admin cannot bypass
        assert can_view_folder(folder, user, access, allow_admin=False) is False
        # With allow_admin, admin bypasses
        assert can_view_folder(folder, user, access, allow_admin=True) is True


# ---------------------------------------------------------------------------
# TestCanManageFolder
# ---------------------------------------------------------------------------


class TestCanManageFolder:
    def test_owner_can_manage_personal_folder(self):
        user = _make_user("owner1")
        folder = _make_folder("owner1", team_id=None)
        access = _team_access()
        assert can_manage_folder(folder, user, access) is True

    def test_non_owner_cannot_manage_personal_folder(self):
        user = _make_user("other")
        folder = _make_folder("owner1", team_id=None)
        access = _team_access()
        assert can_manage_folder(folder, user, access) is False

    def test_team_admin_can_manage_team_folder(self):
        user = _make_user("admin-member")
        folder = _make_folder("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "admin"},
        )
        assert can_manage_folder(folder, user, access) is True

    def test_team_owner_can_manage_team_folder(self):
        user = _make_user("team-owner")
        folder = _make_folder("creator", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "owner"},
        )
        assert can_manage_folder(folder, user, access) is True

    def test_team_member_cannot_manage_team_folder(self):
        user = _make_user("member1")
        folder = _make_folder("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_folder(folder, user, access) is False

    def test_creator_can_manage_own_team_folder(self):
        user = _make_user("member1")
        folder = _make_folder(None, team_id="team-abc", created_by="member1")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_folder(folder, user, access) is True

    def test_creator_cannot_manage_shared_team_root(self):
        user = _make_user("member1")
        folder = _make_folder(
            None,
            team_id="team-abc",
            created_by="member1",
            is_shared_team_root=True,
        )
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_folder(folder, user, access) is False

    def test_non_creator_member_cannot_manage_team_folder(self):
        user = _make_user("member2")
        folder = _make_folder(None, team_id="team-abc", created_by="member1")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_folder(folder, user, access) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        folder = _make_folder("someone_else", team_id="team-xyz")
        access = _team_access()
        assert can_manage_folder(folder, user, access, allow_admin=False) is False
        assert can_manage_folder(folder, user, access, allow_admin=True) is True


# ---------------------------------------------------------------------------
# TestCanViewDocument
# ---------------------------------------------------------------------------


class TestCanViewDocument:
    def test_owner_can_view(self):
        user = _make_user("owner1")
        doc = _make_document("owner1")
        access = _team_access()
        assert can_view_document(doc, user, access) is True

    def test_team_member_can_view_team_doc(self):
        user = _make_user("member1")
        doc = _make_document("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_view_document(doc, user, access) is True

    def test_non_member_cannot_view_team_doc(self):
        user = _make_user("outsider")
        doc = _make_document("owner1", team_id="team-abc")
        access = _team_access()
        assert can_view_document(doc, user, access) is False

    def test_non_owner_cannot_view_personal_doc(self):
        user = _make_user("other")
        doc = _make_document("owner1", team_id=None)
        access = _team_access()
        assert can_view_document(doc, user, access) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        doc = _make_document("someone_else", team_id="team-xyz")
        access = _team_access()
        assert can_view_document(doc, user, access, allow_admin=False) is False
        assert can_view_document(doc, user, access, allow_admin=True) is True


# ---------------------------------------------------------------------------
# TestCanManageDocument
# ---------------------------------------------------------------------------


class TestCanManageDocument:
    def test_owner_can_manage(self):
        user = _make_user("owner1")
        doc = _make_document("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_document(doc, user, access) is True

    def test_team_admin_can_manage(self):
        user = _make_user("team-admin")
        doc = _make_document("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "admin"},
        )
        assert can_manage_document(doc, user, access) is True

    def test_team_member_cannot_manage(self):
        user = _make_user("member1")
        doc = _make_document("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_document(doc, user, access) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        doc = _make_document("someone_else", team_id="team-xyz")
        access = _team_access()
        assert can_manage_document(doc, user, access, allow_admin=False) is False
        assert can_manage_document(doc, user, access, allow_admin=True) is True


# ---------------------------------------------------------------------------
# TestCanViewWorkflow
# ---------------------------------------------------------------------------


class TestCanViewWorkflow:
    def test_owner_can_view(self):
        user = _make_user("owner1")
        wf = _make_workflow("owner1")
        access = _team_access()
        assert can_view_workflow(wf, user, access) is True

    def test_team_member_can_view_a_legacy_workflow(self):
        user = _make_user("member1")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = LEGACY_ID
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_view_workflow(wf, user, access) is True

    def test_team_member_cannot_view_a_newer_unshared_workflow(self):
        """#1164: the team stamp alone; sharing to the team library lets them in."""
        user = _make_user("member1")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = NEW_ID
        access = _team_access(team_uuids={"team-abc"}, roles={"team-abc": "member"})
        assert can_view_workflow(wf, user, access) is False
        admin = _team_access(team_uuids={"team-abc"}, roles={"team-abc": "admin"})
        assert can_view_workflow(wf, user, admin) is True

    def test_non_member_cannot_view(self):
        user = _make_user("outsider")
        wf = _make_workflow("owner1", team_id="team-abc")
        access = _team_access()
        assert can_view_workflow(wf, user, access) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        wf = _make_workflow("someone_else", team_id="team-xyz")
        access = _team_access()
        assert can_view_workflow(wf, user, access, allow_admin=False) is False
        assert can_view_workflow(wf, user, access, allow_admin=True) is True

    def test_team_object_id_membership_allows_view(self):
        user = _make_user("member1")
        wf = _make_workflow("owner1", team_id="team-obj-1")
        wf.id = LEGACY_ID
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "member"},
        )
        assert can_view_workflow(wf, user, access) is True


# ---------------------------------------------------------------------------
# TestCanManageWorkflow
# ---------------------------------------------------------------------------


class TestCanManageWorkflow:
    def test_owner_can_manage(self):
        user = _make_user("owner1")
        wf = _make_workflow("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_workflow(wf, user, access) is True

    def test_team_admin_can_manage(self):
        user = _make_user("team-admin")
        wf = _make_workflow("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "admin"},
        )
        assert can_manage_workflow(wf, user, access) is True

    def test_team_member_cannot_manage(self):
        user = _make_user("member1")
        wf = _make_workflow("owner1", team_id="team-abc")
        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )
        assert can_manage_workflow(wf, user, access) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        wf = _make_workflow("someone_else", team_id="team-xyz")
        access = _team_access()
        assert can_manage_workflow(wf, user, access, allow_admin=False) is False
        assert can_manage_workflow(wf, user, access, allow_admin=True) is True

    def test_team_object_id_admin_role_allows_manage(self):
        user = _make_user("team-admin")
        wf = _make_workflow("owner1", team_id="team-obj-1")
        wf.id = LEGACY_ID
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "admin"},
        )
        assert can_manage_workflow(wf, user, access) is True


# ---------------------------------------------------------------------------
# TestAutomationAccess
# ---------------------------------------------------------------------------


class TestAutomationAccess:
    def test_owner_can_view_and_manage(self):
        user = _make_user("owner1")
        auto = _make_automation(user_id="owner1")
        access = _team_access()
        assert can_view_automation(auto, user, access) is True
        assert can_manage_automation(auto, user, access) is True

    def test_team_member_can_view_shared_automation(self):
        user = _make_user("member1")
        auto = _make_automation(
            user_id="owner1",
            team_id="team-obj-1",
            shared_with_team=True,
        )
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "member"},
        )
        assert can_view_automation(auto, user, access) is True
        assert can_manage_automation(auto, user, access) is False

    def test_team_admin_can_manage_shared_automation(self):
        user = _make_user("admin1")
        auto = _make_automation(
            user_id="owner1",
            team_id="team-obj-1",
            shared_with_team=True,
        )
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "admin"},
        )
        assert can_manage_automation(auto, user, access) is True


# ---------------------------------------------------------------------------
# TestKnowledgeBaseAccess
# ---------------------------------------------------------------------------


class TestKnowledgeBaseAccess:
    def test_owner_can_view_and_manage(self):
        user = _make_user("owner1")
        kb = _make_knowledge_base(user_id="owner1")
        access = _team_access()
        assert can_view_knowledge_base(kb, user, access) is True
        assert can_manage_knowledge_base(kb, user, access) is True

    def test_verified_kb_requires_org_visibility_when_scoped(self):
        user = _make_user("viewer")
        kb = _make_knowledge_base(
            user_id="owner1",
            verified=True,
            organization_ids=["org-a"],
        )
        access = _team_access()
        assert can_view_knowledge_base(
            kb,
            user,
            access,
            user_org_ancestry=["org-a", "org-b"],
        ) is True
        assert can_view_knowledge_base(
            kb,
            user,
            access,
            user_org_ancestry=["org-b"],
        ) is False

    def test_none_ancestry_bypasses_org_scope(self):
        # None follows the get_user_org_ancestry contract: bypass filtering
        # (admins/examiners, or a deployment with no orgs configured). A
        # catalog item they can see must also be viewable/adoptable.
        user = _make_user("examiner1", is_examiner=True)
        kb = _make_knowledge_base(
            user_id="owner1",
            verified=True,
            organization_ids=["org-a"],
        )
        access = _team_access()
        assert can_view_knowledge_base(
            kb, user, access, user_org_ancestry=None,
        ) is True
        assert can_manage_knowledge_base(
            kb, user, access, user_org_ancestry=None,
        ) is True

    def test_empty_ancestry_still_denies_org_scoped_kb(self):
        # [] means "org-less user in an org-enabled deployment" — org-scoped
        # items stay hidden, unlike the None bypass.
        user = _make_user("viewer")
        kb = _make_knowledge_base(
            user_id="owner1",
            verified=True,
            organization_ids=["org-a"],
        )
        access = _team_access()
        assert can_view_knowledge_base(
            kb, user, access, user_org_ancestry=[],
        ) is False

    def test_team_admin_can_manage_shared_kb(self):
        user = _make_user("team-admin")
        kb = _make_knowledge_base(
            user_id="owner1",
            team_id="team-obj-1",
            shared_with_team=True,
        )
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "admin"},
        )
        assert can_manage_knowledge_base(kb, user, access) is True

    def test_examiner_can_manage_verified_kb_they_do_not_own(self):
        # Examiners are the catalog-governance role: they curate verified KBs
        # (validate & improve, tags, org-visibility) even when not the owner.
        user = _make_user("examiner1", is_examiner=True)
        kb = _make_knowledge_base(user_id="owner1", verified=True)
        access = _team_access()
        assert can_manage_knowledge_base(kb, user, access) is True

    def test_examiner_cannot_manage_unverified_kb_they_do_not_own(self):
        # The examiner branch is scoped to verified KBs — no new power over
        # someone else's private/unverified KB.
        user = _make_user("examiner1", is_examiner=True)
        kb = _make_knowledge_base(user_id="owner1", verified=False)
        access = _team_access()
        assert can_manage_knowledge_base(kb, user, access) is False

    def test_examiner_manage_on_verified_kb_respects_org_scope(self):
        # Org-scoped verified KBs stay gated by the user's org ancestry, same
        # as the view path.
        user = _make_user("examiner1", is_examiner=True)
        kb = _make_knowledge_base(
            user_id="owner1",
            verified=True,
            organization_ids=["org-a"],
        )
        access = _team_access()
        assert can_manage_knowledge_base(
            kb, user, access, user_org_ancestry=["org-a"],
        ) is True
        assert can_manage_knowledge_base(
            kb, user, access, user_org_ancestry=["org-b"],
        ) is False


# ---------------------------------------------------------------------------
# TestLibraryAccess
# ---------------------------------------------------------------------------


class TestLibraryAccess:
    def test_owner_can_view_and_manage_personal_library(self):
        user = _make_user("owner1")
        lib = _make_library(owner_user_id="owner1")
        access = _team_access()
        assert can_view_library(lib, user, access) is True
        assert can_manage_library(lib, user, access) is True

    def test_team_member_can_view_but_not_manage_team_library(self):
        user = _make_user("member1")
        lib = _make_library(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "member"},
        )
        assert can_view_library(lib, user, access) is True
        assert can_manage_library(lib, user, access) is False

    def test_team_admin_can_manage_team_library(self):
        user = _make_user("admin1")
        lib = _make_library(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "admin"},
        )
        assert can_manage_library(lib, user, access) is True

    def test_any_authenticated_user_can_view_verified_library(self):
        user = _make_user("viewer")
        lib = _make_library(scope=LibraryScope.VERIFIED, owner_user_id="system")
        access = _team_access()
        assert can_view_library(lib, user, access) is True
        assert can_manage_library(lib, user, access) is False


class TestCanContributeLibrary:
    def test_owner_can_contribute_to_personal_library(self):
        user = _make_user("owner1")
        lib = _make_library(owner_user_id="owner1")
        access = _team_access()
        assert can_contribute_library(lib, user, access) is True

    def test_non_owner_cannot_contribute_to_personal_library(self):
        user = _make_user("other")
        lib = _make_library(owner_user_id="owner1")
        access = _team_access()
        assert can_contribute_library(lib, user, access) is False

    def test_team_member_can_contribute_to_team_library(self):
        user = _make_user("member1")
        lib = _make_library(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "member"},
        )
        assert can_contribute_library(lib, user, access) is True

    def test_team_admin_can_contribute_to_team_library(self):
        user = _make_user("admin1")
        lib = _make_library(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "admin"},
        )
        assert can_contribute_library(lib, user, access) is True

    def test_non_member_cannot_contribute_to_team_library(self):
        user = _make_user("outsider")
        lib = _make_library(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access()
        assert can_contribute_library(lib, user, access) is False

    def test_non_admin_cannot_contribute_to_verified_library(self):
        user = _make_user("viewer")
        lib = _make_library(scope=LibraryScope.VERIFIED, owner_user_id="system")
        access = _team_access()
        assert can_contribute_library(lib, user, access) is False

    def test_admin_can_contribute_to_verified_library(self):
        user = _make_user("admin", is_admin=True)
        lib = _make_library(scope=LibraryScope.VERIFIED, owner_user_id="system")
        access = _team_access()
        assert can_contribute_library(lib, user, access) is True


class TestLibraryFolderAccess:
    def test_owner_can_manage_personal_library_folder(self):
        user = _make_user("owner1")
        folder = _make_library_folder(owner_user_id="owner1")
        access = _team_access()
        assert can_view_library_folder(folder, user, access) is True
        assert can_manage_library_folder(folder, user, access) is True

    def test_team_member_can_view_team_library_folder(self):
        user = _make_user("member1")
        folder = _make_library_folder(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "member"},
        )
        assert can_view_library_folder(folder, user, access) is True
        assert can_manage_library_folder(folder, user, access) is False

    def test_team_admin_can_manage_team_library_folder(self):
        user = _make_user("admin1")
        folder = _make_library_folder(scope=LibraryScope.TEAM, owner_user_id="owner1", team="team-obj-1")
        access = _team_access(
            team_object_ids={"team-obj-1"},
            object_roles={"team-obj-1": "admin"},
        )
        assert can_manage_library_folder(folder, user, access) is True


# ---------------------------------------------------------------------------
# TestCanViewSearchSet
# ---------------------------------------------------------------------------


class TestCanViewSearchSet:
    def test_owner_can_view(self):
        user = _make_user("owner1")
        ss = _make_search_set("owner1")
        assert can_view_search_set(ss, user) is True

    def test_global_set_viewable_by_anyone(self):
        user = _make_user("random-user")
        ss = _make_search_set("owner1", is_global=True)
        assert can_view_search_set(ss, user) is True

    def test_non_owner_cannot_view_non_global(self):
        user = _make_user("other")
        ss = _make_search_set("owner1", is_global=False)
        assert can_view_search_set(ss, user) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        ss = _make_search_set("someone_else", is_global=False)
        assert can_view_search_set(ss, user, allow_admin=False) is False
        assert can_view_search_set(ss, user, allow_admin=True) is True


# ---------------------------------------------------------------------------
# TestCanManageSearchSet
# ---------------------------------------------------------------------------


class TestCanManageSearchSet:
    def test_owner_can_manage(self):
        user = _make_user("owner1")
        ss = _make_search_set("owner1")
        assert can_manage_search_set(ss, user) is True

    def test_non_owner_cannot_manage_even_global(self):
        user = _make_user("other")
        ss = _make_search_set("owner1", is_global=True)
        assert can_manage_search_set(ss, user) is False

    def test_admin_bypass(self):
        user = _make_user("admin1", is_admin=True)
        ss = _make_search_set("someone_else", is_global=True)
        assert can_manage_search_set(ss, user, allow_admin=False) is False
        assert can_manage_search_set(ss, user, allow_admin=True) is True

    def test_a_team_member_cannot_manage_a_teammates_item(self):
        """#1164: membership alone let any teammate edit or delete an unshared Skill."""
        user = _make_user("member")
        ss = _make_search_set("owner1")
        ss.team_id = "team-1"
        member = _team_access(team_uuids={"team-1"}, roles={"team-1": "member"})
        assert can_manage_search_set(ss, user, team_access=member) is False
        # ...nor, since the second half of #1164, open it until it is shared,
        # unless it is a legacy item.
        ss.id = NEW_ID
        assert can_view_search_set(ss, user, team_access=member) is False
        ss.id = LEGACY_ID
        assert can_view_search_set(ss, user, team_access=member) is True

    @pytest.mark.parametrize("role", ["owner", "admin"])
    def test_a_team_owner_or_admin_can_manage_it(self, role):
        user = _make_user("lead")
        ss = _make_search_set("owner1")
        ss.team_id = "team-1"
        assert can_manage_search_set(
            ss, user, team_access=_team_access(team_uuids={"team-1"}, roles={"team-1": role}),
        ) is True
        # Older items are stamped with the team's database id instead of its uuid.
        ss.team_id = "64b000000000000000000001"
        assert can_manage_search_set(
            ss, user,
            team_access=_team_access(team_object_ids={ss.team_id}, object_roles={ss.team_id: role}),
        ) is True

    def test_an_admin_of_another_team_cannot_manage_it(self):
        user = _make_user("elsewhere")
        ss = _make_search_set("owner1")
        ss.team_id = "team-1"
        assert can_manage_search_set(
            ss, user, team_access=_team_access(team_uuids={"team-2"}, roles={"team-2": "admin"}),
        ) is False

    def test_an_item_with_no_team_is_its_creators_alone(self):
        user = _make_user("lead")
        ss = _make_search_set("owner1")
        ss.team_id = None
        assert can_manage_search_set(
            ss, user, team_access=_team_access(team_uuids={"team-1"}, roles={"team-1": "owner"}),
        ) is False


# ---------------------------------------------------------------------------
# TestGetTeamAccessContext
# ---------------------------------------------------------------------------


class TestGetTeamAccessContext:
    async def test_user_with_no_teams(self):
        user = _make_user("lonely")

        mock_find = MagicMock()
        mock_find.to_list = AsyncMock(return_value=[])

        with patch(
            "app.services.access_control.TeamMembership"
        ) as MockTM:
            MockTM.find.return_value = mock_find
            MockTM.user_id = "user_id"  # attribute used in query expression

            result = await get_team_access_context(user)

        assert result.team_uuids == set()
        assert result.roles_by_uuid == {}

    async def test_user_with_one_team(self):
        user = _make_user("member1")

        membership = MagicMock()
        membership.team = "team-obj-id-1"
        membership.role = "member"

        team = MagicMock()
        team.id = "team-obj-id-1"
        team.uuid = "team-uuid-1"

        mock_membership_find = MagicMock()
        mock_membership_find.to_list = AsyncMock(return_value=[membership])

        mock_team_find = MagicMock()
        mock_team_find.to_list = AsyncMock(return_value=[team])

        with (
            patch("app.services.access_control.TeamMembership") as MockTM,
            patch("app.services.access_control.Team") as MockTeam,
        ):
            MockTM.find.return_value = mock_membership_find
            MockTM.user_id = "user_id"
            MockTeam.find.return_value = mock_team_find

            result = await get_team_access_context(user)

        assert result.team_uuids == {"team-uuid-1"}
        assert result.team_object_ids == {"team-obj-id-1"}
        assert result.roles_by_uuid == {"team-uuid-1": "member"}
        assert result.roles_by_object_id == {"team-obj-id-1": "member"}

    async def test_user_with_multiple_teams(self):
        user = _make_user("busy-user")

        m1 = MagicMock()
        m1.team = "team-obj-id-1"
        m1.role = "owner"

        m2 = MagicMock()
        m2.team = "team-obj-id-2"
        m2.role = "member"

        m3 = MagicMock()
        m3.team = "team-obj-id-3"
        m3.role = "admin"

        t1 = MagicMock()
        t1.id = "team-obj-id-1"
        t1.uuid = "team-uuid-1"

        t2 = MagicMock()
        t2.id = "team-obj-id-2"
        t2.uuid = "team-uuid-2"

        t3 = MagicMock()
        t3.id = "team-obj-id-3"
        t3.uuid = "team-uuid-3"

        mock_membership_find = MagicMock()
        mock_membership_find.to_list = AsyncMock(return_value=[m1, m2, m3])

        mock_team_find = MagicMock()
        mock_team_find.to_list = AsyncMock(return_value=[t1, t2, t3])

        with (
            patch("app.services.access_control.TeamMembership") as MockTM,
            patch("app.services.access_control.Team") as MockTeam,
        ):
            MockTM.find.return_value = mock_membership_find
            MockTM.user_id = "user_id"
            MockTeam.find.return_value = mock_team_find

            result = await get_team_access_context(user)

        assert result.team_uuids == {"team-uuid-1", "team-uuid-2", "team-uuid-3"}
        assert result.team_object_ids == {"team-obj-id-1", "team-obj-id-2", "team-obj-id-3"}
        assert result.roles_by_uuid == {
            "team-uuid-1": "owner",
            "team-uuid-2": "member",
            "team-uuid-3": "admin",
        }
        assert result.roles_by_object_id == {
            "team-obj-id-1": "owner",
            "team-obj-id-2": "member",
            "team-obj-id-3": "admin",
        }


# ---------------------------------------------------------------------------
# TestGetAuthorizedFolder
# ---------------------------------------------------------------------------


class TestGetAuthorizedFolder:
    @pytest.fixture(autouse=True)
    def no_project_scope(self):
        with patch("app.services.access_control.find_folder_project", new=AsyncMock(return_value=None)):
            yield

    async def test_not_found_returns_none(self):
        user = _make_user("user1")

        with patch(
            "app.services.access_control.SmartFolder"
        ) as MockFolder:
            MockFolder.find_one = AsyncMock(return_value=None)
            MockFolder.uuid = "uuid"

            result = await get_authorized_folder("missing-uuid", user)

        assert result is None

    async def test_unauthorized_returns_none(self):
        user = _make_user("outsider")
        folder = _make_folder("owner1", team_id="team-abc")

        access = _team_access()  # no team membership

        with patch(
            "app.services.access_control.SmartFolder"
        ) as MockFolder:
            MockFolder.find_one = AsyncMock(return_value=folder)
            MockFolder.uuid = "uuid"

            result = await get_authorized_folder(
                "folder-uuid", user, team_access=access
            )

        assert result is None

    async def test_authorized_returns_folder(self):
        user = _make_user("owner1")
        folder = _make_folder("owner1", team_id=None)

        access = _team_access()

        with patch(
            "app.services.access_control.SmartFolder"
        ) as MockFolder:
            MockFolder.find_one = AsyncMock(return_value=folder)
            MockFolder.uuid = "uuid"

            result = await get_authorized_folder(
                "folder-uuid", user, team_access=access
            )

        assert result is folder

    async def test_manage_mode_checks_manage_permission(self):
        """A team member can view but not manage; manage=True should deny."""
        user = _make_user("member1")
        folder = _make_folder("owner1", team_id="team-abc")

        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )

        with patch(
            "app.services.access_control.SmartFolder"
        ) as MockFolder:
            MockFolder.find_one = AsyncMock(return_value=folder)
            MockFolder.uuid = "uuid"

            # View should succeed
            result_view = await get_authorized_folder(
                "folder-uuid", user, team_access=access
            )
            assert result_view is folder

            # Manage should fail (member role)
            result_manage = await get_authorized_folder(
                "folder-uuid", user, manage=True, team_access=access
            )
            assert result_manage is None


# ---------------------------------------------------------------------------
# TestGetAuthorizedDocument
# ---------------------------------------------------------------------------


class TestGetAuthorizedDocument:
    async def test_not_found_returns_none(self):
        user = _make_user("user1")

        with patch(
            "app.services.access_control.SmartDocument"
        ) as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=None)
            MockDoc.uuid = "uuid"

            result = await get_authorized_document("missing-uuid", user)

        assert result is None

    async def test_unauthorized_returns_none(self):
        user = _make_user("outsider")
        doc = _make_document("owner1", team_id="team-abc")

        access = _team_access()

        with patch(
            "app.services.access_control.SmartDocument"
        ) as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=doc)
            MockDoc.uuid = "uuid"

            result = await get_authorized_document(
                "doc-uuid", user, team_access=access
            )

        assert result is None

    async def test_authorized_returns_document(self):
        user = _make_user("owner1")
        doc = _make_document("owner1")

        access = _team_access()

        with patch(
            "app.services.access_control.SmartDocument"
        ) as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=doc)
            MockDoc.uuid = "uuid"

            result = await get_authorized_document(
                "doc-uuid", user, team_access=access
            )

        assert result is doc

    async def test_manage_mode_checks_manage_permission(self):
        """A team member can view but not manage a team document."""
        user = _make_user("member1")
        doc = _make_document("owner1", team_id="team-abc")

        access = _team_access(
            team_uuids={"team-abc"},
            roles={"team-abc": "member"},
        )

        with patch(
            "app.services.access_control.SmartDocument"
        ) as MockDoc:
            MockDoc.find_one = AsyncMock(return_value=doc)
            MockDoc.uuid = "uuid"

            result_view = await get_authorized_document(
                "doc-uuid", user, team_access=access
            )
            assert result_view is doc

            result_manage = await get_authorized_document(
                "doc-uuid", user, manage=True, team_access=access
            )
            assert result_manage is None


# ---------------------------------------------------------------------------
# TestGetAuthorizedWorkflow
# ---------------------------------------------------------------------------


class TestGetAuthorizedWorkflow:
    async def test_not_found_returns_none(self):
        user = _make_user("user1")

        with patch(
            "app.services.access_control.get_team_access_context",
            new_callable=AsyncMock,
        ) as mock_ctx:
            mock_ctx.return_value = _team_access()

            with (
                patch(
                    "app.models.workflow.Workflow"
                ) as MockWF,
                patch(
                    "beanie.PydanticObjectId",
                    side_effect=lambda x: x,
                ),
            ):
                MockWF.get = AsyncMock(return_value=None)

                result = await get_authorized_workflow("nonexistent-id", user)

        assert result is None

    async def test_unauthorized_returns_none(self):
        user = _make_user("outsider")
        wf = _make_workflow("owner1", team_id="team-abc")

        access = _team_access()

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=access
            )

        assert result is None

    async def test_authorized_returns_workflow(self):
        user = _make_user("owner1")
        wf = _make_workflow("owner1", team_id=None)

        access = _team_access()

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=access
            )

        assert result is wf

    async def test_verified_library_access_can_authorize_workflow(self):
        user = _make_user("viewer")
        wf = _make_workflow("owner1", team_id=None)
        wf.id = "workflow-oid"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
            ) as mock_library_access,
        ):
            MockWF.get = AsyncMock(return_value=wf)
            mock_library_access.return_value = True

            result = await get_authorized_workflow("wf-id", user, team_access=_team_access())

        assert result is wf

    async def test_invalid_id_returns_none(self):
        """If PydanticObjectId raises, the function catches and returns None."""
        user = _make_user("user1")

        with (
            patch(
                "app.models.workflow.Workflow"
            ) as MockWF,
            patch(
                "beanie.PydanticObjectId",
                side_effect=Exception("invalid id"),
            ),
        ):
            MockWF.get = AsyncMock()

            result = await get_authorized_workflow("bad-id", user)

        assert result is None

    async def test_matching_share_token_grants_view_access(self):
        """An outsider with a token matching the workflow's grants view (run) access."""
        user = _make_user("outsider")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.share_token = "tok-abc"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access(), share_token="tok-abc"
            )

        assert result is wf

    async def test_wrong_share_token_returns_none(self):
        """A token that doesn't match the stored one grants nothing."""
        user = _make_user("outsider")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.share_token = "tok-abc"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access(), share_token="wrong-token"
            )

        assert result is None

    async def test_share_token_does_not_grant_manage(self):
        """A valid share token is view/run-only — it never grants manage rights."""
        user = _make_user("outsider")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.share_token = "tok-abc"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access(),
                share_token="tok-abc", manage=True,
            )

        assert result is None

    async def test_examiner_can_view_workflow_with_open_verification_request(self):
        """The cross-team reviewer case: examiner outside the submitter's team.

        Regression test for reviewers getting "Workflow not found" on every
        submission from a team they don't belong to.
        """
        user = _make_user("examiner1", is_examiner=True)
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = "workflow-oid"
        wf.share_token = None

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.services.access_control.has_open_verification_review_access",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_review_access,
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access()
            )

        assert result is wf
        mock_review_access.assert_awaited_once_with("workflow", "workflow-oid", user)

    async def test_verification_review_access_does_not_grant_manage(self):
        """Reviewers read and test-run a submission — they never edit it."""
        user = _make_user("examiner1", is_examiner=True)
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = "workflow-oid"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.services.access_control.has_open_verification_review_access",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_review_access,
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access(), manage=True
            )

        assert result is None
        mock_review_access.assert_not_awaited()

    async def test_examiner_can_validate_workflow_with_open_verification_request(self):
        """Reviewing a submission means grading it: an examiner may author the
        validation plan / test data and start validation runs on a workflow
        while its verification request is open.

        Regression test for "Workflow not found" on Generate Plan in the
        Validate tab of a submission the examiner had just opened and run.
        """
        user = _make_user("examiner1", is_examiner=True)
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = "workflow-oid"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.services.access_control.has_open_verification_review_access",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_review_access,
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access(), validate=True
            )

        assert result is wf
        mock_review_access.assert_awaited_once_with("workflow", "workflow-oid", user)

    async def test_validate_without_open_review_requires_manage(self):
        """``validate`` is manage-level for everyone else: a plain team member
        (view access only) cannot author validation artifacts."""
        user = _make_user("member1")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = LEGACY_ID  # made before the cutoff: team-visible by its stamp

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ) as mock_lib,
            patch(
                "app.services.access_control.has_open_verification_review_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            member = _team_access(team_uuids={"team-abc"}, roles={"team-abc": "member"})
            view = await get_authorized_workflow("wf-id", user, team_access=member)
            validate = await get_authorized_workflow(
                "wf-id", user, team_access=member, validate=True,
            )

        assert view is wf
        assert validate is None
        # The library-backed fallback was asked for manage-level access.
        assert mock_lib.await_args.kwargs["manage"] is True

    async def test_share_token_does_not_grant_validate(self):
        """A share link lets you run a workflow, not write its validation plan."""
        user = _make_user("outsider")
        wf = _make_workflow("owner1", team_id="team-abc")
        wf.id = "workflow-oid"
        wf.share_token = "tok-abc"

        with (
            patch("app.models.workflow.Workflow") as MockWF,
            patch("beanie.PydanticObjectId", side_effect=lambda x: x),
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.services.access_control.has_open_verification_review_access",
                new_callable=AsyncMock,
                return_value=False,
            ),
        ):
            MockWF.get = AsyncMock(return_value=wf)

            result = await get_authorized_workflow(
                "wf-id", user, team_access=_team_access(),
                share_token="tok-abc", validate=True,
            )

        assert result is None


# ---------------------------------------------------------------------------
# TestHasOpenVerificationReviewAccess
# ---------------------------------------------------------------------------


class TestHasOpenVerificationReviewAccess:
    def _patch_request(self, found):
        return patch(
            "app.services.access_control.VerificationRequest.find_one",
            new_callable=AsyncMock,
            return_value=found,
        )

    async def test_non_examiner_never_granted(self):
        """A plain user gains nothing, even while a request is open."""
        user = _make_user("outsider")

        with self._patch_request(MagicMock()) as mock_find:
            result = await has_open_verification_review_access(
                "workflow", "wf-oid", user
            )

        assert result is False
        mock_find.assert_not_awaited()  # short-circuits before touching the DB

    async def test_examiner_with_open_request_granted(self):
        user = _make_user("examiner1", is_examiner=True)

        with (
            patch(
                "app.services.access_control.PydanticObjectId",
                side_effect=lambda x: x,
            ),
            self._patch_request(MagicMock()),
        ):
            result = await has_open_verification_review_access(
                "workflow", "wf-oid", user
            )

        assert result is True

    async def test_admin_with_open_request_granted(self):
        """Admins are notified alongside examiners, so they get the same access."""
        user = _make_user("admin1", is_admin=True)

        with (
            patch(
                "app.services.access_control.PydanticObjectId",
                side_effect=lambda x: x,
            ),
            self._patch_request(MagicMock()),
        ):
            result = await has_open_verification_review_access(
                "workflow", "wf-oid", user
            )

        assert result is True

    async def test_examiner_without_open_request_denied(self):
        """No open request (or a terminal one) means no carve-out."""
        user = _make_user("examiner1", is_examiner=True)

        with (
            patch(
                "app.services.access_control.PydanticObjectId",
                side_effect=lambda x: x,
            ),
            self._patch_request(None),
        ):
            result = await has_open_verification_review_access(
                "workflow", "wf-oid", user
            )

        assert result is False

    async def test_query_is_scoped_to_kind_and_open_statuses(self):
        """Guard the predicate itself: right kind, right id, terminal excluded."""
        user = _make_user("examiner1", is_examiner=True)

        with (
            patch(
                "app.services.access_control.PydanticObjectId",
                side_effect=lambda x: x,
            ),
            self._patch_request(MagicMock()) as mock_find,
        ):
            await has_open_verification_review_access(
                "knowledge_base", "kb-oid", user
            )

        query = mock_find.await_args.args[0]
        assert query["item_kind"] == "knowledge_base"
        assert query["item_id"] == "kb-oid"
        statuses = set(query["status"]["$in"])
        assert statuses == {"submitted", "in_review", "returned"}
        assert "approved" not in statuses
        assert "rejected" not in statuses
        assert "draft" not in statuses

    async def test_invalid_object_id_returns_false(self):
        user = _make_user("examiner1", is_examiner=True)

        with (
            patch(
                "app.services.access_control.PydanticObjectId",
                side_effect=Exception("invalid id"),
            ),
            self._patch_request(MagicMock()) as mock_find,
        ):
            result = await has_open_verification_review_access(
                "workflow", "bad-id", user
            )

        assert result is False
        mock_find.assert_not_awaited()


# ---------------------------------------------------------------------------
# TestGetAuthorizedSearchSet
# ---------------------------------------------------------------------------


class TestGetAuthorizedSearchSet:
    async def test_not_found_returns_none(self):
        user = _make_user("user1")

        with patch(
            "app.models.search_set.SearchSet"
        ) as MockSS:
            MockSS.find_one = AsyncMock(return_value=None)
            MockSS.uuid = "uuid"

            result = await get_authorized_search_set("missing-uuid", user)

        assert result is None

    async def test_unauthorized_returns_none(self):
        user = _make_user("outsider")
        ss = _make_search_set("owner1", is_global=False)

        with (
            patch("app.models.search_set.SearchSet") as MockSS,
            patch(
                "app.services.access_control.get_team_access_context",
                new_callable=AsyncMock,
            ) as mock_ctx,
        ):
            mock_ctx.return_value = _team_access()
            MockSS.find_one = AsyncMock(return_value=ss)
            MockSS.uuid = "uuid"

            result = await get_authorized_search_set("ss-uuid", user)

        assert result is None

    async def test_authorized_returns_search_set(self):
        user = _make_user("owner1")
        ss = _make_search_set("owner1")

        with (
            patch("app.models.search_set.SearchSet") as MockSS,
            patch(
                "app.services.access_control.get_team_access_context",
                new_callable=AsyncMock,
            ) as mock_ctx,
        ):
            mock_ctx.return_value = _team_access()
            MockSS.find_one = AsyncMock(return_value=ss)
            MockSS.uuid = "uuid"

            result = await get_authorized_search_set("ss-uuid", user)

        assert result is ss

    async def test_global_search_set_viewable_by_non_owner(self):
        user = _make_user("random-user")
        ss = _make_search_set("owner1", is_global=True)

        with (
            patch("app.models.search_set.SearchSet") as MockSS,
            patch(
                "app.services.access_control.get_team_access_context",
                new_callable=AsyncMock,
            ) as mock_ctx,
        ):
            mock_ctx.return_value = _team_access()
            MockSS.find_one = AsyncMock(return_value=ss)
            MockSS.uuid = "uuid"

            result = await get_authorized_search_set("ss-uuid", user)

        assert result is ss

    async def test_global_search_set_not_manageable_by_non_owner(self):
        user = _make_user("random-user")
        ss = _make_search_set("owner1", is_global=True)

        with (
            patch("app.models.search_set.SearchSet") as MockSS,
            patch(
                "app.services.access_control.get_team_access_context",
                new_callable=AsyncMock,
            ) as mock_ctx,
        ):
            mock_ctx.return_value = _team_access()
            MockSS.find_one = AsyncMock(return_value=ss)
            MockSS.uuid = "uuid"

            result = await get_authorized_search_set(
                "ss-uuid", user, manage=True
            )

        assert result is None

    async def test_library_backed_access_can_authorize_search_set(self):
        user = _make_user("viewer")
        ss = _make_search_set("owner1", is_global=False)
        ss.id = "search-set-oid"

        with (
            patch("app.models.search_set.SearchSet") as MockSS,
            patch(
                "app.services.access_control.get_team_access_context",
                new_callable=AsyncMock,
            ) as mock_ctx,
            patch(
                "app.services.access_control.has_library_backed_object_access",
                new_callable=AsyncMock,
            ) as mock_library_access,
        ):
            mock_ctx.return_value = _team_access()
            MockSS.find_one = AsyncMock(return_value=ss)
            MockSS.uuid = "uuid"
            mock_library_access.return_value = True

            result = await get_authorized_search_set("ss-uuid", user)

        assert result is ss
