"""The two everyday/advanced programs share module credit and issue distinct certificates."""
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import fitz
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.dependencies import get_current_user
from app.routers import certification
from app.services import certification_service as service, chat_tools
from app.services.certification_programs import PROGRAMS
from app.services.certification_versions import runtime, readers
from tests.integration import test_certification_enrollments as base

repo = base.repo
pytestmark = base.pytestmark


def client_for(user_id):
    app = FastAPI()
    app.include_router(certification.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(user_id=user_id, name='Ada', email=None)
    return AsyncClient(transport=ASGITransport(app=app), base_url='http://test')


async def test_program_completion_switching_chat_and_downloads(repo, monkeypatch):
    monkeypatch.setattr(runtime, 'versioning_enabled', lambda: False)
    # Exercise the ordinary completion/write/receipt paths with a passing grade.
    monkeypatch.setattr(service, 'validate_module', AsyncMock(return_value={'passed': True, 'stars': 2}))
    notifications = AsyncMock()
    monkeypatch.setattr(service, '_fire_certification_complete_hooks', notifications)
    learner = 'two-programs'
    context = SimpleNamespace(deps=SimpleNamespace(user_id=learner))
    assert [mid for program in PROGRAMS.values() for mid in program.module_ids] == service.MODULE_ORDER
    async with client_for(learner) as client:
        initial = (await client.get('/progress')).json()
        assert initial['program_id'] == 'essentials' and initial['modules_total'] == 3
        assert (await client.get('/certificate', params={'program_id': 'essentials'})).status_code == 404
        assert (await client.put('/program/architect')).status_code == 200
        for program_id in ('architect', 'essentials'):
            program = PROGRAMS[program_id]
            chat = await chat_tools.get_certification_progress(context)
            assert chat['next_module_id'] == program.module_ids[0]
            assert chat['modules_total'] == len(program.module_ids)
            for mid in program.module_ids:
                request_id = uuid4().hex
                result = await service.complete_module(learner, mid, request_id=request_id)
                assert result['certified'] == (mid == program.module_ids[-1])
                assert result['course_title'] == program.title
            assert await service.complete_module(learner, mid, request_id=request_id) == result
            notifications.assert_any_await(learner, program_id=program_id)
            earned = (await client.get('/progress')).json()
            assert earned['certified'] and earned['total_xp'] == result['total_xp']
            assert await readers.has_earned_certification(learner)
            assert (await service.guided_step(learner)) is None
            pdf = await client.get('/certificate', params={'program_id': program_id})
            assert pdf.status_code == 200 and program_id in pdf.headers['content-disposition']
            with fitz.open(stream=pdf.content, filetype='pdf') as document:
                assert program.title in document[0].get_text()
                assert f'all {len(program.module_ids)} modules' in document[0].get_text()
            if program_id == 'architect':
                assert (await client.put('/program/essentials')).status_code == 200
                assert not (await client.get('/progress')).json()['certified']
        assert notifications.await_count == 2
        assert (await client.put('/program/architect')).status_code == 200
        summary = (await client.get('/progress')).json()
        assert all(program['certified'] for program in summary['programs'])
        assert not summary['legacy_certificate_available']
        assert (await client.put('/program/unknown')).status_code == 422


async def test_existing_module_credit_and_original_certificate(repo, monkeypatch):
    monkeypatch.setattr(runtime, 'versioning_enabled', lambda: False)
    earned_at = datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)
    mids = PROGRAMS['essentials'].module_ids
    await repo.progress.insert_one({'user_id': 'returning', 'modules': {
        mid: {'completed': True, 'xp_earned': 100} for mid in mids},
        'certified': True, 'certified_at': earned_at})
    async with client_for('returning') as client:
        summary = (await client.get('/progress')).json()
        assert summary['certified'] and summary['certified_at'] is None
        assert summary['total_xp'] == 300 and summary['legacy_certificate_available']
        original = await client.get('/certificate')
        with fitz.open(stream=original.content, filetype='pdf') as document:
            assert 'Vandal Workflow Architect' in document[0].get_text()
        assert (await client.get('/certificate', params={'program_id': 'architect'})).status_code == 404
        await client.put('/program/architect')
        # CERT-10 issues on new completion only; a read never invents history.
        assert (await client.get('/certificate', params={'program_id': 'essentials'})).status_code == 409


async def test_pre_split_learner_can_finish_original_certificate_and_receive_program_notice(repo, monkeypatch):
    from app.models.user import User
    from app.services import engagement_service

    monkeypatch.setattr(runtime, 'versioning_enabled', lambda: False)
    monkeypatch.setattr(service, 'validate_module', AsyncMock(return_value={'passed': True, 'stars': 1}))
    mail = AsyncMock(return_value=True)
    monkeypatch.setattr(engagement_service, 'send_email', mail)
    monkeypatch.setattr(engagement_service, 'Settings', lambda: SimpleNamespace(
        promotional_emails_enabled=True, frontend_url='https://example.test'))
    learner = 'grandfathered'
    await User(user_id=learner, email='learner@example.test').insert()
    # Old records have no program selection or original-course eligibility field.
    await repo.progress.insert_one({'user_id': learner, 'modules': {
        mid: {'completed': True, 'stars': 1, 'xp_earned': service.MODULE_XP[mid] + 25}
        for mid in service.MODULE_ORDER if mid != 'governance'}})
    request_id = uuid4().hex
    result = await service.complete_module(learner, 'governance', request_id=request_id)
    assert result['certified'] and result['program_id'] == 'architect'
    assert await service.complete_module(learner, 'governance', request_id=request_id) == result
    assert {call.args[1] for call in mail.await_args_list} == {
        "You're a Certified Vandal Workflow Architect", "You earned Vandalizer Architect"}
    assert mail.await_count == 2
    fresh = await User.find_one(User.user_id == learner)
    assert fresh.certification_complete_sent_at and fresh.certification_program_emails['architect']
    assert (await service.get_progress_dict(learner))['legacy_certificate_available']
