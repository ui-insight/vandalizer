"""What chat can use, grouped for people, with a switch per group.

Chat registers about seventy tool functions. A person deciding what the
Assistant may reach thinks in the work those functions do ("search the web",
"run workflows"), so every tool belongs to exactly one capability here.

Two switches apply to a capability, both stored as "off" lists so a new
capability starts on for everyone:

* an admin's limit for the deployment (``SystemConfig.assistant_capabilities_off``)
* a person's own choice (``User.assistant_capabilities_off``)

A capability that is off is withheld from the model on every request
(``gate`` is each tool's pydantic-ai ``prepare`` hook), and chat is told which
are off so it says so and points at the Assistant page instead of working
around the gap. Tools in ``ALWAYS_ON`` have no switch: approvals, the plan,
help, Skills and reading the person's own files are what chat is.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any

from pydantic_ai import RunContext
from pydantic_ai.tools import ToolDefinition


@dataclass(frozen=True)
class Capability:
    id: str
    label: str
    description: str
    tools: tuple[str, ...]


# Shown on the Assistant page as "Always on", so the page is the whole picture.
ALWAYS_ON: tuple[Capability, ...] = (
    Capability(
        "files", "Read your files",
        "Finds, opens and reads the files and folders you can already see, does arithmetic on their figures, "
        "and totals, counts and ranks the rows of a spreadsheet.",
        ("search_documents", "list_documents", "list_folders", "get_document_text", "search_attached_documents",
         "analyze_documents", "calculate", "query_table", "search_library", "get_quality_info"),
    ),
    Capability(
        "skills", "Skills",
        "Finds your Library Skills, applies the one you choose, uses your core Skills when a task matches, "
        "and can edit a Skill you own.",
        ("list_skills", "get_skill", "select_skill", "use_core_skill", "update_skill"),
    ),
    Capability(
        "guidance", "Plans, help and certification",
        "Keeps a checklist for multi-step requests, answers how-to questions about the app, and runs the "
        "certification course and catalog evaluations, and can save your own copy of a shared item. The course's exercises also need “Extractions and compliance checks” and “Workflows” turned on.",
        ("update_plan", "get_app_help", "get_certification_progress", "get_certification_module",
         "get_certification_lesson", "save_certification_position", "provision_certification_lab",
         "check_certification_module", "complete_certification_module", "submit_certification_assessment",
         # Only offered in a chat opened from a catalog evaluation invite.
         "get_catalog_evaluation", "save_evaluation_progress", "submit_catalog_evaluation",
         # Offered in every other chat: a debrief on a sample just used there.
         "offer_sample_debrief",
         # Making a shared item your own: a copy in a library, and its owner's word that it works.
         "save_copy_to_library", "mark_copy_as_working"),
    ),
)

CAPABILITIES: tuple[Capability, ...] = (
    Capability(
        "web_search", "Search the web",
        "Looks up current information on the public web, such as a sponsor's latest notice.",
        ("web_search",),
    ),
    Capability(
        "web_pages", "Read a web page",
        "Opens a public link you paste and reads the page. Chat also needs it to add a link to a knowledge base.",
        ("fetch_url",),
    ),
    Capability(
        "knowledge_bases", "Knowledge bases",
        "Searches your knowledge bases for answers with citations, and can create one or add your files to it. "
        "Adding a link also needs “Read a web page” on.",
        ("search_knowledge_base", "list_knowledge_bases", "create_knowledge_base", "add_documents_to_kb", "add_url_to_kb"),
    ),
    Capability(
        "extractions", "Extractions and compliance checks",
        "Pulls details such as sponsor names and award amounts from documents using a saved extraction, checks requirements, "
        "and can change the fields of an extraction you own.",
        ("list_extraction_sets", "run_extraction", "check_compliance", "create_extraction_from_document",
         "update_extraction_fields"),
    ),
    Capability(
        "workflows", "Workflows",
        "Runs your saved workflows, reports on a run, handles its approval steps, and can build or edit a workflow.",
        ("list_workflows", "run_workflow", "get_workflow_status", "approve_workflow_step", "reject_workflow_step",
         "create_workflow", "get_workflow_definition", "update_workflow"),
    ),
    Capability(
        "automations", "Automations",
        "Sets up an automation that starts a workflow on its own, for example when a file lands in a folder.",
        ("create_automation",),
    ),
    Capability(
        "validation", "Check accuracy",
        "Tests saved extractions, knowledge bases and workflows, and can apply changes to improve their results.",
        ("list_test_cases", "propose_test_case", "run_validation", "list_optimization_recommendations",
         "get_optimization_run", "start_optimization", "apply_optimization", "regenerate_validation_plan"),
    ),
    Capability(
        "pages", "Pages",
        "Creates and revises shareable Pages, finds saved ones, and fills Page templates from your files.",
        ("find_page_templates", "get_page_template", "create_html_artifact", "find_pages", "get_html_artifact",
         "compare_page_versions", "revise_html_artifact"),
    ),
    Capability(
        "save_files", "Save files to your folders",
        "Saves what chat wrote as a Word, Excel, Markdown or text file in a folder you choose, and can change an "
        "Excel workbook in your files (add a column, a formula or a total row), saving the result as a new version.",
        ("save_to_folder", "edit_spreadsheet"),
    ),
    Capability(
        "projects", "Projects",
        "Creates projects, organizes their files, adds saved workflows and other resources, and summarizes an award.",
        ("create_project", "list_projects", "move_documents_to_project", "list_project_documents",
         "run_pin_on_project", "pin_to_project", "unpin_from_project", "set_project_status", "get_award_snapshot"),
    ),
    Capability(
        "browser", "Use your browser",
        "With the Vandalizer browser extension, opens the sites you allow in your own Chrome, signed in as you, "
        "and reads figures from them. It only reads: it will not submit, save or approve anything.",
        ("browser_open", "browser_read", "browser_click", "browser_type", "browser_select", "browser_finish", "record_value"),
    ),
    Capability(
        "ra_inbox", "RA inbox",
        "Reads a project's deadlines and required material, and proposes new items it finds in your documents.",
        ("list_project_inbox", "propose_obligations"),
    ),
)

_BY_ID = {c.id: c for c in CAPABILITIES}
_CAPABILITY_OF = {tool: c.id for c in CAPABILITIES for tool in c.tools}


def clean_ids(ids: object) -> list[str]:
    """Known switchable ids, in page order, once each."""
    wanted = {i for i in ids if isinstance(i, str)} if isinstance(ids, (list, tuple, set, frozenset)) else set()
    return [c.id for c in CAPABILITIES if c.id in wanted]


# A tool that also does another capability's work is withheld when either is
# off: adding a URL to a knowledge base fetches the page.
ALSO_REQUIRES: dict[str, tuple[str, ...]] = {
    "add_url_to_kb": ("web_pages",),
}

# What each ALSO_REQUIRES tool does, as chat should name it when the other
# switch withholds it. Support ticket: with Read a web page off and Knowledge
# bases on, chat said the switch didn't matter, promised twice to add a link,
# created the knowledge base empty, then said it had no tool for links.
_ALSO_REQUIRES_WORK = {
    "add_url_to_kb": "add a link (URL) to a knowledge base",
}


def admin_off(system_config_doc: dict | None) -> frozenset[str]:
    """Capabilities an administrator switched off for the whole deployment."""
    return frozenset(clean_ids((system_config_doc or {}).get("assistant_capabilities_off")))


def own_off(user: Any) -> frozenset[str]:
    """Capabilities this person switched off for themselves."""
    return frozenset(clean_ids(getattr(user, "assistant_capabilities_off", None)))


def off_for(user: Any, system_config_doc: dict | None) -> frozenset[str]:
    """Capabilities this person's chat goes without: the admin's limit plus their own."""
    return admin_off(system_config_doc) | own_off(user)


def tool_is_off(tool_name: str, off: frozenset[str] | None) -> bool:
    if not off:
        return False
    needed = (_CAPABILITY_OF.get(tool_name), *ALSO_REQUIRES.get(tool_name, ()))
    return any(capability in off for capability in needed)


_EVALUATION_TOOLS = frozenset({
    "get_catalog_evaluation", "save_evaluation_progress", "submit_catalog_evaluation",
})
_NO_TOOL_REQUEST = re.compile(
    r"\bwithout\b[^.\n]{0,100}\b(?:running|using|calling|invoking)\s+(?:another\s+|any\s+)?tools?\b"
    r"|\b(?:do not|don't)\s+(?:run|use|call|invoke)\s+(?:another\s+|any\s+)?tools?\b"
    r"|\buse\s+no\s+tools?\b"
    r"|\bno\s+(?:more|additional)\s+tools?\b",
    re.IGNORECASE,
)


def no_tools_requested(message: str) -> bool:
    """The current request explicitly forbids tool use, not tool output."""
    return bool(_NO_TOOL_REQUEST.search(message or ""))


async def gate(context: RunContext[Any], tool_def: ToolDefinition) -> ToolDefinition | None:
    """Withhold a tool whose capability is off for this request."""
    if no_tools_requested(getattr(context.deps, "user_message", "") or ""):
        return None
    if tool_is_off(tool_def.name, getattr(context.deps, "capabilities_off", None)):
        return None
    # Evaluation tools exist only in a chat opened from an evaluation invite.
    if tool_def.name in _EVALUATION_TOOLS and not getattr(
        getattr(context.deps, "conversation", None), "catalog_evaluation_uuid", None,
    ):
        return None
    # A debrief is offered from a person's own chat, never from inside an evaluation.
    if tool_def.name == "offer_sample_debrief" and getattr(
        getattr(context.deps, "conversation", None), "catalog_evaluation_uuid", None,
    ):
        return None
    # The browser tools need the extension on the chat page this turn.
    if _CAPABILITY_OF.get(tool_def.name) == "browser" and not getattr(context.deps, "browser_available", False):
        return None
    return tool_def


def refusal(context: RunContext[Any], capability_id: str) -> dict | None:
    """For work one tool does on another capability's behalf, where which one
    is known only from its arguments (a project's pinned workflow, an
    automation's action): the same answer as if that tool had been withheld."""
    if capability_id not in (getattr(context.deps, "capabilities_off", None) or ()):
        return None
    label = _BY_ID[capability_id].label
    return {
        "error": f"{label} is turned off in Assistant settings, so this was not run.",
        "hint": "Tell the user it is turned off and where to turn it on. Do not try another way.",
    }


def stranded(pending: list | None, off: frozenset[str]) -> list[dict]:
    """Approval cards that can no longer run: their tool's capability went off."""
    return [p for p in (pending or []) if isinstance(p, dict) and tool_is_off(str(p.get("tool") or ""), off)]


def instructions(own: frozenset[str], admin: frozenset[str] = frozenset()) -> str:
    """Tell chat what is off and who switched it off, so it says so instead of improvising."""
    locked = [c.label for c in CAPABILITIES if c.id in admin]
    personal = [c.label for c in CAPABILITIES if c.id in own and c.id not in admin]
    if not locked and not personal:
        return ""
    off = own | admin
    parts = ["\n\nSome capabilities are turned off, so their tools are not available to you."]
    if personal:
        parts.append(
            " Turned off by this person: " + "; ".join(personal)
            + ". They can turn these back on at [Assistant settings](/assistant)."
        )
    if locked:
        parts.append(
            " Turned off for everyone by an administrator: " + "; ".join(locked)
            + ". This person cannot turn these on; only an administrator can."
        )
    parts.append(
        " If a request needs one, say that it is turned off and who can turn it on. "
        "Do not attempt the task another way, claim you did it, or answer from memory in its place. "
        "Other requests are unaffected."
    )
    for tool, needed in ALSO_REQUIRES.items():
        own_capability = _CAPABILITY_OF[tool]
        blocking = [_BY_ID[c] for c in needed if c in off]
        if own_capability in off or not blocking:
            continue
        names = " and ".join(f"“{c.label}”" for c in blocking)
        who = (
            "only an administrator can turn it on" if all(c.id in admin for c in blocking)
            else "they can turn it on at [Assistant settings](/assistant)"
        )
        parts.append(
            f" Because {names} is off, you cannot {_ALSO_REQUIRES_WORK[tool]}, even though "
            f"“{_BY_ID[own_capability].label}” is on: that needs both. When asked to, say so in your first "
            f"reply, before creating or changing anything, naming {names} as the reason ({who}). "
            "Do not promise to do it later or say the switch doesn't apply. Other work in "
            f"“{_BY_ID[own_capability].label}” is unaffected."
        )
    return "".join(parts)


def browser_not_connected_note(off: frozenset[str], browser_available: bool) -> str:
    """Tell chat the person's browser isn't connected, so it says so.

    The browser tools are withheld without the extension on the chat page
    (see ``gate``). Unlike a switched-off capability, nothing told the model
    why: asked to "use my browser", it read the page with the web reader and
    never mentioned the browser (support ticket). When the switch is off,
    ``instructions`` already covers it.
    """
    if browser_available or "browser" in off:
        return ""
    # Offer the web reader only if chat has it ("Read a web page" can be off too).
    offer = (
        "" if "web_pages" in off
        else " You may offer to read a public page with the web reader instead, and do so if they accept."
    )
    return (
        "\n\nThis person's own browser is not connected to this chat (the Vandalizer Browser extension is "
        "not installed, is switched off, or is not connected to this site), so the browser tools are not "
        "available to you. If they ask you to use their browser, begin your reply by saying their browser "
        "isn't connected, and that they can reconnect it at "
        "[Assistant settings → Set up Vandalizer Browser](/assistant#browser-setup), then ask again. "
        "Do not read the page with fetch_url or a web search in that reply as if it were their browser, and "
        f"never say or imply their browser was used.{offer} Requests that don't ask for their browser are "
        "unaffected."
    )


def describe(user: Any, system_config_doc: dict | None) -> dict:
    """The Assistant page: every capability, who switched it off, and what is always on."""
    config = system_config_doc or {}
    admin_off = set(clean_ids(config.get("assistant_capabilities_off")))
    own_off = set(clean_ids(getattr(user, "assistant_capabilities_off", None)))
    from app.services import web_search_service

    not_set_up = set() if web_search_service.is_configured(config) else {"web_search"}
    rows = []
    for c in CAPABILITIES:
        allowed = c.id not in admin_off
        rows.append({
            "id": c.id, "label": c.label, "description": c.description,
            # What the person chose, kept while an admin limit hides it.
            "enabled": c.id not in own_off,
            "allowed": allowed,
            "available": c.id not in not_set_up,
            "active": allowed and c.id not in own_off and c.id not in not_set_up,
        })
    return {
        "capabilities": rows,
        "always_on": [{"id": c.id, "label": c.label, "description": c.description} for c in ALWAYS_ON],
    }
