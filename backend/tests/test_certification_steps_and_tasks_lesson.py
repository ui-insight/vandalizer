"""Workflow Design teaches steps and tasks before the first workflow lab (#1283).

Feedback from a learner who finished the course: "expand on tasks vs steps
to give more examples of when a user might want to run multiple tasks at the
same time". The model was first explained in Advanced Nodes, three modules
after learners start building workflows.

The lesson is teaching only. These tests pin that it says what the engine and
the editor do, that it reaches a learner already partway through the module
without touching anything else they saved, and that grading is unchanged.
"""

import hashlib
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services import certification_service as svc
from app.services.certification_programs import PROGRAMS
from app.services.certification_versions.catalog import CourseCatalog
from app.services.workflow_engine import MultiTaskNode, Node, WorkflowEngine

DATA = Path(__file__).resolve().parents[1] / "certification-data"
FRONTEND = Path(__file__).resolve().parents[2] / "frontend/src/components"
LESSON_ID = "workflow_design.steps-and-tasks"
BEFORE = "workflow_design.when-to-split-when-to-combine"
ORIGINAL = [
    "workflow_design.from-process-map-to-workflow-architecture",
    "workflow_design.the-extract-reason-deliver-pattern",
    "workflow_design.designing-for-your-reviewer",
    "workflow_design.walkthrough-designing-a-compliance-review-pipeline",
    BEFORE,
    "workflow_design.worked-example-designing-subaward-intake",
    "workflow_design.chat-driven-workflow-design-v5-0",
    "workflow_design.glossary-review",
]


def _lessons() -> list[dict]:
    return json.loads((DATA / "lessons.json").read_text())["workflow_design"]["lessons"]


def _lesson() -> dict:
    return next(row for row in _lessons() if row["id"] == LESSON_ID)


# --- The lesson is in the live course, and only there -----------------------

def test_the_lesson_follows_the_step_boundary_lesson_and_keeps_every_original():
    ids = [row["id"] for row in _lessons()]
    assert ids.index(LESSON_ID) == ids.index(BEFORE) + 1
    assert [i for i in ids if i != LESSON_ID] == ORIGINAL


def test_chat_and_the_panel_serve_the_same_lesson():
    panel = next(m for m in json.loads((DATA / "panel-modules.json").read_text()) if m["id"] == "workflow_design")
    shown = next(row for row in panel["lessons"] if row["id"] == LESSON_ID)
    lesson = _lesson()
    assert shown["content"] == lesson["content"]
    assert shown["knowledgeCheck"] == lesson["knowledge_check"]
    assert shown["diagram"] == lesson["diagram"] == "steps-and-tasks"
    # The diagram key is one the lesson card can draw, with a text equivalent.
    card = (FRONTEND / "certification/LessonContent.tsx").read_text()
    assert card.count("'steps-and-tasks':") == 2


def test_the_frozen_course_package_does_not_gain_the_lesson():
    package = CourseCatalog().load("legacy-2026-10-02.1", preview=True)
    frozen = [row["id"] for row in package.json("lessons.json")["workflow_design"]["lessons"]]
    assert frozen == ORIGINAL


def test_the_quick_check_sorts_three_tasks_into_two_steps():
    check = svc.lesson_check(_lesson())
    assert check is not None
    right = [o for o in check["options"] if o["correct"] is True]
    assert len(check["options"]) == 3 and len(right) == 1
    assert right[0]["text"] == "Put A and B in step 1, and C in step 2."
    assert all(o["explanation"] for o in check["options"])
    # Chat gets the question without the answer key.
    assert "correct" not in json.dumps(svc.lesson_check_for_learner(_lesson()))


def test_the_lesson_gives_two_parallel_examples_and_a_counter_example():
    content = _lesson()["content"]
    for heading in ("**Steps run in order.**", "**Tasks in a step run at the same time.**",
                    "**When tasks can share a step.**", "**When a task needs a later step.**", "**Practice:**"):
        assert heading in content
    assert "*Independent checks on one document.*" in content
    assert "*Different groups of fields.*" in content


# --- What the lesson says is what the product does --------------------------

