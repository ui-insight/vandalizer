"""Certification replies must follow the requested operation and tool payload."""
from types import SimpleNamespace

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart

from app.services.certification_claims import require_certification_operation, require_reconciled_certification_narration


def _deps(message=''):
    return SimpleNamespace(user_message=message, certification_operation_retry_used=False, certification_narration_retry_used=False)


def _ctx(results=(), *, calls=(), message=''):
    return SimpleNamespace(
        partial_output=False,
        messages=[
            ModelRequest(parts=[UserPromptPart(content=message)]),
            *[ModelResponse(parts=[call]) for call in calls],
            *[ModelResponse(parts=[ToolReturnPart(tool_name=name, tool_call_id=f'call-{index}', content=content)]) for index, (name, content) in enumerate(results)],
        ],
        deps=_deps(message),
    )


def _completion(**changes):
    return {
        'module_id': 'process_mapping', 'title': 'Thinking in Workflows', 'xp_earned': 175,
        'total_xp': 450, 'base_xp_awarded': 100, 'star_bonus_awarded': 75,
        'modules_completed': 3, 'modules_total': 3, 'certified': True, **changes,
    }


def test_wrong_award_retries_then_uses_the_confirmed_receipt():
    ctx = _ctx([('complete_certification_module', _completion())])
    with pytest.raises(ModelRetry, match='canonical values'):
        require_reconciled_certification_narration(ctx, 'You earned **75 XP**!')
    corrected = require_reconciled_certification_narration(ctx, 'You earned **75 XP**!')
    assert '175 XP' in corrected and '100 base + 75 star bonus' in corrected
    assert '3/3 modules' in corrected and '+75 XP' not in corrected


def test_wrong_next_module_is_rejected():
    ctx = _ctx([('complete_certification_module', _completion(certified=False, modules_completed=1, next_module_id='foundations'))])
    ctx.deps.certification_narration_retry_used = True
    corrected = require_reconciled_certification_narration(ctx, 'Your next module is Workflow Design.')
    assert 'Next module: Foundations' in corrected


def test_wrong_module_count_cannot_stand_beside_a_certified_card():
    ctx = _ctx([('complete_certification_module', _completion(
        title='Collaboration & Governance', xp_earned=325, total_xp=1975,
        base_xp_awarded=300, star_bonus_awarded=25, modules_completed=8, modules_total=8,
    ))])
    ctx.deps.certification_narration_retry_used = True
    corrected = require_reconciled_certification_narration(ctx, 'Certified yes — you completed 3 of 8 modules.')
    assert '8/8 modules' in corrected and '3 of 8' not in corrected


def test_check_projection_replaces_stale_base_xp():
    check = {
        'module_id': 'multi_step', 'title': 'Multi-Step Workflows', 'passed': True, 'stars': 1,
        'base_xp_to_award': 150, 'star_bonus_to_award': 25, 'xp_to_award': 175,
        'total_xp_after': 550, 'modules_completed_after': 3, 'modules_total': 8,
    }
    ctx = _ctx([('check_certification_module', check)])
    ctx.deps.certification_narration_retry_used = True
    corrected = require_reconciled_certification_narration(ctx, 'You can earn 125 XP: 100 base + 25 star bonus.')
    assert '175 XP' in corrected and '150 base' in corrected and '125 XP' not in corrected


def test_saved_module_xp_earned_not_base_xp():
    progress = {
        'course_title': 'Vandalizer Architect', 'total_xp': 1975, 'modules_completed': 8,
        'modules_total': 8, 'certified': True,
        'modules': [{'module_id': 'ai_literacy', 'title': 'AI Literacy', 'xp': 50, 'xp_earned': 125, 'completed': True, 'stars': 3}],
    }
    ctx = _ctx([('get_certification_progress', progress)])
    ctx.deps.certification_narration_retry_used = True
    corrected = require_reconciled_certification_narration(ctx, 'AI Literacy: 50 of 125 XP earned.')
    assert '50 of 125' not in corrected and '1975' in corrected


def test_failed_check_and_current_total_are_not_rewritten():
    progress = {'course_title': 'Vandalizer Essentials', 'total_xp': 150, 'modules_completed': 1, 'modules_total': 3, 'certified': False, 'modules': []}
    failed = {'module_id': 'foundations', 'title': 'Foundations', 'passed': False, 'stars': 0, 'checks': [{'name': 'Run', 'passed': False, 'detail': 'Missing'}]}
    ctx = _ctx([('get_certification_progress', progress), ('check_certification_module', failed)])
    output = 'Total XP: 150; no XP awarded. The check failed.'
    assert require_reconciled_certification_narration(ctx, output) == output


