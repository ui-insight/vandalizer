"""Request/response models for config endpoints."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator


class ModelInfo(BaseModel):
    name: str
    tag: str = ""
    external: bool = False
    thinking: bool = False
    speed: str = ""
    tier: str = ""
    privacy: str = ""
    supports_structured: bool = True
    multimodal: bool = False
    supports_pdf: bool = False
    context_window: int = 128000
    # USD per 1M tokens, optional. Used by KB Autovalidate to render dollar
    # estimates next to token budgets when admins have populated these fields.
    cost_per_1m_input: Optional[float] = None
    cost_per_1m_output: Optional[float] = None


class UserConfigResponse(BaseModel):
    model: str
    temperature: float = 0.7
    top_p: float = 0.9
    available_models: list[ModelInfo] = []


class UpdateUserConfigRequest(BaseModel):
    model: Optional[str] = None
    temperature: Optional[float] = None
    top_p: Optional[float] = None


class ThemeConfigResponse(BaseModel):
    highlight_color: str = "#eab308"
    highlight_text_color: str = "#000000"
    highlight_complement: str = "#154cf7"
    ui_radius: str = "12px"
    org_name: str = ""
    app_name: str = ""
    logo_data_url: str = ""
    icon_data_url: str = ""
    icon_hide_in_nav: bool = False


class UpdateThemeConfigRequest(BaseModel):
    highlight_color: Optional[str] = None
    ui_radius: Optional[str] = None
    org_name: Optional[str] = None
    app_name: Optional[str] = None
    logo_data_url: Optional[str] = None
    icon_data_url: Optional[str] = None
    icon_hide_in_nav: Optional[bool] = None


HOME_IDEA_CATEGORIES = (
    "Documents", "Extract", "Workflows", "Knowledge", "Research",
    "Projects", "Pages", "Automate", "Quality", "Learn",
)
MAX_HOME_IDEAS = 200


class HomeIdea(BaseModel):
    """One "Ideas to try" card on the chat home."""

    id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    category: str = "Documents"
    title: str = Field(min_length=1, max_length=60)
    teaser: str = Field(default="", max_length=80)
    prompt: str = Field(min_length=1, max_length=2000)

    @field_validator("title", "teaser", "prompt", mode="before")
    @classmethod
    def _strip(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("category")
    @classmethod
    def _known_category(cls, value: str) -> str:
        if value not in HOME_IDEA_CATEGORIES:
            raise ValueError(f"category must be one of: {', '.join(HOME_IDEA_CATEGORIES)}")
        return value


class HomeIdeasPayload(BaseModel):
    """`ideas` is None while the built-in list is in use; sending None restores it."""

    ideas: Optional[list[HomeIdea]] = Field(default=None, max_length=MAX_HOME_IDEAS)

    @field_validator("ideas")
    @classmethod
    def _unique_ids(cls, value: Optional[list[HomeIdea]]) -> Optional[list[HomeIdea]]:
        if value is not None and len({idea.id for idea in value}) != len(value):
            raise ValueError("each idea needs its own id")
        return value


class RecentActivityItem(BaseModel):
    id: str  # ActivityEvent id — the frontend opens the item by it
    type: str  # conversation | search_set_run | workflow_run
    title: str
    relative_time: str  # "2h ago", "yesterday"
    status: str  # completed | failed | running
    item_kind: Optional[str] = None
    item_id: Optional[str] = None
    pending_review: bool = False
    # Title of the project the work was done in, when the viewer can open it.
    project_title: Optional[str] = None


class HomeDocument(BaseModel):
    uuid: str
    title: str


class OnboardingStatusResponse(BaseModel):
    has_documents: bool = False
    has_workflows: bool = False
    has_run_workflow: bool = False
    has_extraction_sets: bool = False
    has_library_items: bool = False
    has_pinned_item: bool = False
    has_favorited_item: bool = False
    has_team_members: bool = False
    has_automations: bool = False
    has_enabled_automation: bool = False
    has_knowledge_base: bool = False
    has_ready_knowledge_base: bool = False
    has_chatted_with_docs: bool = False
    has_conversations: bool = False
    first_session_completed: bool = False
    is_certified: bool = False
    suggestion_pills: list[str] = []
    has_only_onboarding_docs: bool = False
    top_extraction_set_name: Optional[str] = None
    top_workflow_name: Optional[str] = None
    recent_documents: list[HomeDocument] = []
    recent_activity: list[RecentActivityItem] = []
    maturity_stage: str = "newcomer"
    unprocessed_doc_count: int = 0
    daily_guidance: Optional[str] = None
    since_last_visit: Optional[str] = None
