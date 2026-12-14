import json
import os
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from app.services.certification_versions.catalog import CourseCatalog, CourseCatalogError
from app.services.certification_versions.delivery import CourseDelivery, public_modules
from app.services.certification_versions import editorial_corrections as corrections
from app.services.certification_versions.runtime import CourseOperation, _operation
from app.services.chat_tools import get_certification_lesson

VERSION = 'legacy-2026-10-02.1'

# Exercises rewritten as plain steps for the current course. Their
# "Original exercise guidance and limits" notice describes the original
# course's internal checks, so it is no longer shown with them.
PLAIN_EXERCISES = {'batch_processing', 'ai_literacy', 'foundations', 'process_mapping'}


def test_corrections_are_bound_to_real_frozen_lessons_and_share_one_export():
    package = CourseCatalog().load(VERSION, preview=True)
    source = corrections._load()
    original = package.json('lessons.json')
    ids = {lesson['id'] for module in original.values() for lesson in module['lessons']}
    bodies = {lesson['id']: lesson['content'] for module in original.values() for lesson in module['lessons']}
    current = json.loads((corrections.SOURCE.parent / 'lessons.json').read_text())
    current_bodies = {lesson['id']: lesson['content'] for module in current.values() for lesson in module['lessons']}
    for notice in source.notices:
        assert notice.manifest_sha256 == package.manifest_sha256
        assert set(notice.lesson_ids) <= ids
        assert notice.assessment_changed is False
        frozen_digests = {hashlib.sha256(bodies[key].encode()).hexdigest() for key in notice.lesson_ids}
        current_digests = {hashlib.sha256(current_bodies[key].encode()).hexdigest() for key in notice.lesson_ids}
        assert frozen_digests <= set(notice.unversioned_content_sha256) <= frozen_digests | current_digests
    frontend = Path(__file__).resolve().parents[2] / 'frontend/src/components/certification/editorialCorrections.json'
    assert json.loads(frontend.read_text()) == json.loads(corrections.SOURCE.read_text())


def test_skills_artifact_guidance_reaches_current_unversioned_lessons_only_by_exact_content():
    current = json.loads((corrections.SOURCE.parent / 'lessons.json').read_text())
    bodies = {lesson['id']: lesson['content'] for module in current.values() for lesson in module['lessons']}
    notices = [notice for notice in corrections._load().notices if notice.issued_at == '2026-10-27']
    assert len(notices) == 4
    for notice in notices:
        for lesson_id in notice.lesson_ids:
            found = corrections.notices_for(None, lesson_id, bodies[lesson_id])
            assert notice.id in {item['id'] for item in found}
            assert all(item['identity_basis'] == 'preserved_lesson_text' for item in found)
            assert corrections.notices_for(None, lesson_id, bodies[lesson_id] + ' changed') == []
            assert corrections.notices_for('f' * 64, lesson_id, bodies[lesson_id]) == []


def test_wrong_package_unknown_lesson_and_unversioned_content_do_not_inherit_corrections():
    notice = corrections._load().notices[0]
    for manifest, lesson in [('0' * 64, notice.lesson_ids[0]), (notice.manifest_sha256, 'foreign.lesson'), (None, notice.lesson_ids[0])]:
        assert corrections.notices_for(manifest, lesson) == []
    first = corrections.notices_for(notice.manifest_sha256, notice.lesson_ids[0])
    first[0]['paragraphs'].clear()
    assert corrections.notices_for(notice.manifest_sha256, notice.lesson_ids[0])[0]['paragraphs']


