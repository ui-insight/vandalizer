"""Making a sample your own from chat: keep a copy, change it, say it works.

    INTEGRATION_MONGODB=1 uv run pytest tests/integration/test_sample_outcomes_mongodb.py
"""

import os
from types import SimpleNamespace

import pytest

from app.models.audit_log import AuditLog
from app.models.chat import ChatConversation
from app.models.library import Library, LibraryItem, LibraryItemKind, LibraryScope
from app.models.sample_outcome import SampleOutcome
from app.models.search_set import SearchSet, SearchSetItem
from app.models.team import Team, TeamMembership
from app.models.user import User
from app.models.workflow import Workflow
from app.services import chat_outcome_tools as tools
from app.services import library_service
from app.services import sample_outcome_service as svc
from app.services.catalog_provenance import provenance_for

pytestmark = [
    pytest.mark.skipif(not os.environ.get("INTEGRATION_MONGODB"), reason="Set INTEGRATION_MONGODB=1 to run MongoDB integration tests"),
    pytest.mark.asyncio(loop_scope="session"),
]


async def _setup():
    team = Team(uuid="team-osp", name="Sponsored Programs", owner_user_id="ra")
    await team.insert()
    rae = User(user_id="ra", email="ra@x.test", name="Rae RA", current_team=team.id)
    tam = User(user_id="tam", email="tam@x.test", name="Tam Teammate", current_team=team.id)
    sam = User(user_id="sam", email="sam@other.test", name="Sam Elsewhere")
    for user in (rae, tam, sam):
        await user.insert()
    for user_id in ("ra", "tam"):
        await TeamMembership(team=team.id, user_id=user_id, role="member").insert()
    sample = Workflow(name="Award setup", user_id="system", verified=True)
    await sample.insert()
    skill = SearchSet(title="Budget review", uuid="sample-skill", status="active", set_type="prompt",
                      user_id="system", verified=True, extraction_config={"when_to_use": "Reviewing a budget"})
    await skill.insert()
    await SearchSetItem(searchphrase="Check each cost line.", searchset="sample-skill", searchtype="prompt",
                        title="Budget review", user_id="system").insert()
    # Shared with everyone: what makes them samples anyone can use.
    catalog = await library_service.get_or_create_verified_library()
    for obj, kind in ((sample, LibraryItemKind.WORKFLOW), (skill, LibraryItemKind.SEARCH_SET)):
        row = LibraryItem(item_id=obj.id, kind=kind, added_by_user_id="system", verified=True)
        await row.insert()
        catalog.items.append(row.id)
    await catalog.save()
    return rae, tam, sam, team, sample, skill


async def _chat(user, uuid="own-chat"):
    conversation = ChatConversation(uuid=uuid, title="Award work", user_id=user.user_id)
    await conversation.insert()
    return conversation


def _ctx(conversation, user, turn=1):
    return SimpleNamespace(
        deps=SimpleNamespace(conversation=conversation, user=user, user_id=user.user_id, turn_marker=turn,
                             approved_confirmations=None, approval_mode="none", approval_waiting=0),
        tool_call_id=f"call-{turn}",
    )


async def _approve(tool, conversation, user, *args, **kwargs):
    """Preview on one turn, approve on the next: what the card's button does."""
    card = await tool(_ctx(conversation, user, 1), *args, **kwargs)
    assert card.get("needs_confirmation") is True, card
    return card, await tool(_ctx(conversation, user, 2), *args, confirmed=True, **kwargs)