def test_every_editor_label_the_lesson_names_is_in_the_workflow_editor():
    editor = (FRONTEND / "workspace/WorkflowEditorPanel.tsx").read_text()
    content = _lesson()["content"]
    labels = {"ADD STEP": "ADD STEP", "ADD A TASK": "'ADD A TASK'", "Tasks": "label: 'Tasks'",
              "Input": "label: 'Input'", "Output": "label: 'Output'"}
    for label, source in labels.items():
        assert f"**{label}**" in content
        assert source in editor, label
    # The task names are the ones the Add a task list shows.
    assert "label: 'Extractions'" in editor and "Extractions task" in content
    assert "label: 'Prompts'" in editor and "Prompts task" in content
    # The editor makes the same two claims on a step's Tasks and Output tabs.
    assert "they run at the same time" in editor
    assert re.search(r"collected <strong>in the order listed below</strong>\s+into a single list", editor)
    # The aside on a task's own input quotes the task editor's Advanced option.
    assert "**Advanced**" in content and re.search(r"\n\s+Advanced\n", editor)
    option = "Give this task a different input from the rest of the step"
    assert f"“{option}”" in content and option in editor


class _Task(Node):
    def __init__(self, name: str, run):
        super().__init__(name)
        self._run = run

    def process(self, inputs: dict) -> dict:
        return {"output": self._run(inputs), "step_name": self.name}


def test_tasks_in_a_step_run_together_on_the_same_input_and_combine_in_listed_order():
    both_running = threading.Barrier(2, timeout=10)
    first_may_finish = threading.Event()
    seen: dict[str, object] = {}

    def first(inputs):
        seen["first"] = inputs["output"]
        both_running.wait()          # passes only if the sibling is running too
        first_may_finish.wait(10)    # finishes last
        return "first result"

    def second(inputs):
        seen["second"] = inputs["output"]
        both_running.wait()
        first_may_finish.set()       # finishes first
        return "second result"

    step = MultiTaskNode("Check the proposal")
    step.max_workers = 2
    step.add_tasks([_Task("First", first), _Task("Second", second)])
    out = step.process({"output": "the proposal"})
    # Same input, neither saw the other's result, and the list follows the
    # order the tasks are listed in, not the order they finished.
    assert seen == {"first": "the proposal", "second": "the proposal"}
    assert out["output"] == ["first result", "second result"]


def test_the_next_step_starts_after_every_task_and_receives_the_list():
    order: list[str] = []

    def task(label):
        def run(inputs):
            order.append(label)
            return f"{label} result"
        return run

    def memo(inputs):
        order.append("memo")
        return f"memo from {inputs['output']}"

    engine = WorkflowEngine()
    one, two = MultiTaskNode("Check the proposal"), MultiTaskNode("Draft the memo")
    one.add_tasks([_Task("A", task("a")), _Task("B", task("b"))])
    two.add_task(_Task("C", memo))
    engine.add_node(one)
    engine.add_node(two)
    engine.connect(one, two)
    final, steps = engine.execute(initial_output={"output": "the proposal"})
    assert order[-1] == "memo" and sorted(order[:2]) == ["a", "b"]
    assert steps[0]["output"] == ["a result", "b result"]
    assert final == "memo from ['a result', 'b result']"


def test_a_one_task_step_passes_its_output_straight_through():
    step = MultiTaskNode("Draft the memo")
    step.add_task(_Task("C", lambda inputs: "the memo"))
    assert step.process({"output": "the proposal"})["output"] == "the memo"
    assert "passes that task’s output straight through, not as a list of one" in _lesson()["content"]


def test_a_failed_task_fails_the_step_and_the_next_step_does_not_run():
    ran: list[str] = []

    def fails(inputs):
        raise RuntimeError("could not read the budget table")

    def later(inputs):
        ran.append("later")
        return "memo"

    engine = WorkflowEngine()
    one, two = MultiTaskNode("Check the proposal"), MultiTaskNode("Draft the memo")
    one.add_tasks([_Task("A", lambda inputs: "fine"), _Task("B", fails)])
    two.add_task(_Task("C", later))
    engine.add_node(one)
    engine.add_node(two)
    engine.connect(one, two)
    with pytest.raises(RuntimeError, match="budget table"):
        engine.execute(initial_output={"output": "the proposal"})
    assert ran == []


def test_the_server_limits_how_many_tasks_run_at_once():
    from app.config import Settings

    assert "workflow_step_max_parallel_tasks" in Settings.model_fields
    with patch("app.config.Settings", return_value=SimpleNamespace(workflow_step_max_parallel_tasks=3)):
        assert MultiTaskNode("Step").max_workers == 3


# --- It reaches a learner partway through, and nothing else moves -----------

def _progress(read, module=None):
    return SimpleNamespace(
        id="p1", unlocked=False, learning_position=None, selected_program="architect",
        lessons_read={"workflow_design": list(read)}, modules={"workflow_design": module or {}},
    )


async def _gate(prog):
    with patch.object(svc, "get_progress", AsyncMock(return_value=prog)):
        return await svc.lesson_gate("u1", "workflow_design")