def test_multiple_modules_or_programs_skip_numeric_rewrite():
    first = {'module_id': 'foundations', 'title': 'Foundations', 'passed': True, 'stars': 2, 'xp_to_award': 150, 'total_xp_after': 150, 'base_xp_to_award': 100, 'star_bonus_to_award': 50, 'modules_completed_after': 1, 'modules_total': 3}
    second = {'module_id': 'process_mapping', 'title': 'Thinking in Workflows', 'passed': True, 'stars': 3, 'xp_to_award': 175, 'total_xp_after': 325, 'base_xp_to_award': 100, 'star_bonus_to_award': 75, 'modules_completed_after': 2, 'modules_total': 3}
    ctx = _ctx([('check_certification_module', first), ('check_certification_module', second)])
    output = 'Foundations awards 150 XP; Thinking in Workflows awards 175 XP.'
    assert require_reconciled_certification_narration(ctx, output) == output


def test_wrong_module_denominator_is_rejected():
    progress = {'course_title': 'Vandalizer Essentials', 'total_xp': 150, 'modules_completed': 2, 'modules_total': 3, 'certified': False, 'modules': []}
    ctx = _ctx([('get_certification_progress', progress)])
    with pytest.raises(ModelRetry):
        require_reconciled_certification_narration(ctx, 'You have completed 2 of 8 modules.')


def test_correct_narration_is_unchanged():
    output = 'Thinking in Workflows complete: +175 XP (100 base + 75 star bonus), 450 XP total, 3/3 modules.'
    ctx = _ctx([('complete_certification_module', _completion())])
    assert require_reconciled_certification_narration(ctx, output) == output


def test_failed_reflection_save_cannot_be_claimed_as_saved():
    error = {'error': "The answer for 'experience' does not match the learner's current message. Nothing was saved."}
    ctx = _ctx([('submit_certification_assessment', error)], message='I have tried a chatbot a few times for synthetic drafting and summarization tasks.')
    with pytest.raises(ModelRetry, match='exact current message'):
        require_certification_operation(ctx, 'Your answer has been saved.')
    honest = require_certification_operation(ctx, 'Your answer has been saved.')
    assert 'was not saved' in honest


def test_named_check_requires_matching_tool_then_fails_honestly():
    message = 'Check my progress on the "Foundations" certification module.'
    ctx = _ctx(message=message)
    with pytest.raises(ModelRetry, match='check_certification_module'):
        require_certification_operation(ctx, 'Here is your general course progress.')
    honest = require_certification_operation(ctx, 'Here is your general course progress.')
    assert 'could not check' in honest and 'No module check was performed' in honest


def test_matching_check_tool_passes_operation_gate():
    message = 'Check my progress on the "Foundations" certification module.'
    ctx = _ctx(calls=[ToolCallPart(tool_name='check_certification_module', args={'module_id': 'foundations'}, tool_call_id='check')], message=message)
    assert require_certification_operation(ctx, 'All five fields pass.') == 'All five fields pass.'


def test_practical_no_reflection_statement_is_not_a_false_positive():
    module = {'module_id': 'advanced_nodes', 'title': 'Advanced Nodes', 'assessment_mode': 'legacy_practical'}
    ctx = _ctx([('get_certification_module', module)])
    output = 'This practical module has no reflection or self-assessment questions.'
    assert require_certification_operation(ctx, output) == output


def test_combined_check_and_complete_needs_both_operations():
    message = 'Check and complete the "Foundations" certification module.'
    ctx = _ctx(calls=[ToolCallPart(tool_name='check_certification_module', args={'module_id': 'foundations'}, tool_call_id='check')], message=message)
    with pytest.raises(ModelRetry, match='complete_certification_module'):
        require_certification_operation(ctx, 'The check passes.')
    complete = ToolCallPart(tool_name='complete_certification_module', args={'module_id': 'foundations'}, tool_call_id='complete')
    ctx = _ctx(calls=[ToolCallPart(tool_name='check_certification_module', args={'module_id': 'foundations'}, tool_call_id='check'), complete], message=message)
    assert require_certification_operation(ctx, 'Completion is ready for approval.') == 'Completion is ready for approval.'


def test_practical_module_never_invents_reflection_questions():
    module = {'module_id': 'advanced_nodes', 'title': 'Advanced Nodes', 'assessment_mode': 'legacy_practical'}
    ctx = _ctx([('get_certification_module', module)])
    with pytest.raises(ModelRetry, match='no reflection'):
        require_certification_operation(ctx, 'Reflection Question 1: When would you use Research?')
    corrected = require_certification_operation(ctx, 'Reflection Question 1: When would you use Research?')
    assert 'not reflection answers' in corrected
