"""Optional practice challenges (#1284): real features, read-only checks, no credit.

A learner who finished the course asked for more challenges to try out more
of the product. These pin that each challenge names controls the app really
has, that its check finds the learner's own work and nobody else's, and that
practice stays apart from grading: nothing is saved, no progress is read and
what a module needs to pass is what it was.
"""

import inspect
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.services import certification_practice as practice
from app.services import certification_service as svc
from app.services.builtin_kbs import SEED_TITLES, matching_seed_ids
from app.services.certification_programs import PROGRAMS
from app.services.certification_versions.catalog import CourseCatalog

FRONTEND = Path(__file__).resolve().parents[2] / "frontend/src"
DATA = Path(__file__).resolve().parents[1] / "certification-data"
USER = SimpleNamespace(user_id="learner1")


def _challenge(challenge_id: str) -> practice.PracticeChallenge:
    found = practice.get_challenge(challenge_id)
    assert found is not None
    return found


# --- The challenges -----------------------------------------------------------

def test_there_are_four_short_challenges_each_with_a_check():
    ids = [c.id for c in practice.CHALLENGES]
    assert ids == ["regulation_question", "project_deadline", "page_from_chat", "scheduled_automation"]
    assert set(ids) == set(practice._CHECKS)
    for challenge in practice.CHALLENGES:
        assert 5 <= len(challenge.steps) <= 7
        assert challenge.minutes in ("5 minutes", "5 to 10 minutes")
        assert challenge.check_looks_for and challenge.summary and challenge.feature
        assert all(step.count("**") % 2 == 0 for step in challenge.steps)


