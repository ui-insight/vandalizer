"""A knowledge-base chunk that holds only items of a list is read with the
sentence earlier in its section that says what the list is — the lead-in a
chat answer once missed, reading § 200.308(f)'s prior-approval list as
things allowed without approval."""

import re

import pytest

from app.services import chat_service
from app.services import citation_grounding as cg
from app.services.kb_lead_in import STRUCK_OPEN, attach_lead_ins, lead_in, mark_struck, notice_scope, with_lead_in
from app.services.kb_struck_text import STRUCK

SOURCE = "Subpart D—Post Federal Award Requirements"

LEAD_F = (
    "(f) Revisions Requiring Prior Approval. A recipient or subrecipient must request prior written approval "
    "from the Federal agency or pass-through entity for the following program and budget-related reasons:"
)
PART_3 = (
    "(e) Limitation on other prior approval requirements. Unless specified in this guidance, the Federal agency "
    "must not impose additional prior approval requirements without OMB approval.\n"
    f"{LEAD_F}\n"
    "(1) Change in the scope or the objective of the project or program.\n"
    "(2) Change in key personnel that are identified by name or position in the Federal award.\n"
    "(3) The disengagement from a project for more than three months."
)
PART_4 = (
    "(4) The inclusion, unless waived by the Federal agency, of costs that require prior approval.\n"
    "(5) The transfer of funds budgeted for participant support costs to other budget categories."
)
LEAD_G = (
    "(g) Waiver of certain prior approvals. Except for the requirements listed in paragraphs (f)(1) through (10), "
    "the Federal agency is authorized to waive other cost-related and administrative prior written approval "
    "requirements contained in subparts D and E. Such waivers may include authorizing recipients to do one or "
    "more of the following:"
)
PART_8 = (
    "(2) One-time extensions. Initiate a one-time extension of the period of performance by up to 12 months. "
    "One-time extensions require prior approval from the Federal agency when:"
)
PART_9 = (
    "(i) The terms and conditions of the Federal award prohibit the extension;\n"
    "(ii) The extension requires additional Federal funds; or\n"
    "(iii) The extension involves any change in the approved scope of the project.\n"
    "(3) Unobligated Balances. Carry forward unobligated balances to subsequent budget periods.\n"
    "(h) Prior approvals for research awards. The prior approval requirements are automatically waived."
)


def _chunk(n: int, part: int, content: str, key: str = "200.308") -> dict:
    return {
        "content": content,
        "metadata": {"source_name": SOURCE, "source_id": "src", "section_key": key,
                     "section_part": part, "section_parts": 10},
        "chunk_id": f"src_chunk_{n}",
    }


class FakeDM:
    def __init__(self, chunks):
        self.by_id = {c["chunk_id"]: c for c in chunks}
        self.calls = 0

    def get_kb_chunks_by_ids(self, kb_uuid, ids):
        self.calls += 1
        return [self.by_id[i] for i in ids if i in self.by_id]


SECTION = [
    _chunk(33, 1, "§ 200.308 Revision of budget and program plans.\n(a) Approved budget in general. The approved budget."),
    _chunk(34, 2, "(c) Requesting approval for budget revisions. The recipient must use the same format."),
    _chunk(35, 3, PART_3),
    _chunk(36, 4, PART_4),
    _chunk(37, 5, "(8) The need arises for additional Federal funds.\n(9) Transferring funds between construction."),
    _chunk(38, 6, LEAD_G),
    _chunk(39, 7, "(1) Pre-award costs. Incur project costs 90 calendar days before the Federal award date."),
    _chunk(40, 8, PART_8),
    _chunk(41, 9, PART_9),
    _chunk(42, 10, "(i) Transfer of funds. The Federal agency must not permit a transfer of funds that would cause."),
]


def _lead(n: int) -> str | None:
    passage = dict(next(c for c in SECTION if c["chunk_id"] == f"src_chunk_{n}"))
    attach_lead_ins(FakeDM(SECTION), "kb", [passage])
    return passage.get("lead_in")


