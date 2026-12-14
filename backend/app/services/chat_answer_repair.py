"""Check a finished knowledge-base chat answer against every passage the
model was given, and rewrite the sentences that misstate one.

Most wrong KB answers whose deciding passage did reach the model misread it:
"should" becomes "must", an exception is added that the passages do not
give, a conclusion is reversed (error study of 2026-10-28, records commit
ef3a7e2). The per-claim check (``chat_claim_check``) marks such a claim's
chip, but it reads only the passages a claim cites and changes nothing.
Here, unless ``chat_config["answer_repair_enabled"]`` turns it off (it is on
by default, as live since 2026-11-03):

1. Two checkers label each sentence of the answer ok / contradicted /
   unsupported against ALL the passages the model was given, at the same
   time: a fast one (qwen3.5-122b with thinking off, about 2 s) and a slow
   one (kimi-k3), whose check is cut off 20 s after both start.
2. The answer is repaired only when both flag a sentence as contradicted
   (any sentence each). The fast model rewrites the sentences it flagged,
   given its reasons, and keeps the rest. Repairing on the fast checker's
   flags alone gained as much but broke four to six times as many correct
   answers. When the fast checker flags nothing, the slow one is not
   waited for.
3. A repair that changes nothing, a late or failed call, or a reply that
   cannot be read keeps the answer as it was. A checker's unreadable reply
   is asked for once more first, within the same cap.

When ``chat_config["answer_repair_completeness_enabled"]`` is also on (the default),
the same two checks also list what the passages state about
the question that the answer leaves out: a part of the question, an item
of a list it asks for, a condition, limit, exception or deadline a passage
attaches to a rule the answer gives. Of the answers the production
configuration got wrong or incomplete with every gold passage in front of
the model (the A/B of 2026-11-03), three in four were graded partial for
such omissions, which the labelling above is told to ignore. The repair
then adds, in the passage's words and with its citation, the points both
checkers name from the same passage, at most ``MAX_MISSING``. An answer
with nothing contradicted and nothing missing is kept without waiting for
the slow checker, as before.

When ``chat_config["answer_repair_both_checkers_enabled"]`` is on (the default),
a turn the two checkers send to repair (the same rule as above)
is repaired on both checkers' findings, not the fast one's alone: the
sentences the slow checker flagged, with its reasons, and the missing
points both listed (the slow checker's first, repeats dropped, at most
``MAX_MISSING_BOTH``). Of the 21 answers the production configuration
repaired and still got wrong on the 2026-11-13 study, ten lost the point
the graders wanted because only the fast checker's missing points reached
the repair, and four had sentence flags only the fast checker gave (one a
correct answer rewritten into a reversed one) or only the slow one gave.

When ``chat_config["answer_repair_unsupported_enabled"]`` is on (the default),
the repair also gets the sentences the checker whose flags it
fixes labelled unsupported (no passage states them), with its reasons, and
keeps each only where it follows from what a passage states. On the
2026-11-13 study of answers that were wrong because the search missed the
rule, a checker labelled a sentence unsupported in 57% of them (9% of right
ones), and in about 20 of 25 that sentence was the claim the graders
faulted; the repair, which ran on most of those turns, was never shown it.
Which turns are repaired does not change. Where the passages do not settle a
point, the repair says that the passages provided do not state it, never
that the regulations do not set it: the passages are excerpts, and on the
2026-11-14 wording probe the earlier wording let the repair claim that "the
regulations do not set a specific number of days" for a rule with a 180-day
deadline that the search had missed.

When ``chat_config["answer_repair_first_fallback_enabled"]`` is on (the default),
a first check that runs out of time or cannot be read no longer
ends the turn unrepaired: the slow checker is waited for (within its own
cap), and when it labels a sentence contradicted or lists a missing point
the answer is repaired on its findings alone, as the late fallback
(``answer_repair_late_fallback_enabled``) does on the fast checker's when
the slow one is late. The first check failed on about 5-8% of checked turns
under load; on the 2026-11-15 probe, repairing on the slow checker's
findings alone, against keeping the answer, took the majority-correct
answers from 60 to 97 of 141 paired turns (4 lost), and from 4 to 8 of the
13 turns whose first check really failed (none lost).

When ``chat_config["answer_repair_second_alone_enabled"]`` is on (the default),
a turn the fast checker flagged but the two checkers did not agree
on (no contradicted sentence from each, no missing point from the same
passage) is no longer kept as it was when the slow checker found something
itself: a contradicted sentence, a missing point, or, on the both-checker
repair with ``answer_repair_unsupported_enabled``, an unsupported sentence.
The answer is then repaired on the slow checker's findings, as the
both-checker repair does. Of the 70 answers graded wrong on the 2026-11-16
whole-set run, five had a checker naming the exact fault on such a turn
(a term misdefined, a deadline left out, a condition the passages do not
give); replaying those 22 turns with the repair took majority-correct
answers from 12 to 14 of 20 answerable (3 gained, 1 lost), majority
incorrect from 3 to 0, and stopped one unanswerable question being
answered, at about 2.3 s per repaired turn (the checks have already run).

A checker or repairer named here but not configured in System Config is
called on the answering model's endpoint, with its key, as the study called
them. Every step is recorded on the message (``answer_check``), with the
original answer when it was replaced, so a turn can be inspected and graded.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any, Optional

from app.services.model_calls import Ask, parse_json
from app.services.model_calls import norm_text as _norm

logger = logging.getLogger(__name__)

VERSION = 1
DEFAULT_CHECKER = "qwen/qwen3.5-122b"
DEFAULT_SECOND_CHECKER = "moonshotai/kimi-k3"
SECOND_CHECK_SECONDS = 20.0   # the slow checker's cap, from when both checks start (11-12 late-check probe)
CHECK_SECONDS = 15.0          # the fast checker's: 2.0 s median, 3.8 s p90 in the study
REPAIR_SECONDS = 30.0         # check and repair on a flagged turn: 5.0 s median, 9.2 s p90
CHECK_MAX_TOKENS = 6000
REPAIR_MAX_TOKENS = 8000
PASSAGE_CHARS = 3000          # of a passage shown to the checker and the repairer
MAX_MISSING = 3               # points the completeness repair adds to one answer at most
MAX_MISSING_BOTH = 4          # the same, from both checkers' lists (answer_repair_both_checkers_enabled)

# The tools a measured KB turn ran. A turn that read attached documents, the
# web or anything else answers from text the checkers are not shown.
KB_TOOLS = frozenset({"search_knowledge_base", "list_knowledge_bases"})

# The study's checker prompt (probe.py), word for word: the labelling task,
# then the reply's shape; CHECK_INSTRUCTIONS is the two joined.
_CHECK_TASK = """You check an assistant's answer against the knowledge-base passages it was given. Research administrators act on these answers, so a sentence that misstates a passage is a serious error.

