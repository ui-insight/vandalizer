"""What a person did with a shared item after trying it: the copy they kept.

One row per copy made from chat. It records where the copy came from (the
item copied, and the sample-library item at the start of the chain), whose it
is, and whether its owner said it works for them. The pill on an approval
card reads it, and the catalog team reads it to see what became of a sample.
"""

import datetime
from typing import Literal, Optional

from beanie import Document
from pydantic import Field

OutcomeKind = Literal["workflow", "search_set", "skill", "knowledge_base"]


class SampleOutcome(Document):
    uuid: str
    # The copy: kinds and references as chat tools name them (a workflow's
    # id, or a search set's, Skill's or knowledge base's uuid).
    item_kind: OutcomeKind
    item_ref: str
    item_name: str = Field(default="", max_length=300)
    user_id: str
    # "team": the copy is in this team's library. "personal": only its owner's.
    scope: Literal["personal", "team"] = "personal"
    team_id: Optional[str] = None
    # The item this copy was made from.
    source_kind: Optional[OutcomeKind] = None
    source_ref: Optional[str] = None
    source_name: str = Field(default="", max_length=300)
    # The sample-library item the chain of copies started from, when there is
    # one: a team copy of a personal copy of a sample still counts for it.
    sample_kind: Optional[OutcomeKind] = None
    sample_ref: Optional[str] = None
    # The owner said this copy works for them (their office, for a team copy).
    # Their word, not an examiner's review.
    works: bool = False
    marked_by_user_id: Optional[str] = None
    marked_by_name: str = Field(default="", max_length=60)
    marked_at: Optional[datetime.datetime] = None
    # What the copy read like when it was marked, so a later edit shows as
    # "changed since" instead of carrying the mark onto text nobody tried.
    marked_version: Optional[str] = None
    # Where it happened, for the catalog team's audit of the conversation.
    conversation_uuid: Optional[str] = None
    evaluation_uuid: Optional[str] = None
    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc)
    )

    class Settings:
        name = "sample_outcome"
        indexes = ["uuid", "user_id", [("item_kind", 1), ("item_ref", 1)], [("sample_kind", 1), ("sample_ref", 1)]]
