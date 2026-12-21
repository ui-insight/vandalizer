"""Give an uncited claim in a knowledge-base answer the passage that holds it.

A KB answer cites its passages sentence by sentence, and the source chips
judge each citation against the passage it names. On the KB accuracy eval's
sweep of 2026-11-05 (``runs/2026-11-05_sweep_18e58332``) 37% of claim
sentences carried no citation at all, and a claim with no citation is one the
reader cannot check. Most of them are true: the grader found a passage that
states them for the great majority. The passage is in the pool the model was
given; the model simply did not write the marker.

This runs after the answer is final (the repair may have rewritten it) and
while chat still holds it back, with the lexical test the chips use
(``citation_grounding``: every figure, date and quoted phrase of the claim on
the passage; a claim without anchors needs most of its content words there),
held to a stricter bar than the attached-document page pass: an anchorless
claim needs :data:`MIN_SHARE` of its content words on the passage, an anchored
one all its anchors and :data:`ANCHORED_MIN_SHARE` of its words, and the
passage must beat every passage of another source by :data:`MARGIN` in word
share. Set on the sweep's rows against the grader's own reading
(``runs/2026-11-06_kb-citation-attach_fe141a3d``): 93.6% of the citations it
adds name the grader's passage or its section under qwen, 98.1% under kimi.
Headings, questions, summaries, sentences about what the passages do not say,
and sentences already citing are left alone.

The lexical test cannot reach a paraphrase or a conclusion. The answer check
(``chat_answer_repair``), when it runs, has already read every sentence
against every passage, and its record names, for each sentence it found
"ok", the passage that states it. Those picks are used first: an uncited
sentence the first checker placed on a passage, and the second checker did
not call contradicted or unsupported, is given that passage; the lexical test
then runs on what is left. In the A/B of 2026-11-07
(``runs/2026-11-06_ab_checker-attach_dfebdd63``) uncited KB claims fell from
29% to 17% (paired -11 points, p < 0.0001) with wrong citations flat; the
lexical step's negation, lead-in and length guards would drop half the picks
for no gain in precision, so only the structural skips (fence, table row,
heading, question) apply to a pick.

The passages are the check's (``chat_answer_repair.turn_passages``): a
pre-fetched snippet labelled "S3 · <its chip label>", which the answer
carries back as [S3], and a search result by its chip label, which the
answer cites by name. Both steps are on unless ``chat_config`` turns them
off (``kb_citation_attach_enabled``, ``kb_citation_attach_checker_enabled``);
the picks exist only when the answer check ran.
"""

import re
import time
from typing import Any, Optional

from app.services import citation_grounding as cg
from app.services import doc_page_citations as dpc

VERSION = 3
KIND = "kb_citation_attach"
MAX_ATTACH = 20
MIN_SHARE = 0.85          # an anchorless claim: share of its content words on the passage
ANCHORED_MIN_SHARE = 0.6  # an anchored claim: every anchor there, and this share of its words
MARGIN = 0.2              # over the best passage of any other source
MIN_STEMS = dpc.MIN_ATTACH_STEMS