For each numbered answer sentence, compare it with ALL the passages, not only the ones it cites, and label it:
- "contradicted": a passage says something incompatible with the sentence. For example: must / shall / should / may changed into another; a condition, limit or exception the passage attaches is dropped, so the rule reads broader or narrower than the passage; an exception, approval route, condition or option is added that the passages do not give; the rule is reversed (yes / no, is / is not, required / not required); a wrong number, date or threshold; two separate rules (for example different lettered paragraphs or list items) merged, so the terms of one are applied to the other; the wrong subject or scope.
- "unsupported": no passage states it, and no passage contradicts it.
- "ok": a passage states it, or the sentence makes no claim (a heading, transition or offer to help).

Judge only against the passages; do not use your own knowledge of the regulations. Do not mark a sentence for wording, style or brevity, or because it leaves out details the question did not ask about."""
_CHECK_RETURN = """

Return ONLY a JSON object:
{"sentences": [{"n": 1, "label": "ok" | "contradicted" | "unsupported", "passage": <P number or null>, "why": "<short reason; for contradicted, quote the conflicting passage words>"}]}"""
CHECK_INSTRUCTIONS = _CHECK_TASK + _CHECK_RETURN

# The completeness extension: the same labelling, then what the answer
# leaves out, in the same reply.
_MISSING_TASK = """

Then list what the passages state about the question that the answer leaves out, so that a reader acting on the answer would miss it: a part of the question not answered; an item of a list the question asks for; a condition, limit, exception, deadline, approval or who-must-act that a passage attaches to a rule the answer gives. Only points a passage states and the question asks about, each in the passage's own words; not details the question did not ask about, not wording, order or brevity, not points the answer already makes. At most three, the most consequential first; an empty list when nothing is missing."""
_COMPLETENESS_RETURN = """

Return ONLY a JSON object:
{"sentences": [{"n": 1, "label": "ok" | "contradicted" | "unsupported", "passage": <P number or null>, "why": "<short reason; for contradicted, quote the conflicting passage words>"}],
 "missing": [{"passage": <P number>, "what": "<the point left out, in the passage's words>"}]}"""
COMPLETENESS_INSTRUCTIONS = _CHECK_TASK + _MISSING_TASK + _COMPLETENESS_RETURN

# With answer_check_name_passage_enabled: the same checks, and the checker
# names the passage behind every "ok" claim, so the citation attach
# (kb_citation_attach, checker picks) can cite the sentences it would
# otherwise leave uncited. On the 11-06 A/B's rows half of the supported
# claims still uncited after the attach were "ok" labels with no passage;
# asked this way the checker named one for 83–94% of them (re-check study,
# runs/2026-11-06_ab_checker-attach_dfebdd63).
_NAME_PASSAGE = """

For every "ok" sentence that makes a claim, name the passage that states it: the one passage that states most of it when several do. Leave "passage" null only for a sentence that makes no claim (a heading, transition or offer to help)."""
_PASSAGE_REQUIRED = ('"passage": <P number; required for an ok sentence that makes a claim, null only when it makes '
                     'no claim>')
CHECK_INSTRUCTIONS_NAMED = (_CHECK_TASK + _NAME_PASSAGE
                            + _CHECK_RETURN.replace('"passage": <P number or null>', _PASSAGE_REQUIRED))
COMPLETENESS_INSTRUCTIONS_NAMED = (_CHECK_TASK + _NAME_PASSAGE + _MISSING_TASK
                                   + _COMPLETENESS_RETURN.replace('"passage": <P number or null>', _PASSAGE_REQUIRED))
_COMPLETENESS_SET = frozenset({COMPLETENESS_INSTRUCTIONS, COMPLETENESS_INSTRUCTIONS_NAMED})

