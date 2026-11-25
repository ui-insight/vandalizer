"""Keep a tool call the model wrote out as text from becoming the answer.

gpt-oss speaks its own chat format ("harmony"), and the model server turns the
tool calls in it into real ones. Now and then the model writes a call the
server can't parse, and the server passes it through as reply text. The
whole answer the user got was

    <|start|>assistant<|channel|>commentary to=functions.search_documents
    <|constrain|>json={"query":"indirect rate","search_content":false}<|call|>

(attached-document eval, 2026-10-29: 2 of 630 turns). So the agent's output
validator sends such a reply back once so the model makes the call properly,
and a reply that is still markup when the run has no retry left is never
shown: chat holds the answer until the run ends and shows
:data:`UNFINISHED_NOTE` in its place (:func:`shown_answer`).
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING

from pydantic_ai import ModelRetry, RunContext

if TYPE_CHECKING:
    from app.services.chat_deps import AgenticChatDeps

logger = logging.getLogger(__name__)

# The markers only a harmony tool call (or a leaked harmony message) carries.
_MARKERS = ("<|channel|>", "<|call|>")
_CALL_TARGET_RE = re.compile(r"to=functions\.(\w+)")


def has_tool_call_markup(text: str) -> bool:
    """Whether *text* holds harmony tool-call markup."""
    return any(marker in (text or "") for marker in _MARKERS)


RETRY_INSTRUCTION = (
    "Your reply was a tool call{tool} written out as text, in chat markup "
    "(<|channel|>, <|call|>), so no tool ran and the user saw only the markup. "
    "If you need the tool, call it through the tool interface; otherwise "
    "answer the user directly. Never write chat markup in a reply."
)

# Shown when the reply was still markup once the run had no retry left: the
# markup itself never reaches the user, so without this the answer is blank.
UNFINISHED_NOTE = (
    "_This reply didn't finish: the model wrote a tool call out as text "
    "instead of running it. Please ask again._"
)


def shown_answer(answer: str) -> str:
    """The answer to show for a run's final *answer*: the note in place of
    one that is still tool-call markup, otherwise the answer itself."""
    if not has_tool_call_markup(answer):
        return answer
    logger.warning("Dropped tool-call markup the model wrote as its reply: %.300r", answer)
    return UNFINISHED_NOTE


def require_no_tool_call_markup(ctx: RunContext["AgenticChatDeps"], output: str) -> str:
    """Output validator: send a reply written as tool-call markup back to the model.

    Only while the run has an output retry left. pydantic-ai counts output
    retries per run, across all validators, and ends the run with an error
    once they run out; a reply it can't send back is accepted here and
    replaced before it is shown (:func:`shown_answer`).
    """
    if ctx.partial_output or ctx.retry >= ctx.max_retries or not has_tool_call_markup(output):
        return output
    target = _CALL_TARGET_RE.search(output)
    raise ModelRetry(RETRY_INSTRUCTION.format(tool=f" to {target.group(1)}" if target else ""))
