"""Learner certification endpoints."""
from typing import Self, TypedDict, NotRequired

import datetime
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.certification_versions.core_work_sample import SampleIncomplete, SampleSelection
from app.config import Settings
from app.dependencies import get_current_user, get_settings
from app.models.user import User
from app.models.certification import CertificationProgramId, ProgramCredential
from app.services.certification_programs import current_credential_id, program_credentials_for_user
from app.services.certification_versions.writes import save_progress
from app.routers.certification_connected import router as connected_router
from app.routers.certification_advanced import router as advanced_router
from app.routers.certification_output import router as output_router
from app.routers.certification_validation import router as validation_router
from app.routers.certification_batch import router as batch_router
from app.routers.certification_governance import router as governance_router
from app.routers.certification_selection import router as selection_router
from app.routers.certification_upgrades import router as upgrades_router
from app.routers.certification_journey import router as journey_router
from app.routers.certification_practice import router as practice_router
from app.services import certification_service as svc
from app.services.certificate_pdf import render_certificate_pdf
from app.services.certification_versions.runtime import course_operation
from app.services.certification_versions.runtime import current_operation
from app.services.certification_versions.credentials import CredentialRepository, CredentialRecord, CompetencyCredentialSnapshot
from app.services.certification_versions.catalog import CourseCatalogError
from app.services.certification_versions.chat_practice import ChatPracticeCheck
from app.services.certification_versions.learner_decisions import DecisionSubmission, DecisionValidationError, LearnerDecisionRepository, load_prompt
from app.services.certification_versions.practical_preparation import PreparationSubmission
from app.services.certification_versions.practical_execution import ExecutionSubmission
from app.services.certification_versions.practical_assessment import AssessmentSubmission, AssessmentRetrySubmission
from app.services.certification_versions.process_submissions import ProcessSubmission
from app.services.certification_versions.workflow_design_inputs import DesignCaptureRequest
from app.services.certification_versions.workflow_design_submissions import WorkflowDesignSubmission
from app.utils.content_disposition import content_disposition


class AssessmentPayload(BaseModel):
    answers: dict


class LessonPositionPayload(BaseModel):
    module_id: str
    lesson_id: str
    expected_revision: int = Field(ge=0, strict=True)


class LessonReadPayload(BaseModel):
    module_id: str
    lesson_id: str


class LessonCheckPayload(BaseModel):
    module_id: str
    lesson_id: str
    choice: int


async def _require_lessons_read(user_id: str, module_id: str, action: str) -> None:
    """The panel's exercise steps open after the module's lessons, as in chat."""
    gate = await svc.lesson_gate(user_id, module_id)
    if gate is not None:
        raise HTTPException(status_code=409, detail=svc.lesson_gate_error(module_id, gate, action)["error"])


class ScenarioSubmissionPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    request_id: str = Field(pattern=r'^[a-f0-9]{32}$')
    bank_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    answers: dict[str, str]
    work_sample: SampleSelection | None = None


class CompletionOptions(TypedDict):
    require_attempt_counter: bool
    expected_attempts: NotRequired[int]
    assessment_selection: NotRequired[dict]


class OutcomeCompletionPayload(BaseModel):
    model_config = ConfigDict(extra='forbid')
    consent: Literal['complete_selected_saved_outcomes']
    review_attempt_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')
    scenario_attempt_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')

    @model_validator(mode='after')
    def require_selection(self) -> Self:
        if self.review_attempt_id is None and self.scenario_attempt_id is None:
            raise ValueError('Explicitly select original saved assessments')
        return self

router = APIRouter()
router.include_router(connected_router)
router.include_router(advanced_router)
router.include_router(output_router)
router.include_router(validation_router)
router.include_router(batch_router)
router.include_router(governance_router)
router.include_router(selection_router)
router.include_router(upgrades_router)
router.include_router(journey_router)
router.include_router(practice_router)