# The study's v1 repair prompt (repair.py), word for word. The tighter v2 did
# not help. REPAIR_INSTRUCTIONS is the task and the reply's shape joined.
_REPAIR_TASK = """You correct an assistant's answer for research administrators, who act on it. A checker compared each numbered sentence of the answer with the knowledge-base passages the assistant was given, and flagged some sentences as contradicting a passage. The checker can be wrong.

For each flagged sentence, read the passage the checker names, and the other passages:
- If a passage does contradict the sentence, rewrite the sentence so it says what the passage says: keep the passage's must / shall / should / may, its conditions, limits and exceptions, its numbers and its scope. Do not add an exception, approval route or option the passages do not give. Do not merge separate rules (for example different lettered paragraphs or list items).
- If the passages support the sentence as written, keep it unchanged.

If a correction changes the answer's conclusion, also correct the opening or summary sentences that state it, so the answer does not contradict itself. If, once corrected, the passages do not settle the question, say so plainly. Keep every other sentence as written unless it repeats a point you corrected. Keep the answer's format (markdown, bullets) and its [Source: <label>] citations; cite with the passage labels given. Judge only against the passages; do not use your own knowledge of the regulations."""
_REPAIR_REPLY = """

Reply in exactly this format:
CHANGED: <numbers of the sentences you rewrote, comma-separated, or none>
KEPT: <numbers of flagged sentences you kept because the checker was wrong, or none>
ANSWER:
<the full corrected answer>"""
REPAIR_INSTRUCTIONS = _REPAIR_TASK + _REPAIR_REPLY

# With the completeness extension: the flagged sentences as above, then the
# points the checkers found missing, added in the passage's words.
REPAIR_COMPLETENESS_INSTRUCTIONS = _REPAIR_TASK + """

The checkers also listed points the passages state about the question that the answer leaves out (MISSING, each with the passage that states it). For each, read that passage: if it does state the point and the question asks about it, add one sentence that says it as the passage says it, with its [Source: <label>] citation, where it belongs: in the list it extends, or right after the sentence it qualifies. If the passage does not state it, or the answer already says it, add nothing for it. Add nothing else.

Reply in exactly this format:
CHANGED: <numbers of the sentences you rewrote, comma-separated, or none>
KEPT: <numbers of flagged sentences you kept because the checker was wrong, or none>
ADDED: <numbers of the missing points you added, comma-separated, or none>
ANSWER:
<the full corrected answer>"""

# With answer_repair_unsupported_enabled: the sentences the checker labelled
# unsupported go to the repair too, beside the contradicted ones. The repair
# checks each against the passages rather than deleting it, since in right
# answers such a sentence is mostly the answer's own conclusion applied to the
# asker's case. Used only on a turn that has such a sentence. Where the
# passages are silent it says so about the passages, not the rules (the
# 2026-11-14 wording probe: claims about what the rules do not set, 4 of 34
# paired turns before, 0 after, with no measured accuracy cost).
_UNSUPPORTED_TASK = """

The checker also marked some sentences as unsupported: no passage states them. The checker can be wrong here too. For each, read the passages:
- If the sentence follows from what a passage states, applied to the question's case, keep it.
- Otherwise do not keep the claim: rewrite the sentence to say what the passages do state about the point, or say plainly that the passages provided do not state it, or remove the sentence if the answer does not need it. Do not supply the claim from your own knowledge, and do not put a "generally" or "typically" claim in its place.
The passages are excerpts, not the whole rule: when they do not state something, write that the passages provided do not state it. Never write that the regulations, the policy or the agency do not set, require or address it.
If this changes the answer's conclusion, also correct the opening or summary sentences that state it. List an unsupported sentence you rewrote or removed under CHANGED, and one you kept under KEPT."""
REPAIR_UNSUPPORTED_INSTRUCTIONS = _REPAIR_TASK + _UNSUPPORTED_TASK + _REPAIR_REPLY
REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS = (_REPAIR_TASK + _UNSUPPORTED_TASK
                                                + REPAIR_COMPLETENESS_INSTRUCTIONS[len(_REPAIR_TASK):])
REPAIR_INSTRUCTION_SET = frozenset({REPAIR_INSTRUCTIONS, REPAIR_COMPLETENESS_INSTRUCTIONS,
                                    REPAIR_UNSUPPORTED_INSTRUCTIONS, REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS})


def repair_instructions(completeness: bool, unsupported: bool) -> str:
    """The repairer's instructions: with the missing points to add
    (completeness), and with unsupported sentences to check when the turn
    sends any."""
    if unsupported:
        return REPAIR_COMPLETENESS_UNSUPPORTED_INSTRUCTIONS if completeness else REPAIR_UNSUPPORTED_INSTRUCTIONS
    return REPAIR_COMPLETENESS_INSTRUCTIONS if completeness else REPAIR_INSTRUCTIONS


@dataclass(frozen=True)
class RepairConfig:
    checker: str
    second_checker: Optional[str]   # None: repair on the first checker's flags alone
    repairer: str
    second_check_seconds: float = SECOND_CHECK_SECONDS
    completeness: bool = False      # also add what the answer leaves out
    name_passage: bool = False      # the checker names the passage behind every ok claim
    late_fallback: bool = False     # a second check past its cap: repair on the first checker's findings alone
    both_checkers: bool = False     # repair on the second checker's flags and both checkers' missing points
    unsupported: bool = False       # also send the repair the sentences that checker labelled unsupported
    first_fallback: bool = False    # a failed first check: repair on the second checker's findings alone
    second_alone: bool = False      # checkers disagree, the second found something: repair on its findings