class TestLeadIn:
    def test_a_later_item_of_the_prior_approval_list_gets_its_lead_in(self):
        assert _lead(36) == LEAD_F
        assert _lead(37) == LEAD_F

    def test_the_first_item_of_a_list_gets_the_line_right_above_it(self):
        assert _lead(39).startswith("(g) Waiver of certain prior approvals.")

    def test_a_nested_list_gets_its_own_lead_in_and_its_parents(self):
        lead = _lead(41)
        assert lead.split("\n")[0].startswith("(g) Waiver of certain prior approvals.")
        assert lead.split("\n")[1].endswith("One-time extensions require prior approval from the Federal agency when:")

    def test_a_long_lead_in_keeps_its_opening_and_the_sentence_with_the_colon(self):
        lead = _lead(39)
        assert " … " in lead and lead.endswith("one or more of the following:")
        assert len(lead) < len(LEAD_G)

    def test_a_lettered_paragraph_after_h_is_not_read_as_a_roman_numeral(self):
        assert _lead(42) is None

    def test_a_chunk_that_opens_with_a_paragraph_of_the_section_gets_none(self):
        # "(c)" sits under the section heading, which is no lead-in.
        assert _lead(34) is None
        assert _lead(35) is None

    def test_the_first_part_of_a_section_and_a_section_passage_read_nothing(self):
        dm = FakeDM(SECTION)
        first = dict(SECTION[0])
        section = {**SECTION[3], "_section": "200.308"}
        attach_lead_ins(dm, "kb", [first, section])
        assert dm.calls == 0 and "lead_in" not in first and "lead_in" not in section

    def test_a_chunk_of_another_section_is_not_read(self):
        other = [_chunk(35, 3, PART_3, key="200.307"), _chunk(36, 4, PART_4)]
        passage = dict(other[1])
        attach_lead_ins(FakeDM(other), "kb", [passage])
        assert "lead_in" not in passage

    def test_a_failed_read_leaves_the_passage_as_it_was(self):
        class Broken:
            def get_kb_chunks_by_ids(self, kb_uuid, ids):
                raise RuntimeError("chroma down")

        passage = dict(SECTION[3])
        attach_lead_ins(Broken(), "kb", [passage])
        assert "lead_in" not in passage

    def test_the_store_is_opened_only_when_a_passage_needs_it(self):
        opened = []
        attach_lead_ins(lambda: opened.append(1), "kb", [dict(SECTION[0])])
        assert opened == []
        passage = dict(SECTION[3])
        attach_lead_ins(lambda: FakeDM(SECTION), "kb", [passage])
        assert passage["lead_in"] == LEAD_F


class TestListShapes:
    def test_an_item_inside_a_numbered_parent_with_no_words_gets_none(self):
        before = (
            "(5)(i) Time logs are not required for lobbying costs during a calendar month when:\n"
            "(A) The employee engages in lobbying 25 percent or less of the compensated hours; and\n"
            "(B) Within the preceding five-year period, the organization has not materially misstated time.\n"
            "(ii) When conditions are met, the organization is not required to establish records."
        )
        assert lead_in(before, "(iii) In consultation with OMB, the Federal agency must establish procedures.") is None

    def test_a_policy_sub_heading_belongs_to_its_letter_not_to_the_next(self):
        before = (
            "E. Procedure.\nE-3. Financial set-up. After the award is executed the following steps will be completed:\n"
            "- An account is created.\n- The PI is notified."
        )
        assert lead_in(before, "F. Contact information. Any questions go to OSP.") is None

    def test_a_table_of_contents_above_the_body_is_another_list(self):
        before = "Contents:\nA. Definitions\nB. Policy\nC. Procedure"
        assert lead_in(before, "A. Definitions.\nA-1. Prize Competition. Any competition.") is None

    def test_bullets_under_a_colon_line(self):
        before = "Examples of program income include:\n- Fees for services performed;"
        assert lead_in(before, "- Sale of software, tapes or publications,") == "Examples of program income include:"

    def test_a_lead_in_must_introduce_what_follows(self):
        before = "(a) Title. Title to equipment vests in the recipient.\n(1) Use the equipment for the project."
        assert lead_in(before, "(2) While the equipment is used, the recipient must not encumber it.") is None


NOTICE = "NSF PAPPG (NSF 24-1) — Supplement 1 (NSF 26-200)"
SCOPE_13 = (f"{NOTICE}, which takes precedence over the earlier text it revises for awards made on or after "
            "December 8, 2025: 13. Equipment-Related Thresholds")


def _revision(n: int, part: int, content: str, key: str = "Supplement 1 item 13",
              title: str = f"{NOTICE}, for awards made on or after Dec. 8, 2025 — 13. Equipment-Related Thresholds"):
    return {
        "content": content,
        "metadata": {"source_name": NOTICE, "source_id": "supp", "section_key": key, "section_title": title,
                     "heading_path": title, "section_part": part, "section_parts": 2},
        "chunk_id": f"supp_chunk_{n}",
    }


REVISION = [
    _revision(24, 1, "#### 13. Equipment-Related Thresholds\n\nChapter IX.E.2.g.(i) is revised to increase the "
                     "equipment threshold from $5,000 to $10,000. NSF may reserve title as follows:"),
    _revision(25, 2, "(a) Items with a unit acquisition cost of $10,000 or more."),
]