# Every control a step puts in bold, and where the app shows it.
LABELS = {
    "regulation_question": {
        "Searched a built-in knowledge base": ("components/chat/ChatPanel.tsx", "Searched a built-in knowledge base"),
        "Sources:": ("components/chat/ChatMessage.tsx", "Sources:"),
        "Searched but not used": ("components/chat/ChatMessage.tsx", "Searched but not used ("),
        "Knowledge": ("components/workspace/UtilityBar.tsx", "label: 'Knowledge'"),
        "Sample library": ("components/workspace/KnowledgePanel.tsx", "label: 'Sample library'"),
        "Open in Chat": ("components/library/ExploreTab.tsx", "Open in Chat"),
    },
    "project_deadline": {
        "Projects": ("components/workspace/UtilityBar.tsx", 'title="Projects"'),
        "New project": ("components/workspace/ProjectsPanel.tsx", "New project"),
        "Create a project": ("components/workspace/ProjectsPanel.tsx", "Create a project"),
        "Create": ("components/workspace/ProjectsPanel.tsx", "'Create'"),
        "Due and needed": ("components/chat/RAInbox.tsx", "Due and needed"),
        "Add deadline": ("components/chat/RAInbox.tsx", "Add deadline"),
        "Title": ("components/chat/RAInbox.tsx", "Title\n"),
        "Due date": ("components/chat/RAInbox.tsx", "Due date"),
        "Source": ("components/chat/RAInbox.tsx", "Source (optional)"),
        "Exit project": ("components/chat/ProjectChatBadge.tsx", "Exit project"),
        "Chat": ("components/workspace/UtilityBar.tsx", "label: 'Chat'"),
        "Build snapshot": ("components/projects/AwardSnapshotPanel.tsx", "'Build snapshot'"),
        "Award snapshot": ("components/projects/AwardSnapshotPanel.tsx", ">Award snapshot<"),
        "Delete": ("components/chat/RAInbox.tsx", "/> Delete"),
    },
    "page_from_chat": {
        "…": ("components/chat/ChatInput.tsx", "More chat options"),
        "Export conversation": ("components/chat/ChatExportActions.tsx", "'Export conversation'"),
        "Word (.docx)": ("components/chat/ChatExportActions.tsx", "'Word (.docx)'"),
        "Save transcript as page": ("components/chat/ChatExportActions.tsx", "'Save transcript as page'"),
        "Open saved page": ("components/chat/ChatExportActions.tsx", "Open saved page"),
        "Print / Save as PDF": ("components/artifacts/PagePrintLink.tsx", "Print / Save as PDF"),
        "Files": ("components/workspace/UtilityBar.tsx", "label: 'Files'"),
        "Pages": ("components/workspace/LeftPanel.tsx", "setFilesView('pages')"),
        "Advanced page options": ("pages/Artifacts.tsx", "Advanced page options"),
        "Delete page": ("pages/Artifacts.tsx", "/>Delete page</button>"),
    },
    "scheduled_automation": {
        "Automations": ("components/workspace/UtilityBar.tsx", "label: 'Automations'"),
        "New": ("components/workspace/AutomationsPanel.tsx", "New\n"),
        "Name": ("components/workspace/AutomationCreationWizard.tsx", "'Name', 'Trigger'"),
        "Trigger": ("components/workspace/AutomationCreationWizard.tsx", "'Name', 'Trigger'"),
        "Inputs": ("components/workspace/AutomationCreationWizard.tsx", "['Inputs']"),
        "Action": ("components/workspace/AutomationCreationWizard.tsx", "'Action', 'Review & create'"),
        "Review & create": ("components/workspace/AutomationCreationWizard.tsx", "'Review & create'"),
        "Schedule": ("components/workspace/AutomationCreationWizard.tsx", "label: 'Schedule'"),
        # Shown capitalised from the frequency list.
        "Weekly": ("components/workspace/ScheduleConfigFields.tsx", "['daily', 'weekly', 'monthly']"),
        "Runs on": ("components/workspace/ScheduleConfigFields.tsx", 'title="Runs on"'),
        "Specific documents": ("components/workspace/ScheduleConfigFields.tsx", "Specific documents"),
        "Choose documents": ("components/workspace/ScheduleConfigFields.tsx", "'Choose documents'"),
        # The picker's button counts what is ticked: "Add 1 Selected".
        "Add 1 Selected": ("components/shared/DocumentPickerDialog.tsx", "`Add ${selected.size > 0 ? `${selected.size} ` : ''}Selected`"),
        "Files": ("components/workspace/UtilityBar.tsx", "label: 'Files'"),
        "Run Workflow": ("components/workspace/AutomationCreationWizard.tsx", "label: 'Run Workflow'"),
        "Run Extraction": ("components/workspace/AutomationCreationWizard.tsx", "label: 'Run Extraction'"),
        "Sample library": ("components/workspace/ItemPickerModal.tsx", "label: 'Sample library'"),
        "Save paused": ("components/workspace/AutomationCreationWizard.tsx", "Save paused"),
        "Create & enable": ("components/workspace/AutomationCreationWizard.tsx", "Create &amp; enable"),
        "Paused": ("components/workspace/automationList.ts", "label: 'Paused'"),
        "More": ("components/workspace/AutomationEditorPanel.tsx", ">More</summary>"),
        "Delete automation": ("components/workspace/AutomationEditorPanel.tsx", "<span>Delete automation</span>"),
    },
}


@pytest.mark.parametrize("challenge", practice.CHALLENGES, ids=lambda c: c.id)
def test_every_control_a_challenge_names_is_in_the_app(challenge):
    text = " ".join([challenge.summary, *challenge.steps, challenge.clean_up])
    named = set(re.findall(r"\*\*(.+?)\*\*", text))
    known = LABELS[challenge.id]
    assert named == set(known), named ^ set(known)
    for label, (path, source) in known.items():
        assert source in (FRONTEND / path).read_text(), (label, path)


def test_the_suggested_question_is_one_chat_sends_to_a_built_in_knowledge_base():
    step = _challenge("regulation_question").steps[1]
    question = re.search(r"“(.+)”", step).group(1)
    assert matching_seed_ids(question) == ["kb-2cfr200"]
    assert SEED_TITLES["kb-2cfr200"] in _challenge("regulation_question").summary


def test_the_fallback_names_a_knowledge_base_the_check_counts():
    # Only a verified built-in (one with a seed_id) counts, so the step names one.
    challenge = _challenge("regulation_question")
    assert f"open “{SEED_TITLES['kb-2cfr200']}”" in challenge.steps[5]
    assert f"open {SEED_TITLES['kb-2cfr200']} from Knowledge" in inspect.getsource(practice._check_regulation_question)