def check_instructions(config: RepairConfig) -> str:
    """The first and second checkers' instructions for *config*."""
    if config.completeness:
        return COMPLETENESS_INSTRUCTIONS_NAMED if config.name_passage else COMPLETENESS_INSTRUCTIONS
    return CHECK_INSTRUCTIONS_NAMED if config.name_passage else CHECK_INSTRUCTIONS


def repair_config(sys_config_doc: Optional[dict]) -> Optional[RepairConfig]:
    """The check-and-repair settings in ``chat_config``, or None when it is off.
    The extensions default to on: turning the check on gives the configuration
    measured on the KB accuracy eval (2026-11-03 to 11-16).

    Keys: ``answer_repair_enabled`` (default True; live since 2026-11-03),
    ``answer_repair_checker_model`` (default qwen3.5-122b),
    ``answer_repair_second_checker_model`` (default kimi-k3; empty for none),
    ``answer_repair_model`` (default: the first checker),
    ``answer_repair_second_check_seconds`` (default 20),
    ``answer_repair_completeness_enabled`` (default True),
    ``answer_check_name_passage_enabled`` (default True),
    ``answer_repair_late_fallback_enabled`` (default True),
    ``answer_repair_both_checkers_enabled`` (default True),
    ``answer_repair_unsupported_enabled`` (default True),
    ``answer_repair_first_fallback_enabled`` (default True) and
    ``answer_repair_second_alone_enabled`` (default True)."""
    cfg = (sys_config_doc or {}).get("chat_config") or {}
    if not bool(cfg.get("answer_repair_enabled", True)):
        return None
    checker = str(cfg.get("answer_repair_checker_model") or DEFAULT_CHECKER)
    second = cfg.get("answer_repair_second_checker_model", DEFAULT_SECOND_CHECKER)
    try:
        cap = float(cfg.get("answer_repair_second_check_seconds") or SECOND_CHECK_SECONDS)
    except (TypeError, ValueError):
        cap = SECOND_CHECK_SECONDS
    return RepairConfig(
        checker=checker,
        second_checker=str(second) if second else None,
        repairer=str(cfg.get("answer_repair_model") or checker),
        second_check_seconds=cap if cap > 0 else SECOND_CHECK_SECONDS,
        completeness=bool(cfg.get("answer_repair_completeness_enabled", True)),
        name_passage=bool(cfg.get("answer_check_name_passage_enabled", True)),
        late_fallback=bool(cfg.get("answer_repair_late_fallback_enabled", True)),
        both_checkers=bool(cfg.get("answer_repair_both_checkers_enabled", True)),
        unsupported=bool(cfg.get("answer_repair_unsupported_enabled", True)),
        first_fallback=bool(cfg.get("answer_repair_first_fallback_enabled", True)),
        second_alone=bool(cfg.get("answer_repair_second_alone_enabled", True)),
    )


def in_scope(tool_results: list[dict], *, attached_documents: bool) -> bool:
    """Whether a turn is one the check was measured on: a KB answer with no
    attached documents and no tools beyond the KB's own."""
    return not attached_documents and all(r.get("tool_name") in KB_TOOLS for r in tool_results or [])


# ------------------------------------------------------------------ passages

# A pre-fetched snippet's label in the check and the repair: its number, then
# the citation the reader sees ("S3 · PAPPG.pdf, p. 54"). Unique, so a
# [Source: <label>] citation the repair writes names one snippet and is put
# back as [S3].
_PREFETCH_LABEL_RE = re.compile(r"^S(\d+) · ")


def turn_passages(prefetched: dict[int, dict], citations: list[dict], tool_texts: dict[int, str]) -> list[dict]:
    """The passages the model was given this turn, in the order it was given
    them, each once: the pre-fetched snippets (``prefetched``: snippet number
    -> ``{content, lead_in}``, with the lead-in of a list a snippet opens
    inside), then what its own KB searches returned (``tool_texts``, by
    snippet number). Each is ``{ref, label, content, lead_in}``. ``ref`` is a
    pre-fetched snippet's number, which the answer cites as [S<ref>], and None
    for a search's, which the answer cites by name; labels come from
    ``citations`` and are unique."""
    names = {c["ref"]: str(c.get("cite_label") or c.get("document_title") or "")
             for c in citations or [] if isinstance(c.get("ref"), int)}
    found: list[dict[str, Any]] = [{"ref": n, "label": f"S{n} · {names.get(n) or 'knowledge base'}",
              "content": p.get("content") or "", "lead_in": p.get("lead_in")}
             for n, p in sorted((prefetched or {}).items())]
    found += [{"ref": None, "label": names.get(n) or f"search result {n}", "content": text or "", "lead_in": None}
              for n, text in sorted((tool_texts or {}).items()) if n not in (prefetched or {})]
    out: list[dict] = []
    seen: set[str] = set()
    labels: dict[str, int] = {}
    for p in found:
        key = _norm(str(p["content"]))[:300]
        if not key or key in seen:
            continue
        seen.add(key)
        label = str(p["label"])
        count = labels[label] = labels.get(label, 0) + 1
        out.append(p if count == 1 else {**p, "label": f"{p['label']} ({count})"})
    return out