# "[Source: PAPPG.pdf, p. 54]", "[**Source:** ...]", "[Source filename: ...]", "[Source: A; B]", "[S3]", "[S1, S3]".
CITE_RE = re.compile(
    r"\[(?:(?:S\d{1,2}\s*[,;]\s*)?[*_]{0,3}source(?:\s+filename)?[*_]{0,3}:[*_]{0,3}\s*[^\[\]]{3,300}|S\d{1,2}(?:\s*[,;]\s*S?\d{1,2})*)\]",
    re.IGNORECASE,
)
# One or more citations placed right after the sentence's closing period on the
# same line (e.g. "...are unallowable. [Source: Subpart E]" or "...for its
# results. *Ch. VII.A.1* · [Source: NSF PAPPG ...]") still cite it.
# Segment branches are strictly disjoint (1-2 letters vs 3-6 Roman chars vs
# 1-4 digits) with bounded repetitions to prevent catastrophic backtracking.
_LOCATOR_CODE = r"(?:[A-Za-z]{1,2}|[IVXLC]{3,6}|\d{1,4})(?:[.\-–—](?:\d{1,4}|[A-Za-z]{1,2}|[IVXLC]{3,6})){0,6}(?:\([a-z0-9ivx]{1,4}\)){0,4}"
_TRAILING_LOCATOR_LEAD = (
    r"[ \t]+[*_]{0,3}(?:"
    r"(?:Source|Ref\.?|Citation)s?[*_]{0,3}[ \t]*:[*_]{0,3}[ \t]*|"
    r"(?:(?:§+|(?:Ch|Sec|Art|App)\.)[ \t]*|(?:Chapter|Section|Article|Part|Subpart|Appendix|Ch|Sec|Art|App)[ \t]+)"
    + _LOCATOR_CODE + r"[*_]{0,3}[ \t]*[·•—–:-][*_]{0,3}[ \t]*"
    r")"
)
_TRAILING_CITE_RE = re.compile(
    r"(?P<lead>" + _TRAILING_LOCATOR_LEAD + r")?(?:[ \t]*" + CITE_RE.pattern + r")+",
    re.IGNORECASE,
)
_PART_RE = re.compile(r"\s*·\s*part\s+\d+\s*$", re.IGNORECASE)
_REF_PREFIX_RE = re.compile(r"^S\d+\s*·\s*")
_COUNT_RE = re.compile(r"\s*\(\d+\)\s*$")


def config(sys_config_doc: Optional[dict]) -> Optional[dict]:
    """The settings in ``chat_config``, or None when the step is off."""
    cfg = (sys_config_doc or {}).get("chat_config") or {}
    if not bool(cfg.get("kb_citation_attach_enabled", True)):
        return None

    def share(key: str, default: float) -> float:
        value = cfg.get(key)
        if value is None:
            return default
        try:
            return min(1.0, max(0.0, float(value)))
        except (TypeError, ValueError):
            return default

    return {"min_share": share("kb_citation_attach_min_share", MIN_SHARE),
            "anchored_min_share": share("kb_citation_attach_anchored_min_share", ANCHORED_MIN_SHARE),
            "margin": share("kb_citation_attach_margin", MARGIN),
            "checker": bool(cfg.get("kb_citation_attach_checker_enabled", True))}


def section_of(label: str) -> str:
    """What a passage's citation names to the reader: its label without the
    snippet number, a "· part N" or the count that keeps two labels apart.
    Two passages with the same one are one citation."""
    s = _REF_PREFIX_RE.sub("", (label or "").strip())
    return _PART_RE.sub("", _COUNT_RE.sub("", s)).strip().lower()


def index_sources(sources: list[dict]) -> list[dpc.PageIndex]:
    """One index per passage of the pool, in pool order; ``page`` carries the
    passage's position (1-based) and ``title`` its citation label. The
    lead-in the model was shown counts as part of the passage."""
    out = []
    for i, s in enumerate(sources or [], 1):
        text = " ".join(t for t in ((s.get("lead_in") or ""), (s.get("content") or "")) if t)
        label = s.get("label") or s.get("cite_label") or ""
        if text.strip() and label:
            out.append(dpc.PageIndex(str(s.get("chunk_id") or i), label, i, text))
    return out


# A sentence's identity across the check's split and this one: markers, markdown, a list lead, the odd quote,
# dash or space normalised, lowercased; shorter keys than this are not matched.
_KEY_TRANS = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
                            "—": "-", "‑": "-", " ": " ", " ": " "})
_KEY_MIN = 20
DISPUTED = ("contradicted", "unsupported")


