"""An evaluation of a workflow that was made outside this install.

Someone ran the workflow on their own documents, scored it their own way and
published the results somewhere. This is the note that says so: who, when,
with which model, on how much, what they concluded in their own words, what
they caution, and where to read it.

It is about a fingerprint (``workflow_fingerprint``), not a workflow id, so
it shows on every copy of that exact workflow and stops applying when a copy
is edited. It is never a score: nothing here feeds quality tiers, alerts or
gates, which stay about what this install measured itself.
"""

import datetime
from typing import Literal, Optional
from uuid import uuid4

from beanie import Document
from pydantic import BaseModel, Field, field_validator
from pymongo import IndexModel

# "api": posted with a management API key (issued by an admin).
# "import": carried in a workflow file somebody imported.
Source = Literal["api", "import"]

MAX_CAVEATS = 6
MAX_LINKS = 5


class EvaluationLink(BaseModel):
    label: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=1, max_length=500)

    # Before the length check: a label of spaces is no label.
    @field_validator("label", mode="before")
    @classmethod
    def _one_line(cls, value: object) -> object:
        return _line(value) if isinstance(value, str) else value

    @field_validator("url")
    @classmethod
    def _web_address(cls, value: str) -> str:
        from app.services.browser_policy import host_of

        value = value.strip()
        # https only: the link is shown to people as somewhere to read results.
        # ``host_of`` reads the host the way a browser will, and refuses an
        # address a browser would read differently (a backslash, sign-in
        # details, stray whitespace), so the site that is checked against
        # the admins' list is the site the link opens.
        if not value.lower().startswith("https://") or host_of(value) is None:
            raise ValueError("links must be plain https:// addresses without sign-in details")
        if "\\" in value or any(ord(c) < 33 or ord(c) == 127 for c in value):
            raise ValueError("not a web address")
        return value


def _line(value: str) -> str:
    """One line of plain text: the pill shows it as written."""
    return " ".join(str(value).split())


class EvaluationRecord(BaseModel):
    """What an evaluator says about their evaluation. The schema an export
    file and the management API share (docs/external-evaluations.md)."""

    fingerprint: str = Field(max_length=80)
    issuer: str = Field(min_length=1, max_length=120)
    # The evaluator's own conclusion, in their words. Not a score to compare.
    summary: str = Field(default="", max_length=400)
    evaluated_on: Optional[datetime.date] = None
    model: str = Field(default="", max_length=120)
    # How much it was run on, as they describe it: "20 RFAs × 5 runs".
    sample: str = Field(default="", max_length=160)
    method: str = Field(default="", max_length=200)
    # The version label the evaluator uses for what they tested: "v3.1.0".
    version: str = Field(default="", max_length=60)
    caveats: list[str] = Field(default_factory=list, max_length=MAX_CAVEATS)
    # What it needs to run as evaluated: "A model with more than 8,192 tokens of context".
    requirements: list[str] = Field(default_factory=list, max_length=MAX_CAVEATS)
    links: list[EvaluationLink] = Field(default_factory=list, max_length=MAX_LINKS)

    @field_validator("fingerprint")
    @classmethod
    def _is_fingerprint(cls, value: str) -> str:
        from app.services.workflow_fingerprint import is_fingerprint

        if not is_fingerprint(value):
            raise ValueError("not a workflow fingerprint (vf1: followed by 64 hex characters)")
        return value

    # Before the length checks: an issuer of spaces is no issuer, and a row
    # saved with one could never be loaded again.
    @field_validator("issuer", "summary", "model", "sample", "method", "version", mode="before")
    @classmethod
    def _one_line(cls, value: object) -> object:
        return _line(value) if isinstance(value, str) else value

    @field_validator("caveats", "requirements")
    @classmethod
    def _short_lines(cls, value: list[str]) -> list[str]:
        lines = [_line(entry) for entry in value]
        if any(len(entry) > 300 for entry in lines):
            raise ValueError("each entry is at most 300 characters")
        return [entry for entry in lines if entry]


class ExternalEvaluation(Document):
    uuid: str = Field(default_factory=lambda: uuid4().hex)
    item_kind: Literal["workflow"] = "workflow"
    record: EvaluationRecord
    # Denormalised from the record for the lookup every card makes.
    fingerprint: str
    # Posting the same evaluation again replaces it (``external_evaluation_service.identity``).
    identity: str
    # Workflows on this install it was attached to by id: the one a file was
    # imported as, or the one named when it was posted. Lets a later edit
    # read as "changed since it was evaluated" rather than as nothing.
    item_ids: list[str] = Field(default_factory=list)
    source: Source = "api"
    added_by_user_id: str = ""
    # The API key's name, for a record posted through the management API.
    added_by_key: str = ""
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc))
    updated_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(datetime.timezone.utc))

    class Settings:
        name = "external_evaluations"
        indexes = [
            IndexModel("uuid", unique=True),
            IndexModel([("identity", 1), ("source", 1)], unique=True),
            [("item_kind", 1), ("fingerprint", 1)],
            "item_ids",
        ]