def test_a_passage_searched_but_not_used_is_stored_as_the_check_skips_it():
    from app.services.chat_service import _mark_used_citations

    citations = [{"ref": 1, "kb_uuid": "kb1"}, {"ref": 2, "kb_uuid": "kb1"}]
    _mark_used_citations("The rate is 15 percent [S1].", citations)
    assert [c["used"] for c in citations] == [True, False]
    # The Sources list counts a citation as used unless it says otherwise.
    assert "return c.used !== false" in (FRONTEND / "utils/snippetRefs.ts").read_text()


def test_the_export_carries_source_references_as_the_page_challenge_says():
    from app.services import chat_export

    assert "Source references" in inspect.getsource(chat_export) or "evidence" in inspect.getsource(chat_export)
    # A Page saved from a transcript is that same export, stored.
    from app.services import transcript_pages
    assert "render_chat_export" in inspect.getsource(transcript_pages)
    assert "'kind': 'chat_export'" in inspect.getsource(transcript_pages)


def test_a_deadline_added_by_hand_is_stored_the_way_the_check_reads_it():
    from app.services import obligation_service

    source = inspect.getsource(obligation_service)
    assert re.search(r"created_by=user\.user_id,\s+entered_by_hand=True,\s+kind=\"deadline\"", source)


# --- The list -----------------------------------------------------------------

@pytest.mark.asyncio
async def test_the_list_says_practice_is_ungraded_and_reads_no_learner_data():
    with patch.object(practice, "_builtin_kb_uuids", AsyncMock(return_value=["kb1"])), \
         patch.object(svc, "get_progress", AsyncMock(side_effect=AssertionError("progress must not be read"))):
        listed = await practice.list_challenges()
    assert "not graded" in listed["note"] and "no XP or stars" in listed["note"]
    assert [c["id"] for c in listed["challenges"]] == [c.id for c in practice.CHALLENGES]
    assert all(c["available"] and c["unavailable_reason"] == "" for c in listed["challenges"])
    assert set(listed["challenges"][0]) == {"id", "title", "feature", "minutes", "summary", "steps",
                                            "check_looks_for", "clean_up", "available", "unavailable_reason"}


@pytest.mark.asyncio
async def test_a_site_without_built_in_knowledge_bases_says_so_on_that_challenge_only():
    with patch.object(practice, "_builtin_kb_uuids", AsyncMock(return_value=[])):
        listed = await practice.list_challenges()
        result = await practice.check_challenge(USER, "regulation_question")
    by_id = {c["id"]: c for c in listed["challenges"]}
    assert by_id["regulation_question"]["available"] is False
    assert "no built-in knowledge bases" in by_id["regulation_question"]["unavailable_reason"]
    assert all(c["available"] for cid, c in by_id.items() if cid != "regulation_question")
    assert result["complete"] is False and result["feedback"] == [practice.NO_BUILTIN_KBS]


# --- The checks ---------------------------------------------------------------

def _query(rows):
    """A Beanie find() whose chained calls end in to_list()."""
    query = MagicMock()
    query.sort.return_value = query
    query.limit.return_value = query
    query.to_list = AsyncMock(return_value=rows)
    return query


def _assert_practice_only(result, challenge_id, complete):
    assert result["challenge_id"] == challenge_id and result["complete"] is complete
    assert result["saved"] is False and result["credit_awarded"] is False
    assert result["feedback"] and all(isinstance(line, str) and line for line in result["feedback"])


