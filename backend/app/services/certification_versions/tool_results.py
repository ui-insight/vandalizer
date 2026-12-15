"""Strict display contracts for certification chat results.

These validate response shape, not learner competence. A bad write response is
uncertain: inspect existing state rather than invoking the operation again.
"""
from typing import ParamSpec, Self
from collections.abc import Awaitable, Callable
from functools import wraps
import logging
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

logger = logging.getLogger(__name__)
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Count = Annotated[int, Field(ge=0)]
Stars = Annotated[int, Field(ge=0, le=3)]


class Result(BaseModel):
    model_config = ConfigDict(strict=True, extra='allow')
    enrollment_id: Text | None = None
    course_version: Text | None = None
    course_title: Text | None = None
    manifest_sha256: Text | None = None
    maximum_stars: Annotated[int, Field(ge=1, le=3)] | None = None
    credit_basis: Literal['required_outcomes', 'legacy_rubric'] | None = None
    # A newer course is offered for comparison; the pinned course is unchanged.
    optional_update_available: bool | None = None

    @model_validator(mode='after')
    def identity(self) -> Self:
        if self.enrollment_id and not all((self.course_version, self.course_title, self.manifest_sha256)):
            raise ValueError('An enrolled result requires its complete course identity')
        if (self.maximum_stars is None) != (self.credit_basis is None):
            raise ValueError('Reward metadata requires both its scale and credit basis')
        if self.credit_basis == 'required_outcomes' and self.maximum_stars != 1:
            raise ValueError('Required-outcome credit has one completion threshold')
        if (self.maximum_stars is not None and 'stars' in type(self).model_fields
                and getattr(self, 'stars') > self.maximum_stars):
            raise ValueError('Stars cannot exceed the pinned course scale')
        return self


