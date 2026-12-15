"""Require grounded, current UI guidance for workflow sharing."""
from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps


def _turn_messages(ctx: RunContext['AgenticChatDeps']) -> list:
    messages: list[object] = []
    for message in ctx.messages or []:
        if isinstance(message, ModelRequest) and any(isinstance(part, UserPromptPart) for part in message.parts):
            messages = []
        else:
            messages.append(message)
    return messages


def _has_sharing_help(ctx: RunContext['AgenticChatDeps']) -> bool:
    for message in _turn_messages(ctx):
        for part in getattr(message, 'parts', ()):
            if not isinstance(part, ToolReturnPart) or part.tool_name != 'get_app_help':
                continue
            content = part.content
            if isinstance(content, str):
                try:
                    content = json.loads(content)
                except ValueError:
                    continue
            if isinstance(content, dict) and (content.get('topic') or {}).get('id') == 'workflow-sharing':
                return True
    return False


def require_workflow_sharing_help(ctx: RunContext['AgenticChatDeps'], output: str) -> str:
    """Never invent a sharing route when the learner asks for examiner review."""
    deps = ctx.deps
    if ctx.partial_output or deps is None:
        return output
    user_message = getattr(deps, 'user_message', '') or ''
    asks_sharing = (
        re.search(r'\bworkflow\b', user_message, re.IGNORECASE)
        and re.search(r'\b(?:share|sharing|examiner|submit for verification)\b', user_message, re.IGNORECASE)
    )
    if not asks_sharing or _has_sharing_help(ctx):
        return output
    if not getattr(deps, 'workflow_sharing_help_retry_used', False):
        deps.workflow_sharing_help_retry_used = True
        raise ModelRetry(
            "The learner asked to share a workflow or request examiner review. Call "
            "get_app_help with topic='workflow-sharing' before answering. Use its exact "
            "Library → Mine → More actions → Share… path and evaluation-state branches; "
            "do not substitute Automations, Publish, or a reviewer picker."
        )
    return (
        "Open **Library → Mine**, find your workflow, then choose **More actions (⋯) → Share…**. "
        "Choose **I’ve already validated it — share it with its score** when validation results exist, "
        "or **I haven’t validated it yet — ask an examiner to test it** for unevaluated work. "
        "Complete Summary, inspect Review, and submit. Chat cannot submit the request for you."
    )