def _key(text: str) -> str:
    s = CITE_RE.sub(" ", text or "").translate(_KEY_TRANS)
    s = dpc._MARKUP_RE.sub(" ", dpc._LEAD_RE.sub("", s.strip()))
    return re.sub(r"\s+", " ", s).strip().lower().strip(" .;:,-")


def checker_picks(record: Optional[dict], passages: list[dict]) -> dict[str, str]:
    """``{sentence key: passage label}`` from an answer-check record
    (``chat_answer_repair``): the sentences its first checker read as "ok" and
    placed on a passage (its P number, 1-based in *passages*, the list the
    check numbered) that its second checker, where it read them, did not call
    contradicted or unsupported. Empty for any other record."""
    checks = (record or {}).get("checks") or []
    sentences = (record or {}).get("sentences") or []
    if not checks or not sentences or not passages:
        return {}
    first: dict[int, int] = {}
    for lab in checks[0].get("labels") or []:
        n, p = lab.get("n"), lab.get("passage")
        if lab.get("label") == "ok" and isinstance(n, int) and isinstance(p, int) and 0 < p <= len(passages):
            first[n] = p
    disputed = {lab.get("n") for chk in checks[1:2] for lab in (chk.get("labels") or []) if lab.get("label") in DISPUTED}
    out: dict[str, str] = {}
    for n, p in first.items():
        if n in disputed or not 0 < n <= len(sentences):
            continue
        label = passages[p - 1].get("label") or passages[p - 1].get("cite_label") or ""
        key = _key(sentences[n - 1])
        if label and len(key) >= _KEY_MIN:
            out[key] = label
    return out


def _picked(picks: dict[str, str], sentence: str, passages: list[dpc.PageIndex]) -> Optional[dpc.PageIndex]:
    """The passage a pick names for *sentence* (the same sentence, or one that
    holds or sits inside it, as the two splits may differ), when the pool has
    a passage of that label (or, failing that, one cited the same way)."""
    key = _key(sentence)
    if len(key) < _KEY_MIN:
        return None
    label = picks.get(key)
    if label is None:
        label = next((lab for k, lab in picks.items() if k in key or key in k), None)
    if label is None:
        return None
    want = label.strip().lower()
    for p in passages:
        if p.title.strip().lower() == want:
            return p
    section = section_of(label)
    return next((p for p in passages if section_of(p.title) == section), None)


def best_passage(claim: dpc.Claim, passages: list[dpc.PageIndex], *, min_share: float = MIN_SHARE,
                 anchored_min_share: float = ANCHORED_MIN_SHARE, margin: float = MARGIN) -> Optional[dpc.PageIndex]:
    """The passage that holds *claim* when one source wins outright: every
    anchor there and the share of words the bar asks; the best passage by
    (anchors, share), and no passage cited another way within *margin* of
    its share (one cited the same way is the same citation to the reader)."""
    scored = []
    for p in passages:
        s = dpc._score(claim, p, floor=anchored_min_share)
        if s is None:
            continue
        anchors, share = s
        if anchors == 0 and share < min_share:
            continue
        scored.append((s, p))
    if not scored:
        return None
    scored.sort(key=lambda sp: (-sp[0][0], -sp[0][1], sp[1].page))
    (best_anchors, best_share), best = scored[0]
    for (anchors, share), p in scored[1:]:
        if section_of(p.title) == section_of(best.title):
            continue
        if anchors == best_anchors and best_share - share < margin:
            return None
        break
    return best


