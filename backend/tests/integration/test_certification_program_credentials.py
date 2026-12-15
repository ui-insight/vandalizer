"""Exactly-once preserved issuance for Essentials and Architect completions."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import fitz
import pytest
from fastapi import HTTPException

from app.models.certification import CertificationCredential, CertificationEnrollment, CertificationProgress
from app.models.user import User
from app.routers.certification import download_certificate, download_preserved_certificate, list_credentials
from app.services import certification_service as service
from app.services.certification_programs import PROGRAMS
from app.services.certification_versions import runtime
from app.services.certification_versions.credentials import CredentialRepository
from tests.integration import test_certification_enrollments as base

repo = base.repo
pytestmark = base.pytestmark


async def seed_before_final(repo, user_id: str, program_id: str) -> None:
    """Seed prior credit, leaving one real completion/replay path to exercise."""
    program = PROGRAMS[program_id]
    progress = await CertificationProgress.find_one(CertificationProgress.user_id == user_id)
    modules = dict(progress.modules if progress else {})
    for index, module_id in enumerate(program.module_ids[:-1]):
        modules[module_id] = {
            'completed': True, 'stars': 2, 'xp_earned': service.MODULE_XP[module_id] + 50,
            'completed_at': f'2026-02-{index + 1:02d}T12:00:00+00:00', 'attempts': 1,
        }
    total_xp = sum(row.get('xp_earned', 0) for row in modules.values())
    if progress is None:
        await repo.progress.insert_one({
            'user_id': user_id, 'legacy_course_eligible': False,
            'modules': modules, 'total_xp': total_xp, 'level': service._compute_level(total_xp),
        })
    else:
        await repo.progress.update_one({'_id': progress.id}, {'$set': {
            'modules': modules, 'total_xp': total_xp, 'level': service._compute_level(total_xp),
        }})


async def finish_program(user_id: str, program_id: str) -> tuple[dict, str]:
    program = PROGRAMS[program_id]
    request_id = uuid4().hex
    result = await service.complete_module(user_id, program.module_ids[-1], request_id=request_id)
    assert result['certified'] and result['program_id'] == program_id
    return result, request_id


def pdf_text(response) -> str:
    with fitz.open(stream=response.body, filetype='pdf') as document:
        return document[0].get_text()


@pytest.mark.parametrize('failure_stage', ['before_insert', 'after_insert'])
async def test_program_completion_replay_finishes_original_frozen_issuance(repo, monkeypatch, failure_stage):
    monkeypatch.setattr(runtime, 'versioning_enabled', lambda: False)
    grade = AsyncMock(return_value={'passed': True, 'stars': 2})
    monkeypatch.setattr(service, 'validate_module', grade)
    monkeypatch.setattr(service, '_fire_certification_complete_hooks', AsyncMock())
    user_id = f'program-replay-{failure_stage}'
    await User(user_id=user_id, name='Original profile name', email='learner@example.test').insert()
    await seed_before_final(repo, user_id, 'essentials')
    request_id = uuid4().hex
    original_persist = CredentialRepository.persist

    async def interrupt(self, record):
        if failure_stage == 'after_insert':
            await original_persist(self, record)
        raise RuntimeError('Simulated credential interruption')

    monkeypatch.setattr(CredentialRepository, 'persist', interrupt)
    with pytest.raises(RuntimeError, match='Simulated credential interruption'):
        await service.complete_module(user_id, 'process_mapping', request_id=request_id)

    pending = await CertificationProgress.find_one(CertificationProgress.user_id == user_id)
    assert pending.pending_credential['schema_version'] == 1
    assert pending.pending_credential['learner_name'] == 'Original profile name'
    frozen_date = pending.pending_credential['certified_at']
    frozen_recorded_at = pending.pending_credential['recorded_at']
    assert await CertificationCredential.count() == (1 if failure_stage == 'after_insert' else 0)

    learner = await User.find_one(User.user_id == user_id)
    learner.name = 'Changed profile name'
    await learner.save()
    monkeypatch.setattr(CredentialRepository, 'persist', original_persist)
    replayed = await service.complete_module(user_id, 'process_mapping', request_id=request_id)
    repeated = await service.complete_module(user_id, 'process_mapping', request_id=request_id)

    assert repeated == replayed
    assert replayed['certified'] and replayed['xp_earned'] > 0
    assert grade.await_count == 1
    record = await CredentialRepository().for_program(user_id, 'essentials')
    assert record.learner_name == 'Original profile name'
    assert record.certified_at == frozen_date and record.recorded_at == frozen_recorded_at
    assert await CertificationCredential.count() == 1
    saved = await CertificationProgress.find_one(CertificationProgress.user_id == user_id)
    assert saved.pending_credential is None

    # A later profile and recording time cannot replace the first issuance.
    later = CredentialRepository.prepare_program(saved, PROGRAMS['essentials'], 'Another profile name')
    concurrent = await asyncio.gather(*(CredentialRepository().persist(later) for _ in range(4)))
    assert all(item.model_dump() == record.model_dump() for item in concurrent)
    assert await CertificationCredential.count() == 1


async def test_history_and_both_download_routes_use_the_same_immutable_program_snapshot(repo, monkeypatch):
    monkeypatch.setattr(runtime, 'versioning_enabled', lambda: False)
    monkeypatch.setattr(service, 'validate_module', AsyncMock(return_value={'passed': True, 'stars': 2}))
    monkeypatch.setattr(service, '_fire_certification_complete_hooks', AsyncMock())
    user_id = 'two-preserved-programs'
    await User(user_id=user_id, name='Issued learner name', email=None).insert()
    await seed_before_final(repo, user_id, 'essentials')
    _essentials_result, essentials_request = await finish_program(user_id, 'essentials')
    essentials = await CredentialRepository().for_program(user_id, 'essentials')

    await seed_before_final(repo, user_id, 'architect')
    await finish_program(user_id, 'architect')
    architect = await CredentialRepository().for_program(user_id, 'architect')
    assert essentials.credential_id != architect.credential_id
    assert await CertificationCredential.count() == 2
    assert await CertificationEnrollment.count() == 0

    learner = await User.find_one(User.user_id == user_id)
    learner.name = 'Current profile name'
    await learner.save()
    current_user = SimpleNamespace(user_id=user_id, name=learner.name, email=None)
    history = await list_credentials(user=current_user)
    by_program = {item['program_id']: item for item in history['credentials']}
    assert set(by_program) == {'essentials', 'architect'}
    assert by_program['essentials']['credential_id'] == essentials.credential_id
    assert by_program['architect']['credential_id'] == architect.credential_id
    assert all(item['learner_name'] == 'Issued learner name' for item in history['credentials'])

    # Replaying an old completion after another program finished adds nothing.
    await service.complete_module(user_id, 'process_mapping', request_id=essentials_request)
    assert await CertificationCredential.count() == 2

    current = await download_certificate(user=current_user, program_id='essentials')
    preserved = await download_preserved_certificate(essentials.credential_id, user=current_user)
    current_text = pdf_text(current)
    assert pdf_text(preserved) == current_text
    assert 'Issued learner name' in current_text and 'Current profile name' not in current_text
    assert 'Vandalizer Essentials' in current_text
    assert essentials.credential_id.upper() in current_text
    assert 'vandalizer-essentials-certificate.pdf' in current.headers['content-disposition']

    # Live profile/progress edits do not alter a later download's identity.
    await repo.progress.update_one({'user_id': user_id}, {'$set': {
        'modules.process_mapping.completed_at': '2035-01-01T00:00:00+00:00', 'total_xp': 99999,
    }})
    repeated = await download_certificate(user=current_user, program_id='essentials')
    assert pdf_text(repeated) == current_text
    assert await CertificationCredential.count() == 2


async def test_preexisting_program_completion_is_not_backfilled_by_a_download(repo, monkeypatch):
    monkeypatch.setattr(runtime, 'versioning_enabled', lambda: False)
    user_id = 'preexisting-program-completion'
    program = PROGRAMS['essentials']
    await repo.progress.insert_one({
        'user_id': user_id, 'legacy_course_eligible': False,
        'modules': {module_id: {
            'completed': True, 'stars': 2, 'xp_earned': 150,
            'completed_at': '2026-01-01T00:00:00+00:00',
        } for module_id in program.module_ids},
        'total_xp': 450, 'level': 'builder',
    })
    user = SimpleNamespace(user_id=user_id, name='Learner', email=None)
    with pytest.raises(HTTPException) as unavailable:
        await download_certificate(user=user, program_id='essentials')
    assert unavailable.value.status_code == 409
    assert 'history reconciliation' in unavailable.value.detail
    assert await CertificationCredential.count() == 0