async def test_a_sample_that_works_is_kept_as_a_team_copy_marked_by_the_office(mongo_client):
    rae, tam, sam, team, sample, _ = await _setup()
    conversation = await _chat(rae)

    card, saved = await _approve(tools.save_copy_to_library, conversation, rae, "workflow", str(sample.id),
                                 destination="team", works_for_them=True)
    assert card["approval_label"] == "Save copy"
    assert 'marked "Works for our office"' in card["preview"] and "not an examiner's review" in card["preview"]
    assert card["provenance"]["in_sample_library"] is True  # the card shows what is known about the sample
    # Nothing is copied until the card is approved.
    assert saved["status"] == "saved" and saved["destination"] == "team" and saved["works"] is True
    assert saved["team_name"] == "Sponsored Programs" and saved["copied_from"] == "Award setup"

    copy = await Workflow.get(saved["item_ref"])
    assert copy.id != sample.id and copy.verified is False and copy.user_id == "ra"
    assert copy.team_id == str(team.id)
    library = await Library.find_one({"scope": LibraryScope.TEAM.value, "team": team.id})
    row = await LibraryItem.find_one({"item_id": copy.id})
    assert row.id in library.items and row.cloned_from_id == sample.id
    # The original is untouched and still everyone's sample.
    assert (await Workflow.get(sample.id)).verified is True

    outcome = await SampleOutcome.find_one({"item_ref": saved["item_ref"]})
    assert (outcome.scope, outcome.team_id, outcome.works) == ("team", str(team.id), True)
    assert (outcome.sample_kind, outcome.sample_ref) == ("workflow", str(sample.id))
    assert outcome.conversation_uuid == "own-chat" and outcome.marked_by_name == "Rae RA"
    assert await AuditLog.find({"action": "sample.copy_saved", "resource_id": saved["item_ref"]}).count() == 1

    # A teammate sees the office's mark; the person who made it sees "You".
    theirs = await provenance_for("workflow", saved["item_ref"], tam)
    assert theirs["status"] == "works" and theirs["headline"] == "Works for our office"
    assert theirs["lines"][0] == 'A copy of the sample "Award setup".'
    assert theirs["lines"][1].startswith("Rae RA marked this copy as working for your office on ")
    assert (await provenance_for("workflow", saved["item_ref"], rae))["lines"][1].startswith("You marked")
    # Someone outside the team, or nobody in particular, is not shown it.
    for viewer in (sam, None):
        outside = await provenance_for("workflow", saved["item_ref"], viewer)
        assert outside["status"] == "working_copy"
        assert outside["lines"] == ['A copy of the sample "Award setup".', "It has not been tested on examples."]
    # The sample tells everyone a copy was kept, without saying whose.
    on_sample = await provenance_for("workflow", str(sample.id), sam)
    assert on_sample["kept_by"] == 1
    assert "One person or team saved their own copy and said it works for them." in on_sample["lines"]
    assert not any("Rae" in line or "Sponsored" in line for line in on_sample["lines"])

    # Asking again finds the copy instead of making another.
    again = await tools.save_copy_to_library(_ctx(conversation, rae, 3), "workflow", str(sample.id), destination="team")
    assert again["status"] == "already_saved" and again["item_ref"] == saved["item_ref"]
    assert await Workflow.find({"user_id": "ra"}).count() == 1