@pytest.mark.asyncio
@pytest.mark.parametrize("message,complete", [(SimpleNamespace(id="m2"), True), (None, False)])
async def test_the_rule_question_check_looks_only_in_the_learners_recent_chats(message, complete):
    from app.models.chat import ChatConversation, ChatMessage

    chats = [SimpleNamespace(messages=["m1", "m2"]), SimpleNamespace(messages=["m3"])]
    with patch.object(practice, "_builtin_kb_uuids", AsyncMock(return_value=["kb1", "kb2"])), \
         patch.object(ChatConversation, "find", return_value=_query(chats)) as find, \
         patch.object(ChatMessage, "find_one", AsyncMock(return_value=message)) as find_one:
        result = await practice.check_challenge(USER, "regulation_question")
    find.assert_called_once_with({"user_id": "learner1"})
    find.return_value.sort.assert_called_once_with("-updated_at")
    find.return_value.limit.assert_called_once_with(50)
    find_one.assert_awaited_once_with({
        "_id": {"$in": ["m1", "m2", "m3"]}, "role": "assistant",
        "citations": {"$elemMatch": {"kb_uuid": {"$in": ["kb1", "kb2"]}, "used": {"$ne": False}}},
    })
    _assert_practice_only(result, "regulation_question", complete)


@pytest.mark.asyncio
async def test_a_learner_with_no_chats_is_not_checked_against_every_message():
    from app.models.chat import ChatConversation, ChatMessage

    with patch.object(practice, "_builtin_kb_uuids", AsyncMock(return_value=["kb1"])), \
         patch.object(ChatConversation, "find", return_value=_query([])), \
         patch.object(ChatMessage, "find_one", AsyncMock()) as find_one:
        result = await practice.check_challenge(USER, "regulation_question")
    find_one.assert_not_awaited()
    _assert_practice_only(result, "regulation_question", False)


@pytest.mark.asyncio
@pytest.mark.parametrize("projects,deadline,complete,says", [
    ([], None, False, "don't own a project"),
    ([SimpleNamespace(uuid="p1")], None, False, "Add deadline"),
    ([SimpleNamespace(uuid="p1"), SimpleNamespace(uuid="p2")], SimpleNamespace(title="Final technical report"), True,
     "Final technical report"),
])
async def test_the_project_check_needs_a_hand_added_deadline_on_a_project_the_learner_owns(projects, deadline, complete, says):
    from app.models.obligation import Obligation
    from app.models.project import Project

    with patch.object(Project, "find", return_value=_query(projects)) as find, \
         patch.object(Obligation, "find_one", AsyncMock(return_value=deadline)) as find_one:
        result = await practice.check_challenge(USER, "project_deadline")
    find.assert_called_once_with({"owner_user_id": "learner1"})
    if projects:
        find_one.assert_awaited_once_with({
            "project_uuid": {"$in": [p.uuid for p in projects]}, "kind": "deadline", "entered_by_hand": True,
            "created_by": "learner1", "status": {"$ne": "superseded"},
        })
    else:
        find_one.assert_not_awaited()
    _assert_practice_only(result, "project_deadline", complete)
    assert says in " ".join(result["feedback"])


@pytest.mark.asyncio
@pytest.mark.parametrize("page,complete", [(SimpleNamespace(title="Rule question"), True), (None, False)])
async def test_the_page_check_needs_the_learners_own_undeleted_transcript_page(page, complete):
    from app.models.artifact import Artifact

    with patch.object(Artifact, "find_one", AsyncMock(return_value=page)) as find_one:
        result = await practice.check_challenge(USER, "page_from_chat")
    find_one.assert_awaited_once_with({"user_id": "learner1", "source.kind": "chat_export", "deleted_at": None})
    _assert_practice_only(result, "page_from_chat", complete)


@pytest.mark.asyncio
@pytest.mark.parametrize("automations,complete,says", [
    ([], False, "Save paused"),
    ([SimpleNamespace(name="Practice: weekly intake check", enabled=False)], True, "It is paused"),
    ([SimpleNamespace(name="Monday intake", enabled=True)], True, "switched on and will run"),
    ([SimpleNamespace(name="Monday intake", enabled=True), SimpleNamespace(name="Practice", enabled=False)], True, "“Practice”"),
])
async def test_the_automation_check_finds_a_schedule_and_says_whether_it_will_run(automations, complete, says):
    from app.models.automation import Automation

    with patch.object(Automation, "find", return_value=_query(automations)) as find:
        result = await practice.check_challenge(USER, "scheduled_automation")
    find.assert_called_once_with({"user_id": "learner1", "trigger_type": "schedule"})
    _assert_practice_only(result, "scheduled_automation", complete)
    assert says in " ".join(result["feedback"])