@pytest.mark.asyncio
async def test_a_learner_who_read_the_original_lessons_has_one_lesson_left():
    gate = await _gate(_progress(ORIGINAL))
    assert gate["lesson_count"] == 9
    assert gate["unread_lessons"] == [6] and gate["next_lesson"] == 6
    assert gate["lessons_read"] == [1, 2, 3, 4, 5, 7, 8, 9]


@pytest.mark.asyncio
async def test_a_learner_partway_keeps_every_lesson_already_read():
    gate = await _gate(_progress(ORIGINAL[:3]))
    assert gate["lessons_read"] == [1, 2, 3] and gate["next_lesson"] == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("module", [
    {"completed": True, "stars": 3},
    {"attempts": 1},
    {"self_assessment": {"step_splitting": "a"}},
])
async def test_a_learner_who_started_or_finished_the_module_is_not_sent_back(module):
    assert await _gate(_progress(ORIGINAL, module)) is None


@pytest.mark.asyncio
async def test_passing_the_check_records_the_lesson_and_writes_nothing_else():
    prog = _progress(ORIGINAL)
    collection = MagicMock(update_one=AsyncMock())
    right = next(n for n, o in enumerate(_lesson()["knowledge_check"]["options"]) if o["correct"])
    with patch.object(svc, "get_progress", AsyncMock(return_value=prog)), \
         patch.object(svc.CertificationProgress, "get_motor_collection", return_value=collection):
        wrong = await svc.answer_lesson_check("u1", "workflow_design", LESSON_ID, 0)
        assert wrong["correct"] is False and wrong["unread_lessons"] == [6]
        collection.update_one.assert_not_awaited()
        passed = await svc.answer_lesson_check("u1", "workflow_design", LESSON_ID, right)
    assert passed["correct"] is True and passed["unread_lessons"] == []
    collection.update_one.assert_awaited_once_with(
        {"_id": "p1"}, {"$addToSet": {"lessons_read.workflow_design": {"$each": [LESSON_ID]}}},
    )
    assert prog.modules == {"workflow_design": {}}


# --- Grading is unchanged ---------------------------------------------------

def test_required_modules_and_credit_are_unchanged():
    assert PROGRAMS["architect"].module_ids == (
        "foundations", "process_mapping", "workflow_design", "extraction_engine", "multi_step", "advanced_nodes",
        "output_delivery", "validation_qa", "batch_processing", "governance",
    )
    assert PROGRAMS["ai_literacy"].module_ids == ("ai_literacy",)
    assert svc.course_module_xp()["workflow_design"] == 100
    assert sum(svc.course_module_xp().values()) == 1850 and len(svc.course_module_order()) == 11


def test_only_the_stated_lesson_count_changed_in_the_exercise():
    current = json.loads((DATA / "exercises.json").read_text())
    frozen = CourseCatalog().load("legacy-2026-10-02.1", preview=True).json("exercises.json")
    for module_id, exercise in current.items():
        for key in ("documents", "expected_fields", "expected_values", "star_criteria"):
            assert exercise[key] == frozen[module_id][key], (module_id, key)
    # Before this lesson the module's exercise was exactly this, with "8 lessons"
    # in the first step of each list: overview, star criteria and every other
    # step are byte for byte what they were.
    design = json.dumps(current["workflow_design"], sort_keys=True, ensure_ascii=False)
    assert design.count("9 lessons") == 2
    assert hashlib.sha256(design.replace("9 lessons", "8 lessons").encode()).hexdigest() == (
        "6c0f842bff060a69163241a57405d89cfbcc8d1a09e5408df4df47d4092e36cb")
    assert current["workflow_design"]["star_criteria"] == {
        "3": "Complete all 4 design reflection questions (everyone earns 3 stars)"}


ANSWERS = {"step_splitting": "a", "pattern": "b", "concern": "c", "human_role": "d"}


@pytest.mark.asyncio
@pytest.mark.parametrize("answers,read,passed,stars", [
    (ANSWERS, [], True, 3),                       # reading is not graded
    (ANSWERS, ORIGINAL + [LESSON_ID], True, 3),
    ({k: v for k, v in ANSWERS.items() if k != "human_role"}, ORIGINAL + [LESSON_ID], False, 0),
    ({}, ORIGINAL + [LESSON_ID], False, 0),
])
async def test_the_module_still_passes_on_its_four_reflection_answers(answers, read, passed, stars):
    prog = SimpleNamespace(modules={"workflow_design": {"self_assessment": answers}},
                           lessons_read={"workflow_design": read})
    with patch.object(svc, "get_progress", AsyncMock(return_value=prog)):
        result = await svc._validate_workflow_design("u1")
    assert (result["passed"], result["stars"]) == (passed, stars)
    assert [c["name"] for c in result["checks"]] == ["Design reflection completed"]