class TestNoticeScope:
    def test_a_supplement_revision_says_from_which_awards_it_applies(self):
        passage = dict(REVISION[0])
        opened = []
        attach_lead_ins(lambda: opened.append(1), "kb", [passage])
        assert passage["lead_in"] == SCOPE_13
        assert opened == []  # read from the chunk's own metadata

    def test_a_later_part_opening_a_list_gets_the_scope_above_its_list_lead_in(self):
        passage = dict(REVISION[1])
        attach_lead_ins(FakeDM(REVISION), "kb", [passage])
        scope, list_lead = passage["lead_in"].split("\n")
        assert scope == SCOPE_13
        assert list_lead.endswith("NSF may reserve title as follows:")

    def test_a_second_pass_does_not_repeat_it(self):
        passage = dict(REVISION[1])
        attach_lead_ins(FakeDM(REVISION), "kb", [passage])
        first = passage["lead_in"]
        attach_lead_ins(FakeDM(REVISION), "kb", [passage])
        assert passage["lead_in"] == first

    def test_other_sections_get_none(self):
        no_date = f"{NOTICE} — 13. Equipment-Related Thresholds"
        for p in (_revision(30, 1, "Contact the Policy Office.", key="Supplement 1 contacts",
                            title=f"{NOTICE} — Contact information"),
                  _revision(24, 1, REVISION[0]["content"], title=no_date),
                  _revision(31, 1, "Entity List.", key="Supplement No. 4 to Part 744",
                            title="Supplement No. 4 to Part 744—Entity List"),
                  dict(SECTION[0])):
            passage = dict(p)
            attach_lead_ins(FakeDM([]), "kb", [passage])
            assert "lead_in" not in passage, p["metadata"]["section_key"]

    def test_the_date_is_written_out_so_a_copied_date_stays_one_sentence(self):
        # citation_grounding ends a sentence at "Dec." before "8, 2025"; an answer copying "Dec. 8, 2025"
        # got a source marker inside the date ("on or after Dec [Source: …]. 8, 2025").
        jan = f"{NOTICE}, for awards made on or after Jan. 22, 2026 — 1. Public Access"
        passage = dict(_revision(40, 1, "Chapter XI.D.4 is revised as follows:", key="Supplement 2 item 1", title=jan))
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert passage["lead_in"].endswith("on or after January 22, 2026: 1. Public Access")
        date = passage["lead_in"].split("on or after ")[1].split(":")[0]
        assert len(cg._sentences("It applies to awards made on or after Jan. 22, 2026.")) == 2
        assert len(cg._sentences(f"It applies to awards made on or after {date}.")) == 1

    def test_the_model_reads_it_above_the_revision(self):
        passage = dict(REVISION[0])
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert with_lead_in(passage["content"], passage["lead_in"]).startswith(
            f"[Lead-in, earlier in this section: {SCOPE_13}]\n#### 13. Equipment-Related Thresholds")


EQUIPMENT_13 = (
    "#### 13. Equipment-Related Thresholds\n\nChapter IX.E.2.g.(i) is revised to increase the equipment threshold "
    "from $5,000 to $10,000 to align with updates provided in Title 2 CFR § 200.313. The following underlined text "
    "is added and strikes previous text:\n\n- (i) In accordance with 2 CFR § 200.313(e), NSF may identify items of "
    "equipment having a unit acquisition cost of $5,000 $10,000 or more where NSF reserves the right to transfer "
    "the title to the Federal government or to a third party named by the Federal government at any time during "
    "the award period."
)
NOTICE_2 = "NSF PAPPG (NSF 24-1) — Supplement 2 (NSF 26-202)"
DMSP_TITLE = f"{NOTICE_2}, for awards made on or after Jan. 22, 2026 — 3. Data Management and Sharing Plan"
DMSP_OLD = ("a document of no more than two pages uploaded under “Data Management and Sharing Plan” in the "
            "supplementary documentation section of Research.gov.")


def _dmsp(n: int, part: int, content: str) -> dict:
    passage = _revision(n, part, content, key="Supplement 2 item 3", title=DMSP_TITLE)
    passage["metadata"]["source_name"] = NOTICE_2
    return passage


