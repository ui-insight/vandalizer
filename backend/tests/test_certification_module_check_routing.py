"""'Check my module' runs the module check, never the module's workflow.

Support ticket: asked to "check my Advanced Nodes module", chat read the
module card, said "the certification data doesn't provide a pass/fail
checklist", and staged a Run workflow approval. On Module 4 it ran the
extraction. The check reads saved work and returns pass/fail per requirement.
"""

import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.certification_versions.catalog import CourseCatalog
from app.services.certification_versions.runtime import CourseOperation, _operation

VERSION = 'legacy-2026-10-02.1'


@pytest.mark.asyncio
async def test_practical_module_card_points_at_the_module_check(monkeypatch):
    from app.services import certification_service
    from app.services.chat_tools import get_certification_module

    package = CourseCatalog().load(VERSION, preview=True)
    token = _operation.set(CourseOperation('user1', package, SimpleNamespace(enrollment_id='a' * 32), False))
    monkeypatch.setattr(certification_service, 'get_progress_dict', AsyncMock(return_value={'modules': {}}))
    try:
        card = await get_certification_module(SimpleNamespace(deps=SimpleNamespace(user_id='user1')), 'advanced_nodes')
    finally:
        _operation.reset(token)

    assert card.get('error') is None
    assert card['assessment_mode'] == 'legacy_practical'
    assert 'check_certification_module' in card['module_check']
    assert 'without running anything' in card['module_check']


def test_check_tool_says_it_runs_nothing_and_covers_practical_modules():
    from app.services.chat_tools import check_certification_module

    doc = inspect.getdoc(check_certification_module)
    assert 'legacy_practical' in doc
    assert 'runs nothing' in doc
    assert 'never run a workflow' in doc


def test_prompt_routes_check_requests_to_the_check():
    from app.services.llm_service import AGENTIC_CHAT_SYSTEM_PROMPT

    assert 'When the learner asks to check a legacy module' in AGENTIC_CHAT_SYSTEM_PROMPT
    assert 'do not run a workflow or extraction to check a module' in AGENTIC_CHAT_SYSTEM_PROMPT
    assert "not prerequisites for creating" in AGENTIC_CHAT_SYSTEM_PROMPT
    assert "configured-field-count credit" in AGENTIC_CHAT_SYSTEM_PROMPT
    assert "Never stage run_validation" in AGENTIC_CHAT_SYSTEM_PROMPT
    assert "never choose another" in AGENTIC_CHAT_SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_extraction_check_does_not_prescribe_ground_truth(monkeypatch):
    from app.services import certification_service
    from app.services.chat_tools import check_certification_module

    package = CourseCatalog().load(VERSION, preview=True)
    token = _operation.set(CourseOperation('user1', package, SimpleNamespace(enrollment_id='a' * 32), False))
    monkeypatch.setattr(certification_service, 'lesson_gate', AsyncMock(return_value=None))
    monkeypatch.setattr(certification_service, 'validate_module', AsyncMock(return_value={
        'passed': False, 'stars': 0,
        'checks': [{'name': '15+ extraction fields', 'passed': False, 'detail': '0 unique fields'}],
    }))
    monkeypatch.setattr(certification_service, 'get_progress_dict', AsyncMock(return_value={
        'modules': {}, 'total_xp': 0,
    }))
    try:
        result = await check_certification_module(SimpleNamespace(deps=SimpleNamespace(user_id='user1')), 'extraction_engine')
    finally:
        _operation.reset(token)

    guidance = result['assistant_instruction']
    assert 'not prerequisites' in guidance
    assert 'not prescribe a test case' in guidance
    assert 'ground truth' in guidance
    assert 'not already earned' in guidance


