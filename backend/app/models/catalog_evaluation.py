"""Catalog evaluations: an invited person tries one catalog item and reports back.

An admin creates a ``CatalogEvaluationInvite`` for one item (workflow,
extraction, Skill or knowledge base) with the documents to run it on, or asks
the evaluator to upload their own. The emailed link opens an evaluation chat:
one ``CatalogEvaluation`` per person who opens the link. Chat runs the item,
interviews them, saves a ``EvaluationReport`` as it goes, and files it once
they approve it.
"""

import datetime
from typing import Literal, Optional
from uuid import uuid4

from beanie import Document
from pydantic import BaseModel, Field
from pymongo import IndexModel

ItemKind = Literal["workflow", "search_set", "skill", "knowledge_base"]
DocumentMode = Literal["provided", "synthetic", "upload", "none"]
# "person": an invite emailed to one address. "everyone": an evaluation
# request shown on everyone's Home, which each person can choose to try.
# "debrief": one standing record per sample-library item, for people who used
# the item in their own chat and chose to say how it went.
Audience = Literal["person", "everyone", "debrief"]
Source = Literal["evaluator", "drafted"]
Verdict = Literal["useful", "needs_fixes", "not_useful"]


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


class ReportSection(BaseModel):
    """One answered part of the report and where it came from."""

    text: str = Field(default="", max_length=6000)
    # "evaluator": they said or confirmed it. "drafted": chat inferred it and
    # they have not confirmed it, so readers can tell the two apart.
    source: Source = "drafted"


class FieldCorrection(BaseModel):
    field: str = Field(max_length=300)
    produced: str = Field(default="", max_length=2000)
    correct: str = Field(default="", max_length=2000)


class SuggestedChange(BaseModel):
    tag: Literal["fix", "add", "cut"]
    text: str = Field(max_length=2000)


class ChangeFollowup(BaseModel):
    """What the catalog team did about one suggested change in a filed report.

    Kept beside the report, not in it: the report is the evaluator's, and
    chat can rewrite its lists while the interview is open.
    """
    # Position in ``report.suggested_changes`` and its text when decided, so
    # a follow-up is never read against a different change.
    index: int = Field(ge=0, le=49)
    change_text: str = Field(default="", max_length=2000)
    status: Literal["done", "declined"]
    note: str = Field(default="", max_length=500)
    by_user_id: str = ""
    by_name: str = Field(default="", max_length=200)
    at: datetime.datetime = Field(default_factory=_now)


class OpenQuestion(BaseModel):
    text: str = Field(max_length=1000)
    owner: str = Field(default="", max_length=200)


class EvaluationReport(BaseModel):
    """The same sections for every evaluation, so reports compare across items."""

    current_practice: Optional[ReportSection] = None  # how they do this today
    what_worked: Optional[ReportSection] = None
    what_was_wrong: Optional[ReportSection] = None
    corrections: list[FieldCorrection] = Field(default_factory=list, max_length=200)
    what_is_missing: Optional[ReportSection] = None
    verdict: Optional[Verdict] = None
    verdict_reason: Optional[ReportSection] = None
    task_frequency: str = Field(default="", max_length=300)  # how often the task comes up
    suggested_changes: list[SuggestedChange] = Field(default_factory=list, max_length=50)
    open_questions: list[OpenQuestion] = Field(default_factory=list, max_length=50)

    def has_content(self) -> bool:
        return any(
            getattr(self, name) for name in (
                "current_practice", "what_worked", "what_was_wrong", "corrections", "what_is_missing",
                "verdict", "verdict_reason", "task_frequency", "suggested_changes", "open_questions",
            )
        )


class EvaluationReportUpdate(BaseModel):
    """What chat sends to save progress: only the parts that changed.

    Every field defaults to None, meaning "leave the saved value alone", so a
    partial save never erases an earlier answer. A list, when given, replaces
    the saved list: send the whole list.
    """

    current_practice: Optional[ReportSection] = None
    what_worked: Optional[ReportSection] = None
    what_was_wrong: Optional[ReportSection] = None
    corrections: Optional[list[FieldCorrection]] = Field(default=None, max_length=200)
    what_is_missing: Optional[ReportSection] = None
    verdict: Optional[Verdict] = None
    verdict_reason: Optional[ReportSection] = None
    task_frequency: Optional[str] = Field(default=None, max_length=300)
    suggested_changes: Optional[list[SuggestedChange]] = Field(default=None, max_length=50)
    open_questions: Optional[list[OpenQuestion]] = Field(default=None, max_length=50)


