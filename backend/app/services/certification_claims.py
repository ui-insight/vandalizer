"""Keep certification tool routing and learner-facing progress claims honest."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import ModelRequest, ToolCallPart, ToolReturnPart, UserPromptPart

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

_CERT_TOOLS = {
    'get_certification_progress', 'get_certification_module', 'check_certification_module',
    'complete_certification_module', 'submit_certification_assessment',
}


def _turn_messages(ctx: RunContext['AgenticChatDeps']) -> list:
    messages: list[object] = []
    for message in ctx.messages or []:
        if isinstance(message, ModelRequest) and any(isinstance(part, UserPromptPart) for part in message.parts):
            messages = []
        else:
            messages.append(message)
    return messages


def _content(part: ToolReturnPart) -> dict | None:
    content = part.content
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except ValueError:
            return None
    return content if isinstance(content, dict) else None


def _calls(ctx: RunContext['AgenticChatDeps']) -> list[ToolCallPart]:
    return [part for message in _turn_messages(ctx) for part in getattr(message, 'parts', ())
            if isinstance(part, ToolCallPart)]


def _arguments(call: ToolCallPart) -> dict:
    if isinstance(call.args, dict):
        return call.args
    if isinstance(call.args, str):
        try:
            value = json.loads(call.args)
            return value if isinstance(value, dict) else {}
        except ValueError:
            return {}
    return {}


def _results(ctx: RunContext['AgenticChatDeps']) -> list[tuple[str, dict]]:
    return [(part.tool_name, content) for message in _turn_messages(ctx) for part in getattr(message, 'parts', ())
            if isinstance(part, ToolReturnPart) and part.tool_name in _CERT_TOOLS and (content := _content(part)) is not None]


def _module_titles() -> dict[str, str]:
    from app.services.certification_service import MODULE_TITLES
    return MODULE_TITLES


def _requested_module(user_message: str, verb: str) -> tuple[str, str] | None:
    for module_id, title in _module_titles().items():
        pattern = rf'\b{verb}\b[^\n]*["“]{re.escape(title)}["”][^\n]*certification module\b'
        if re.search(pattern, user_message, re.IGNORECASE):
            return module_id, title
    return None


def require_certification_operation(ctx: RunContext['AgenticChatDeps'], output: str) -> str:
    """A named check/completion needs its matching tool, and practical modules
    must not acquire reflection questions the course never defined."""
    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    user_message = getattr(deps, 'user_message', '') or ''
    results = _results(ctx)
    reflection_error = next((content for name, content in reversed(results)
                             if name == 'submit_certification_assessment' and content.get('error')), None)
    if reflection_error and re.search(r'\b(?:saved|recorded|stored|completed)\b', output, re.IGNORECASE):
        retry_used = getattr(deps, 'certification_operation_retry_used', False)
        if not retry_used:
            deps.certification_operation_retry_used = True
            raise ModelRetry(
                f'The reflection save failed: {reflection_error["error"]} Do not claim it was saved. '
                f'Call submit_certification_assessment again with the learner’s exact current message: '
                f'{user_message}'
            )
        return f'The answer was not saved: {reflection_error["error"]}'
    calls = _calls(ctx)
    retry_used = getattr(deps, 'certification_operation_retry_used', False)
    for verb, tool_name in (('check', 'check_certification_module'), ('complete', 'complete_certification_module')):
        requested = _requested_module(user_message, verb)
        if not requested:
            continue
        module_id, title = requested
        if any(call.tool_name == tool_name and _arguments(call).get('module_id') == module_id for call in calls):
            continue
        if not retry_used:
            deps.certification_operation_retry_used = True
            raise ModelRetry(
                f'The learner explicitly asked to {verb} "{title}". Call {tool_name} with '
                f'module_id="{module_id}" before answering. General course progress or a '
                'question does not perform that operation. Relay the actual result.'
            )
        return f'I could not {verb} **{title}**. No {verb.replace("check", "module check").replace("complete", "module completion")} was performed.'
    practical = next((content for name, content in reversed(results)
                      if name == 'get_certification_module' and content.get('assessment_mode') == 'legacy_practical'), None)
    if practical and re.search(r'\b(?:let me ask (?:the )?(?:first )?(?:reflection|self-assessment)|first reflection question|reflection questions? for [^.\n]*module|self-assessment questions? for [^.\n]*module|question\s+1\s*:|Q1\s*[-:])', output, re.IGNORECASE):
        if not retry_used:
            deps.certification_operation_retry_used = True
            raise ModelRetry(
                f'"{practical.get("title", "This module")}" is legacy_practical and has no reflection '
                'questions. Do not invent an assessment gate. Follow its practical instructions '
                'and, for a named check, call check_certification_module.'
            )
        return f'**{practical.get("title", "This practical module")}** requires its saved practical work, not reflection answers. No additional question is required.'
    return output


def _canonical(ctx: RunContext['AgenticChatDeps']) -> dict | None:
    results = _results(ctx)
    operation_results = [(name, content) for name, content in results if name in {'check_certification_module', 'complete_certification_module'}]
    if len({content.get('module_id') for _, content in operation_results}) > 1:
        return None
    course_results = [(name, content) for name, content in results
                      if name in {'get_certification_progress', 'check_certification_module', 'complete_certification_module'}]
    if len({content.get('program_id') or content.get('course_title') for _, content in course_results}) > 1:
        return None
    for name, content in reversed(results):
        if name == 'complete_certification_module' and content.get('needs_confirmation') is not True and not content.get('error'):
            return {
                'kind': 'completion', 'title': content.get('title', 'Module'),
                'xp': int(content.get('xp_earned') or 0),
                'total': int(content.get('total_xp') or 0),
                'base': int(content.get('base_xp_awarded') or 0),
                'bonus': int(content.get('star_bonus_awarded') or 0),
                'completed': content.get('modules_completed'),
                'total_modules': content.get('modules_total'),
                'certified': content.get('certified') is True,
                'next_module_id': content.get('next_module_id'),
            }
    for name, content in reversed(results):
        if name == 'check_certification_module' and not content.get('error'):
            if content.get('passed') is not True or not isinstance(content.get('xp_to_award'), int) or not isinstance(content.get('total_xp_after'), int):
                return None
            return {
                'kind': 'check', 'title': content.get('title', 'Module'),
                'xp': int(content.get('xp_to_award') or 0),
                'total': int(content.get('total_xp_after') or 0),
                'base': int(content.get('base_xp_to_award') or 0),
                'bonus': int(content.get('star_bonus_to_award') or 0),
                'completed': content.get('modules_completed_after'),
                'total_modules': content.get('modules_total'),
                'certified': content.get('certified_after') is True,
                'passed': content.get('passed') is True,
                'stars': int(content.get('stars') or 0),
            }
    for name, content in reversed(results):
        if name == 'get_certification_progress' and not content.get('error'):
            return {
                'kind': 'progress', 'title': content.get('course_title', 'Course'),
                'total': int(content.get('total_xp') or 0),
                'completed': content.get('modules_completed'),
                'total_modules': content.get('modules_total'),
                'certified': content.get('certified') is True,
                'modules': content.get('modules') or [],
            }
    return None


def _numbers(text: str) -> list[int]:
    return [int(value.replace(',', '')) for value in re.findall(r'(?<![\w.])\d[\d,]*(?![\w.])', text)]


def _has_number(text: str, value: int) -> bool:
    return value in _numbers(text)


def _count_mismatch(output: str, completed: int, total: int) -> bool:
    for match in re.finditer(r'\b(\d+)\s*(?:of|/)\s*(\d+)\s+modules\b', output, re.IGNORECASE):
        if int(match.group(1)) != completed or int(match.group(2)) != total:
            return True
    for match in re.finditer(r'\bmodules completed\s*:?\s*(\d+)\s*(?:of|/)\s*(\d+)\b', output, re.IGNORECASE):
        if int(match.group(1)) != completed or int(match.group(2)) != total:
            return True
    return False


def _contradicts(output: str, canonical: dict) -> bool:
    output = output.replace('*', '')
    completed, total_modules = canonical.get('completed'), canonical.get('total_modules')
    if isinstance(completed, int) and isinstance(total_modules, int) and _count_mismatch(output, completed, total_modules):
        return True
    # Module-count patterns can be wrong even when "certified" is also stated.
    if canonical.get('certified') and isinstance(total_modules, int):
        for match in re.finditer(rf'\b(\d+)\s*(?:of|/)\s*({total_modules})\s+modules\b', output, re.IGNORECASE):
            if int(match.group(1)) != total_modules:
                return True
    if canonical.get('next_module_id'):
        next_title = _module_titles().get(canonical['next_module_id'], canonical['next_module_id'])
        next_match = re.search(r'\bnext module is\s+([^.\n]+)', output, re.IGNORECASE)
        if next_match and next_match.group(1).strip(' \"“”') != next_title:
            return True
    if canonical['kind'] in ('completion', 'check'):
        xp = canonical['xp']
        # Look only at award/ready/earned phrases, not every number in the answer.
        for match in re.finditer(r'\b(?:\+|award(?:ed|ing)?\s+|earn(?:ed|ing)?\s+|ready(?:\s+to\s+award)?\s*)(\d[\d,]*)\s+XP\b', output, re.IGNORECASE):
            if int(match.group(1).replace(',', '')) != xp:
                return True
        for match in re.finditer(r'\b(\d[\d,]*)\s+XP\s+(?:awarded|earned|ready|to award)\b', output, re.IGNORECASE):
            if int(match.group(1).replace(',', '')) != xp:
                return True
        for match in re.finditer(r'\b(\d[\d,]*)\s+(?:XP\s+)?base\b', output, re.IGNORECASE):
            if int(match.group(1).replace(',', '')) != canonical['base']:
                return True
        for match in re.finditer(r'\b(\d[\d,]*)\s+(?:XP\s+)?star(?:\s+bonus|s)?\b', output, re.IGNORECASE):
            # "3 stars" is a count, not XP; only explicit XP/bonus wording counts.
            if 'xp' in match.group(0).lower() or 'bonus' in match.group(0).lower():
                if int(match.group(1).replace(',', '')) != canonical['bonus']:
                    return True
        if canonical['kind'] == 'completion':
            for match in re.finditer(r'\b(?:total\s+XP\s*:?\s*|XP\s+total\s*:?\s*)(\d[\d,]*)\b', output, re.IGNORECASE):
                if int(match.group(1).replace(',', '')) != canonical['total']:
                    return True
            for match in re.finditer(r'\b(\d[\d,]*)\s+XP\s+total\b', output, re.IGNORECASE):
                if int(match.group(1).replace(',', '')) != canonical['total']:
                    return True
        else:
            for match in re.finditer(r'\b(?:bringing|resulting|new total|total after)[^\n]*?(\d[\d,]*)\s+XP\b', output, re.IGNORECASE):
                if int(match.group(1).replace(',', '')) != canonical['total']:
                    return True
    if canonical['kind'] == 'progress':
        for match in re.finditer(r'\b(?:total\s+XP\s*:?\s*)(\d[\d,]*)\b', output, re.IGNORECASE):
            if int(match.group(1).replace(',', '')) != canonical['total']:
                return True
        for row in canonical.get('modules', []):
            earned = row.get('xp_earned')
            if not isinstance(earned, int):
                continue
            title = re.escape(row.get('title', ''))
            for match in re.finditer(rf'{title}[^\n]*?(\d[\d,]*)\s*(?:of|/)\s*(\d[\d,]*)\s+XP\s+earned', output, re.IGNORECASE):
                if int(match.group(1).replace(',', '')) != earned:
                    return True
    return False


def _fallback(canonical: dict) -> str:
    kind = canonical['kind']
    if kind == 'completion':
        text = (f"**{canonical['title']} complete.** +{canonical['xp']} XP "
                f"({canonical['base']} base + {canonical['bonus']} star bonus) · "
                f"{canonical['total']} XP total")
        if isinstance(canonical.get('completed'), int):
            text += f" · {canonical['completed']}/{canonical['total_modules']} modules complete"
        if canonical.get('certified'):
            text += ' · Course complete'
        elif canonical.get('next_module_id'):
            text += f" · Next module: {_module_titles().get(canonical['next_module_id'], canonical['next_module_id'])}"
        return text + '.'
    if kind == 'check':
        if not canonical['passed']:
            return f"**{canonical['title']}** does not pass its module check yet. Review the failed requirements shown in the check card."
        return (f"**{canonical['title']} check passed with {canonical['stars']} stars.** "
                f"Completion would award {canonical['xp']} XP ({canonical['base']} base + "
                f"{canonical['bonus']} star bonus), bringing the program to {canonical['total']} XP "
                f"and {canonical['completed']}/{canonical['total_modules']} modules. You can complete it when you are ready.")
    text = f"**{canonical['title']} progress:** {canonical['completed']}/{canonical['total_modules']} modules · {canonical['total']} XP"
    return text + (' · Course complete.' if canonical.get('certified') else '.')


def require_reconciled_certification_narration(ctx: RunContext['AgenticChatDeps'], output: str) -> str:
    """Retry once on contradictory reward/progress prose, then replace it with
    the current tool payload rather than leaving two different answers visible."""
    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    canonical = _canonical(ctx)
    if not canonical or not _contradicts(output, canonical):
        return output
    if getattr(deps, 'certification_narration_retry_used', False):
        return _fallback(canonical)
    deps.certification_narration_retry_used = True
    raise ModelRetry(
        'Your certification narration contradicts the current tool result. Use only these canonical values: '
        + json.dumps(canonical, default=str)
        + '. Do not calculate from memory or earlier turns. Correct every XP, base, bonus and module-count statement.'
    )