@pytest.mark.asyncio
async def test_real_agent_retries_a_missing_named_check(monkeypatch):
    from pydantic_ai.messages import ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel
    from app.models.user import User
    from app.services import llm_service
    from app.services.access_control import TeamAccessContext
    from app.services.chat_deps import AgenticChatDeps

    requests = []
    def respond(messages, info):
        requests.append(messages[-1].parts)
        returned = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returned:
            return ModelResponse(parts=[TextPart('Foundations: 2 stars, 150 XP to award, 150 XP after completion.')])
        if any(isinstance(part, RetryPromptPart) for part in messages[-1].parts):
            return ModelResponse(parts=[ToolCallPart('check_certification_module', {'module_id': 'foundations'})])
        return ModelResponse(parts=[TextPart('Here is your general progress, but no module check.')])

    monkeypatch.setattr(llm_service, 'get_agent_model', lambda *args, **kwargs: FunctionModel(function=respond))
    monkeypatch.setattr('app.services.certification_service.validate_module', AsyncMock(return_value={
        'passed': True, 'stars': 2, 'checks': [{'name': 'Extraction', 'passed': True, 'detail': 'Saved'}],
    }))
    monkeypatch.setattr('app.services.certification_service.get_progress_dict', AsyncMock(return_value={'modules': {}, 'total_xp': 0}))
    llm_service._agentic_chat_agent_cache.clear()
    try:
        agent = llm_service.create_agentic_chat_agent('scripted-certification-check', system_config_doc={})
        prompt = 'Check my progress on the "Foundations" certification module.'
        deps = AgenticChatDeps(user=SimpleNamespace(user_id='scripted-check'), user_id='scripted-check', team_id=None,
            team_access=TeamAccessContext(), organization_id=None, system_config_doc={}, model_name='scripted-certification-check',
            user_message=prompt)
        result = await agent.run(prompt, deps=deps, instructions=llm_service.AGENTIC_CHAT_SYSTEM_PROMPT)
    finally:
        llm_service._agentic_chat_agent_cache.clear()
    assert any(isinstance(part, RetryPromptPart) for part in requests[1])
    assert result.output == 'Foundations: 2 stars, 150 XP to award, 150 XP after completion.'


@pytest.mark.asyncio
async def test_real_agent_reconciles_xp_against_check_projection(monkeypatch):
    from pydantic_ai.messages import ModelResponse, RetryPromptPart, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel
    from app.models.user import User
    from app.services import llm_service
    from app.services.access_control import TeamAccessContext
    from app.services.chat_deps import AgenticChatDeps

    def respond(messages, info):
        returned = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returned:
            canonical = returned[-1].content
            return ModelResponse(parts=[TextPart(f"{canonical['xp_to_award']} XP ({canonical['base_xp_to_award']} base + {canonical['star_bonus_to_award']} bonus), {canonical['total_xp_after']} total")])
        if any(isinstance(part, RetryPromptPart) for part in messages[-1].parts):
            return ModelResponse(parts=[ToolCallPart('check_certification_module', {'module_id': 'multi_step'})])
        return ModelResponse(parts=[TextPart('125 XP ready: 100 base + 25 bonus')])

    monkeypatch.setattr(llm_service, 'get_agent_model', lambda *args, **kwargs: FunctionModel(function=respond))
    monkeypatch.setattr('app.services.certification_service.validate_module', AsyncMock(return_value={
        'passed': True, 'stars': 1, 'checks': [{'name': 'Workflow', 'passed': True, 'detail': 'Saved'}],
    }))
    monkeypatch.setattr('app.services.certification_service.get_progress_dict', AsyncMock(return_value={'modules': {}, 'total_xp': 375}))
    llm_service._agentic_chat_agent_cache.clear()
    try:
        agent = llm_service.create_agentic_chat_agent('scripted-certification-xp', system_config_doc={})
        prompt = 'Check my progress on the "Multi-Step Workflows" certification module.'
        deps = AgenticChatDeps(user=SimpleNamespace(user_id='scripted-xp'), user_id='scripted-xp', team_id=None,
            team_access=TeamAccessContext(), organization_id=None, system_config_doc={}, model_name='scripted-certification-xp',
            user_message=prompt)
        result = await agent.run(prompt, deps=deps, instructions=llm_service.AGENTIC_CHAT_SYSTEM_PROMPT)
    finally:
        llm_service._agentic_chat_agent_cache.clear()
    assert result.output == '175 XP (150 base + 25 bonus), 550 total'
