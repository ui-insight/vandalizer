"""Chat tools for making a shared item your own.

After someone tries a sample they keep a copy (``save_copy_to_library``),
change the copy until it suits their office (``update_workflow``,
``update_skill``, the knowledge-base tools), and say when it works
(``mark_copy_as_working``). Each shows an approval card first; the work is in
``sample_outcome_service``.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException
from pydantic_ai import RunContext

from app.services import sample_outcome_service as outcomes
from app.services.chat_deps import AgenticChatDeps
from app.services.sample_outcome_service import NOUNS, OutcomeError


def _refused(exc: OutcomeError) -> dict:
    return {"error": exc.message, "hint": exc.hint} if exc.hint else {"error": exc.message}


def _works_label(team_name: str) -> str:
    return "Works for our office" if team_name else "Works for me"


def _where(team_name: str) -> str:
    return f"the {team_name} team library" if team_name else "your library"


# The capability that owns each kind: a copy is that kind of work, so it is
# refused when its capability is switched off.
_CAPABILITY = {
    "workflow": "workflows", "search_set": "extractions", "skill": "skills", "knowledge_base": "knowledge_bases",
}


def _active_skill_uuid(context: RunContext[AgenticChatDeps]) -> Optional[str]:
    active = getattr(context.deps.conversation, "active_skill", None)
    if isinstance(active, dict):
        return active.get("uuid")
    return getattr(active, "uuid", None)


async def save_copy_to_library(
    context: RunContext[AgenticChatDeps], item_kind: str, item_ref: str, destination: str = "mine",
    works_for_them: bool = False, confirmed: bool = False,
) -> dict:
    """Save the person's own copy of a workflow, extraction, Skill or knowledge base they can use.

    Use after they have tried a shared item (a sample) and want to keep it:
    - It works for them as it is: works_for_them=true. The copy is marked
      "Works for our office" (team) or "Works for me" (their own library).
    - It needs changes: works_for_them=false. That is a working copy; revise
      it with them (update_workflow, update_skill, add_documents_to_kb,
      add_url_to_kb), run it again, and call mark_copy_as_working when they
      say it works.
    Also use it to share a copy they revised with their team: pass the copy's
    own id and destination "team".

    The copy is theirs to change and is separate from the original, which
    stays as it is for everyone else. It is not reviewed by an examiner, and
    the mark is their own word. Preview first; save only after they approve.
    Set works_for_them only when the person said so in their own words.

    Args:
        context: The call context.
        item_kind: "workflow", "extraction", "skill" or "knowledge_base".
        item_ref: The workflow's id, or the extraction's, Skill's or knowledge base's uuid.
        destination: "mine" for their own library, "team" for the library of the team they are working in.
        works_for_them: True only if they said it works for them as it is.
        confirmed: Must be true to save. If false, returns a preview for the person to approve.
    """
    from app.services import assistant_capabilities
    from app.services.chat_tools import _confirm_gate, _with_provenance

    user = context.deps.user
    try:
        plan = await outcomes.plan_copy(user, item_kind, item_ref, destination)
    except OutcomeError as exc:
        return _refused(exc)
    refused = assistant_capabilities.refusal(context, _CAPABILITY[plan["kind"]])
    if refused is not None:
        return refused
    noun, where = NOUNS[plan["kind"]], _where(plan["team_name"])
    if plan["existing"]:
        existing = plan["existing"]
        return {
            "status": "already_saved", "item_kind": plan["kind"], "item_ref": existing["item_ref"],
            "name": existing["name"], "works": existing["works"],
            "message": f'A copy of this {noun} is already in {where}: "{existing["name"]}".',
            "assistant_instruction": (
                "Do not make another copy. Tell them in one line where the existing copy is. If they say it "
                "works for them and it is not marked yet, call mark_copy_as_working for that copy."
            ),
        }
    text = f'Save your own copy of the {noun} "{plan["name"]}" to {where}.'
    if plan["team_name"]:
        text += " Everyone in the team can use it, and they are told it was added."
    if works_for_them:
        text += f' It will be marked "{_works_label(plan["team_name"])}": your word that it suits your work, not an examiner\'s review.'
    else:
        text += " It is a working copy you can change. The original stays as it is."
    if plan["kind"] == "knowledge_base":
        text += " Its sources are indexed again for the copy, which can take a few minutes."
    # The team is part of what was approved: a card naming one team never
    # saves into another the person switched to afterwards.
    key = {"kind": plan["kind"], "ref": plan["ref"], "destination": destination, "works": bool(works_for_them),
           "team_id": plan["team_id"]}
    preview: dict[str, Any] = await _with_provenance({
        "action": "save_copy_to_library",
        "title": f'Save a copy of "{plan["name"]}"',
        "approval_label": "Save copy",
        "preview": text,
        "needs_confirmation": True,
    }, plan["kind"], plan["ref"], context)
    pending = await _confirm_gate(context, tool_name="save_copy_to_library", key=key, confirmed=confirmed, preview=preview)
    if pending is not None:
        return pending
    try:
        saved = await outcomes.save_copy(
            user, plan["kind"], plan["ref"], destination=destination, works=bool(works_for_them),
            conversation=context.deps.conversation, approved_team_id=plan["team_id"],
        )
    except OutcomeError as exc:
        return _refused(exc)
    where = _where(saved["team_name"])
    # Trying "it" again must run the copy, not the sample still pinned here.
    reselect = (
        f'This conversation is still using the original Skill: call select_skill with skill_uuid '
        f'"{saved["item_ref"]}" so the copy is the one in use before trying it again. '
        if saved["item_kind"] == "skill" and _active_skill_uuid(context) == plan["ref"] else ""
    )
    return {
        "status": "saved", **saved,
        "message": f'Saved "{saved["name"]}" to {where}.',
        "assistant_instruction": (
            "Say in one or two lines that the copy is saved, its name, and that it is in "
            + ("the team's library, where teammates can use it" if saved["team_name"] else "their library")
            + " ([Library](/library)). Use this copy's item_ref from now on, not the original's. "
            + reselect
            + (
                "It is marked as working for them; say that is their own word and not an examiner's review "
                "only if they ask what the mark means."
                if saved["works"] else
                "Then ask what they want to change first, one change at a time. After each change, offer to run "
                "the copy again on their document. When they say it works, call mark_copy_as_working."
            )
        ),
    }


async def mark_copy_as_working(
    context: RunContext[AgenticChatDeps], item_kind: str, item_ref: str, confirmed: bool = False,
) -> dict:
    """Record that the person says their own copy of an item now works for them.

    Use when they have revised a working copy and say, in their own words,
    that it does what they need. The copy is marked "Works for our office"
    if it is in their team's library, otherwise "Works for me", with their
    name and the date; their teammates see it on the item. It is their word
    about their own copy: it is not an examiner's review and does not put
    the item in the sample library. Only for an item they own; for a shared
    sample, save a copy first. Preview first; mark only after they approve.

    Args:
        context: The call context.
        item_kind: "workflow", "extraction", "skill" or "knowledge_base".
        item_ref: The workflow's id, or the extraction's, Skill's or knowledge base's uuid.
        confirmed: Must be true to mark. If false, returns a preview for the person to approve.
    """
    from app.services.chat_tools import _confirm_gate

    user = context.deps.user
    try:
        plan = await outcomes.plan_mark(user, item_kind, item_ref)
    except OutcomeError as exc:
        return _refused(exc)
    label = _works_label(plan["team_name"])
    if plan["already"]:
        return {"status": "already_marked", "name": plan["name"],
                "message": f'"{plan["name"]}" is already marked "{label}".'}
    preview = {
        "action": "mark_copy_as_working",
        "title": f'Mark "{plan["name"]}" as working',
        "approval_label": "Mark as working",
        "preview": (
            f'Mark your {NOUNS[plan["kind"]]} "{plan["name"]}" as "{label}", with your name and today\'s date. '
            + (f"Everyone in {plan['team_name']} sees it on the item. " if plan["team_name"] else "")
            + "It is your word that it suits your work, not an examiner's review."
        ),
        "needs_confirmation": True,
    }
    pending = await _confirm_gate(
        context, tool_name="mark_copy_as_working",
        key={"kind": plan["kind"], "ref": plan["ref"], "team_id": plan["team_id"]},
        confirmed=confirmed, preview=preview,
    )
    if pending is not None:
        return pending
    try:
        marked = await outcomes.mark_works(
            user, plan["kind"], plan["ref"], conversation=context.deps.conversation,
            approved_team_id=plan["team_id"],
        )
    except OutcomeError as exc:
        return _refused(exc)
    return {
        "status": "marked", **marked,
        "message": f'"{marked["name"]}" is marked "{label}".',
        "assistant_instruction": (
            "Confirm in one line. If the copy is only in their own library and they work in a team, you may "
            "offer once to share it with the team (save_copy_to_library with destination \"team\")."
        ),
    }


_MAX_INSTRUCTIONS = 32000


async def update_skill(
    context: RunContext[AgenticChatDeps], skill_uuid: str, instructions: Optional[str] = None,
    title: Optional[str] = None, when_to_use: Optional[str] = None, confirmed: bool = False,
) -> dict:
    """Change a Skill the person owns: its instructions, title, or "when to use" line.

    Read it first with get_skill and send the complete new instructions, not
    a fragment: they replace the saved text. Leave a part out to keep it as
    it is. Only for a Skill they can edit; for a shared sample, make their
    copy first with save_copy_to_library and edit the copy. The approval card
    shows the full new instructions. Preview first; save only after they
    approve. A conversation that already selected this Skill keeps the
    version it selected until select_skill is called again.

    Args:
        context: The call context.
        skill_uuid: The Skill's uuid.
        instructions: The complete new instructions, or omit to keep them.
        title: A new title, or omit to keep it.
        when_to_use: A new one-line "when to use", or omit to keep it. An empty string clears it.
        confirmed: Must be true to save. If false, returns a preview for the person to approve.
    """
    from app.models.search_set import SearchSet
    from app.services import access_control, audit_service, search_set_service, skill_service
    from app.services.chat_tools import _armed_stash, _confirm_gate
    from app.services.name_conflicts import DuplicateNameError
    from app.services.verification_service import check_and_flag_stale_verification

    user = context.deps.user
    # One edit waits per Skill. Approving runs exactly what its card showed:
    # a long text re-sent by the model need not match byte for byte.
    key = {"skill_uuid": skill_uuid}
    stash = _armed_stash(context, "update_skill", key) if confirmed else None
    if stash:
        instructions, title, when_to_use = stash.get("instructions"), stash.get("title"), stash.get("when_to_use")
    if instructions is None and title is None and when_to_use is None:
        return {"error": "Nothing to change. Pass the new instructions, title, or when_to_use."}
    skill: SearchSet | None = await access_control.get_authorized_search_set(skill_uuid, user, manage=True)
    if skill is None or skill.set_type != "prompt":
        return {
            "error": "That Skill was not found, or this person cannot edit it.",
            "hint": "A shared Skill is edited as a copy: call save_copy_to_library for it, then update the copy.",
        }
    if instructions is not None:
        instructions = instructions.strip()
        if not instructions:
            return {"error": "A Skill needs instructions. Send the complete new text."}
        if len(instructions) > _MAX_INSTRUCTIONS:
            return {"error": "Skill instructions must be 32,000 characters or fewer."}
    if title is not None:
        title = title.strip()
        if not title:
            return {"error": "A Skill needs a title."}
    items = await skill.get_items()
    current = items[0].searchphrase if items else (skill.extraction_config or {}).get("content", "")
    new_title = title if title is not None else (skill.title or "Untitled Skill")
    changed = [
        part for part, differs in (
            ("instructions", instructions is not None and instructions != (current or "").strip()),
            ("title", title is not None and title != skill.title),
            ("when to use", when_to_use is not None
             and when_to_use.strip() != skill_service.when_to_use_of(skill.extraction_config)),
        ) if differs
    ]
    if not changed:
        return {"status": "unchanged", "message": "The Skill already reads that way; nothing was saved."}
    preview: dict[str, Any] = {
        "action": "update_skill",
        "title": new_title,
        "approval_label": "Update Skill",
        "preview": f'Change the {", ".join(changed)} of your Skill "{skill.title}".'
                   + (" It is shared with everyone, so it will be flagged for an examiner to look at again."
                      if skill.verified else ""),
        "needs_confirmation": True,
    }
    if instructions is not None:
        preview["skill_instructions"] = instructions
    if when_to_use is not None:
        preview["when_to_use"] = when_to_use.strip()
    pending = await _confirm_gate(
        context, tool_name="update_skill", key=key, confirmed=confirmed, preview=preview,
        stash={"instructions": instructions, "title": title, "when_to_use": when_to_use},
    )
    if pending is not None:
        return pending

    core_before = await skill_service.core_version_before_edit(user, skill_uuid)
    edited: set[str] = set()
    try:
        if title is not None or when_to_use is not None:
            await search_set_service.update_search_set(skill_uuid, title=title, when_to_use=when_to_use)
            edited |= {part for part, value in (("title", title), ("when_to_use", when_to_use)) if value is not None}
    except DuplicateNameError as exc:
        return {"error": str(exc), "hint": "Ask them for a different title."}
    if instructions is not None:
        if items:
            await search_set_service.update_item(str(items[0].id), searchphrase=instructions)
        else:
            fresh = await SearchSet.find_one(SearchSet.uuid == skill_uuid)
            config = {**((fresh.extraction_config if fresh else skill.extraction_config) or {}), "content": instructions}
            await search_set_service.update_search_set(skill_uuid, extraction_config=config)
        edited.add("instructions")
    await skill_service.keep_own_edit_accepted(user, skill_uuid, core_before, frozenset(edited))
    await check_and_flag_stale_verification("search_set", str(skill.id))
    await audit_service.log_event(
        action="skill.updated_in_chat", actor_user_id=user.user_id, resource_type="search_set",
        resource_id=skill_uuid, resource_name=new_title, team_id=skill.team_id,
        detail={"changed": changed, "conversation_uuid": getattr(context.deps.conversation, "uuid", None)},
    )
    try:
        snapshot = await skill_service.snapshot_skill(skill_uuid, user)
    except HTTPException as exc:
        return {"status": "updated", "message": f"Skill updated, but it cannot be used yet: {exc.detail}"}
    active_uuid = _active_skill_uuid(context)
    copied = await outcomes.outcome_for("skill", skill_uuid)
    # In use here, either as itself or as the sample this copy was made from.
    selected_here = bool(active_uuid) and (
        active_uuid == skill_uuid or bool(copied and copied.source_ref == active_uuid)
    )
    return {
        "status": "updated", "skill_uuid": skill_uuid, "title": snapshot.title, "version": snapshot.version,
        "changed": changed,
        "message": f'Skill "{snapshot.title}" updated.',
        "assistant_instruction": (
            "Confirm in one line what changed. "
            + ("This conversation is not using this new text yet: call select_skill for this Skill "
               f'(skill_uuid "{skill_uuid}") so it applies here before trying it again. ' if selected_here else "")
            + "If they are revising a copy of a sample, offer to try it again on their document."
        ),
    }


_MAX_FIELDS = 100
_MAX_FIELD_NAME = 200


def _field_text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _field_key(value: Any) -> str:
    """A field's name as it is matched: case and spacing aside, whole."""
    return " ".join(str(value or "").split()).lower()