async def test_a_working_copy_is_revised_then_marked_and_then_shared(mongo_client):
    rae, tam, _, team, _, skill = await _setup()
    conversation = await _chat(rae)

    _, saved = await _approve(tools.save_copy_to_library, conversation, rae, "skill", "sample-skill")
    assert saved["status"] == "saved" and saved["destination"] == "mine" and saved["works"] is False
    copy_uuid = saved["item_ref"]
    assert copy_uuid != "sample-skill" and saved["item_kind"] == "skill"
    pill = await provenance_for("skill", copy_uuid, rae)
    assert pill["status"] == "working_copy" and pill["headline"] == "Working copy"

    # The shared original cannot be edited from chat; the copy can.
    refused = await tools.update_skill(_ctx(conversation, rae, 3), "sample-skill", instructions="Mine now.")
    assert "error" in refused and "save_copy_to_library" in refused["hint"]
    card, updated = await _approve(tools.update_skill, conversation, rae, copy_uuid,
                                   instructions="Check each cost line against the sponsor cap.", title="OSP budget review")
    assert card["approval_label"] == "Update Skill"
    assert card["skill_instructions"] == "Check each cost line against the sponsor cap."
    assert card["preview"] == 'Change the instructions, title of your Skill "Budget review (Copy)".'
    assert updated["status"] == "updated" and updated["changed"] == ["instructions", "title"]
    edited = await SearchSet.find_one({"uuid": copy_uuid})
    assert edited.title == "OSP budget review"
    assert edited.extraction_config["when_to_use"] == "Reviewing a budget"  # left as it was
    assert (await SearchSetItem.find_one({"searchset": copy_uuid})).searchphrase == "Check each cost line against the sponsor cap."
    assert (await SearchSetItem.find_one({"searchset": "sample-skill"})).searchphrase == "Check each cost line."
    assert await AuditLog.find({"action": "skill.updated_in_chat", "resource_id": copy_uuid}).count() == 1
    same = await tools.update_skill(_ctx(conversation, rae, 5), copy_uuid, title="OSP budget review")
    assert same["status"] == "unchanged"

    # A sample is not theirs to mark; their copy is, once they approve.
    assert "error" in await tools.mark_copy_as_working(_ctx(conversation, rae, 5), "skill", "sample-skill")
    card, marked = await _approve(tools.mark_copy_as_working, conversation, rae, "skill", copy_uuid)
    assert '"Works for me"' in card["preview"]
    assert marked["status"] == "marked" and marked["works"] is True and marked["name"] == "OSP budget review"
    pill = await provenance_for("skill", copy_uuid, rae)
    assert pill["status"] == "works" and pill["headline"] == "Works for me"
    assert (await provenance_for("skill", "sample-skill", tam))["kept_by"] == 1
    again = await tools.mark_copy_as_working(_ctx(conversation, rae, 7), "skill", copy_uuid)
    assert again["status"] == "already_marked"

    # Sharing the revised copy with the team makes the team's own copy, which
    # still counts for the sample it started from, once.
    _, shared = await _approve(tools.save_copy_to_library, conversation, rae, "skill", copy_uuid,
                               destination="team", works_for_them=True)
    team_outcome = await SampleOutcome.find_one({"item_ref": shared["item_ref"]})
    assert team_outcome.scope == "team" and team_outcome.source_ref == copy_uuid
    assert team_outcome.sample_ref == "sample-skill"
    seen = await provenance_for("skill", shared["item_ref"], tam)
    # The teammate cannot open Rae's own copy, so it is not named to them; she sees it.
    assert seen["headline"] == "Works for our office" and seen["lines"][0] == "A copy of another Skill."
    assert (await provenance_for("skill", shared["item_ref"], rae))["lines"][0] == 'A copy of "OSP budget review".'
    assert (await provenance_for("skill", "sample-skill", tam))["kept_by"] == 2


async def test_a_copy_needs_an_item_the_person_can_use_and_a_team_to_share_with(mongo_client):
    rae, _, sam, _, sample, _ = await _setup()
    private = Workflow(name="Private", user_id="ra")
    await private.insert()
    conversation = await _chat(sam, "sam-chat")
    assert "error" in await tools.save_copy_to_library(_ctx(conversation, sam), "workflow", str(private.id))
    assert "error" in await tools.save_copy_to_library(_ctx(conversation, sam), "automation", str(sample.id))
    assert "error" in await tools.save_copy_to_library(_ctx(conversation, sam), "workflow", str(sample.id), destination="everyone")
    # No team to share with: said plainly, with the alternative.
    no_team = await tools.save_copy_to_library(_ctx(conversation, sam), "workflow", str(sample.id), destination="team")
    assert "not working in a team" in no_team["error"] and "mine" in no_team["hint"]
    # A model that says "confirmed" without an earlier card gets a card, not a copy.
    eager = await tools.save_copy_to_library(_ctx(conversation, sam), "workflow", str(sample.id), confirmed=True)
    assert eager.get("needs_confirmation") is True
    assert await SampleOutcome.find().count() == 0 and await Workflow.find({"user_id": "sam"}).count() == 0
    # Someone else's copy is not theirs to mark.
    assert "error" in await tools.mark_copy_as_working(_ctx(conversation, sam), "workflow", str(private.id))