class CatalogEvaluationInvite(Document):
    uuid: str = Field(default_factory=lambda: uuid4().hex)
    # The link's secret. Anyone holding it can open the evaluation and read
    # its packaged documents (an explicit product decision), so it is long,
    # random, and revocable.
    token: str
    item_kind: ItemKind
    # What chat tools take: a workflow's ObjectId, or a search set's / KB's uuid.
    item_ref: str
    item_name: str
    # The item's state when invited (a Skill's content hash; otherwise its
    # last-updated time), so a report says which version it judged.
    item_version: Optional[str] = None
    document_mode: DocumentMode = "provided"
    document_uuids: list[str] = Field(default_factory=list)
    # The catalog item's organization limits when invited: someone outside
    # them can't run it, so opening the link says so up front.
    organization_ids: list[str] = Field(default_factory=list)
    audience: Audience = "person"
    # Empty for an evaluation request (audience "everyone").
    invitee_email: str = ""
    invitee_name: str = ""
    note: str = Field(default="", max_length=2000)
    created_by_user_id: str
    created_at: datetime.datetime = Field(default_factory=_now)
    expires_at: Optional[datetime.datetime] = None
    revoked_at: Optional[datetime.datetime] = None
    email_sent_at: Optional[datetime.datetime] = None
    email_error: Optional[str] = None

    class Settings:
        name = "catalog_evaluation_invites"
        indexes = [
            IndexModel([("token", 1)], unique=True),
            IndexModel([("uuid", 1)], unique=True),
            IndexModel([("item_kind", 1), ("item_ref", 1)]),
            IndexModel([("audience", 1), ("revoked_at", 1), ("created_at", -1)]),
            IndexModel(
                [("audience", 1), ("item_kind", 1), ("item_ref", 1)],
                name="one_active_evaluation_request_per_item",
                unique=True,
                partialFilterExpression={"audience": "everyone", "revoked_at": None},
            ),
        ]

    def usable(self, now: Optional[datetime.datetime] = None) -> bool:
        if self.revoked_at is not None:
            return False
        if self.expires_at is None:
            return True
        expires = self.expires_at if self.expires_at.tzinfo else self.expires_at.replace(tzinfo=datetime.timezone.utc)
        return expires > (now or _now())


class EvaluationReply(BaseModel):
    """A message from the catalog team back to the evaluator: thanks, or what changed because of them."""

    text: str = Field(max_length=2000)
    by_user_id: str
    by_name: str = ""
    sent_at: datetime.datetime = Field(default_factory=_now)
    emailed: bool = False


class CatalogEvaluation(Document):
    """One person's evaluation, opened from an invite link."""

    uuid: str = Field(default_factory=lambda: uuid4().hex)
    invite_uuid: str
    user_id: str
    # Who actually did it: a forwarded link means this may not be the invitee.
    evaluator_email: str = ""
    evaluator_name: str = ""
    conversation_uuid: str
    # The evaluator's copies of the invite's documents. Kept here because the
    # chat's own document selection changes with every turn.
    provided_document_uuids: list[str] = Field(default_factory=list)
    # Which invite document each copy was made from (copy uuid -> source
    # uuid), so a restart knows which copies are missing. Empty on records
    # from before this was kept.
    provided_document_sources: dict[str, str] = Field(default_factory=dict)
    # Documents of their own they attached in the evaluation chat.
    uploaded_document_uuids: list[str] = Field(default_factory=list)
    status: Literal["in_progress", "submitted"] = "in_progress"
    report: EvaluationReport = Field(default_factory=EvaluationReport)
    progress_note: str = Field(default="", max_length=500)
    # Why the item couldn't be run for them (missing, not ready, or failed in
    # the chat). The report is then about the breakage, so admins see this first.
    item_problem: str = Field(default="", max_length=500)
    replies: list[EvaluationReply] = Field(default_factory=list)
    # The catalog team's follow-up on each change the report asked for.
    followups: list[ChangeFollowup] = Field(default_factory=list)
    # One reminder at most for an evaluation left unfinished.
    reminded_at: Optional[datetime.datetime] = None
    # A debrief: what chat said the item produced in the person's own chat,
    # before this conversation. Chat's account, not a record of the run.
    prior_run_note: str = Field(default="", max_length=6000)
    # The item's state when a debrief began (an invite records its own).
    item_version: Optional[str] = None
    # The person was told, before the conversation began, that the catalog
    # team can read it. Only such conversations may be shown to examiners.
    transcript_notice: bool = False
    # They chose to be named on the item ("Rae RA, Boise State"). Off unless
    # they tick it; the name and office are as they were when they chose.
    credit_opt_in: bool = False
    credit_label: str = Field(default="", max_length=300)
    # An admin or examiner took their name off the item; they cannot put it back.
    credit_removed: bool = False
    started_at: datetime.datetime = Field(default_factory=_now)
    updated_at: datetime.datetime = Field(default_factory=_now)
    submitted_at: Optional[datetime.datetime] = None

    class Settings:
        name = "catalog_evaluations"
        indexes = [
            IndexModel([("uuid", 1)], unique=True),
            IndexModel([("conversation_uuid", 1)], unique=True),
            IndexModel([("invite_uuid", 1), ("user_id", 1)], unique=True),
            IndexModel([("user_id", 1)]),
        ]
