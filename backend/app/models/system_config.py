"""SystemConfig model  - singleton for runtime-editable settings."""

import datetime
import uuid
from copy import deepcopy
from typing import Optional

from beanie import Document


DEFAULT_QUALITY_CONFIG: dict = {
    "verification_gates": {
        "require_validation": False,
        "min_extraction_accuracy": 0.7,
        "min_extraction_consistency": 0.8,
        "min_workflow_grade": "C",
    },
    "quality_tiers": {
        "excellent": {"min_score": 90},
        "good": {"min_score": 70},
        "fair": {"min_score": 50},
    },
    "monitoring": {
        "auto_revalidate": True,
        "revalidate_interval_days": 7,
        "stale_threshold_days": 14,
        "degradation_alert_threshold": 10,
        "auto_review_on_degradation": True,
    },
    "kb_verification_gates": {
        "min_sources": 3,
        "min_chunks": 50,
        "min_source_health": 0.8,
        "min_retrieval_precision": 0.6,
    },
}


DEFAULT_CLASSIFICATION_CONFIG = {
    "enabled": True,
    "auto_classify_on_upload": True,
    "default_classification": "unrestricted",
    "levels": [
        {"name": "unrestricted", "label": "Unrestricted", "color": "#22c55e", "severity": 0},
        {"name": "internal", "label": "Internal", "color": "#3b82f6", "severity": 1},
        {"name": "ferpa", "label": "FERPA", "color": "#f59e0b", "severity": 2},
        {"name": "cui", "label": "CUI", "color": "#f97316", "severity": 3},
        {"name": "itar", "label": "ITAR", "color": "#ef4444", "severity": 4},
    ],
}

DEFAULT_RETENTION_CONFIG = {
    "enabled": False,
    "policies": {
        "unrestricted": {"retention_days": 365, "soft_delete_grace_days": 30, "warning_days_before": 14},
        "internal": {"retention_days": 730, "soft_delete_grace_days": 30},
        "ferpa": {"retention_days": 2555, "soft_delete_grace_days": 60},
        "cui": {"retention_days": 1825, "soft_delete_grace_days": 60},
        "itar": {"retention_days": 1825, "soft_delete_grace_days": 90},
    },
    "activity_retention_days": 180,
    "chat_retention_days": 365,
    "workflow_result_retention_days": 365,
    # Activity rail items in running/queued status get auto-failed when their
    # last_updated_at hasn't advanced in this long (dead workers, dropped streams).
    "activity_stale_threshold_minutes": 30,
}

DEFAULT_TELEMETRY_CONFIG = {
    # decided=True once an admin has made an explicit in-app choice; until then
    # the env default (settings.telemetry_enabled) governs and the opt-in banner
    # may show. organization/contact_email are the voluntary identity tier.
    "decided": False,
    "enabled": False,
    "organization": "",
    "contact_email": "",
}

DEFAULT_COMPLIANCE_CONFIG = {
    "enabled": False,
    "check_on_upload": True,
    "rules": (
        "Check that the document does not contain any sensitive PII data "
        "that should not be processed by an external LLM. Flag SSNs, credit "
        "card numbers, medical records, or classified information."
    ),
    "chunk_size": 8000,
    "chunk_overlap": 200,
}


DEFAULT_EXTRACTION_CONFIG = {
    "mode": "two_pass",
    "model": "",
    "one_pass": {
        "thinking": True,
        "structured": True,
        "model": "",
    },
    "two_pass": {
        "pass_1": {"thinking": True, "structured": False, "model": ""},
        "pass_2": {"thinking": False, "structured": True, "model": ""},
    },
    "chunking": {"enabled": False, "max_keys_per_chunk": 10},
    "repetition": {"enabled": False},
    "use_images": False,
}


def ensure_stable_ids(entries: list[dict]) -> bool:
    """Assign a stable uuid4 `id` to any dict in `entries` that lacks one.

    Mutates the dicts in place (so callers pass e.g. `cfg.available_models` or
    `cfg.oauth_providers` directly). An existing `id` is never touched, so IDs
    stay stable once assigned — calling this repeatedly on already-backfilled
    entries is a no-op. Returns True if any entry was changed, so callers know
    whether the config needs to be persisted.
    """
    changed = False
    for entry in entries:
        if isinstance(entry, dict) and not entry.get("id"):
            entry["id"] = str(uuid.uuid4())
            changed = True
    return changed