async def test_a_team_working_copy_is_marked_for_the_office(mongo_client):
    rae, tam, _, team, sample, _ = await _setup()
    conversation = await _chat(rae)
    _, saved = await _approve(tools.save_copy_to_library, conversation, rae, "workflow", str(sample.id), destination="team")
    assert (await provenance_for("workflow", saved["item_ref"], tam))["status"] == "working_copy"
    card, marked = await _approve(tools.mark_copy_as_working, conversation, rae, "workflow", saved["item_ref"])
    assert '"Works for our office"' in card["preview"] and "Everyone in Sponsored Programs sees it" in card["preview"]
    assert marked["team_name"] == "Sponsored Programs"
    assert (await provenance_for("workflow", saved["item_ref"], tam))["headline"] == "Works for our office"
    assert await AuditLog.find({"action": "sample.copy_marked_working"}).count() == 1


async def test_deleting_an_account_takes_its_name_off_the_copies_it_marked(mongo_client):
    rae, tam, _, _, sample, _ = await _setup()
    saved = await svc.save_copy(rae, "workflow", str(sample.id), destination="team", works=True)
    await svc.forget_user("ra")
    pill = await provenance_for("workflow", saved["item_ref"], tam)
    assert pill["lines"][1].startswith("A teammate marked this copy as working for your office")


async def test_a_personal_copy_shared_with_the_team_later_is_marked_for_the_office(mongo_client):
    rae, tam, _, team, sample, _ = await _setup()
    conversation = await _chat(rae)
    _, saved = await _approve(tools.save_copy_to_library, conversation, rae, "workflow", str(sample.id))
    copy = await Workflow.get(saved["item_ref"])
    # Filed in the team library afterwards, from the Library.
    team_library = await library_service.get_or_create_team_library("ra", str(team.id))
    filed = LibraryItem(item_id=copy.id, kind=LibraryItemKind.WORKFLOW, added_by_user_id="ra")
    await filed.insert()
    team_library.items.append(filed.id)
    await team_library.save()
    card, marked = await _approve(tools.mark_copy_as_working, conversation, rae, "workflow", saved["item_ref"])
    assert '"Works for our office"' in card["preview"]
    outcome = await SampleOutcome.find_one({"item_ref": saved["item_ref"]})
    assert (outcome.scope, outcome.team_id) == ("team", str(team.id))
    # What the card promised: the teammate sees the office's mark.
    assert (await provenance_for("workflow", saved["item_ref"], tam))["headline"] == "Works for our office"


async def test_a_copy_goes_only_to_the_team_named_on_the_card(mongo_client):
    rae, _, _, team, sample, _ = await _setup()
    other = Team(uuid="team-b", name="Team B", owner_user_id="ra")
    await other.insert()
    await TeamMembership(team=other.id, user_id="ra", role="member").insert()
    conversation = await _chat(rae)
    card = await tools.save_copy_to_library(_ctx(conversation, rae, 1), "workflow", str(sample.id), destination="team")
    assert "Sponsored Programs team library" in card["preview"]
    # They switch teams in another tab, then approve the card.
    rae.current_team = other.id
    await rae.save()
    after = await tools.save_copy_to_library(_ctx(conversation, rae, 2), "workflow", str(sample.id),
                                             destination="team", confirmed=True)
    assert after.get("needs_confirmation") is True and "Team B team library" in after["preview"]
    assert await SampleOutcome.find().count() == 0 and await Workflow.find({"user_id": "ra"}).count() == 0
    with pytest.raises(svc.OutcomeError):
        await svc.save_copy(rae, "workflow", str(sample.id), destination="team", approved_team_id=str(team.id))


async def test_an_existing_copy_is_found_however_it_was_made_or_asked_for(mongo_client):
    rae, tam, _, team, sample, _ = await _setup()
    # Tam shared the sample with the team from the Library: no outcome row.
    catalog_row = await LibraryItem.find_one({"item_id": sample.id})
    shared = await library_service.share_to_team(str(catalog_row.id), tam, str(team.id))
    assert await SampleOutcome.find().count() == 0, shared
    conversation = await _chat(rae)
    # Even an eager confirmed=true gets "already saved", not a second card.
    again = await tools.save_copy_to_library(_ctx(conversation, rae, 1), "workflow", str(sample.id),
                                             destination="team", confirmed=True)
    assert again["status"] == "already_saved"
    assert (await Workflow.get(again["item_ref"])).name == again["name"]
    assert await Workflow.find({"verified": {"$ne": True}}).count() == 1
    with pytest.raises(svc.OutcomeError):
        await svc.save_copy(rae, "workflow", str(sample.id), destination="team")