def to_labels(answer: str, passages: list[dict]) -> str:
    """``answer`` with each [S3] citation of a pre-fetched snippet written as
    ``[Source: <its label>]``, the form the checkers and the repair were
    measured on. A number no passage carries is left as written."""
    from app.services.kb_answer_grounding import _SNIPPET_NUMBER_RE, _SNIPPET_REF_RE

    by_ref = {p["ref"]: p["label"] for p in passages if p.get("ref") is not None}

    def expand(m: re.Match[str]) -> str:
        refs = [int(x) for x in _SNIPPET_NUMBER_RE.findall(m.group(0))]
        if not refs or any(n not in by_ref for n in refs):
            return m.group(0)
        return "[Source: " + "; ".join(dict.fromkeys(by_ref[n] for n in refs)) + "]"

    return _SNIPPET_REF_RE.sub(expand, answer or "")


def to_refs(answer: str) -> str:
    """A checked or repaired ``answer`` with its citations of pre-fetched
    snippets put back as [S3]: the inverse of :func:`to_labels`. A citation
    by any other name is kept as written."""
    def back(m: re.Match[str]) -> str:
        refs: list[str] = []
        others: list[str] = []
        for piece in re.split(r"\s*;\s*", m.group(1).strip()):
            hit = _PREFETCH_LABEL_RE.match(piece)
            (refs if hit else others).append(f"S{hit.group(1)}" if hit else piece)
        out = f"[{', '.join(dict.fromkeys(refs))}]" if refs else ""
        if others:
            out += (" " if out else "") + "[Source: " + "; ".join(others) + "]"
        return out

    return re.sub(r"\[Source:\s*([^\[\]]{3,600})\]", back, answer or "")


# ----------------------------------------------------------------- sentences

CITE_RE = re.compile(r"\[(?:Source:\s*)?([^\[\]]{3,300})\]")


def split_answer(answer: str) -> list[str]:
    """The answer's sentences, as the study's grader numbers them: each keeps
    the citation brackets it ends with."""
    out: list[str] = []
    for part in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(*])|\n+", answer or ""):
        s = part.strip()
        if not s:
            continue
        if out and re.fullmatch(r"(\s*\[[^\]]+\]\s*)+[.;,]?", s):
            out[-1] += " " + s
            continue
        if len(re.sub(r"\W", "", CITE_RE.sub("", s))) < 10:
            continue
        out.append(s)
    return out


def _norm_label(s: Optional[str]) -> str:
    return _norm(re.sub(r"^\s*source:\s*", "", s or "", flags=re.I))


def cited_ids(sentence: str, passages: list[dict]) -> list[int]:
    """The P numbers (from 1) of the passages a sentence's citations name."""
    ids: set[int] = set()
    labels = [_norm_label(p.get("label")) for p in passages]
    for m in CITE_RE.finditer(sentence):
        for piece in re.split(r"\s*;\s*", _norm_label(m.group(1))):
            for i, pl in enumerate(labels):
                if pl and (piece == pl or (len(piece) > 12 and (piece in pl or pl in piece))):
                    ids.add(i + 1)
    return sorted(ids)


def _cites(ids: list[int]) -> str:
    return ", ".join(f"P{i}" for i in ids) if ids else "nothing"


def _heading(question: str, prev_question: Optional[str], passages: list[dict], *, label_prefix: str) -> list[str]:
    lines = [f"QUESTION: {question}"]
    if prev_question:
        lines.append(f"EARLIER QUESTION IN THIS CONVERSATION: {prev_question}")
    lines.append("\nPASSAGES THE ASSISTANT WAS GIVEN:" + (" (none)" if not passages else ""))
    for i, p in enumerate(passages, 1):
        lead = f"[Lead-in, earlier in this section: {p['lead_in']}]\n" if p.get("lead_in") else ""
        lines.append(f"[P{i}] {label_prefix}{p.get('label') or ''}\n{lead}{(p.get('content') or '')[:PASSAGE_CHARS]}\n")
    return lines


def _numbered(sents: list[tuple[str, list[int]]]) -> list[str]:
    return [f"S{n} (cites {_cites(ids)}): {CITE_RE.sub('', s).strip()}" for n, (s, ids) in enumerate(sents, 1)]


def check_prompt(question: str, prev_question: Optional[str], passages: list[dict],
                 sents: list[tuple[str, list[int]]]) -> str:
    return "\n".join([*_heading(question, prev_question, passages, label_prefix=""),
                      "ANSWER SENTENCES:", *_numbered(sents)])


def repair_prompt(question: str, prev_question: Optional[str], passages: list[dict], answer: str,
                  sents: list[tuple[str, list[int]]], flags: list[dict],
                  missing: Optional[list[dict]] = None) -> str:
    """``missing`` (the completeness extension) lists the points to add; None
    leaves the study's prompt as it was."""
    lines = [*_heading(question, prev_question, passages, label_prefix="label: "),
             f"ANSWER:\n{answer}\n", "ANSWER SENTENCES:", *_numbered(sents), "\nCHECKER FLAGS:"]
    for f in flags:
        if f.get("label") == "unsupported":
            lines.append(f"S{f['n']} unsupported: {f.get('why') or ''}")
            continue
        lines.append(f"S{f['n']} contradicted" + (f" by P{f['passage']}" if f.get("passage") else "")
                     + f": {f.get('why') or ''}")
    if missing is not None:
        if not flags:
            lines.append("none")
        lines.append("\nMISSING FROM THE ANSWER:")
        for i, m in enumerate(missing, 1):
            lines.append(f"M{i} (stated by P{m['passage']}): {m.get('what') or ''}")
        if not missing:
            lines.append("none")
    return "\n".join(lines)