@pytest.mark.asyncio
@pytest.mark.parametrize('notice_index', range(len(corrections._load().notices)))
async def test_panel_direct_lesson_and_chat_keep_original_teaching_and_expose_same_correction(notice_index):
    package = CourseCatalog().load(VERSION, preview=True)
    original_bytes = package.artifact_bytes
    lesson_id = corrections._load().notices[notice_index].lesson_ids[0]
    module_id = lesson_id.split('.')[0]
    assert lesson_id.startswith(module_id + '.')
    original = next(row for row in package.json('lessons.json')[module_id]['lessons'] if row['id'] == lesson_id)
    panel = next(row for row in public_modules(package) if row['id'] == module_id)
    rendered = next(row for row in panel['lessons'] if row['id'] == lesson_id)
    delivery = CourseDelivery()
    delivery._resolve = AsyncMock(return_value=(SimpleNamespace(uuid='a' * 32, course_version=VERSION), package, None))
    direct = await delivery.lesson('user1', 'a' * 32, module_id, lesson_id)
    token = _operation.set(CourseOperation('user1', package, SimpleNamespace(enrollment_id='a' * 32), False))
    try:
        # Delivery parity, not lesson order: the guided course's order check
        # (test_guided_course.py) is off for this fetch of any lesson.
        with patch('app.services.certification_service.lesson_gate', AsyncMock(return_value=None)):
            chat = await get_certification_lesson(SimpleNamespace(deps=SimpleNamespace(user_id='user1')), module_id, lesson_id=lesson_id, enrollment_id='a' * 32)
    finally:
        _operation.reset(token)
    assert chat.get('error') is None
    assert rendered['editorialNotices'] == direct['editorial_notices'] == chat['editorial_notices']
    assert chat['content'] == direct['content'] == rendered['content'] == original['content']
    assert chat['lesson_revision'] == direct['revision'] == rendered['revision'] == original['revision']
    assert direct.get('knowledge_check') == original.get('knowledge_check')
    # Chat gets the same check without its answer key.
    from app.services.certification_service import lesson_check_for_learner
    assert chat['lesson_check'] == lesson_check_for_learner(original)
    assert package.artifact_bytes == original_bytes
    assert set(chat['editorial_notices'][0]) == {'id', 'issued_at', 'title', 'paragraphs', 'assessment_changed', 'identity_basis'}
    unknown = corrections.notices_for(None, None, original['content'])
    assert unknown and unknown[0]['identity_basis'] == 'preserved_lesson_text'
    assert 'course_version' not in unknown[0] and 'manifest_sha256' not in unknown[0]
    assert corrections.notices_for(None, lesson_id, original['content'] + ' changed') == []
    assert corrections.notices_for('f' * 64, lesson_id, original['content']) == []
    if path := os.environ.get('CERTIFICATION_EDITORIAL_EXPORT'):
        Path(path).write_text(json.dumps({'course': {**package.summary(), 'modules': public_modules(package),
            **package.json('course-structure.json')}, 'lesson': chat}, indent=2) + '\n')


@pytest.mark.parametrize('change', ['assessment', 'duplicate', 'empty'])
def test_ambiguous_or_assessment_changing_notices_are_rejected(change):
    data = json.loads(corrections.SOURCE.read_text())
    if change == 'assessment':
        data['notices'][0]['assessment_changed'] = True
    elif change == 'duplicate':
        data['notices'].append(data['notices'][0])
    else:
        data['notices'][0]['paragraphs'] = ['']
    with pytest.raises(ValidationError):
        corrections.EditorialNotices.model_validate(data)


def test_unavailable_corrections_do_not_silently_deliver_uncorrected_guidance(tmp_path, monkeypatch):
    corrections._load.cache_clear()
    monkeypatch.setattr(corrections, 'SOURCE', tmp_path / 'missing.json')
    try:
        with pytest.raises(CourseCatalogError, match='guidance is unavailable'):
            corrections.notices_for('a' * 64, 'module.lesson')
    finally:
        corrections._load.cache_clear()


@pytest.mark.parametrize('module_id', ['governance', 'ai_literacy'])
def test_module_notices_preserve_original_description_and_require_exact_identity(module_id):
    package = CourseCatalog().load(VERSION, preview=True)
    original_bytes = package.artifact_bytes
    original = next(row for row in package.json('panel-modules.json') if row['id'] == module_id)
    rendered = next(row for row in public_modules(package) if row['id'] == module_id)
    notice = next(row for row in corrections._load().module_notices if module_id in row.module_ids)
    assert notice.manifest_sha256 == package.manifest_sha256
    assert notice.unversioned_content_sha256 == [hashlib.sha256(original['description'].encode()).hexdigest()]
    assert rendered['description'] == original['description']
    assert rendered['editorialNotices'] == corrections.module_notices_for(package.manifest_sha256, module_id)
    assert rendered['editorialNotices'][0]['identity_basis'] == 'course_manifest'
    assert set(rendered['editorialNotices'][0]) == {'id', 'issued_at', 'title', 'paragraphs', 'assessment_changed', 'identity_basis'}
    assert corrections.module_notices_for(None, module_id) == []
    assert corrections.module_notices_for('f' * 64, module_id, original['description']) == []
    assert corrections.module_notices_for(package.manifest_sha256, 'foreign') == []
    assert corrections.module_notices_for(None, module_id, original['description'] + ' changed') == []
    matched = corrections.module_notices_for(None, module_id, original['description'])
    assert matched[0]['identity_basis'] == 'preserved_module_description'
    matched[0]['paragraphs'].clear()
    assert corrections.module_notices_for(None, module_id, original['description'])[0]['paragraphs']
    assert package.artifact_bytes == original_bytes