_RULE_META = {"id", "type", "source", "auto_disabled_reason", "name", "description", "message"}


def _rules_naming(rules: list[dict], name: str) -> tuple[list[dict], bool]:
    """The checks that use a field, and whether each names it in a way that
    can be rewritten (a value of its own, not part of a longer expression)."""
    key, using, rewritable = _field_key(name), [], True
    for rule in rules or []:
        exact = inside = False
        for param, value in rule.items():
            if param in _RULE_META:
                continue
            for text in (value if isinstance(value, list) else [value]):
                if not isinstance(text, str):
                    continue
                if _field_key(text) == key:
                    exact = True
                elif key and key in _field_key(text):
                    inside = True
        if exact or inside:
            using.append(rule)
            rewritable = rewritable and not inside
    return using, rewritable


def _rename_in_rules(rules: list[dict], old: str, new: str) -> list[dict]:
    key, out = _field_key(old), []
    for rule in rules or []:
        changed = dict(rule)
        for param, value in rule.items():
            if param in _RULE_META:
                continue
            if isinstance(value, str) and _field_key(value) == key:
                changed[param] = new
            elif isinstance(value, list):
                changed[param] = [new if isinstance(v, str) and _field_key(v) == key else v for v in value]
        out.append(changed)
    return out


def _allowed_values(value: Any) -> Optional[list[str]]:
    """A list of allowed values, or None when what was sent is not a list."""
    if not isinstance(value, list):
        return None
    return [_field_text(v, 200) for v in value if _field_text(v, 200)][:50]