# ------------------------------------------------------------------- parsing

def _passage_number(v: object) -> Optional[int]:
    """3 for 3, "3" or "P3"; None for anything else."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    m = re.fullmatch(r"\s*P?(\d+)\s*", v) if isinstance(v, str) else None
    return int(m.group(1)) if m else None


def parse_reply(text: str) -> tuple[list[dict], list[dict]]:
    """A checker's labels, one per sentence it read (``{n, label, passage,
    why}``), and the points it listed as missing from the answer
    (``{passage, what}``, those naming a passage; empty when it was not asked
    for them)."""
    obj = parse_json(text)
    if not isinstance(obj, dict):
        raise ValueError("checker reply is not a JSON object")
    items = obj.get("sentences") or []
    if not isinstance(items, list):
        raise ValueError("checker reply has no sentence list")
    out = []
    for s in items:
        if not isinstance(s, dict):
            continue
        n = s.get("n")
        out.append({
            "n": n if isinstance(n, int) and not isinstance(n, bool) else None,
            "label": str(s.get("label") or "").strip().lower(),
            "passage": _passage_number(s.get("passage")),
            "why": str(s.get("why") or "")[:1000],
        })
    missing = []
    listed = obj.get("missing")
    for m in listed if isinstance(listed, list) else []:
        if not isinstance(m, dict):
            continue
        p, what = _passage_number(m.get("passage")), str(m.get("what") or "").strip()
        if p is not None and what:
            missing.append({"passage": p, "what": what[:600]})
    return out, missing


def parse_check(text: str) -> list[dict]:
    """A checker's labels, one per sentence it read: ``{n, label, passage, why}``."""
    return parse_reply(text)[0]


def contradicted(labels: list[dict], n_sentences: int) -> list[dict]:
    """The sentences a checker flagged as contradicting a passage."""
    return [s for s in labels if s["label"] == "contradicted" and s["n"] is not None and 1 <= s["n"] <= n_sentences]


def unsupported(labels: list[dict], n_sentences: int) -> list[dict]:
    """The sentences a checker labelled unsupported: no passage states them."""
    return [s for s in labels if s["label"] == "unsupported" and s["n"] is not None and 1 <= s["n"] <= n_sentences]


def missing_points(missing: list[dict], n_passages: int) -> list[dict]:
    """The missing points a checker listed that name one of the passages."""
    return [m for m in missing if 1 <= m["passage"] <= n_passages]


def confirmed_missing(first: list[dict], second: Optional[list[dict]]) -> list[dict]:
    """The first checker's missing points the second also found something
    missing from the same passage (all of them without a second checker), at
    most ``MAX_MISSING``."""
    if second is None:
        return first[:MAX_MISSING]
    named = {m["passage"] for m in second}
    return [m for m in first if m["passage"] in named][:MAX_MISSING]


def _words(text: Optional[str]) -> set[str]:
    return set(re.findall(r"\w+", unicodedata.normalize("NFKC", text or "").lower()))


def same_point(a: dict, b: dict) -> bool:
    """Whether two missing points say the same thing: most of the shorter
    one's words are in the other, or half the words of both together."""
    wa, wb = _words(a.get("what")), _words(b.get("what"))
    if not wa or not wb:
        return False
    common = len(wa & wb)
    return common / min(len(wa), len(wb)) >= 0.8 or common / len(wa | wb) >= 0.5


def both_missing(first: list[dict], second: list[dict]) -> list[dict]:
    """Both checkers' missing points for the repair: the second checker's
    first, then the first checker's that repeat none of them, at most
    ``MAX_MISSING_BOTH``, each marked ``by`` the checker that listed it."""
    points = [{**m, "by": "second"} for m in second]
    for m in first:
        if not any(same_point(m, p) for p in points):
            points.append({**m, "by": "first"})
    return points[:MAX_MISSING_BOTH]


def second_found(second: dict, n_sentences: int, config: RepairConfig) -> bool:
    """Whether the second checker's own findings give the repair something
    (``answer_repair_second_alone_enabled``): a contradicted sentence, a
    missing point, or an unsupported sentence where the repair is sent those
    on their own (the both-checker repair with the unsupported repair on)."""
    if second.get("flagged") or second.get("missing"):
        return True
    return (config.both_checkers and config.unsupported
            and bool(unsupported(second.get("labels") or [], n_sentences)))


_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_ANSWER_RE = re.compile(r"^\s*ANSWER:\s*\n?(.*)\Z", re.S | re.M)


def _numbers(text: str, tag: str) -> list[int]:
    """The numbers on the reply's ``TAG:`` line, none when it is missing."""
    line = re.search(rf"^\s*{tag}:(.*)$", text, re.M)
    return [int(x) for x in re.findall(r"\d+", line.group(1))] if line else []