def attach_citations(answer: str, sources: list[dict], *, min_share: float = MIN_SHARE,
                     anchored_min_share: float = ANCHORED_MIN_SHARE, margin: float = MARGIN,
                     picks: Optional[dict[str, str]] = None) -> tuple[str, dict]:
    """``(answer, record)``: the answer with each uncited checkable claim
    given the one passage that holds it, as "[Source: <label>]" before the
    sentence's closing punctuation; the record says what was considered and
    attached. With *picks* (:func:`checker_picks`), an uncited sentence the
    check placed on a passage is given that passage first, past only the
    structural skips; the lexical test decides the rest. The answer comes
    back unchanged when nothing qualifies."""
    started = time.monotonic()
    record: dict[str, Any] = {"version": VERSION, "kind": KIND, "claims": 0, "attached": [], "ambiguous": 0,
                              "no_passage": 0, "changed": False, "checker_picks": len(picks or {}),
                              "by_checker": 0}

    def done(text: str) -> tuple[str, dict]:
        record["changed"] = text != answer
        record["seconds"] = round(time.monotonic() - started, 3)
        return text, record

    passages = index_sources(sources)
    if not answer or not passages:
        return done(answer)
    inserts: list[tuple[int, str]] = []
    in_fence = False
    claimed_until = 0
    for start, end in cg._sentences(answer, CITE_RE):
        if start < claimed_until:
            start = claimed_until
        if start >= end:
            continue
        seg = answer[start:end]
        if seg.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence or CITE_RE.search(seg):
            continue
        trailing = _TRAILING_CITE_RE.match(answer[end:])
        if trailing:
            after_trailing = answer[end + trailing.end():]
            lead_text = (trailing.group("lead") or "").strip()
            is_source_prefix = bool(re.match(r"(?:source|ref\.?|citation)s?:", lead_text, re.I))
            is_plain_colon_heading = lead_text.endswith(":") and not lead_text.startswith(("*", "_")) and not is_source_prefix
            is_next_sentence_subject = bool(
                re.match(r"[ \t]+[a-z]|,[ \t]+[A-Za-z]", after_trailing)
                or (is_plain_colon_heading and re.match(r"[ \t]+[A-Za-z]", after_trailing))
            )
            if not is_next_sentence_subject:
                # Claim the post-period citation for this sentence so the next
                # sentence starts after it and is still checked if uncited.
                claimed_until = end + trailing.end()
                continue
        body = seg.strip()
        if not body or dpc._TABLE_SEP_RE.match(body) or dpc._HEADING_RE.match(body) or "?" in body:
            continue
        plain = dpc._MARKUP_RE.sub(" ", dpc._LEAD_RE.sub("", body))
        plain = cg._without_file_names(plain)
        picked = _picked(picks, body, passages) if picks else None
        if picked is not None:
            record["claims"] += 1
            record["by_checker"] += 1
            inserts.append((dpc._insertion_point(answer, start, end), f" [Source: {picked.title}]"))
            record["attached"].append({"ref": picked.page, "label": picked.title,
                                       "sentence": " ".join(plain.split())[:120], "via": "checker"})
            if len(inserts) >= MAX_ATTACH:
                break
            continue
        if dpc._SKIP_START_RE.match(plain) or dpc._NEGATIVE_RE.search(plain):
            continue
        claim = dpc._claim(plain)
        # A segment with no content words is not a claim: the sentence splitter leaves a numbered list's "3." on
        # its own, and its number alone is an anchor every passage with a "(3)" satisfies (39 of 1,515 answers
        # on the 11-06 re-run carried a marker on a bare list number).
        if not claim.stems or (not claim.anchors and len(claim.stems) < MIN_STEMS):
            continue
        record["claims"] += 1
        best = best_passage(claim, passages, min_share=min_share, anchored_min_share=anchored_min_share,
                            margin=margin)
        if best is None:
            if any(dpc._score(claim, p, floor=anchored_min_share) is not None for p in passages):
                record["ambiguous"] += 1
            else:
                record["no_passage"] += 1
            continue
        inserts.append((dpc._insertion_point(answer, start, end), f" [Source: {best.title}]"))
        record["attached"].append({"ref": best.page, "label": best.title, "sentence": " ".join(plain.split())[:120],
                                   "via": "lexical"})
        if len(inserts) >= MAX_ATTACH:
            break
    text = answer
    for at, marker in sorted(inserts, reverse=True):
        text = text[:at] + marker + text[at:]
    return done(text)
