"""SearchSet and SearchSetItem models matching existing MongoDB collections."""

import datetime
from typing import Optional

from beanie import Document
from pydantic import Field


class SearchSetItem(Document):
    """Represents an extraction item."""

    searchphrase: str
    searchset: Optional[str] = None
    searchtype: str
    text_blocks: list[str] = []
    pdf_binding: Optional[str] = None
    user_id: Optional[str] = None
    title: Optional[str] = None
    is_optional: bool = False
    enum_values: list[str] = []
    # What the field means and other labels a document may use for it
    # ("Direct-cost total", "Subtotal direct costs"). Sent to the model with
    # the field name; unlike the instructions it never renames the field, so
    # cross-field rules keyed on the name keep working (#1057).
    description: Optional[str] = None

    class Settings:
        name = "search_set_item"
        indexes = ["searchset"]


class SearchSet(Document):
    """Represents an extraction set."""

    title: str
    uuid: str
    status: str
    set_type: str
    user_id: Optional[str] = None
    team_id: Optional[str] = None
    is_global: bool = False
    # True only on items that existed before #1164, marked at startup by
    # team_visibility.mark_legacy_team_visibility. Those stay visible to every
    # member of the stamped team, as they always were. Every newer item
    # reaches teammates only once it is shared to the team's library; the team
    # stamp alone no longer shows it to them.
    legacy_team_visibility: bool = False
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc))
    user: Optional[str] = None
    fillable_pdf_url: Optional[str] = None
    verified: bool = False
    created_by_user_id: Optional[str] = None
    extraction_config: dict = {}
    item_order: list[str] = []
    domain: Optional[str] = None  # nsf | nih | dod | doe — for domain-specific prompts
    cross_field_rules: list[dict] = []  # cross-field validation rules
    tuning_result: Optional[dict] = None  # persisted "Find Best Settings" result
    # Optimizer apply-back: when set, takes precedence over `extraction_config`
    # at extraction time. Resolved via `effective_extraction_config()`. Cleared
    # by the revert endpoint.
    extraction_config_override: Optional[dict] = None
    extraction_config_override_set_at: Optional[datetime.datetime] = None

    class Settings:
        name = "search_set"
        indexes = [
            "uuid",
            "user_id",
            "team_id",
        ]

    async def get_items(self) -> list[SearchSetItem]:
        return await SearchSetItem.find(SearchSetItem.searchset == self.uuid).to_list()

    async def get_extraction_items(self) -> list[SearchSetItem]:
        return await SearchSetItem.find(
            SearchSetItem.searchset == self.uuid,
            SearchSetItem.searchtype == "extraction",
        ).to_list()

    async def item_count(self) -> int:
        return await SearchSetItem.find(
            SearchSetItem.searchset == self.uuid
        ).count()

    def normalized_cross_field_rules(self) -> list[dict]:
        """Return cross-field rules with ids/counters stamped in.

        Lazy import — avoids a circular at module load between
        `app.models.search_set` and `app.services.cross_field_rules`.
        """
        from app.services.cross_field_rules import normalize_rules
        return normalize_rules(self.cross_field_rules)
