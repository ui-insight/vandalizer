"""Optional practice challenges for features the certification labs don't use (#1284).

Feedback from a learner who finished the course: "it would be great to have
even more challenges to help users understand capabilities and try out more
functionality." The graded labs build extractions and workflows; none of them
has the learner ask a built-in knowledge base, keep a project's deadlines,
save a Page or schedule an automation.

Practice is separate from the course on purpose. Nothing here is a module, an
exercise or a rubric: this file never reads or writes certification progress,
awards no XP or stars, and has no part in completion or certificates. A check
only looks at the learner's own workspace for the thing the challenge asks
them to make, and saves nothing, so a challenge can be checked again at any
time and "complete" is never stored.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models.user import User

# The newest chats searched for a cited answer; a learner checks right after
# asking, so the answer is in one of the first few.
RECENT_CHATS = 50

PRACTICE_NOTE = (
    "Practice is optional. It is not graded, gives no XP or stars, and does not count toward "
    "any module or certificate. A check only looks at your own workspace and saves nothing. "
    "Try in the workspace closes this panel; open it again to run the check. What you make "
    "for practice stays in your workspace until you delete it."
)


@dataclass(frozen=True)
class PracticeChallenge:
    id: str
    title: str
    feature: str
    minutes: str
    summary: str
    steps: tuple[str, ...]
    check_looks_for: str
    clean_up: str = ""


CHALLENGES: tuple[PracticeChallenge, ...] = (
    PracticeChallenge(
        id="regulation_question",
        title="Ask a rule question and read the passage it cites",
        feature="Chat with a built-in knowledge base",
        minutes="5 minutes",
        summary=(
            "Vandalizer includes reference knowledge bases for common rulebooks, such as OMB Uniform "
            "Guidance (2 CFR 200). They are listed under Knowledge, on the Sample library tab. When a "
            "question names one of these rulebooks and nothing is attached, chat searches the matching "
            "knowledge base and cites the passages it used."
        ),
        steps=(
            "Start a new chat. Do not attach a file or a knowledge base.",
            "Ask: “Under 2 CFR 200, what is the de minimis indirect cost rate? Cite the section.”",
            "Look for the note **Searched a built-in knowledge base**. It names the knowledge base chat searched.",
            "In the answer, click a numbered citation to open its passage. Compare the passage with the "
            "sentence it supports.",
            "Under the answer, read the **Sources:** list. A **Searched but not used** line, when there is "
            "one, lists passages chat found and left out.",
            "If no note appears, open **Knowledge**, choose **Sample library**, open “OMB Uniform Guidance "
            "(2 CFR 200)” and click **Open in Chat**. Ask your question in that chat.",
        ),
        check_looks_for=(
            "One of your 50 most recent chats has an answer that cites a passage from a built-in "
            "knowledge base. A passage listed under Searched but not used does not count."
        ),
    ),
    PracticeChallenge(
        id="project_deadline",
        title="Give a project its first deadline",
        feature="Projects and the Due and needed list",
        minutes="5 minutes",
        summary=(
            "A project keeps one award's files, chats and deadlines together. Its **Due and needed** list "
            "holds deadlines chat found in the project's files, each with the passage it came from, and "
            "deadlines you add by hand. The project you make here stays in your Projects list until you "
            "delete it."
        ),
        steps=(
            "Click **Projects** in the left bar, then **New project** (with no projects yet, the empty list "
            "also offers **Create a project**). Name it for a fictional award, such as "
            "“Maple Hollow soil study”, and click **Create**. The project opens.",
            "Find **Due and needed** on the project’s chat start screen and click **Add deadline**.",
            "Enter a **Title** such as “Final technical report”, a **Due date**, and a **Source** such as "
            "“Award notice, section 4”. Click **Add deadline**.",
            "Read the new row. It says the deadline was added by hand and is not checked against a document.",
            "Click **Exit project**. You are back on the Projects list. Click **Chat** in the left bar: the "
            "new chat’s start screen shows **Due and needed** for all your projects, with your deadline in it.",
            "Optional: once a project holds its award documents, **Build snapshot** on the **Award snapshot** "
            "bar reads the key facts and shows the source of each. The button stays off until the project "
            "has documents.",
        ),
        check_looks_for="A project you own has a deadline you added by hand.",
        clean_up="Use **Delete** on the row to remove the practice deadline.",
    ),
    PracticeChallenge(
        id="page_from_chat",
        title="Export a chat and save it as a Page",
        feature="Pages and exports",
        minutes="5 to 10 minutes",
        summary=(
            "An export gives a colleague a file. A Page is a saved report with its own link. Both carry "
            "the source references recorded with each answer, so a reader can check them."
        ),
        steps=(
            "Open a chat that has at least one answer. The chat from the rule question works well.",
            "In the chat box, open the **…** (More) menu and click **Export conversation**.",
            "Choose **Word (.docx)** and open the downloaded file. Find the source references under an answer.",
            "Open **…** and **Export conversation** again and choose **Save transcript as page**. The menu "
            "closes while the Page is saved. Open **…** once more and click **Open saved page**, under "
            "Export conversation. If the link is not there, step 6 finds the Page.",
            "On the Page, try **Print / Save as PDF**. The Page is private to you until you share it.",
            "Find the Page again: open **Files** and switch to **Pages**.",
        ),
        check_looks_for="You have a Page saved from a chat transcript.",
        clean_up="On the Page, open **Advanced page options** and click **Delete page**.",
    ),
    PracticeChallenge(
        id="scheduled_automation",
        title="Schedule a sample workflow and save it paused",
        feature="Automations and scheduled runs",
        minutes="5 to 10 minutes",
        summary=(
            "An automation runs a saved workflow or extraction for you. A schedule starts it at a set "
            "time. Saving it paused lets you set everything up and review it before anything runs."
        ),
        steps=(
            "Click **Automations** in the left bar, then **New**.",
            "**Name**: enter “Practice: weekly intake check”.",
            "**Trigger**: choose **Schedule**.",
            "**Inputs**: choose **Weekly**, a day and a time. Under **Runs on**, choose **Specific "
            "documents**, click **Choose documents**, tick one document, such as a certification sample, and "
            "click **Add 1 Selected**. With no documents yet, upload one in **Files** first.",
            "**Action**: choose **Run Workflow** or **Run Extraction**, open the picker and choose an item "
            "on its **Sample library** tab.",
            "**Review & create**: read the summary, then click **Save paused**. **Create & enable** would "
            "switch it on to run on its schedule; the check still passes and reminds you to pause it.",
            "Find the automation in the list. Its status reads **Paused**, so it will not run.",
        ),
        check_looks_for="You have an automation with a Schedule trigger.",
        clean_up="Open the automation, then choose **More** and **Delete automation**.",
    ),
)

_BY_ID = {challenge.id: challenge for challenge in CHALLENGES}


def get_challenge(challenge_id: str) -> PracticeChallenge | None:
    return _BY_ID.get(challenge_id)


def _public(challenge: PracticeChallenge, unavailable: str = "") -> dict:
    return {
        "id": challenge.id, "title": challenge.title, "feature": challenge.feature,
        "minutes": challenge.minutes, "summary": challenge.summary, "steps": list(challenge.steps),
        "check_looks_for": challenge.check_looks_for, "clean_up": challenge.clean_up,
        "available": not unavailable, "unavailable_reason": unavailable,
    }


NO_BUILTIN_KBS = (
    "This site has no built-in knowledge bases installed, so this challenge can't be done here. "
    "Ask your administrator about installing them."
)


async def _builtin_kb_uuids() -> list[str]:
    from app.services.builtin_kbs import builtin_kbs

    return [kb.uuid for kb in await builtin_kbs() if getattr(kb, "uuid", None)]


async def list_challenges() -> dict:
    """Every practice challenge, for the learning panel. Reads no learner data."""
    try:
        has_builtin = bool(await _builtin_kb_uuids())
    except Exception:
        # The list is still worth showing; the check itself reports the problem.
        has_builtin = True
    return {
        "note": PRACTICE_NOTE,
        "challenges": [
            _public(c, NO_BUILTIN_KBS if c.id == "regulation_question" and not has_builtin else "")
            for c in CHALLENGES
        ],
    }


def _result(challenge: PracticeChallenge, complete: bool, feedback: list[str]) -> dict:
    return {
        "challenge_id": challenge.id, "complete": complete, "feedback": feedback,
        # Stated in the response so no caller can mistake a check for credit.
        "saved": False, "credit_awarded": False,
    }


async def _recent_message_ids(user_id: str) -> list[Any]:
    from app.models.chat import ChatConversation

    chats = await ChatConversation.find({"user_id": user_id}).sort("-updated_at").limit(RECENT_CHATS).to_list()
    return [message_id for chat in chats for message_id in (chat.messages or [])]


async def _check_regulation_question(user: User) -> tuple[bool, list[str]]:
    from app.models.chat import ChatMessage

    kb_uuids = await _builtin_kb_uuids()
    if not kb_uuids:
        return False, [NO_BUILTIN_KBS]
    message_ids = await _recent_message_ids(user.user_id)
    # A citation chat searched but the answer left out is stored with
    # ``used: False`` (chat_service._mark_used_citations) and shown under
    # "Searched but not used"; one without the flag predates numbering and
    # counts, as it does in the Sources list (snippetRefs.isUsedCitation).
    cited = await ChatMessage.find_one({
        "_id": {"$in": message_ids}, "role": "assistant",
        "citations": {"$elemMatch": {"kb_uuid": {"$in": kb_uuids}, "used": {"$ne": False}}},
    }) if message_ids else None
    if cited is not None:
        return True, ["Found an answer in your chats that cites a built-in knowledge base. "
                      "Opening the passage and comparing it with the answer is the part only you can do."]
    return False, [
        "None of your recent chats has an answer that cites a built-in knowledge base yet.",
        "A passage chat searched but left out of the answer, under Searched but not used, does not count.",
        "Ask the question in a new chat with nothing attached. If the answer has no numbered citations, "
        "open OMB Uniform Guidance (2 CFR 200) from Knowledge, Sample library with Open in Chat and ask there.",
    ]


async def _check_project_deadline(user: User) -> tuple[bool, list[str]]:
    from app.models.obligation import Obligation
    from app.models.project import Project

    owned = [p.uuid for p in await Project.find({"owner_user_id": user.user_id}).to_list()]
    if not owned:
        return False, ["You don't own a project yet. Create one from Projects, then add a deadline to it."]
    deadline = await Obligation.find_one({
        "project_uuid": {"$in": owned}, "kind": "deadline", "entered_by_hand": True,
        "created_by": user.user_id, "status": {"$ne": "superseded"},
    })
    if deadline:
        return True, [f"Found the deadline “{deadline.title}” that you added by hand to one of your projects."]
    return False, ["You own a project, but none of your projects has a deadline you added by hand. "
                   "Open the project and use Add deadline under Due and needed."]


async def _check_page_from_chat(user: User) -> tuple[bool, list[str]]:
    from app.models.artifact import Artifact

    page = await Artifact.find_one({"user_id": user.user_id, "source.kind": "chat_export", "deleted_at": None})
    if page:
        return True, [f"Found your Page “{page.title or 'Untitled'}”, saved from a chat transcript.",
                      "The Word export is a download, so this check can't see it."]
    return False, ["You have no Page saved from a chat transcript yet. In a chat, open Export conversation "
                   "and choose Save transcript as page."]


async def _check_scheduled_automation(user: User) -> tuple[bool, list[str]]:
    from app.models.automation import Automation

    found = await Automation.find({"user_id": user.user_id, "trigger_type": "schedule"}).to_list()
    if not found:
        return False, ["You have no automation with a Schedule trigger yet. Create one from Automations, "
                       "New, and finish with Save paused."]
    paused = [a for a in found if not a.enabled]
    if paused:
        return True, [f"Found your scheduled automation “{paused[0].name}”. It is paused, so it will not run."]
    return True, [f"Found your scheduled automation “{found[0].name}”.",
                  "It is switched on and will run on its schedule. Pause or delete it if it was only for practice."]


_CHECKS = {
    "regulation_question": _check_regulation_question,
    "project_deadline": _check_project_deadline,
    "page_from_chat": _check_page_from_chat,
    "scheduled_automation": _check_scheduled_automation,
}


async def check_challenge(user: User, challenge_id: str) -> dict | None:
    """Look in the learner's own workspace for what the challenge asks them to
    make. Read-only; None for an unknown challenge."""
    challenge = get_challenge(challenge_id)
    if challenge is None:
        return None
    complete, feedback = await _CHECKS[challenge_id](user)
    return _result(challenge, bool(complete), feedback)