async def _upgrade_comparison(user: User, enrollment_id: str, target_version: str | None=None) -> dict:
    from app.services.certification_versions.runtime import versioning_enabled
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.upgrade_comparison import UpgradeComparison, UpgradeUnavailable
    if not versioning_enabled():
        raise HTTPException(status_code=404, detail='Course comparison is not available')
    try:
        comparison = UpgradeComparison()
        if target_version is None:
            return await comparison.options(user.user_id, enrollment_id)
        return await comparison.inspect(user.user_id, enrollment_id, target_version)
    except UpgradeUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/upgrade-options', response_model=None)
async def get_upgrade_options(enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _upgrade_comparison(user, enrollment_id)


@router.get('/upgrade-preview', response_model=None)
async def get_upgrade_preview(enrollment_id: str, target_version: str, user: User = Depends(get_current_user)) -> dict:
    return await _upgrade_comparison(user, enrollment_id, target_version)


def _credential_response(record: CredentialRecord) -> Response:
    pdf = render_certificate_pdf(
        name=record.learner_name, level=record.level,
        certified_at=datetime.datetime.fromisoformat(record.certified_at) if record.certified_at else None,
        credential_id=record.credential_id.upper(),
        course_title=record.course_title, course_version=record.course_version,
        module_count=len(record.module_ids), legacy_unknown=record.provenance == 'legacy_completion_unverified',
        credential_promise=(record.credential_scope.promise if isinstance(record, CompetencyCredentialSnapshot) else None),
    )
    return Response(content=pdf, media_type='application/pdf', headers={
        'Content-Disposition': content_disposition(f"vandal-certification-{record.credential_id}.pdf"),
    })


def _program_credential_response(user: User, credential_id: str, program_id: CertificationProgramId, credential: ProgramCredential) -> Response:
    pdf = render_certificate_pdf(
        name=user.name or user.email or user.user_id, level=credential.level,
        certified_at=datetime.datetime.fromisoformat(credential.certified_at) if credential.certified_at else None,
        credential_id=credential_id, credential_title=credential.course_title, module_count=credential.module_count,
    )
    return Response(content=pdf, media_type='application/pdf', headers={
        'Content-Disposition': content_disposition(f'vandalizer-{program_id}-certificate.pdf'),
    })


@router.get('/credentials', response_model=None)
async def list_credentials(user: User = Depends(get_current_user)) -> dict:
    """List earned certificates independently of the learner's selected course."""
    try:
        records = await CredentialRepository().list(user.user_id)
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    credentials = [{
        'credential_id': record.credential_id, 'enrollment_id': record.enrollment_id,
        'learner_name': record.learner_name, 'course_title': record.course_title,
        'course_version': record.course_version, 'certified_at': record.certified_at,
        'provenance': record.provenance,
        **({'credential_scope': record.credential_scope.model_dump(mode='json')}
           if isinstance(record, CompetencyCredentialSnapshot) else {}),
    } for record in records]
    for credential_id, (program_id, credential) in (await program_credentials_for_user(user.user_id)).items():
        credentials.append({
            'credential_id': credential_id, 'enrollment_id': None, 'program_id': program_id,
            'learner_name': user.name or user.email or user.user_id, 'course_title': credential.course_title,
            'course_version': None, 'certified_at': credential.certified_at, 'provenance': 'unversioned_program_completion',
        })
    return {'credentials': credentials}


@router.get('/credentials/{credential_id}/certificate', response_model=None)
async def download_preserved_certificate(credential_id: str, user: User = Depends(get_current_user)) -> Response:
    try:
        record = await CredentialRepository().get(user.user_id, credential_id)
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if record is not None:
        return _credential_response(record)
    program = (await program_credentials_for_user(user.user_id)).get(current_credential_id(credential_id))
    if program is None:
        raise HTTPException(status_code=404, detail='This credential is unavailable')
    return _program_credential_response(user, credential_id, *program)


@router.put('/position', response_model=None)
@course_operation(write=True, http=True)
async def save_lesson_position(payload: LessonPositionPayload, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    return await svc.save_learning_position(user.user_id, payload.module_id, payload.lesson_id, payload.expected_revision)


@router.post('/lessons/read', response_model=None)
@course_operation(http=True)
async def mark_lesson_read(payload: LessonReadPayload, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    """A lesson opened in the panel or the chat lesson card, so chat knows.
    It counts as read only when the lesson has no knowledge check."""
    read = await svc.record_lessons_opened(user.user_id, payload.module_id, [payload.lesson_id])
    return {"module_id": payload.module_id, "lesson_ids_read": read, **svc.lesson_reading(payload.module_id, read)}


@router.post('/lessons/check', response_model=None)
@course_operation(http=True)
async def answer_lesson_check(payload: LessonCheckPayload, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    """Grade a lesson's knowledge check; a correct answer records the lesson as read."""
    result = await svc.answer_lesson_check(user.user_id, payload.module_id, payload.lesson_id, payload.choice)
    if "error" in result:
        raise HTTPException(status_code=409, detail=result["error"])
    return result


@router.get("/progress", response_model=None)
@course_operation(http=True)
async def get_progress(user: User = Depends(get_current_user)) -> dict:
    return await svc.get_progress_dict(user.user_id)


@router.put('/program/{program_id}', response_model=None)
@course_operation(write=True, http=True)
async def select_program(program_id: CertificationProgramId, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    prog = await svc.get_progress(user.user_id)
    if not svc.programs_apply(prog):
        raise HTTPException(status_code=409, detail='This enrollment uses its published course definition')
    if prog.selected_program != program_id:
        prog.selected_program = program_id
        await save_progress(prog)
    return {'program_id': program_id}


@router.get('/course', response_model=None)
@course_operation(http=True)
async def get_course(user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    return await svc.get_course_definition(user.user_id)


@router.get("/certificate", response_model=None)
async def download_certificate(user: User = Depends(get_current_user), enrollment_id: str | None = None, program_id: CertificationProgramId | None = None) -> Response:
    """Return the caller's named program or enrolled-course certificate."""
    if program_id is not None:
        if enrollment_id is not None:
            raise HTTPException(status_code=409, detail='Choose a program certificate or an enrollment certificate')
        credentials = await program_credentials_for_user(user.user_id)
        matches = [(key, record) for key, (kind, record) in credentials.items() if kind == program_id]
        if not matches:
            raise HTTPException(status_code=404, detail='Complete the program to download its certificate')
        if len(matches) != 1:
            raise HTTPException(status_code=409, detail='Program certificate history needs reconciliation')
        credential_id, credential = matches[0]
        return _program_credential_response(user, credential_id, program_id, credential)
    return await _download_course_certificate(user, enrollment_id)


@course_operation(http=True)
async def _download_course_certificate(user: User, enrollment_id: str | None = None) -> Response:
    prog = await svc.get_progress(user.user_id)
    if current_operation():
        record = await CredentialRepository().for_enrollment(user.user_id, prog.enrollment_id)
        if record is not None:
            return _credential_response(record)
        if prog.certified:
            raise HTTPException(status_code=409, detail='The original credential needs history reconciliation before download')
    if not prog.certified or not prog.certified_at:
        raise HTTPException(status_code=404, detail="Complete your selected course's requirements to earn a certificate")
    pdf = render_certificate_pdf(
        name=user.name or user.email or user.user_id,
        level=prog.level,
        certified_at=prog.certified_at,
        credential_id=str(prog.id)[-8:].upper(),
        module_count=len(svc.MODULE_ORDER),
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="vandal-workflow-architect-certificate.pdf"'},
    )


@router.post("/modules/{module_id}/validate", response_model=None)
@course_operation(http=True)
async def validate_module(module_id: str, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    await _require_lessons_read(user.user_id, module_id, "Checking the module")
    result = await svc.validate_module(user.user_id, module_id)
    return result


@router.post("/modules/{module_id}/complete", response_model=None)
@course_operation(write=True, http=True)
async def complete_module(module_id: str, user: User = Depends(get_current_user), enrollment_id: str | None = None, request_id: str | None = None, payload: OutcomeCompletionPayload | None = None, expected_attempts: Annotated[int | None, Query(ge=0)] = None) -> dict:
    await _require_lessons_read(user.user_id, module_id, "Completing the module")
    selected: CompletionOptions = {'require_attempt_counter': True}
    if expected_attempts is not None:
        selected['expected_attempts'] = expected_attempts
    if payload is not None:
        if not request_id:
            raise HTTPException(status_code=422, detail='Selected outcome completion requires an explicit request_id')
        selected['assessment_selection'] = payload.model_dump(exclude={'consent'}, exclude_none=True)
    result = await svc.complete_module(user.user_id, module_id, request_id=request_id, **selected)
    if "error" in result:
        detail = ({'message': result['error'], 'code': 'certification_execution_failed', 'attempt_id': result['attempt_id']}
                  if result.get('failure_kind') == 'execution' else result['error'])
        raise HTTPException(status_code=400, detail=detail)
    return result


@router.post("/modules/{module_id}/assessment", response_model=None)
@course_operation(write=True, http=True)
async def submit_assessment(
    module_id: str,
    payload: AssessmentPayload,
    user: User = Depends(get_current_user),
    enrollment_id: str | None = None,
) -> dict:
    """Store self-assessment answers for a module."""
    result = await svc.store_assessment(user.user_id, module_id, payload.answers)
    return result


@router.get('/modules/{module_id}/lab-status', response_model=None)
@course_operation(http=True)
async def get_lab_status(module_id: str, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    from app.services.certification_versions.lab_status import read_lab_status
    return await read_lab_status(user, module_id)


@router.post("/modules/{module_id}/provision", response_model=None)
@course_operation(write=True, http=True)
async def provision_module(
    module_id: str,
    user: User = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
    enrollment_id: str | None = None,
) -> dict:
    """Provision sample documents for a certification module into the user's workspace."""
    if not svc.lab_used_in_lessons(module_id):
        await _require_lessons_read(user.user_id, module_id, "Setting up the lab")
    result = await svc.provision_module_documents(user, module_id, settings)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/modules/{module_id}/exercise", response_model=None)
@course_operation(http=True)
async def get_exercise(module_id: str, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    """Return the exercise definition for a certification module."""
    exercise = svc.get_exercise(module_id)
    if not exercise:
        raise HTTPException(status_code=404, detail=f"No exercise for module {module_id}")
    return exercise


@router.post('/modules/ai_literacy/chat-practice-check', response_model=None)
@course_operation(http=True)
async def check_chat_practice(payload: ChatPracticeCheck, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    """Check the Module 0 scoped chat practice against the packaged document; saves nothing."""
    from app.services.certification_versions.batch_inputs import pdf_pages
    from app.services.certification_versions.chat_practice import ChatPractice, check_practice
    operation = current_operation()
    raw = operation.package.json('exercises.json').get('ai_literacy', {}).get('chat_practice') if operation else None
    if operation is None or not raw:
        raise HTTPException(status_code=404, detail='This course does not offer the scoped chat practice')
    practice = ChatPractice.model_validate(raw)
    return check_practice(practice, pdf_pages(operation.package.read('documents/' + practice.document)), payload)


@router.get('/modules/{module_id}/scenarios', response_model=None)
@course_operation(http=True)
async def get_scenario_assessment(module_id: str, user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    from app.services.certification_versions.scenario_submissions import public_scenarios
    operation = current_operation()
    if operation is None:
        raise HTTPException(status_code=404, detail='This course does not offer scenario assessments')
    return public_scenarios(operation.package, module_id)


@router.post('/modules/{module_id}/scenarios', response_model=None)
@course_operation(write=True, http=True)
async def submit_scenario_assessment(module_id: str, payload: ScenarioSubmissionPayload,
        user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    from app.services.certification_versions.scenario_submissions import ScenarioSubmissionRepository
    operation = current_operation()
    if operation is None:
        raise HTTPException(status_code=404, detail='This course does not offer scenario assessments')
    try:
        return await ScenarioSubmissionRepository().submit(
            operation, module_id, payload.request_id, payload.bank_sha256, payload.answers,
            actor_user_id=user.user_id, sample=payload.work_sample,
        )
    except SampleIncomplete as exc:
        raise HTTPException(status_code=422, detail={'code': 'work_sample_incomplete', 'message': str(exc)}) from exc


@router.get('/scenario-attempts/{attempt_id}', response_model=None)
async def get_scenario_submission(attempt_id: str, user: User = Depends(get_current_user)) -> dict:
    from app.services.certification_versions.scenario_submissions import ScenarioSubmissionRepository
    try:
        record = await ScenarioSubmissionRepository().status(user.user_id, attempt_id)
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail='This scenario submission is unavailable')
    return record


@router.get('/modules/{module_id}/decisions/{prompt_id}', response_model=None)
@course_operation(http=True)
async def get_practical_decision_prompt(module_id: str, prompt_id: str,
        user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    operation = current_operation()
    if operation is None:
        raise HTTPException(status_code=404, detail='This course does not offer practical decision capture')
    prompt = load_prompt(operation.package, module_id, prompt_id)
    return {**prompt.model_dump(mode='json'), 'prompt_sha256': prompt.digest}


@router.post('/modules/{module_id}/decisions/{prompt_id}', response_model=None)
@course_operation(write=True, http=True)
async def submit_practical_decision(module_id: str, prompt_id: str, payload: DecisionSubmission,
        user: User = Depends(get_current_user), enrollment_id: str | None = None) -> dict:
    operation = current_operation()
    if operation is None:
        raise HTTPException(status_code=404, detail='This course does not offer practical decision capture')
    try:
        return await LearnerDecisionRepository().submit(operation, module_id, prompt_id, payload, actor_user_id=user.user_id)
    except DecisionValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get('/learner-decisions/{decision_id}', response_model=None)
async def get_practical_decision(decision_id: str, user: User = Depends(get_current_user)) -> dict:
    try:
        record = await LearnerDecisionRepository().get(user.user_id, decision_id)
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=404, detail='This learner decision is unavailable')
    return record


async def _course_history(user: User, enrollment_id: str | None=None) -> dict:
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.course_history import CourseHistory
    try:
        history = CourseHistory()
        return await history.course(user.user_id, enrollment_id) if enrollment_id else await history.courses(user.user_id)
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/practical-history', response_model=None)
async def get_practical_history_courses(user: User = Depends(get_current_user)) -> dict:
    return await _course_history(user)


@router.get('/practical-history/{enrollment_id}', response_model=None)
async def get_practical_history_course(enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _course_history(user, enrollment_id)


async def _scenario_history(user: User, enrollment_id: str, module_id: str, attempt_id: str | None=None) -> dict:
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.scenario_history import ScenarioHistory
    try:
        history = ScenarioHistory()
        result = await history.attempt(user.user_id, enrollment_id, module_id, attempt_id) if attempt_id else await history.attempts(user.user_id, enrollment_id, module_id)
        if result is None:
            raise HTTPException(status_code=404, detail='This saved scenario result is unavailable')
        return result
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/practical-history/{enrollment_id}/modules/{module_id}/scenarios', response_model=None)
async def get_scenario_history(enrollment_id: str, module_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _scenario_history(user, enrollment_id, module_id)


@router.get('/practical-history/{enrollment_id}/modules/{module_id}/scenarios/{attempt_id}', response_model=None)
async def get_scenario_history_attempt(enrollment_id: str, module_id: str, attempt_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _scenario_history(user, enrollment_id, module_id, attempt_id)


async def _practical_history(user: User, enrollment_id: str, module_id: str, *, prompt_id: str | None=None, run_id: str | None=None) -> dict:
    from app.services.certification_versions.runtime import versioning_enabled
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.practical_history import PracticalHistory
    try:
        history = PracticalHistory()
        if run_id is None:
            return await history.runs(user.user_id, enrollment_id, module_id, delivery_enabled=versioning_enabled())
        if prompt_id is None:
            raise HTTPException(status_code=422, detail='A practical decision prompt is required')
        return await history.context(user.user_id, enrollment_id, module_id, prompt_id, run_id, delivery_enabled=versioning_enabled())
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/modules/{module_id}/practical-runs', response_model=None)
async def get_practical_runs(module_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _practical_history(user, enrollment_id, module_id)


async def _practical_preparation(user: User, enrollment_id: str, *, module_id: str | None=None, payload: PreparationSubmission | None=None, request_id: str | None=None) -> dict:
    from app.services.certification_versions import runtime
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.practical_preparation import PracticalPreparation, PreparationUnavailable, PreparationRejected
    if payload is not None and not runtime.versioning_enabled():
        raise HTTPException(status_code=404, detail='Practical preparation is not available')
    try:
        service = PracticalPreparation()
        if payload is None:
            if request_id is None:
                raise HTTPException(status_code=422, detail='A preparation request ID is required')
            return await service.get(user.user_id, enrollment_id, request_id)
        if module_id is None:
            raise HTTPException(status_code=422, detail='A preparation module is required')
        return await service.prepare(user.user_id, enrollment_id, module_id, payload)
    except PreparationUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PreparationRejected as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post('/modules/{module_id}/practical-runs', response_model=None)
async def prepare_practical_run(module_id: str, payload: PreparationSubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _practical_preparation(user, enrollment_id, module_id=module_id, payload=payload)


@router.get('/practical-preparations/{request_id}', response_model=None)
async def get_practical_preparation(request_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _practical_preparation(user, enrollment_id, request_id=request_id)


async def _practical_execution(user: User, enrollment_id: str, run_id: str, payload: ExecutionSubmission | None=None) -> dict:
    from app.services.certification_versions.runtime import versioning_enabled
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.practical_execution import PracticalExecution, ExecutionUnavailable
    from app.services.certification_versions.practical_preparation import PreparationUnavailable
    enabled = versioning_enabled()
    if payload is not None and not enabled:
        raise HTTPException(status_code=404, detail='Practical execution is not available')
    try:
        service = PracticalExecution()
        if payload is None:
            return await service.get(user.user_id, enrollment_id, run_id, delivery_enabled=enabled)
        return await service.execute(user.user_id, enrollment_id, run_id, payload)
    except (ExecutionUnavailable, PreparationUnavailable) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/practical-runs/{run_id}/execution', response_model=None)
async def get_practical_execution(run_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _practical_execution(user, enrollment_id, run_id)


@router.post('/practical-runs/{run_id}/execution', response_model=None)
async def execute_practical_run(run_id: str, payload: ExecutionSubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _practical_execution(user, enrollment_id, run_id, payload)


@router.get('/modules/{module_id}/decisions/{prompt_id}/runs/{run_id}', response_model=None)
async def get_practical_decision_context(module_id: str, prompt_id: str, run_id: str, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _practical_history(user, enrollment_id, module_id, prompt_id=prompt_id, run_id=run_id)


async def _saved_review_delivery(user: User, enrollment_id: str, *, module_id: str | None=None, attempt_id: str | None=None) -> dict:
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.review_delivery import ReviewDelivery, SavedReviewUnavailable
    # Like preserved credentials and decision receipts, owned history remains
    # readable when course delivery is disabled. These reads never initialize.
    try:
        delivery = ReviewDelivery()
        if attempt_id is not None:
            return await delivery.get(user.user_id, enrollment_id, attempt_id)
        if module_id is None:
            raise HTTPException(status_code=422, detail='A module is required to list assessments')
        return await delivery.list(user.user_id, enrollment_id, module_id)
    except SavedReviewUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/modules/{module_id}/automatic-reviews', response_model=None)
async def list_saved_automatic_reviews(module_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _saved_review_delivery(user, enrollment_id, module_id=module_id)


@router.get('/automatic-reviews/{attempt_id}', response_model=None)
async def get_saved_automatic_review(attempt_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _saved_review_delivery(user, enrollment_id, attempt_id=attempt_id)


@router.get('/modules/{module_id}/readiness', response_model=None)
async def preview_module_readiness(module_id: str, enrollment_id: str,
        review_attempt_id: str | None = None, scenario_attempt_id: str | None = None,
        user: User = Depends(get_current_user)) -> dict:
    """Combine explicitly selected owned receipts; never grade or award credit."""
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.module_readiness import ModuleReadiness
    from app.services.certification_versions.review_delivery import SavedReviewUnavailable
    try:
        return await ModuleReadiness().preview(user.user_id, enrollment_id, module_id,
            review_attempt_id=review_attempt_id, scenario_attempt_id=scenario_attempt_id)
    except SavedReviewUnavailable as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


async def _request_automatic_assessment(user: User, enrollment_id: str, payload: AssessmentSubmission | AssessmentRetrySubmission, *, run_id: str | None=None, parent_id: str | None=None) -> dict:
    from app.services.certification_versions.runtime import versioning_enabled
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.practical_assessment import PracticalAssessment
    from app.services.certification_versions.practical_execution import ExecutionUnavailable
    from app.services.certification_versions.practical_preparation import PreparationUnavailable
    from app.services.certification_versions.review_delivery import SavedReviewUnavailable
    if not versioning_enabled():
        raise HTTPException(status_code=404, detail='Automatic assessment is not available')
    try:
        service = PracticalAssessment()
        if parent_id is not None:
            return await service.retry(user.user_id, enrollment_id, parent_id, payload)
        if run_id is None:
            raise HTTPException(status_code=422, detail='A saved run is required for assessment')
        return await service.request(user.user_id, enrollment_id, run_id, payload)
    except (ExecutionUnavailable, PreparationUnavailable, SavedReviewUnavailable) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=getattr(exc, 'detail', str(exc))) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post('/practical-runs/{run_id}/automatic-reviews', response_model=None)
async def request_automatic_assessment(run_id: str, payload: AssessmentSubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _request_automatic_assessment(user, enrollment_id, payload, run_id=run_id)


@router.post('/automatic-reviews/{attempt_id}/retry', response_model=None)
async def retry_automatic_assessment(attempt_id: str, payload: AssessmentRetrySubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _request_automatic_assessment(user, enrollment_id, payload, parent_id=attempt_id)



async def _process_design_action(user: User, enrollment_id: str, *, payload: ProcessSubmission | AssessmentSubmission | AssessmentRetrySubmission | None=None, submission_id: str | None=None, assessment: bool=False, parent_id: str | None=None) -> dict:
    from app.services.certification_versions import runtime
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.process_delivery import ProcessDelivery, ProcessAssessment, ProcessDesignUnavailable
    from app.services.certification_versions.review_delivery import SavedReviewUnavailable
    if payload is not None and not runtime.versioning_enabled():
        raise HTTPException(status_code=404, detail='Process-design assessment is not available')
    try:
        if assessment:
            if not isinstance(payload, (AssessmentSubmission, AssessmentRetrySubmission)):
                raise HTTPException(status_code=422, detail='An assessment request is required')
            service = ProcessAssessment()
            if parent_id is not None:
                return await service.retry(user.user_id, enrollment_id, parent_id, payload)
            if submission_id is None:
                raise HTTPException(status_code=422, detail='A saved design is required for assessment')
            return await service.request(user.user_id, enrollment_id, submission_id, payload)
        delivery = ProcessDelivery()
        if payload is not None:
            return await delivery.save(user.user_id, enrollment_id, payload)
        if submission_id is not None:
            return await delivery.get(user.user_id, enrollment_id, submission_id)
        return await delivery.list(user.user_id, enrollment_id, delivery_enabled=runtime.versioning_enabled())
    except (ProcessDesignUnavailable, SavedReviewUnavailable) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=getattr(exc, 'detail', str(exc))) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/modules/process_mapping/process-designs', response_model=None)
async def list_process_designs(enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _process_design_action(user, enrollment_id)


@router.post('/modules/process_mapping/process-designs', response_model=None)
async def save_process_design(payload: ProcessSubmission, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _process_design_action(user, enrollment_id, payload=payload)


@router.get('/process-designs/{submission_id}', response_model=None)
async def get_process_design(submission_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _process_design_action(user, enrollment_id, submission_id=submission_id)


@router.post('/process-designs/{submission_id}/automatic-reviews', response_model=None)
async def assess_process_design(submission_id: str, payload: AssessmentSubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _process_design_action(user, enrollment_id, payload=payload, submission_id=submission_id, assessment=True)


@router.post('/process-automatic-reviews/{attempt_id}/retry', response_model=None)
async def retry_process_assessment(attempt_id: str, payload: AssessmentRetrySubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _process_design_action(user, enrollment_id, payload=payload, parent_id=attempt_id, assessment=True)


async def _workflow_design_action(user: User, enrollment_id: str, *, payload: DesignCaptureRequest | WorkflowDesignSubmission | AssessmentSubmission | AssessmentRetrySubmission | None=None, reference: str | None=None, action: Literal['list', 'capture', 'approve', 'assess', 'retry']='list') -> dict:
    from app.services.certification_versions import runtime
    from app.services.certification_versions.enrollments import EnrollmentConflict
    from app.services.certification_versions.workflow_design_delivery import WorkflowDesignDelivery, WorkflowDesignAssessment, WorkflowDesignUnavailable
    from app.services.certification_versions.review_delivery import SavedReviewUnavailable
    if payload is not None and not runtime.versioning_enabled():
        raise HTTPException(status_code=404, detail='Workflow Design assessment is not available')
    try:
        if action in ('assess', 'retry'):
            if reference is None or not isinstance(payload, (AssessmentSubmission, AssessmentRetrySubmission)):
                raise HTTPException(status_code=422, detail='A saved design and assessment request are required')
            service = WorkflowDesignAssessment()
            method = service.request if action == 'assess' else service.retry
            return await method(user.user_id, enrollment_id, reference, payload)
        delivery = WorkflowDesignDelivery()
        if payload is not None:
            return await delivery.save(user.user_id, enrollment_id, payload, capture=action == 'capture')
        if reference is not None:
            return await delivery.get(user.user_id, enrollment_id, reference, capture=action == 'capture')
        return await delivery.list(user.user_id, enrollment_id, delivery_enabled=runtime.versioning_enabled())
    except (WorkflowDesignUnavailable, SavedReviewUnavailable) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except EnrollmentConflict as exc:
        raise HTTPException(status_code=409, detail=getattr(exc, 'detail', str(exc))) from exc
    except CourseCatalogError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get('/modules/workflow_design/designs', response_model=None)
async def list_workflow_designs(enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id)


@router.post('/modules/workflow_design/design-captures', response_model=None)
async def capture_workflow_design(payload: DesignCaptureRequest, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id, payload=payload, action='capture')


@router.get('/workflow-design-captures/{snapshot_id}', response_model=None)
async def get_workflow_design_capture(snapshot_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id, reference=snapshot_id, action='capture')


@router.post('/modules/workflow_design/designs', response_model=None)
async def approve_workflow_design(payload: WorkflowDesignSubmission, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id, payload=payload, action='approve')


@router.get('/workflow-designs/{submission_id}', response_model=None)
async def get_workflow_design(submission_id: str, enrollment_id: str, user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id, reference=submission_id)


@router.post('/workflow-designs/{submission_id}/automatic-reviews', response_model=None)
async def assess_workflow_design(submission_id: str, payload: AssessmentSubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id, payload=payload, reference=submission_id, action='assess')


@router.post('/workflow-design-automatic-reviews/{attempt_id}/retry', response_model=None)
async def retry_workflow_design_assessment(attempt_id: str, payload: AssessmentRetrySubmission, enrollment_id: str,
        user: User = Depends(get_current_user)) -> dict:
    return await _workflow_design_action(user, enrollment_id, payload=payload, reference=attempt_id, action='retry')


@router.get("/levels", response_model=None)
async def get_levels() -> dict:
    """Return the level definitions and XP thresholds."""
    return {
        "levels": [{"name": name, "xp_threshold": xp} for name, xp in svc.LEVELS],
        "module_xp": svc.MODULE_XP,
        "module_order": svc.MODULE_ORDER,
    }
