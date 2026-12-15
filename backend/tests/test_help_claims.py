from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolReturnPart, UserPromptPart

from app.services.help_claims import require_workflow_sharing_help


def _ctx(results=(), *, message):
    return SimpleNamespace(
        partial_output=False,
        messages=[
            ModelRequest(parts=[UserPromptPart(content=message)]),
            *[ModelResponse(parts=[ToolReturnPart(tool_name=name, tool_call_id=f'call-{index}', content=content)]) for index, (name, content) in enumerate(results)],
        ],
        deps=SimpleNamespace(user_message=message, workflow_sharing_help_retry_used=False),
    )


def test_sharing_answer_must_use_help_then_falls_back_to_real_path():
    ctx = _ctx(message='Share this workflow for examiner review.')
    with pytest.raises(ModelRetry, match='workflow-sharing'):
        require_workflow_sharing_help(ctx, 'Open Automations and choose a reviewer.')
    corrected = require_workflow_sharing_help(ctx, 'Open Automations and choose a reviewer.')
    assert 'Library → Mine' in corrected
    assert 'More actions (⋯) → Share…' in corrected
    assert 'Automations' not in corrected
    assert 'ask an examiner to test it' in corrected


def test_valid_workflow_sharing_help_allows_answer():
    result = {'topic': {'id': 'workflow-sharing', 'body': 'Library → Mine'}}
    ctx = _ctx([('get_app_help', result)], message='Share this workflow for examiner review.')
    assert require_workflow_sharing_help(ctx, 'Open Library → Mine.') == 'Open Library → Mine.'


def test_unrelated_workflow_question_does_not_require_sharing_help():
    ctx = _ctx(message='Explain what this workflow does.')
    assert require_workflow_sharing_help(ctx, 'It extracts budget fields.') == 'It extracts budget fields.'