@pytest.mark.parametrize('change', ['assessment', 'duplicate_id', 'duplicate_target', 'empty_target'])
def test_invalid_module_corrections_are_rejected(change):
    data = json.loads(corrections.SOURCE.read_text())
    notice = data['module_notices'][0]
    if change == 'assessment':
        notice['assessment_changed'] = True
    elif change == 'duplicate_id':
        notice['id'] = data['notices'][0]['id']
    elif change == 'duplicate_target':
        notice['module_ids'] *= 2
    else:
        notice['module_ids'] = ['']
    with pytest.raises(ValidationError):
        corrections.EditorialNotices.model_validate(data)


@pytest.mark.asyncio
@pytest.mark.parametrize('module_id', sorted({module for notice in corrections._load().module_notices for module in notice.module_ids}))
async def test_historical_module_notice_reaches_exercise_and_tutor_without_rewriting_criteria(monkeypatch, module_id):
    from app.services import certification_service
    from app.services.chat_tools import get_certification_module
    package = CourseCatalog().load(VERSION, preview=True)
    original = package.json('exercises.json')[module_id]
    module = next(row for row in public_modules(package) if row['id'] == module_id)
    token = _operation.set(CourseOperation('user1', package, SimpleNamespace(enrollment_id='a' * 32), False))
    monkeypatch.setattr(certification_service, 'get_progress_dict', AsyncMock(return_value={'modules': {}}))
    try:
        exercise = certification_service.get_exercise(module_id)
        chat = await get_certification_module(SimpleNamespace(deps=SimpleNamespace(user_id='user1')), module_id)
    finally:
        _operation.reset(token)
    assert chat.get('error') is None
    assert chat['editorial_notices'] == exercise['editorial_notices'] == module['editorialNotices']
    assert chat['star_criteria'] == exercise['star_criteria'] == original['star_criteria']
    assert {key: value for key, value in exercise.items() if key != 'editorial_notices'} == original
    preserved_texts = [module['description']]
    if module_id == 'multi_step':
        preserved_texts.append(original['overview'])
    for text in preserved_texts:
        matched = corrections.module_notices_for(None, module_id, text)
        assert matched[0]['identity_basis'] == 'preserved_module_description'
        assert corrections.module_notices_for('f' * 64, module_id, text) == []
    assert package.json('exercises.json')[module_id] == original
    if (path := os.environ.get('CERTIFICATION_MODULE_EXPORT')) and module_id == os.environ.get('CERTIFICATION_MODULE_EXPORT_TARGET', module_id):
        Path(path).write_text(json.dumps({'course': {**package.summary(), 'modules': public_modules(package),
            **package.json('course-structure.json')}, 'module': chat, 'exercise': exercise}, indent=2) + '\n')