class TestStruckText:
    def test_the_struck_threshold_is_marked_and_the_one_in_the_prose_is_not(self):
        passage = dict(_revision(24, 1, EQUIPMENT_13))
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert "threshold from $5,000 to $10,000" in passage["content"]
        assert "unit acquisition cost of [struck through: $5,000] $10,000 or more" in passage["content"]
        assert passage["content"].count(STRUCK_OPEN) == 1

    def test_removed_sentence_is_marked_and_its_replacement_is_not(self):
        text = ("- (ii) Data Management and Sharing Plan (DMSP). Proposals must include a DMSP created using the tool "
                f"implemented on Research.gov. {DMSP_OLD} This supplementary document should describe how the "
                "proposal will conform to NSF policy.")
        passage = _dmsp(40, 2, text)
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert f"implemented on Research.gov. [struck through: {DMSP_OLD}]" in passage["content"]
        assert "This [struck through: supplementary] document should describe" in passage["content"]

    def test_a_span_cut_by_the_chunk_edge_is_marked_on_both_sides(self):
        cut = DMSP_OLD.index(" under")
        end_of_one = ("- (ii) Data Management and Sharing Plan (DMSP). Proposals must include a DMSP created using "
                      f"the tool implemented on Research.gov. {DMSP_OLD[:cut]}")
        start_of_next = f"{DMSP_OLD[cut + 1:]} This supplementary document should describe how the proposal"
        one, nxt = _dmsp(40, 2, end_of_one), _dmsp(41, 3, start_of_next)
        attach_lead_ins(FakeDM([]), "kb", [one, nxt])
        assert one["content"].endswith(f"[struck through: {DMSP_OLD[:cut]}]")
        assert nxt["content"].startswith(f"[struck through: {DMSP_OLD[cut + 1:]}] This")

    def test_a_chunk_holding_only_a_long_span_is_marked(self):
        # Supplement 2 item 3's struck list of plan contents is a chunk of its own, "- " before it, nothing after.
        before, text, after = next(s for s in STRUCK["Supplement 2 item 3"] if s[1].startswith(", and may include"))
        passage = _dmsp(45, 4, f"- {text}")
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert passage["content"] == f"- {STRUCK_OPEN}{text}]"
        short = _dmsp(46, 5, "- Data Management and Sharing Plan")  # a short span needs the text around it
        attach_lead_ins(FakeDM([]), "kb", [short])
        assert STRUCK_OPEN not in short["content"]

    def test_line_breaks_inside_a_span_do_not_stop_it(self):
        broken = EQUIPMENT_13.replace("cost of $5,000 $10,000", "cost of\n$5,000\n$10,000")
        passage = dict(_revision(24, 1, broken))
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert "cost of\n[struck through: $5,000]\n$10,000" in passage["content"]

    def test_every_span_is_marked_in_its_own_words(self):
        for key, spans in STRUCK.items():
            assert re.fullmatch(r"Supplement [12] item \d{1,2}", key)
            for before, text, after in spans:
                assert mark_struck(f"{before}{text}{after}", spans).count(f"{STRUCK_OPEN}{text}]") >= 1, (key, text)

    def test_a_second_pass_and_other_sources_are_left_alone(self):
        passage = dict(_revision(24, 1, EQUIPMENT_13))
        attach_lead_ins(FakeDM([]), "kb", [passage])
        once = passage["content"]
        attach_lead_ins(FakeDM([]), "kb", [passage])
        assert passage["content"] == once
        other = _revision(24, 1, EQUIPMENT_13)
        other["metadata"] = {**other["metadata"], "source_name": "Some other notice"}
        chapter = dict(SECTION[0])
        attach_lead_ins(FakeDM([]), "kb", [other, chapter])
        assert STRUCK_OPEN not in other["content"] and chapter["content"] == SECTION[0]["content"]

    def test_the_date_line_stays_and_a_struck_list_lead_in_is_marked(self):
        key = "Supplement 2 item 1"
        before, text, after = next(s for s in STRUCK[key] if s[1].endswith("proceedings:"))
        title = f"{NOTICE_2}, for awards made on or after Jan. 22, 2026 — 1. Public Access to Research Products"
        passage = _revision(50, 2, "- are deposited in NSF’s Public Access Repository;", key=key, title=title)
        passage["metadata"] = {**passage["metadata"], "source_name": NOTICE_2}
        scope = notice_scope(passage["metadata"])
        passage["lead_in"] = f"{scope}\n{before}{text}"
        attach_lead_ins(FakeDM([]), "kb", [passage])
        first, second = passage["lead_in"].split("\n")
        assert first == scope
        assert second == f"{before}{STRUCK_OPEN}{text}]"


@pytest.mark.asyncio
async def test_chat_shows_the_model_the_lead_in_above_the_chunk(monkeypatch):
    async def none(*a, **k):
        return {}

    monkeypatch.setattr("app.services.knowledge_service.resolve_openable_documents", none)
    passage = {**SECTION[3], "lead_in": LEAD_F}
    segment, sources = await chat_service._render_kb_segment([passage], "participant support to travel?")
    assert f"[Lead-in, earlier in this section: {LEAD_F}]\n(4) The inclusion" in segment.text
    assert with_lead_in(PART_4, None) == PART_4