class SavedOutcome(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    outcome_id: Text
    state: Literal['supported', 'revision_required', 'selection_required', 'assessment_pending', 'grading_unavailable']


class SavedAssessment(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    scenario_attempt_id: Text
    status: Literal['requirements_supported', 'revision_required', 'selection_required', 'assessment_pending',
                    'grading_unavailable', 'unavailable']
    outcomes: list[SavedOutcome]
    next_step: Text
    credit_awarded: Literal[False]

    @model_validator(mode='after')
    def readable(self) -> Self:
        if (self.status == 'unavailable') != (not self.outcomes):
            raise ValueError('Only an unreadable saved assessment omits its outcomes')
        return self


class ModuleRow(BaseModel):
    model_config = ConfigDict(strict=True, extra='allow')
    module_id: Text
    title: Text
    xp: Count
    completed: bool
    stars: Stars
    # Historical retained cards may predate the completion precondition.
    attempts: Count | None = None
    # Base XP plus every star's bonus; absent on cards saved before it existed.
    max_xp: Count | None = None
    # Saved earned XP, not the module's base XP; absent on historical rows.
    xp_earned: Count | None = None
    xp_carried: Count | None = None
    saved_assessment: SavedAssessment | None = None

    @model_validator(mode='after')
    def reward_range(self) -> Self:
        if self.max_xp is not None and self.max_xp < self.xp:
            raise ValueError('A module cannot award less than its base XP')
        return self


class ProgressionSummary(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    policy_id: Text
    state: Literal['design_draft', 'release_candidate']
    required_modules: Annotated[int, Field(gt=0)]
    required_outcomes: Annotated[int, Field(gt=0)]
    base_xp_total: Annotated[int, Field(gt=0)]
    rules: list[Text] = Field(min_length=1)


class ProgressResult(Result):
    total_xp: Count
    level: Text
    certified: bool
    modules_completed: Count
    modules_total: Annotated[int, Field(gt=0)]
    next_module_id: Text | None
    modules: list[ModuleRow] = Field(min_length=1)
    progression_policy: ProgressionSummary | None = None

    @model_validator(mode='after')
    def counts(self) -> Self:
        ids = [row.module_id for row in self.modules]
        completed = sum(row.completed for row in self.modules)
        if len(set(ids)) != len(ids) or self.modules_total != len(ids) or self.modules_completed != completed:
            raise ValueError('Module counts and identities must match their rows')
        if self.certified and completed != len(ids):
            raise ValueError('Certified progress cannot omit required completed modules')
        if self.next_module_id and not any(row.module_id == self.next_module_id and not row.completed for row in self.modules):
            raise ValueError('The next module must be an incomplete course module')
        if self.maximum_stars is not None and any(row.stars > self.maximum_stars for row in self.modules):
            raise ValueError('Module stars cannot exceed the pinned course scale')
        if self.progression_policy is not None and (
                not self.enrollment_id or self.credit_basis != 'required_outcomes'
                or self.progression_policy.required_modules != self.modules_total
                or self.progression_policy.base_xp_total != sum(row.xp for row in self.modules)):
            raise ValueError('Progression policy must match the pinned course and module rewards')
        return self


class RequiredOutcome(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    outcome_id: Text
    statement: Text
    method: Literal['deterministic', 'scenario_choice', 'structured_review']


class ModuleResult(Result):
    module_id: Text
    title: Text
    xp: Count
    completed: bool
    stars: Stars
    # Historical retained cards may predate the completion precondition.
    attempts: Count | None = None
    # Base XP plus every star's bonus, and the per-star bonus, when known.
    max_xp: Count | None = None
    star_bonus_xp: Count | None = None
    xp_earned: Count | None = None
    xp_carried: Count | None = None
    overview: str
    instructions: list[Text]
    agent_guidance: list[Text] = Field(default_factory=list)
    lesson_titles: list[Text]
    expected_fields: list[Text]
    star_criteria: dict[str, Text]
    sample_documents: list[Text]
    provisioned_docs: list[Text]
    assessment_keys: list[Text]
    assessment_questions: list[dict]
    assessment_mode: Literal['legacy_reflection', 'legacy_practical', 'selected_saved_outcomes'] | None = None
    required_outcomes: list[RequiredOutcome] = Field(default_factory=list)
    selected_outcome_completion: bool = False
    scenario_case_count: Count | None = None
    saved_assessment: SavedAssessment | None = None

    @model_validator(mode='after')
    def criteria(self) -> Self:
        if not set(self.star_criteria) <= {'1', '2', '3'}:
            raise ValueError('Star criteria must name supported star counts')
        ids = [outcome.outcome_id for outcome in self.required_outcomes]
        if self.assessment_mode == 'selected_saved_outcomes':
            if (not ids or len(ids) != len(set(ids)) or self.assessment_keys or self.assessment_questions
                    or any(not identity.startswith(self.module_id + '.') for identity in ids)):
                raise ValueError('Selected-outcome instructions must match this module without legacy reflection keys')
        elif self.required_outcomes or self.selected_outcome_completion:
            raise ValueError('Outcome requirements cannot be attached to a legacy assessment route')
        return self


class KnowledgeOption(BaseModel):
    model_config = ConfigDict(strict=True, extra='allow')
    text: Text
    correct: bool
    explanation: Text


class KnowledgeCheck(BaseModel):
    model_config = ConfigDict(strict=True, extra='allow')
    question: Text
    options: list[KnowledgeOption] = Field(min_length=2)

    @model_validator(mode='after')
    def one_answer(self) -> Self:
        if sum(option.correct for option in self.options) != 1:
            raise ValueError('Practice requires exactly one correct answer')
        return self


class LessonCheckPrompt(BaseModel):
    """A lesson's knowledge check as chat sees it: no answer key."""
    model_config = ConfigDict(strict=True, extra='forbid')
    question: Text
    options: list[Text] = Field(min_length=2)


class LessonResult(Result):
    module_id: Text
    module_title: Text
    title: Text
    content: Text
    objective: str
    lesson_number: Annotated[int, Field(gt=0)]
    lesson_count: Annotated[int, Field(gt=0)]
    is_last: bool
    knowledge_check: KnowledgeCheck | None = None
    lesson_check: LessonCheckPrompt | None = None
    diagram: str | None = None

    @model_validator(mode='after')
    def position(self) -> Self:
        if self.lesson_number > self.lesson_count or self.is_last != (self.lesson_number == self.lesson_count):
            raise ValueError('Lesson position must agree with the course sequence')
        return self


class CheckRow(BaseModel):
    model_config = ConfigDict(strict=True, extra='allow')
    role: Literal['required', 'advisory'] | None = None
    name: Text
    passed: bool
    detail: str


class CheckResult(Result):
    module_id: Text
    title: Text
    passed: bool
    stars: Stars
    checks: list[CheckRow] = Field(min_length=1)
    # The counter a following completion is fenced against. Optional so cards
    # saved before checks carried it stay readable.
    expected_attempts: Count | None = None
    # Read-only projection from this exact check and current saved progress.
    base_xp: Count | None = None
    star_bonus_xp: Count | None = None
    base_xp_to_award: Count | None = None
    star_bonus_to_award: Count | None = None
    xp_to_award: Count | None = None
    total_xp_after: Count | None = None
    modules_completed_after: Count | None = None
    modules_total: Count | None = None
    certified_after: bool | None = None

    @model_validator(mode='after')
    def required_summary(self) -> Self:
        if any(check.role is not None for check in self.checks):
            required = [check for check in self.checks if check.role == 'required']
            if (any(check.role is None for check in self.checks) or not required
                    or self.passed != all(check.passed for check in required)):
                raise ValueError('The summary must match every required check')
        if self.xp_to_award is not None:
            if (self.base_xp_to_award is None or self.star_bonus_to_award is None
                    or self.xp_to_award != self.base_xp_to_award + self.star_bonus_to_award):
                raise ValueError('Projected XP must equal its base and star-bonus parts')
            if (self.total_xp_after is None or self.modules_completed_after is None or self.modules_total is None
                    or self.certified_after is None or self.modules_total < 1
                    or not 1 <= self.modules_completed_after <= self.modules_total
                    or self.certified_after != (self.modules_completed_after == self.modules_total)):
                raise ValueError('Projected module counts and certification must agree')
        return self


class CompletionResult(Result):
    module_id: Text
    title: Text
    stars: Stars
    xp_earned: Count
    total_xp: Count
    level: Text
    level_up: bool
    certified: bool
    credit_origin: Literal['transferred'] | None = None
    xp_carried: Count | None = None
    source_enrollment_id: Text | None = None
    # What made up the award; absent on receipts saved before they were sent.
    base_xp: Count | None = None
    star_bonus_xp: Count | None = None
    base_xp_awarded: Count | None = None
    star_bonus_awarded: Count | None = None
    modules_completed: Count | None = None
    modules_total: Count | None = None
    next_module_id: Text | None = None

    @model_validator(mode='after')
    def reward(self) -> Self:
        if self.xp_earned > self.total_xp:
            raise ValueError('Awarded XP cannot exceed the resulting total')
        if self.credit_origin == 'transferred':
            if self.xp_earned != 0 or self.xp_carried is None or self.xp_carried > self.total_xp or not self.source_enrollment_id:
                raise ValueError('Transferred credit must separate carried XP from new rewards')
        elif self.xp_carried is not None or self.source_enrollment_id is not None:
            raise ValueError('Transfer metadata requires its explicit credit origin')
        if self.base_xp_awarded is not None or self.star_bonus_awarded is not None:
            if (self.base_xp_awarded is None or self.star_bonus_awarded is None
                    or self.xp_earned != self.base_xp_awarded + self.star_bonus_awarded):
                raise ValueError('Confirmed XP must equal its base and star-bonus parts')
        if self.modules_completed is not None:
            if (self.modules_completed is None or self.modules_total is None or self.modules_total < 1
                    or not 0 <= self.modules_completed <= self.modules_total
                    or self.certified != (self.modules_completed == self.modules_total)):
                raise ValueError('Confirmed module counts and certification must agree')
        return self


class ProvisionResult(Result):
    module_id: Text
    provisioned_docs: list[Text]
    document_names: list[Text]
    folder: Text
    message: Text


class ReflectionResult(Result):
    module_id: Text
    stored: bool
    message: Text
    # Exact saved state; optional so historical reflection cards stay readable.
    saved_answers: dict[str, str] | None = None
    answered_keys: list[Text] | None = None
    remaining_keys: list[Text] | None = None
    assessment_complete: bool | None = None
    next_question: dict | None = None

    @model_validator(mode='after')
    def saved(self) -> Self:
        if self.stored is not True:
            raise ValueError('A saved-answer response must confirm storage')
        if self.assessment_complete is not None:
            if self.remaining_keys is None or self.assessment_complete != (len(self.remaining_keys) == 0):
                raise ValueError('Reflection completion must agree with remaining answers')
            if not self.assessment_complete and self.next_question is None:
                raise ValueError('An incomplete reflection needs its next question')
            if self.assessment_complete and self.next_question is not None:
                raise ValueError('A complete reflection cannot have a next question')
        return self


P = ParamSpec('P')


def certification_result(schema: type[Result]) -> Callable[[Callable[P, Awaitable[dict]]], Callable[P, Awaitable[dict]]]:
    """Keep the original payload and signature; never coerce or repeat work."""
    def decorate(function: Callable[P, Awaitable[dict]]) -> Callable[P, Awaitable[dict]]:
        @wraps(function)
        async def wrapped(*args: P.args, **kwargs: P.kwargs) -> dict:
            try:
                result = await function(*args, **kwargs)
                if isinstance(result, dict) and isinstance(result.get('error'), str) and result['error'].strip():
                    return result
                # An approval preview awards nothing and has no result to
                # check; validated against the result schema it read as an
                # unconfirmable response.
                if isinstance(result, dict) and result.get('needs_confirmation') is True:
                    return result
                schema.model_validate(result)
                return result
            except (ValidationError, KeyError, TypeError, AttributeError) as exc:
                # Log the operation and exception type only: validation errors
                # may contain learner answers or source data.
                logger.warning('Certification response contract failed for %s (%s)', function.__name__, type(exc).__name__)
                return {
                    'error': 'The certification response could not be confirmed.',
                    'code': 'certification_response_invalid',
                    'hint': 'Inspect current course progress and saved results before continuing. Work may already be saved; do not repeat a write merely because its response is incomplete.',
                }
        return wrapped
    return decorate