async def test_a_deleted_copy_or_account_no_longer_counts_for_the_sample(mongo_client):
    rae, tam, sam, _, sample, _ = await _setup()
    mine = await svc.save_copy(sam, "workflow", str(sample.id), destination="mine", works=True)
    team_copy = await svc.save_copy(rae, "workflow", str(sample.id), destination="team", works=True)
    assert (await provenance_for("workflow", str(sample.id), tam))["kept_by"] == 2
    await (await Workflow.get(team_copy["item_ref"])).delete()
    assert (await provenance_for("workflow", str(sample.id), tam))["kept_by"] == 1
    assert await SampleOutcome.find_one({"item_ref": team_copy["item_ref"]}) is None
    await svc.forget_user("sam")
    assert await SampleOutcome.find_one({"item_ref": mine["item_ref"]}) is None
    assert (await provenance_for("workflow", str(sample.id), tam))["kept_by"] == 0
    # A team copy outlives its author, without their id.
    kept = await svc.save_copy(rae, "skill", "sample-skill", destination="team", works=True)
    await svc.forget_user("ra")
    row = await SampleOutcome.find_one({"item_ref": kept["item_ref"]})
    assert (row.user_id, row.marked_by_user_id, row.marked_by_name) == ("", None, "")


async def test_a_mark_is_about_the_text_that_was_marked(mongo_client):
    rae, tam, _, _, _, _ = await _setup()
    conversation = await _chat(rae)
    saved = await svc.save_copy(rae, "skill", "sample-skill", destination="team", works=True)
    copy_uuid = saved["item_ref"]
    assert (await provenance_for("skill", copy_uuid, tam))["status"] == "works"
    # A long text re-sent with a changed space still saves what the card showed.
    card = await tools.update_skill(_ctx(conversation, rae, 1), copy_uuid, instructions="Check every line twice.")
    assert card.get("needs_confirmation") is True
    updated = await tools.update_skill(_ctx(conversation, rae, 2), copy_uuid,
                                       instructions="Check every line  twice.", confirmed=True)
    assert updated["status"] == "updated", updated
    assert (await SearchSetItem.find_one({"searchset": copy_uuid})).searchphrase == "Check every line twice."
    pill = await provenance_for("skill", copy_uuid, tam)
    assert pill["status"] == "working_copy"
    assert pill["lines"][1].startswith("Rae RA marked this copy as working for your office")
    assert pill["lines"][2] == "It has been changed since then, so that was about the earlier version."
    # It can be marked again, for the new text.
    _, marked = await _approve(tools.mark_copy_as_working, conversation, rae, "skill", copy_uuid)
    assert marked["status"] == "marked"
    assert (await provenance_for("skill", copy_uuid, tam))["status"] == "works"


async def test_trying_a_revised_copy_again_uses_the_copy(mongo_client):
    rae, _, _, _, _, _ = await _setup()
    conversation = await _chat(rae)
    conversation.active_skill = await __import__("app.services.skill_service", fromlist=["x"]).snapshot_skill("sample-skill", rae)
    await conversation.save()
    _, saved = await _approve(tools.save_copy_to_library, conversation, rae, "skill", "sample-skill")
    assert f'select_skill with skill_uuid "{saved["item_ref"]}"' in saved["assistant_instruction"]
    _, updated = await _approve(tools.update_skill, conversation, rae, saved["item_ref"], instructions="New text.")
    assert "call select_skill for this Skill" in updated["assistant_instruction"]


async def test_a_copy_is_refused_when_its_capability_is_off(mongo_client):
    rae, _, _, _, sample, _ = await _setup()
    conversation = await _chat(rae)
    ctx = _ctx(conversation, rae)
    ctx.deps.capabilities_off = frozenset({"workflows"})
    refused = await tools.save_copy_to_library(ctx, "workflow", str(sample.id))
    assert "turned off" in refused["error"]
    ctx.deps.capabilities_off = frozenset({"skills"})
    assert (await tools.save_copy_to_library(ctx, "workflow", str(sample.id))).get("needs_confirmation") is True