def parse_repair(text: str, passages: list[dict]) -> tuple[str, list[int], list[int]]:
    """``(answer, changed, kept)`` from a repair reply, the answer cleaned."""
    t = _THINK_RE.sub("", text or "")
    m = _ANSWER_RE.search(t)
    if not m or not m.group(1).strip():
        raise ValueError(f"no ANSWER block: {t[:200]!r}")
    return clean(m.group(1).strip(), passages), _numbers(t, "CHANGED"), _numbers(t, "KEPT")


def parse_added(text: str) -> list[int]:
    """The missing points a completeness repair says it added (``ADDED:``)."""
    return _numbers(_THINK_RE.sub("", text or ""), "ADDED")


_HYPHENS_RE = re.compile("[‐‑‒–]")


def clean(answer: str, passages: list[dict]) -> str:
    """Put a repaired answer back in the app's form: the model sometimes
    copies the prompt's "S2 (cites P4):" sentence prefixes, cites passages as
    [P3] or [Source: P3], and retypes labels with non-breaking hyphens."""
    def unprefix(mm: re.Match[str]) -> str:  # "- **S2** (cites P4, P5): text" → "- text [P4, P5]", made a cite below
        ids = re.findall(r"P(\d+)", mm.group(2) or "")
        return str(mm.group(1)) + str(mm.group(3)).rstrip() + (f" [P{', P'.join(ids)}]" if ids else "")
    answer = re.sub(r"^(\W*?)\**S\d+\**\s*\((cites[^)]*|no citation)\)\s*:?\s*(.*)$", unprefix, answer, flags=re.M)

    def by_number(mm: re.Match[str]) -> str:  # [P3] / [P3, P4] / [Source: P3; P4] → [Source: <label>]
        ids = [int(x) for x in re.findall(r"\d+", mm.group(0))]
        return " ".join(f"[Source: {passages[i - 1].get('label')}]" for i in ids if 1 <= i <= len(passages))
    answer = re.sub(r"\[(?:Source:\s*)?P\d+(?:\s*[,;]\s*P?\d+)*\]", by_number, answer)

    def hy(s: str) -> str:
        return _HYPHENS_RE.sub("-", s).strip()
    true: dict[str, str] = {hy(str(p["label"])): str(p["label"]) for p in passages if p.get("label")}

    def snap(mm: re.Match[str]) -> str:  # a label retyped with other hyphens: the passage's own label
        pieces = [true.get(hy(x), x.strip()) for x in re.split(r"\s*;\s*", mm.group(1))]
        return "[Source: " + "; ".join(pieces) + "]"
    return re.sub(r"\[Source:\s*([^\[\]]{3,600})\]", snap, answer)


# ------------------------------------------------------------------ the step

async def _check(ask: Ask, model: str, prompt: str, n_sentences: int, timeout: float,
                 *, instructions: str = CHECK_INSTRUCTIONS, n_passages: int = 0) -> dict:
    """One checker's record. With the completeness instructions it also
    carries ``missing``: the points the checker found left out, those naming
    one of the ``n_passages`` passages."""
    started = time.monotonic()
    rec: dict = {"model": model}
    completeness = instructions in _COMPLETENESS_SET

    async def read() -> tuple[list[dict], list[dict]]:
        # A reply that cannot be read is asked for once more, inside the same
        # cap, as the study's probe did; ``retried`` keeps why.
        reply = await ask(model, instructions, prompt, CHECK_MAX_TOKENS)
        try:
            return parse_reply(reply)
        except ValueError as e:
            rec["retried"] = f"{type(e).__name__}: {e}"[:300]
        return parse_reply(await ask(model, instructions, prompt, CHECK_MAX_TOKENS))

    try:
        labels, missing = await asyncio.wait_for(read(), timeout)
        rec.update(labels=labels, flagged=[s["n"] for s in contradicted(labels, n_sentences)])
        if completeness:
            rec["missing"] = missing_points(missing, n_passages)
    except asyncio.TimeoutError:
        rec["error"] = "timed_out"
    except Exception as e:  # noqa: BLE001 — a failed check repairs nothing
        logger.warning("Answer check by %s failed: %s", model, e)
        rec["error"] = f"{type(e).__name__}: {e}"[:300]
    rec["seconds"] = round(time.monotonic() - started, 2)
    return rec


