import datetime
from typing import Optional

from beanie import Document
from beanie import PydanticObjectId
from pydantic import Field


class User(Document):
    user_id: str
    email: Optional[str] = None
    is_admin: bool = False
    is_staff: bool = False
    is_examiner: bool = False
    name: Optional[str] = None
    current_team: Optional[PydanticObjectId] = None
    api_token_hash: Optional[str] = None
    api_token_created_at: Optional[datetime.datetime] = None
    api_token_expires_at: Optional[datetime.datetime] = None
    browser_automation_session_id: Optional[str] = None
    m365_enabled: bool = False
    m365_connected_at: Optional[datetime.datetime] = None
    password_hash: Optional[str] = None
    # Set ("oauth"/"saml") whenever the account signs in via an identity
    # provider. Once set, the provider owns the email: profile edits to it are
    # blocked, because every SSO login syncs the address back from the IdP.
    # password_hash alone can't tell — SSO users may also set a local password.
    sso_provider: Optional[str] = None
    # Incremented to invalidate all outstanding access/refresh tokens (e.g. on
    # password reset, email change, or account recovery). Tokens embed the value
    # they were minted with; get_current_user/refresh reject any token whose
    # version is stale.
    token_version: int = 0
    is_demo_user: bool = False
    # Legacy clock field from the 14-day-trial era. New trials are token-
    # metered and leave this None; feedback_prompt_service is None-safe.
    demo_expires_at: Optional[datetime.datetime] = None
    # active | exhausted | locked ("expired"/"locked" are legacy clock states;
    # "exhausted" is soft — the app stays browsable, only LLM spend is gated).
    demo_status: Optional[str] = None
    # Lifetime LLM token budget for this trial account. None = the deployment
    # default (Settings.trial_token_budget); raised by feedback-priced top-ups
    # from the trial-end screen (demo_service.self_topup_trial).
    trial_token_budget: Optional[int] = None
    # Set once the account has demonstrably received mail at its address — by
    # clicking any emailed sign-in/reset link, or by arriving through SSO. Only
    # gates LLM spend for trial accounts (see trial_budget.check_*); staff on a
    # self-hosted deployment arrive by bootstrap, invite, or SSO and are never
    # asked. Accounts predating the field read False and are verified by their
    # next emailed link.
    email_verified: bool = False
    organization_id: Optional[str] = None  # org uuid for university hierarchy

    # Engagement tracking
    last_login_at: Optional[datetime.datetime] = None
    first_session_completed: bool = False
    onboarding_drip_step: int = 0  # 0=not started, 1-4=sent step N
    onboarding_drip_next_at: Optional[datetime.datetime] = None  # when to send next drip
    last_nudge_sent_at: Optional[datetime.datetime] = None
    # Shared across every marketing-class sender (drips, nudges, one-shot
    # sends) — the cross-sequence frequency cap keys off this.
    last_marketing_email_at: Optional[datetime.datetime] = None
    email_preferences: dict = {}  # {"onboarding": True, "nudges": True, "announcements": True}
    # The RA inbox on Home (#999) can be turned off per user.
    home_inbox_hidden: bool = False
    # Deadline reminders for RA inbox items. Missing keys take the defaults in
    # app.services.deadline_reminders.DEFAULT_SETTINGS (bell on, email off).
    deadline_reminders: dict = {}
    # Chat capabilities this person switched off on the Assistant page
    # (ids from app.services.assistant_capabilities). Empty: everything on.
    assistant_capabilities_off: list[str] = []
    # Outside reference sources (MCP servers, by name) this person switched
    # off on the Assistant page. Empty: every source an administrator
    # enabled is on. A name no longer enabled is ignored.
    mcp_servers_off: list[str] = []
    # Core Skills: Library Skills this person keeps available in every chat,
    # as ``{"uuid", "version"}``. The version is the Skill's text as the
    # person accepted it: an edit by anyone stops chat using the Skill until
    # they accept the new text (skill_service.core_skill_states).
    core_skills: list[dict] = []
    # Shared Skills this person reviewed and accepted, as ``{"uuid", "version"}``.
    # A Skill someone else wrote is used in their chats only at a version listed
    # here (skill_service.require_reviewed). Several versions of one Skill can be
    # listed: a conversation keeps the version it pinned.
    accepted_skills: list[dict] = []

    # v5.0 launch — one-time announcement send tracking
    v5_announcement_sent_at: Optional[datetime.datetime] = None

    # Agentic chat tutorial drip (separate from the cert-module onboarding drip)
    agentic_drip_step: int = 0  # 0=not started, 1-5=sent step N
    agentic_drip_next_at: Optional[datetime.datetime] = None

    # Chat-milestone tracking (powers post-launch engagement nudges)
    first_chat_workflow_at: Optional[datetime.datetime] = None
    chat_workflow_count: int = 0
    powerup_milestone_sent_at: Optional[datetime.datetime] = None  # 30-workflow upsell
    certification_program_emails: dict[str, datetime.datetime] = Field(default_factory=dict)
    certification_complete_sent_at: Optional[datetime.datetime] = None

    # Role segmentation for drips (optional — set at registration or by admin)
    # Values: "research_admin", "pi", "sponsored_programs", "compliance", "it", "other"
    role_segment: Optional[str] = None

    class Settings:
        name = "user"
        indexes = [
            "user_id",
            "email",
            "api_token_hash",
        ]