async def test_a_mark_recorded_before_content_versions_is_not_read_as_changed(mongo_client):
    from app.models.sample_outcome import SampleOutcome
    from app.services.sample_outcome_service import _edited_since_marked

    old = SampleOutcome(uuid="o", item_kind="skill", item_ref="x", item_name="x", user_id="u", works=True, marked_version="3fa9c0de")
    assert _edited_since_marked(old, "h:3fa9c0de") is False
    assert _edited_since_marked(old, None) is False
    old.marked_version = "h:aaa"
    assert _edited_since_marked(old, "h:bbb") is True and _edited_since_marked(old, "h:aaa") is False


async def test_chat_changes_the_fields_of_an_extraction_the_person_owns_after_they_approve(mongo_client):
    from app.models.audit_log import AuditLog
    from app.models.search_set import SearchSetItem

    rae, tam, sam, *_ = await _setup()
    conversation = await _chat(rae)
    await SearchSet(title="Award fields", uuid="ext-own", space="x", status="active", set_type="extraction", user_id="ra").insert()
    for name in ("Award number", "PI", "Fax number"):
        await SearchSetItem(searchphrase=name, title=name, searchset="ext-own", searchtype="extraction", user_id="ra").insert()
    await SearchSet(title="Shared fields", uuid="ext-sample", space="x", status="active", set_type="extraction",
                    user_id="system", verified=True).insert()

    # Not theirs to edit: a sample, or somebody else's.
    refused = await tools.update_extraction_fields(_ctx(conversation, rae, 1), "ext-sample", remove=["x"])
    assert "save_copy_to_library" in refused["hint"]
    assert "error" in await tools.update_extraction_fields(_ctx(conversation, sam, 1), "ext-own", remove=["PI"])
    # A change that cannot be made says why, and saves nothing.
    assert "no field named" in (await tools.update_extraction_fields(_ctx(conversation, rae, 1), "ext-own", remove=["Nope"]))["error"]
    assert "already a field" in (await tools.update_extraction_fields(
        _ctx(conversation, rae, 1), "ext-own", add=[{"name": "pi"}]))["error"]
    assert "at least one field" in (await tools.update_extraction_fields(
        _ctx(conversation, rae, 1), "ext-own", remove=["Award number", "PI", "Fax number"]))["error"]

    card, updated = await _approve(
        tools.update_extraction_fields, conversation, rae, "ext-own",
        add=[{"name": "Sponsor", "description": "The funding agency", "allowed_values": ["NIH", "NSF"]}],
        change=[{"field": "pi", "name": "PI name", "optional": True}],
        remove=["Fax number"],
    )
    assert card["approval_label"] == "Update fields"
    assert card["field_changes"] == [
        'Remove "Fax number".', 'Change "PI": rename to "PI name"; make it optional.', 'Add "Sponsor": The funding agency.',
    ]
    # Nothing was saved by the preview.
    assert updated["status"] == "updated" and sorted(updated["fields"]) == ["Award number", "PI name", "Sponsor"]
    saved = {i.searchphrase: i for i in await SearchSetItem.find({"searchset": "ext-own"}).to_list()}
    assert saved["PI name"].is_optional is True and saved["PI name"].title == "PI name"
    assert saved["Sponsor"].enum_values == ["NIH", "NSF"] and saved["Sponsor"].description == "The funding agency"
    assert await AuditLog.find_one({"action": "extraction.fields_updated_in_chat", "resource_id": "ext-own"}) is not None
    # Asking for what is already so saves nothing and asks for no approval.
    same = await tools.update_extraction_fields(_ctx(conversation, rae, 5), "ext-own", change=[{"field": "PI name", "optional": True}])
    assert same["status"] == "unchanged"