async def update_extraction_fields(
    context: RunContext[AgenticChatDeps], extraction_set_uuid: str,
    add: Optional[list[dict]] = None, change: Optional[list[dict]] = None, remove: Optional[list[str]] = None,
    confirmed: bool = False,
) -> dict:
    """Add, change or remove the fields of an extraction the person owns.

    Only for an extraction they can edit; for a shared sample, make their
    copy first with save_copy_to_library and change the copy. Send every
    change the person asked for in one call. The approval card lists each
    one. Preview first; save only after they approve. Fields are named
    exactly as list_extraction_sets or a run_extraction result names them.

    Args:
        context: The call context.
        extraction_set_uuid: The extraction's uuid.
        add: New fields. Each: {"name": "...", "description": "what to pull and how (optional)",
            "optional": false, "allowed_values": ["..."] (optional)}.
        change: Changes to existing fields. Each: {"field": "current name", "name": "new name (optional)",
            "description": "... (optional; empty string clears it)", "optional": true/false (optional),
            "allowed_values": [...] (optional; empty list clears them)}.
        remove: Names of fields to remove.
        confirmed: Must be true to save. If false, returns a preview for the person to approve.
    """
    from app.services import access_control, assistant_capabilities, audit_service, search_set_service
    from app.services.chat_tools import _confirm_gate
    from app.services.verification_service import check_and_flag_stale_verification

    refused = assistant_capabilities.refusal(context, _CAPABILITY["search_set"])
    if refused is not None:
        return refused
    user = context.deps.user
    for name, value in (("add", add), ("change", change), ("remove", remove)):
        if value is not None and not isinstance(value, list):
            return {"error": f"`{name}` must be a list."}
    add, change, remove = list(add or []), list(change or []), list(remove or [])
    if not (add or change or remove):
        return {"error": "Nothing to change. Pass fields to add, change or remove."}
    ss = await access_control.get_authorized_search_set(extraction_set_uuid, user, manage=True)
    if ss is None or (isinstance(ss.set_type, str) and ss.set_type != "extraction"):
        return {
            "error": "That extraction was not found, or this person cannot edit it.",
            "hint": "A shared extraction is edited as a copy: call save_copy_to_library for it, then change the copy.",
        }
    items = await ss.get_extraction_items()
    by_name = {_field_key(i.searchphrase): i for i in items}
    rules = list(ss.cross_field_rules or [])
    new_rules = rules

    def find(name: Any) -> Any:
        return by_name.get(_field_key(name))

    def in_a_check(item: Any) -> dict:
        return {
            "error": f'"{item.searchphrase}" is used by one of this extraction\'s checks, so it was left as it is.',
            "hint": "Tell them the check has to be changed or removed in the Library first; you cannot edit checks here.",
        }

    lines: list[str] = []
    to_add: list[dict] = []
    to_change: list[tuple[Any, dict]] = []
    to_remove: list[Any] = []
    # Names as they will be once this is applied, to catch two fields with one name.
    names_after = set(by_name)
    for name in remove:
        item = find(name)
        if item is None:
            return {"error": f'There is no field named "{_field_text(name, _MAX_FIELD_NAME)}" to remove.',
                    "hint": "Fields: " + ", ".join(i.searchphrase for i in items)}
        if item not in to_remove:
            if _rules_naming(rules, item.searchphrase)[0]:
                return in_a_check(item)
            to_remove.append(item)
            names_after.discard(_field_key(item.searchphrase))
            lines.append(f'Remove "{item.searchphrase}".')
    for entry in change:
        if not isinstance(entry, dict):
            return {"error": "Each change is an object with the field's current name in `field`."}
        item = find(entry.get("field"))
        if item is None or item in to_remove:
            return {"error": f'There is no field named "{_field_text(entry.get("field"), _MAX_FIELD_NAME)}" to change.',
                    "hint": "Fields: " + ", ".join(i.searchphrase for i in items)}
        updates: dict[str, Any] = {}
        parts: list[str] = []
        if entry.get("name") is not None:
            new_name = _field_text(entry["name"], _MAX_FIELD_NAME)
            if not new_name:
                return {"error": "A field needs a name."}
            if new_name != item.searchphrase:
                old_key = _field_key(item.searchphrase)
                if _field_key(new_name) != old_key and _field_key(new_name) in names_after:
                    return {"error": f'There is already a field named "{new_name}".'}
                using, rewritable = _rules_naming(new_rules, item.searchphrase)
                if using and not rewritable:
                    return in_a_check(item)
                if using:
                    # Its checks name it: they follow the rename.
                    new_rules = _rename_in_rules(new_rules, item.searchphrase, new_name)
                names_after.discard(old_key)
                names_after.add(_field_key(new_name))
                # The title follows the name unless it was given its own.
                updates["searchphrase"] = new_name
                if not item.title or item.title == item.searchphrase:
                    updates["title"] = new_name
                parts.append(f'rename to "{new_name}"')
        if entry.get("description") is not None:
            description = _field_text(entry["description"], 2000)
            if description != (item.description or ""):
                updates["description"] = description
                parts.append(f'description: "{description}"' if description else "clear its description")
        if entry.get("optional") is not None:
            if not isinstance(entry["optional"], bool):
                return {"error": "`optional` must be true or false."}
            if entry["optional"] != bool(item.is_optional):
                updates["is_optional"] = entry["optional"]
                parts.append("make it optional" if entry["optional"] else "make it required")
        if entry.get("allowed_values") is not None:
            values = _allowed_values(entry["allowed_values"])
            if values is None:
                return {"error": "`allowed_values` must be a list of values."}
            if values != list(item.enum_values or []):
                updates["enum_values"] = values
                parts.append("allowed values: " + ", ".join(values) if values else "allow any value")
        if updates:
            to_change.append((item, updates))
            lines.append(f'Change "{item.searchphrase}": {"; ".join(parts)}.')
    for entry in add:
        if not isinstance(entry, dict):
            return {"error": "Each new field is an object with a `name`."}
        name = _field_text(entry.get("name"), _MAX_FIELD_NAME)
        if not name:
            return {"error": "A new field needs a name."}
        if _field_key(name) in names_after:
            return {"error": f'There is already a field named "{name}".'}
        names_after.add(_field_key(name))
        description = _field_text(entry.get("description"), 2000)
        values = _allowed_values(entry.get("allowed_values") or [])
        if values is None:
            return {"error": "`allowed_values` must be a list of values."}
        if entry.get("optional") is not None and not isinstance(entry["optional"], bool):
            return {"error": "`optional` must be true or false."}
        to_add.append({"name": name, "description": description, "optional": bool(entry.get("optional")), "values": values})
        lines.append(f'Add "{name}"' + (f": {description}" if description else "") + ".")
    if not lines:
        return {"status": "unchanged", "message": "The extraction already has those fields as described; nothing was saved."}
    if not names_after:
        return {"error": "An extraction needs at least one field."}
    if to_add and len(names_after) > _MAX_FIELDS:
        return {"error": f"An extraction can have at most {_MAX_FIELDS} fields."}

    title = ss.title or "Untitled extraction"
    # The approval is for these changes, exactly: a different set of changes
    # (a second call in one reply, or a revision typed instead of a click) is
    # a different action with its own card, never run under this one's approval.
    import hashlib

    key = {
        "extraction_set_uuid": extraction_set_uuid,
        "changes": hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16],
    }
    pending = await _confirm_gate(
        context, tool_name="update_extraction_fields", key=key, confirmed=confirmed,
        preview={
            "action": "update_extraction_fields", "title": title, "approval_label": "Update fields",
            "preview": f'Change the fields of your extraction "{title}": ' + " ".join(lines)
                       + (" It is shared with everyone, so it will be flagged for an examiner to look at again."
                          if ss.verified else ""),
            "field_changes": lines,
            "needs_confirmation": True,
        },
    )
    if pending is not None:
        return pending

    # Additions and changes first, removals last, and whatever was applied is
    # recorded even if a later step fails: a half-made edit is still an edit.
    applied: list[str] = []
    try:
        for field in to_add:
            await search_set_service.add_item(
                extraction_set_uuid, field["name"], searchtype="extraction", title=field["name"], user_id=user.user_id,
                is_optional=field["optional"], enum_values=field["values"], description=field["description"] or None,
            )
            applied.append(f'Add "{field["name"]}"')
        for item, updates in to_change:
            await search_set_service.update_item(str(item.id), **updates)
            applied.append(f'Change "{item.searchphrase}"')
        if new_rules is not rules:
            await ss.set({"cross_field_rules": new_rules})
            applied.append("Checks follow the renamed fields")
        for item in to_remove:
            await search_set_service.delete_item(str(item.id))
            applied.append(f'Remove "{item.searchphrase}"')
    finally:
        if applied:
            await check_and_flag_stale_verification("search_set", str(ss.id))
            await audit_service.log_event(
                action="extraction.fields_updated_in_chat", actor_user_id=user.user_id, resource_type="search_set",
                resource_id=extraction_set_uuid, resource_name=title, team_id=ss.team_id,
                detail={"changes": lines[:50], "applied": applied[:50],
                        "conversation_uuid": getattr(context.deps.conversation, "uuid", None)},
            )
    now = [i.searchphrase for i in await ss.get_extraction_items()]
    return {
        "status": "updated", "extraction_set_uuid": extraction_set_uuid, "title": title,
        "changed": lines, "fields": now,
        "assistant_instruction": (
            "Saved. Say what changed in one line. Any earlier test result was about the fields as they were. "
            "If they are revising a copy of a sample, offer to run it again on their document."
        ),
    }
