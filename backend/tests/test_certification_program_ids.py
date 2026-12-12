"""AI Literacy is one module; Workflow Architect is the other ten. Records
saved under the retired three-module "essentials" program still load."""
from types import SimpleNamespace

from app.models.certification import CertificationProgress, ProgramCredential
from app.services import certification_service as service
from app.services.certification_programs import PROGRAMS, current_credential_id, earned_programs


def _done(*module_ids):
    return {mid: {'completed': True, 'xp_earned': 100, 'completed_at': '2026-03-31T19:00:00+00:00'} for mid in module_ids}


def test_the_two_programs_cover_every_module_once():
    assert PROGRAMS['ai_literacy'].module_ids == ('ai_literacy',)
    assert len(PROGRAMS['architect'].module_ids) == 10
    assert [mid for program in PROGRAMS.values() for mid in program.module_ids] == service.MODULE_ORDER
    assert (PROGRAMS['ai_literacy'].title, PROGRAMS['architect'].title) == ('AI Literacy', 'Workflow Architect')


def test_a_record_saved_under_essentials_loads_as_ai_literacy():
    old = ProgramCredential(course_title='Vandalizer Essentials', module_count=3, level='designer', certified_at='2026-03-31T19:51:39+00:00')
    # The model's own reading step, without a database behind the document.
    loaded = CertificationProgress._read_retired_program_ids({
        'user_id': 'u1', 'selected_program': 'essentials', 'program_credentials': {'essentials': old.model_dump()},
        'modules': _done('ai_literacy', 'foundations', 'process_mapping'),
    })
    # AI Literacy is done, so the learner is left on the program their other two modules moved to.
    assert loaded['selected_program'] == 'architect' and loaded['program_credentials'] == {}
    record = SimpleNamespace(enrollment_id=None, course_version=None, **{k: loaded[k] for k in ('program_credentials', 'modules')})
    earned = earned_programs(record)
    # Whoever held the three-module certificate completed AI Literacy.
    assert set(earned) == {'ai_literacy'}
    assert (earned['ai_literacy'].course_title, earned['ai_literacy'].module_count) == ('AI Literacy', 1)
    # Foundations and Thinking in Workflows now count toward Workflow Architect.
    summary = PROGRAMS['architect'].progress(record)
    assert (summary['modules_completed'], summary['modules_total'], summary['certified']) == (2, 10, False)


def test_an_architect_certificate_earned_with_eight_modules_is_kept():
    earlier = ProgramCredential(course_title='Vandalizer Architect', module_count=8, level='architect', certified_at='2026-12-05T00:00:00+00:00')
    record = SimpleNamespace(enrollment_id=None, course_version=None, program_credentials={'architect': earlier},
                             modules=_done(*PROGRAMS['architect'].module_ids[2:]))
    assert earned_programs(record) == {'architect': earlier}
    # And the learner is shown as certified, with the date it was issued, not as 8 of 10.
    summary = PROGRAMS['architect'].progress(record)
    assert summary['certified'] and summary['modules_completed'] == 8 and summary['certified_at'].startswith('2026-12-05')


def test_completing_all_ten_earns_workflow_architect_and_ai_literacy_alone_earns_its_own():
    record = SimpleNamespace(enrollment_id=None, course_version=None, program_credentials={}, modules=_done('ai_literacy'))
    assert set(earned_programs(record)) == {'ai_literacy'}
    record.modules = _done(*service.MODULE_ORDER)
    assert set(earned_programs(record)) == {'ai_literacy', 'architect'}
    assert earned_programs(record)['architect'].module_count == 10


def test_a_credential_id_from_the_retired_program_still_resolves():
    assert current_credential_id('ABC123-ESSENTIALS') == 'ABC123-AI_LITERACY'
    assert current_credential_id('ABC123-ARCHITECT') == 'ABC123-ARCHITECT'


def test_a_learner_past_ai_literacy_in_the_retired_program_is_left_on_workflow_architect():
    read = CertificationProgress._read_retired_program_ids
    assert read({'selected_program': 'essentials', 'modules': _done('ai_literacy')})['selected_program'] == 'architect'
    assert read({'selected_program': 'essentials', 'modules': {}})['selected_program'] == 'ai_literacy'
    assert read({'selected_program': 'essentials'})['selected_program'] == 'ai_literacy'
    untouched = {'selected_program': 'architect', 'program_credentials': {}}
    assert read(untouched) is untouched


def test_an_enrolled_records_essentials_statement_becomes_ai_literacy_in_place():
    old = {'course_title': 'Vandalizer Essentials', 'module_count': 3, 'level': 'designer', 'certified_at': '2026-03-31T19:51:39+00:00'}
    loaded = CertificationProgress._read_retired_program_ids({
        'user_id': 'u1', 'enrollment_id': 'e1', 'course_version': 'legacy', 'program_credentials': {'essentials': old}})
    # An enrolled record's statements are never worked out again, so it is kept, renamed.
    assert loaded['program_credentials'] == {'ai_literacy': {**old, 'course_title': 'AI Literacy', 'module_count': 1}}
    record = SimpleNamespace(enrollment_id='e1', course_version='legacy', modules={},
                             program_credentials={'ai_literacy': ProgramCredential(**loaded['program_credentials']['ai_literacy'])})
    assert set(earned_programs(record)) == {'ai_literacy'}


def test_programs_apply_to_the_original_course_and_its_continuation_but_not_to_an_authored_course(monkeypatch):
    from app.services import certification_service as service

    def serving(provenance):
        operation = SimpleNamespace(package=SimpleNamespace(manifest=SimpleNamespace(historical_provenance=provenance)))
        monkeypatch.setattr(service, 'current_operation', lambda: operation)

    unversioned = SimpleNamespace(enrollment_id=None, course_version=None)
    enrolled = SimpleNamespace(enrollment_id='e1', course_version='v1')
    monkeypatch.setattr(service, 'current_operation', lambda: None)
    assert service.programs_apply(unversioned) and not service.programs_apply(enrolled)
    serving('continuation-baseline')
    assert service.programs_apply(enrolled)
    serving('authored-release')
    assert not service.programs_apply(enrolled)


def test_an_enrolled_record_earns_programs_only_when_told_it_is_the_original_course():
    record = SimpleNamespace(enrollment_id='e1', course_version='v1', program_credentials={}, modules=_done('ai_literacy'))
    assert earned_programs(record) == {}
    assert set(earned_programs(record, award=True)) == {'ai_literacy'}