async def test_a_field_edit_is_approved_as_exactly_what_its_card_showed(mongo_client):
    from app.models.search_set import SearchSetItem

    rae, *_ = await _setup()
    conversation = await _chat(rae)
    await SearchSet(title="Award fields", uuid="ext-2", space="x", status="active", set_type="extraction", user_id="ra",
                    cross_field_rules=[{"id": "r1", "type": "sum_equals", "source_fields": ["Direct costs", "Indirect"],
                                        "target_field": "Total"}]).insert()
    for name in ("Direct costs", "Indirect", "Total", "Fax number", "PI"):
        await SearchSetItem(searchphrase=name, title=name, searchset="ext-2", searchtype="extraction", user_id="ra").insert()

    # Two different edits in one reply are two cards, not one.
    first = await tools.update_extraction_fields(_ctx(conversation, rae, 1), "ext-2", add=[{"name": "Sponsor"}])
    second = await tools.update_extraction_fields(_ctx(conversation, rae, 1), "ext-2", remove=["Fax number"])
    assert first["needs_confirmation"] and second["needs_confirmation"]
    assert second["field_changes"] == ['Remove "Fax number".'] and not second.get("already_waiting")
    # A revision sent as "confirmed" is not what was approved: it gets its own card and nothing is saved.
    revised = await tools.update_extraction_fields(
        _ctx(conversation, rae, 2), "ext-2", change=[{"field": "PI", "name": "Lead"}], confirmed=True)
    assert revised.get("needs_confirmation") is True
    assert sorted(i.searchphrase for i in await SearchSetItem.find({"searchset": "ext-2"}).to_list()) == [
        "Direct costs", "Fax number", "Indirect", "PI", "Total"]

    # A field a check uses is not removed; renamed, its check follows.
    assert "checks" in (await tools.update_extraction_fields(_ctx(conversation, rae, 3), "ext-2", remove=["Total"]))["error"]
    _, renamed = await _approve(tools.update_extraction_fields, conversation, rae, "ext-2",
                                change=[{"field": "Total", "name": "Total award"}])
    assert renamed["status"] == "updated"
    assert (await SearchSet.find_one({"uuid": "ext-2"})).cross_field_rules[0]["target_field"] == "Total award"

    # Wrongly typed values are refused, not saved as nonsense.
    bad = await tools.update_extraction_fields(_ctx(conversation, rae, 6), "ext-2", change=[{"field": "PI", "allowed_values": "NIH, NSF"}])
    assert "must be a list" in bad["error"]
    assert "true or false" in (await tools.update_extraction_fields(
        _ctx(conversation, rae, 6), "ext-2", change=[{"field": "PI", "optional": "false"}]))["error"]


async def test_a_large_extraction_can_still_be_trimmed_and_an_oddly_spaced_field_found(mongo_client):
    from app.models.search_set import SearchSetItem

    rae, *_ = await _setup()
    conversation = await _chat(rae)
    await SearchSet(title="Big", uuid="ext-big", space="x", status="active", set_type="extraction", user_id="ra").insert()
    for n in range(104):
        await SearchSetItem(searchphrase=f"Field {n}", title=f"Field {n}", searchset="ext-big", searchtype="extraction").insert()
    await SearchSetItem(searchphrase="Award  number\n(as printed)", searchset="ext-big", searchtype="extraction").insert()
    card = await tools.update_extraction_fields(_ctx(conversation, rae, 1), "ext-big", remove=["Field 1", "award number (as printed)"])
    assert card.get("needs_confirmation") is True
    assert "at most" in (await tools.update_extraction_fields(_ctx(conversation, rae, 1), "ext-big", add=[{"name": "One more"}]))["error"]


async def test_a_mark_with_no_content_version_can_be_made_again(mongo_client):
    from app.models.sample_outcome import SampleOutcome
    from app.models.search_set import SearchSet
    from app.models.user import User
    from app.services import sample_outcome_service as outcomes

    user = User(user_id="u-old", email="old@x.test", name="Old Mark")
    await user.insert()
    await SearchSet(title="Old copy", uuid="old-copy", space="x", status="active", set_type="extraction", user_id="u-old").insert()
    await SampleOutcome(uuid="o-old", item_kind="search_set", item_ref="old-copy", item_name="Old copy", user_id="u-old",
                        works=True, marked_version="3fa9c0de").insert()
    plan = await outcomes.plan_mark(user, "search_set", "old-copy")
    assert plan["already"] is False and plan["version"].startswith("h:")