@pytest.mark.asyncio
async def test_current_exercise_editorial_changes_preserve_original_requirements_and_tutor_delivery(monkeypatch):
    from app.services import certification_service
    from app.services.chat_tools import get_certification_module
    package = CourseCatalog().load(VERSION, preview=True)
    current = json.loads((corrections.SOURCE.parent / 'exercises.json').read_text())
    modules = json.loads((corrections.SOURCE.parent / 'panel-modules.json').read_text())
    original = package.json('exercises.json')
    monkeypatch.setattr(certification_service, '_EXERCISES', current)
    monkeypatch.setattr(certification_service, 'get_progress_dict', AsyncMock(return_value={'modules': {}}))
    token = _operation.set(None)
    projected = {}
    try:
        for module in modules:
            module_id = module['id']
            assert {key: value for key, value in current[module_id].items() if key not in {'overview', 'instructions', 'chat_instructions'}} == {
                key: value for key, value in original[module_id].items() if key not in {'overview', 'instructions', 'chat_instructions'}}
            exercise = certification_service.get_exercise(module_id)
            chat = await get_certification_module(SimpleNamespace(deps=SimpleNamespace(user_id='user1')), module_id)
            assert chat.get('error') is None
            assert chat['instructions'] == current[module_id]['chat_instructions']
            assert chat['star_criteria'] == original[module_id]['star_criteria']
            # get_exercise leaves the key out when nothing matches; chat sends [].
            assert chat['editorial_notices'] == exercise.get('editorial_notices', [])
            notice_id = module_id + '-exercise-guidance-2026-10-09.1'
            if module_id in PLAIN_EXERCISES:
                # Rewritten in plain steps; the notice about the original
                # checks stays with the frozen course only (support ticket).
                assert notice_id not in {notice['id'] for notice in chat['editorial_notices']}
            else:
                assert notice_id in {notice['id'] for notice in chat['editorial_notices']}
            assert all(notice['identity_basis'] == 'preserved_module_description' for notice in chat['editorial_notices'])
            projected[module_id] = chat
    finally:
        _operation.reset(token)
    if path := os.environ.get('CERTIFICATION_CURRENT_EXERCISE_EXPORT'):
        Path(path).write_text(json.dumps({'course': {**package.summary(), **package.json('course-structure.json'), 'modules': modules},
            'exercises': current, 'tools': projected}, indent=2) + '\n')


def test_batch_processing_steps_are_plain_and_name_no_internal_checks():
    """Support ticket: the steps talked about how the course is checked
    ("size thresholds of three, five and ten", "Original size-based stars")
    instead of what to do."""
    current = json.loads((corrections.SOURCE.parent / 'exercises.json').read_text())['batch_processing']
    text = ' '.join([current['overview'], *current['instructions'], *current['chat_instructions']]).lower()
    for phrase in ('threshold', 'counter', 'size-based stars', 'original', 'source identity', 'reconcile', 'aggregate terminal', 'teaching targets'):
        assert phrase not in text, phrase
    for steps in (current['instructions'], current['chat_instructions']):
        assert len(steps) == 8 and all(len(step) <= 200 for step in steps)
        assert 'Maria Lopez, Robert Kim and Amara Okafor' in steps[4]
        # A retry must be a fresh batch of all three (PR #1154's grading reads
        # the most recent batch of 3+), and the star batches are spelled out.
        assert steps[5] == 'If a document failed, fix the problem and run all three again.'
        assert '5 or more, or 10 or more' in steps[7]
    assert '**Run per document (3 runs)**' in current['instructions'][2]

    package = CourseCatalog().load(VERSION, preview=True)
    notice_id = 'batch_processing-exercise-guidance-2026-10-09.1'
    # The current course no longer shows it, by overview or by description...
    assert notice_id not in {n['id'] for n in corrections.module_notices_for(None, 'batch_processing', current['overview'])}
    description = next(m for m in public_modules(package) if m['id'] == 'batch_processing')['description']
    assert notice_id not in {n['id'] for n in corrections.module_notices_for(None, 'batch_processing', description)}
    # ...while learners pinned to the frozen course keep it.
    assert notice_id in {n['id'] for n in corrections.module_notices_for(package.manifest_sha256, 'batch_processing')}


def test_the_batch_lesson_retries_the_whole_batch_for_the_course_check():
    """#1154 grades the most recent finished batch of 3+ documents, so the
    lesson can't tell learners to rerun only the failed document (review of
    #1155)."""
    lesson_id = 'batch_processing.run-your-first-batch'
    current = json.loads((corrections.SOURCE.parent / 'lessons.json').read_text())
    body = next(l['content'] for l in current['batch_processing']['lessons'] if l['id'] == lesson_id)
    assert 'select only the affected document' not in body
    assert 'run all three documents again as one batch' in body

    notice_id = 'batch_processing-lab-controls-2026-10-09.1'
    # Its "use only affected inputs" advice no longer reaches the current lesson...
    assert notice_id not in {n['id'] for n in corrections.notices_for(None, lesson_id, body)}
    # ...while learners pinned to the frozen course keep it.
    package = CourseCatalog().load(VERSION, preview=True)
    assert notice_id in {n['id'] for n in corrections.notices_for(package.manifest_sha256, lesson_id)}