# --- The routes ---------------------------------------------------------------

def test_the_routes_are_two_reads_under_certification_practice():
    from app.main import app

    paths = app.openapi()["paths"]
    routes = {path: sorted(methods) for path, methods in paths.items() if path.startswith("/api/certification/practice")}
    assert routes == {
        "/api/certification/practice": ["get"],
        "/api/certification/practice/{challenge_id}/check": ["get"],
    }


@pytest.mark.asyncio
async def test_an_unknown_challenge_is_not_found():
    from app.routers.certification_practice import check_practice_challenge

    assert await practice.check_challenge(USER, "workflow_design") is None
    with pytest.raises(HTTPException) as refused:
        await check_practice_challenge("workflow_design", USER)
    assert refused.value.status_code == 404


# --- Practice stays apart from grading ----------------------------------------

def test_practice_code_never_touches_certification_progress_or_writes():
    from app.routers import certification_practice as router

    for module in (practice, router):
        source = inspect.getsource(module)
        code = "\n".join(line for line in source.split('"""')[2].splitlines() if not line.strip().startswith("#"))
        for forbidden in ("certification_service", "CertificationProgress", "get_progress", "complete_module",
                          "validate_module", ".save(", ".insert(", ".update(", "update_one", ".delete(", "$set"):
            assert forbidden not in code, (module.__name__, forbidden)


@pytest.mark.asyncio
async def test_a_complete_check_reads_no_progress_and_awards_nothing():
    from app.models.artifact import Artifact

    with patch.object(Artifact, "find_one", AsyncMock(return_value=SimpleNamespace(title="Page"))), \
         patch.object(svc, "get_progress", AsyncMock(side_effect=AssertionError("progress must not be read"))) as progress, \
         patch.object(svc, "complete_module", AsyncMock(side_effect=AssertionError("no completion"))) as complete:
        result = await practice.check_challenge(USER, "page_from_chat")
    assert result["complete"] is True and result["credit_awarded"] is False
    progress.assert_not_awaited()
    complete.assert_not_awaited()


def test_required_modules_exercises_and_credit_are_what_they_were():
    assert PROGRAMS["architect"].module_ids == (
        "foundations", "process_mapping", "workflow_design", "extraction_engine", "multi_step", "advanced_nodes",
        "output_delivery", "validation_qa", "batch_processing", "governance",
    )
    assert PROGRAMS["ai_literacy"].module_ids == ("ai_literacy",)
    order = svc.course_module_order()
    assert len(order) == 11 and not set(order) & {c.id for c in practice.CHALLENGES}
    assert sum(svc.course_module_xp().values()) == 1850
    current = json.loads((DATA / "exercises.json").read_text())
    frozen = CourseCatalog().load("legacy-2026-10-02.1", preview=True).json("exercises.json")
    assert list(current) == list(frozen)
    for module_id, exercise in current.items():
        for key in ("documents", "expected_fields", "expected_values", "star_criteria"):
            assert exercise[key] == frozen[module_id][key], (module_id, key)
        assert "practice challenge" not in json.dumps(exercise).lower()


REFLECTIONS = {
    "ai_literacy": ("experience", "comfort", "concern"),
    "workflow_design": ("step_splitting", "pattern", "concern", "human_role"),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("module_id", sorted(REFLECTIONS))
@pytest.mark.parametrize("answered", [True, False])
async def test_module_validators_give_the_same_outcomes_on_the_same_answers(module_id, answered):
    keys = REFLECTIONS[module_id]
    answers = {key: "a" for key in (keys if answered else keys[:-1])}
    prog = SimpleNamespace(modules={module_id: {"self_assessment": answers}})
    with patch.object(svc, "get_progress", AsyncMock(return_value=prog)):
        result = await getattr(svc, f"_validate_{module_id}")("learner1")
    assert (result["passed"], result["stars"]) == ((True, 3) if answered else (False, 0))