def _deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge override into base, modifying base in place."""
    for key, value in override.items():
        if key in base and isinstance(base[key], dict) and isinstance(value, dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value
    return base


def _apply_legacy_strategy(config: dict, strategy: str) -> None:
    """Map old extraction_strategy string to new config structure."""
    if strategy == "two_pass":
        config["mode"] = "two_pass"
    elif strategy == "one_pass_thinking":
        config["mode"] = "one_pass"
        config["one_pass"]["thinking"] = True
        config["one_pass"]["structured"] = True
    elif strategy == "one_pass_no_thinking":
        config["mode"] = "one_pass"
        config["one_pass"]["thinking"] = False
        config["one_pass"]["structured"] = True


class SystemConfig(Document):
    """System-wide configuration singleton."""

    ocr_endpoint: str = ""
    ocr_api_key: str = ""
    # When the one-time repair of documents stored with a raw OCR JSON
    # envelope finished (app.services.ocr_envelope_repair). Unset, every API
    # startup queues the sweep; set, startup skips the collection scan.
    ocr_envelope_repair_completed_at: Optional[datetime.datetime] = None
    # Web search (agentic chat tool). Provider is one of "tavily", "searxng",
    # or "brave"; the web_search_service parses each provider's response shape.
    # Endpoint is the search API URL (provider-specific); api_key is encrypted
    # at rest like ocr_api_key.
    web_search_endpoint: str = ""
    web_search_api_key: str = ""
    web_search_provider: str = ""
    # Request/response contract the OCR endpoint speaks — "raw" (POST a file,
    # body is the text) or "docling" (docling-serve convert API). See
    # app/services/ocr_client.py. Existing installs default to "raw", which is
    # the behavior they already had.
    ocr_provider: str = "raw"
    # Provider-specific conversion options (docling: do_ocr, ocr_engine,
    # ocr_lang, table_mode, picture_description_api, ...) sent with every
    # conversion request.
    ocr_options: dict = {}
    ocr_async: bool = False
    ocr_timeout_seconds: int = 120
    llm_endpoint: str = ""
    available_models: list[dict] = []
    # Name of the model to use when no explicit model is chosen. Empty = fall
    # back to the first entry in available_models.
    default_model: str = ""
    # Nominated fallback for requests that don't fit the chosen model's context
    # window. Empty disables routing entirely. Deliberately an explicit choice
    # rather than "whichever window is biggest": routing is the one place the
    # product picks a model for the user, and an unattended pick could send a
    # confidential document to an external provider. See services/model_routing.
    long_document_model: str = ""
    # The model that grades validation runs (the LLM judge), for everyone. A
    # score is only comparable with another scored by the same grader, and the
    # grader used to be whichever chat model the person pressing Run had picked
    # (support ticket: one KB, one question set, a different grader a day
    # apart). Empty = the system default model.
    validation_judge_model: str = ""

    # Legacy fields kept for backwards compatibility
    extraction_model: str = ""
    extraction_strategy: str = ""

    # New extraction configuration
    extraction_config: dict = {}

    # Quality configuration
    quality_config: dict = {}

    # Classification configuration
    classification_config: dict = {}

    # Retention configuration
    retention_config: dict = {}
    # Catalog evaluations: {"data_statement": what evaluators are told about
    # who sees their documents and whether anything trains a model}.
    catalog_evaluation_config: dict = {}

    # Compliance configuration (document content checks on upload)
    compliance_config: dict = {}

    # Agentic-chat behavior flags (harness uplift plan). Keys:
    #   "microcompact_enabled": bool (default True) — clear old read-tool
    #       results from replayed history near the context budget (Phase 3).
    #   "autocompact_enabled": bool (default True) — summarize older
    #       conversation automatically past the compact threshold (Phase 4).
    #   "parallel_tools_enabled": bool (default True) — run read-only tool
    #       calls from one response concurrently; write tools always
    #       serialize regardless (Phase 7). Read at agent construction.
    #   "subagents_enabled": bool (default True) — allow analyze_documents
    #       to fan out per-document sub-analyses (Phase 9).
    #   "doc_answer_check_enabled": bool (default True) — check a finished
    #       answer about attached documents for a value they give for
    #       something other than what was asked, and rewrite it when they do
    #       (chat_doc_answer_check). With it: "doc_answer_check_model",
    #       "doc_answer_rewrite_model".
    #   "doc_low_quality_hold_enabled": bool (default True) — an attached
    #       document whose stored text is garbled (non-letter ratio over
    #       extraction_max_nonletter_ratio) is not sent to the model or its
    #       document tools; a turn left with nothing readable is held with a
    #       pointer to "Retry extraction" (chat_service
    #       _hold_back_low_quality_documents).
    #   "doc_low_quality_hold_list_tools_enabled": bool (default True) —
    #       with the hold above, a held-back document is listed as unreadable
    #       in the attachments block (no uuid), and get_document_text,
    #       search_attached_documents and analyze_documents refuse a garbled
    #       document (chat_tools._garbled_text_held_back).
    #   "doc_answer_check_held_target_enabled": bool (default True) — with
    #       the check after a hold, the checker also gets the held-back
    #       documents' titles, and a question about one of them gets the
    #       can't-read reply instead of another document's figures
    #       (chat_doc_answer_check HELD_LABEL). On a turn a tool result
    #       (a workspace search) keeps out of the check's scope, the checker
    #       still runs for that label alone (check_and_rewrite target_only).
    #   "doc_answer_check_after_hold_enabled": bool (default True) — with
    #       the hold above, the attached-document answer check also runs on a
    #       turn whose garbled documents were held back, reading only the
    #       documents the model read (chat_service
    #       _documents_for_answer_check).
    #   "doc_page_citation_repair_enabled": bool (default True) — point a
    #       finished answer's page references at the pages of the attached
    #       documents that hold what they cite (doc_page_citations). With it:
    #       "doc_page_citation_attach_enabled" (default True): also give a
    #       sentence that cites no page the one page that holds it.
    #   "kb_citation_attach_enabled": bool (default True) — give each
    #       uncited checkable claim of a finished knowledge-base answer the
    #       passage that holds it outright, by the source chips' lexical test
    #       (kb_citation_attach). With it: "kb_citation_attach_min_share"
    #       (content words an anchorless claim needs on the passage; default
    #       0.85), "kb_citation_attach_anchored_min_share" (the same for a
    #       claim whose figures, dates and quoted phrases are all on it;
    #       default 0.6), "kb_citation_attach_margin" (how far the passage
    #       must beat the best one cited another way; default 0.2) and
    #       "kb_citation_attach_checker_enabled" (default True: when the
    #       answer check ran, a sentence its first checker placed on a
    #       passage, and its second checker did not dispute, is given that
    #       passage first; the lexical test decides the rest).
    #   "answer_repair_enabled": bool (default True) — check a finished KB
    #       answer, before it is shown, against every passage the model saw,
    #       and rewrite the sentences two checkers both find contradicted
    #       (chat_answer_repair). With it: "answer_repair_checker_model"
    #       (default qwen/qwen3.5-122b), "answer_repair_second_checker_model"
    #       (default moonshotai/kimi-k3; empty for none), "answer_repair_model"
    #       (default: the first checker) and
    #       "answer_repair_second_check_seconds" (default 20). A checker not
    #       in the model list is called on the answering model's endpoint.
    #       These extend it and default to True, the configuration measured
    #       on the KB accuracy eval:
    #       "answer_repair_completeness_enabled" (the checks also list what
    #       the passages state that the answer leaves out, and the repair
    #       adds the points both name), "answer_repair_both_checkers_enabled"
    #       (the repair reads both checkers' findings),
    #       "answer_repair_unsupported_enabled" (it also reads sentences no
    #       passage states), "answer_repair_late_fallback_enabled" and
    #       "answer_repair_first_fallback_enabled" (a checker that runs late
    #       or fails leaves the repair to the other's findings),
    #       "answer_repair_second_alone_enabled" (the slow checker's own
    #       findings open the repair when the two disagree) and
    #       "answer_check_name_passage_enabled" (the checkers name the
    #       passage behind every "ok" claim).
    #   "kb_section_completion_enabled": bool (default True) — hand a KB
    #       question the rest of every short section its passages come from
    #       (kb_grounding.complete_sections). With it:
    #       "kb_section_completion_max_chars" (a section at most this long is
    #       completed; default 12000) and "kb_section_completion_turn_chars"
    #       (what a turn gains at most; default 24000).
    #   "kb_long_section_pick_enabled": bool (default True) — with section
    #       completion on, a one-KB question also gets, from each section its
    #       passages come from that is too long to complete, the chunks it
    #       lacks that best match the question by BM25
    #       (kb_grounding.pick_long_sections). With it:
    #       "kb_long_section_pick_chunks" (per section; default 2) and
    #       "kb_long_section_pick_turn_chars" (what a turn gains at most;
    #       default 4000).
    #   "kb_defined_term_pick_enabled": bool (default False) — with section
    #       completion on, a question that names a term its base defines
    #       ("Equipment means …") also gets the defining chunk when its
    #       passages lack it (kb_grounding.pick_defined_terms). With it:
    #       "kb_defined_term_pick_terms" (terms per turn; default 2). Measured
    #       to help with gpt-oss-120b answering; neutral to slightly worse
    #       with kimi-k3, so off until measured for the answering model.
    #   "kb_retrieval_helper_enabled": bool (default True) — a KB turn's
    #       search steps before the answer (section pick, rewording, the
    #       follow-up rewrite) run on "kb_retrieval_helper_model" (default
    #       moonshotai/kimi-k3) instead of the answering model; one not in
    #       the model list is called on the answering model's endpoint
    #       (kb_retrieval_helper). "kb_retrieval_helper_fallback_enabled"
    #       (default True): a helper step that fails is asked once of the
    #       answering model.
    #   "empty_pool_check_enabled": bool (default True) — a KB question that
    #       keeps no passage, even reworded, has its best candidates read by
    #       "empty_pool_check_model" (default qwen/qwen3.5-122b), and keeps
    #       those it finds answer the question (kb_empty_check).
    #   "kb_hypothetical_search_enabled": bool (default True) — when that
    #       check keeps nothing either, the base is searched with the text the
    #       model expects it to hold, and the check reads the best
    #       "kb_hypothetical_search_candidates" (default 8) of each
    #       (kb_hypothetical).
    #   The model steps above (answer check and repair, retrieval helper,
    #   empty-pool check, hypothetical search) default on, as on the KB
    #   accuracy eval; their default models run on MindRouter. A site
    #   without them names its own models here or turns the steps off.
    # Missing keys mean "use the default" so deployments never need a
    # migration to pick up new phases.
    chat_config: dict = {}

    # Anonymous telemetry decision (see DEFAULT_TELEMETRY_CONFIG). Lets the
    # in-app opt-in banner durably enable/disable the heartbeat without an env
    # edit; empty until an admin decides.
    telemetry_config: dict = {}

    # UI Configuration
    highlight_color: str = "#eab308"
    ui_radius: str = "12px"

    # Branding — empty strings mean "use the built-in Vandalizer defaults".
    # logo_data_url / icon_data_url accept a data: URL (base64-encoded image) so
    # the brand assets can be served by the same public theme endpoint without
    # separate storage. logo_data_url is the wordmark; icon_data_url is the small
    # square mascot/icon shown beside it (replaces the default Joe Vandal mark).
    org_name: str = ""
    # Conversational name of the tool itself ("Ask <app_name> anything..."),
    # kept separate from org_name because org_name is an institutional claim
    # (creator credits, exports) rather than a product name. Empty falls back
    # to org_name, so an existing deployment reads exactly as it did before.
    app_name: str = ""
    logo_data_url: str = ""
    icon_data_url: str = ""
    # When true, the icon is still used as the favicon and chat avatar but is
    # hidden from the top navigation header (next to the wordmark).
    icon_hide_in_nav: bool = False

    # Authentication
    auth_methods: list[str] = ["password"]
    oauth_providers: list[dict] = []

    # Support contacts — list of {"user_id": ..., "email": ..., "name": ...}
    support_contacts: list[dict] = []

    # "Ideas to try" on the chat home: {"id", "category", "title", "teaser",
    # "prompt"} each. None means the list was never edited, so the client deals
    # from its built-in ideas; an empty list means an admin removed them all.
    home_ideas: Optional[list[dict]] = None

    # Exact hostnames that server-side HTTP (workflow API Call / Fetch steps,
    # automation callbacks, credential token endpoints) may reach even though
    # they resolve to a private address. Merged with the operator's
    # OUTBOUND_URL_ALLOWED_HOSTS env list; see app.utils.url_validation.
    outbound_url_allowed_hosts: list[str] = []

    # Sites chat's browser tools may use (domains; subdomains included).
    # Empty means any site the person allows in the extension. Enforced by
    # app.services.browser_policy and again in the extension.
    browser_allowed_domains: list[str] = []

    # Evaluations made outside this install (external_evaluation_service).
    # A workflow file can carry notes about how it was evaluated elsewhere;
    # their links are shown only when they point at one of these domains
    # (subdomains included). Records posted with a management API key are
    # the admins' own and do not need a domain listed.
    evaluation_link_hosts: list[str] = []
    # Switches the whole feature off: nothing about outside evaluations is shown.
    external_evaluations_off: bool = False

    # Chat capabilities an admin switched off for the whole deployment (ids
    # from app.services.assistant_capabilities). A person can switch more off
    # for themselves on the Assistant page, never back on past this.
    assistant_capabilities_off: list[str] = []

    # MCP servers chat may use (app.services.mcp_registry): {"base_url": the
    # address of an MCP index such as ui-insight/ai4ra-mcp, "enabled": the
    # names of the servers switched on}.
    mcp_config: dict = {}

    # Default team for new user auto-assignment
    default_team_id: Optional[str] = None

    # Verified-catalog version applied to this DB by scripts/seed_catalog.py.
    # Mirrored to a host-side .vandalizer_catalog_version file so setup.sh can
    # compare without execing into the API container.
    catalog_version: Optional[str] = None
    catalog_version_applied_at: Optional[datetime.datetime] = None
    # In-app catalog upgrade job status (set by the admin-triggered Celery task).
    # Shape: {"state": running|completed|failed, "target_version": str,
    #         "started_at": iso, "finished_at": iso, "by": user_id,
    #         "prune": bool, "summary": {...}, "message": str}
    catalog_upgrade: Optional[dict] = None
    # Highest bundled catalog version we have already notified admins about, so
    # the startup "update available" bell fires once per new version, not per boot.
    catalog_upgrade_notified_version: Optional[str] = None

    # Metadata
    updated_at: Optional[datetime.datetime] = None
    updated_by: Optional[str] = None

    class Settings:
        name = "system_config"

    @classmethod
    async def get_config(cls) -> "SystemConfig":
        """Get or create the singleton system configuration."""
        config = await cls.find_one()
        if not config:
            config = cls()
            await config.insert()
        return config

    def get_extraction_config(self) -> dict:
        """Return extraction config with defaults merged in."""
        config = deepcopy(DEFAULT_EXTRACTION_CONFIG)

        if self.extraction_config:
            _deep_merge(config, self.extraction_config)
        else:
            # Legacy migration
            if self.extraction_model:
                config["model"] = self.extraction_model
            if self.extraction_strategy:
                _apply_legacy_strategy(config, self.extraction_strategy)

        return config

    def get_quality_config(self) -> dict:
        """Return quality config with defaults merged in."""
        config = deepcopy(DEFAULT_QUALITY_CONFIG)
        if self.quality_config:
            _deep_merge(config, self.quality_config)
        return config

    def get_classification_config(self) -> dict:
        """Return classification config with defaults merged in."""
        config = deepcopy(DEFAULT_CLASSIFICATION_CONFIG)
        if self.classification_config:
            _deep_merge(config, self.classification_config)
        return config

    def get_retention_config(self) -> dict:
        """Return retention config with defaults merged in."""
        config = deepcopy(DEFAULT_RETENTION_CONFIG)
        if self.retention_config:
            _deep_merge(config, self.retention_config)
        return config

    def get_compliance_config(self) -> dict:
        """Return compliance config with defaults merged in."""
        config = deepcopy(DEFAULT_COMPLIANCE_CONFIG)
        if self.compliance_config:
            _deep_merge(config, self.compliance_config)
        return config

    def get_telemetry_config(self) -> dict:
        """Return telemetry decision with defaults merged in."""
        config = deepcopy(DEFAULT_TELEMETRY_CONFIG)
        if self.telemetry_config:
            _deep_merge(config, self.telemetry_config)
        return config

    def is_compliance_enabled(self) -> bool:
        """Return whether compliance checks are active for document uploads."""
        cfg = self.get_compliance_config()
        return bool(cfg.get("enabled") and (cfg.get("rules") or "").strip())