async def check_and_repair(
    answer: str, question: str, passages: list[dict], config: RepairConfig, ask: Ask,
    *, prev_question: Optional[str] = None,
) -> tuple[str, dict]:
    """``(answer to keep, record)``. The answer is the repaired one only when
    both checkers flagged it (a contradicted sentence each, or, with the
    completeness extension, a missing point from the same passage), or one
    did under a fallback or ``second_alone``, and the repair changed it;
    ``record["outcome"]`` says which step settled it."""
    started = time.monotonic()
    sents = [(s, cited_ids(s, passages)) for s in split_answer(answer)]
    record: dict = {"version": VERSION, "sentences": [s for s, _ in sents], "passages": len(passages), "checks": []}
    completeness = config.completeness
    if completeness:
        record["completeness"] = True

    def done(outcome: str, final: str = answer) -> tuple[str, dict]:
        record["outcome"] = outcome
        record["seconds"] = round(time.monotonic() - started, 2)
        return final, record

    if not sents or not passages:
        return done("not_checked")
    prompt = check_prompt(question, prev_question, passages, sents)
    instructions = check_instructions(config)
    first = asyncio.create_task(_check(ask, config.checker, prompt, len(sents), CHECK_SECONDS,
                                       instructions=instructions, n_passages=len(passages)))
    second = (asyncio.create_task(_check(ask, config.second_checker, prompt, len(sents), config.second_check_seconds,
                                         instructions=instructions, n_passages=len(passages)))
              if config.second_checker else None)
    r2_in_time: Optional[dict] = None   # the second check, when it answered in time
    try:
        r1 = await first
        record["checks"].append(r1)
        missing = r1.get("missing") or []
        if r1.get("error") and second is not None and config.first_fallback:
            # The first checker ran out of time or replied unreadably: repair
            # on the second checker's findings alone, the mirror of the late
            # fallback (the 2026-11-15 probe). Without a contradicted
            # sentence or a missing point from it, the turn ends as before.
            r2 = await second
            record["checks"].append(r2)
            if r2.get("error") or not (r2["flagged"] or r2.get("missing")):
                return done("check_failed")
            record["first_fallback"] = True
            r2_in_time = r2
        elif r1.get("error") or not (r1["flagged"] or missing):
            if second is not None:
                record["checks"].append(
                    second.result() if second.done() else {"model": config.second_checker, "cancelled": True}
                )
            return done("check_failed" if r1.get("error") else "no_flags")
        both_flagged = bool(r1.get("flagged"))
        missing = confirmed_missing(missing, None)
        if second is not None and not record.get("first_fallback"):
            r2 = await second
            record["checks"].append(r2)
            if r2.get("error") == "timed_out" and config.late_fallback:
                # The second checker ran out of time: repair on the first
                # checker's flags and missing points alone, as a turn with no
                # second checker would (the 2026-11-12 late-check probe).
                record["late_fallback"] = True
            elif r2.get("error"):
                return done("second_check_late" if r2["error"] == "timed_out" else "second_check_failed")
            else:
                both_flagged = both_flagged and bool(r2["flagged"])
                missing = confirmed_missing(missing, r2.get("missing") or [])
                if not (both_flagged or missing):
                    if not (config.second_alone and second_found(r2, len(sents), config)):
                        return done("second_check_no_flags")
                    # The checkers did not agree, but the second found
                    # something itself: repair on its findings (the
                    # 2026-11-16 replay of such turns).
                    record["second_alone"] = True
                r2_in_time = r2
    finally:
        for task in (first, second):
            if task is not None and not task.done():
                task.cancel()

    if config.both_checkers and r2_in_time is not None:
        # Repair on both checkers' findings (the 2026-11-13 study): the
        # second checker's flags with its reasons, and both lists of
        # missing points. After a failed first check (first_fallback) the
        # first checker's part is empty, as the 2026-11-15 probe ran it.
        record["both_checkers"] = True
        flags = contradicted(r2_in_time["labels"], len(sents))
        unsure = unsupported(r2_in_time["labels"], len(sents)) if config.unsupported else []
        if completeness:
            missing = both_missing(r1.get("missing") or [], r2_in_time.get("missing") or [])
    elif record.get("first_fallback") or record.get("second_alone"):
        assert r2_in_time is not None   # both set it
        # Without the both-checker repair: the second checker's findings as
        # the first checker's are used on a turn with no second checker.
        flags = contradicted(r2_in_time["labels"], len(sents))
        unsure = unsupported(r2_in_time["labels"], len(sents)) if config.unsupported and flags else []
        missing = confirmed_missing(r2_in_time.get("missing") or [], None)
    else:
        flags = contradicted(r1["labels"], len(sents)) if both_flagged else []
        unsure = unsupported(r1["labels"], len(sents)) if config.unsupported and both_flagged else []
    # With answer_repair_unsupported_enabled, the sentences the same checker
    # labelled unsupported go to the repair beside its contradicted ones
    # (the 2026-11-13 related-text study); which turns are repaired does not
    # change.
    repair: dict = {"model": config.repairer, "flagged": [f["n"] for f in flags]}
    if unsure:
        repair["unsupported"] = [f["n"] for f in unsure]
    if completeness:
        repair["missing"] = missing
    record["repair"] = repair
    at = time.monotonic()
    try:
        reply = await asyncio.wait_for(
            ask(config.repairer,
                repair_instructions(completeness, bool(unsure)),
                repair_prompt(question, prev_question, passages, answer, sents,
                              sorted(flags + unsure, key=lambda f: f["n"]),
                              missing if completeness else None),
                REPAIR_MAX_TOKENS),
            REPAIR_SECONDS,
        )
        fixed, changed, kept = parse_repair(reply, passages)
        added = parse_added(reply) if completeness else []
    except asyncio.TimeoutError:
        repair.update(error="timed_out", seconds=round(time.monotonic() - at, 2))
        return done("repair_failed")
    except Exception as e:  # noqa: BLE001 — a failed repair keeps the answer
        logger.warning("Answer repair by %s failed: %s", config.repairer, e)
        repair.update(error=f"{type(e).__name__}: {e}"[:300], seconds=round(time.monotonic() - at, 2))
        return done("repair_failed")
    unchanged = not (changed or added) or fixed.strip() == answer.strip()
    repair.update(changed=changed, kept=kept, unchanged=unchanged, seconds=round(time.monotonic() - at, 2))
    if completeness:
        repair["added"] = added
    if unchanged:
        return done("unchanged")
    record["original_answer"] = answer
    return done("repaired", fixed)
