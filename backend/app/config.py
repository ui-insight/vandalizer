from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _url_host(url: str) -> str:
    from urllib.parse import urlsplit

    try:
        return (urlsplit(url.strip()).hostname or "").lower()
    except ValueError:
        return ""


def is_local_url(url: str) -> bool:
    """Whether *url* points at the machine it is opened on, not a site."""
    host = _url_host(url)
    # Recognising a local address, not binding to one.
    return not host or host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"} or host.endswith(".localhost")  # nosec B104


def is_placeholder_url(url: str) -> bool:
    """The .env.example placeholder, which is not anyone's site."""
    return _url_host(url) in {"your-domain.com", "example.com", "vandalizer.example.edu"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    mongo_host: str = "mongodb://localhost:27017/"
    mongo_db: str = "vandalizer"
    redis_host: str = "localhost"
    jwt_secret_key: str = "change-me"
    jwt_algorithm: str = "HS256"
    jwt_access_expire_minutes: int = 30
    jwt_refresh_expire_days: int = 60
    upload_dir: str = "../app/static/uploads"
    # The site's public address, used in every link Vandalizer sends out:
    # calendar files, reminder and feedback emails, sign-in and reset links,
    # OAuth redirects. Set FRONTEND_URL; VANDALIZER_BASE_URL (the name the
    # deploy docs and Office/Teams use) is accepted when FRONTEND_URL is not.
    frontend_url: str = "http://localhost:5173"
    vandalizer_base_url: str = ""
    environment: str = "development"
    # Staged rollout: enable only after enrollment rehearsal and all course
    # surfaces have passed version-aware QA. Publication alone never enables it.
    certification_versioning_enabled: bool = False
    # Separate course catalog for a QA staging deployment. Empty means the
    # repository catalog. Releases published in QA staging mode refuse to
    # serve learners when environment is "production".
    certification_catalog_root: str = ""
    # Explicit override for the Secure attribute on auth/CSRF cookies. Leave
    # unset to derive it from environment + frontend_url (see
    # use_secure_cookies): Secure in production, EXCEPT when the deployment is
    # served over plain http:// — a browser silently drops Secure cookies on
    # HTTP, so login would "succeed" and every following request would 401.
    cookie_secure: bool | None = None
    # Human-readable name for THIS deployment, shown in the UI version footer so
    # users can tell environments apart (e.g. "U of I Prod", "National Trial Prod").
    # `environment` alone can't: both prods report "production". Falls back to
    # `environment` when unset.
    deployment_label: str = ""
    # IANA timezone for Celery beat crontab schedules (daily digests, engagement
    # emails, retention jobs). Celery defaults to UTC when unset, which made
    # "daily at 10am" emails land at 3am Pacific. Default matches the primary
    # deployment (Moscow, ID).
    celery_timezone: str = "America/Los_Angeles"
    insight_endpoint: str = ""
    chromadb_persist_dir: str = "../app/static/db"
    # If set (e.g. "chromadb:8000"), connect to a Chroma server via HttpClient.
    # Required when multiple processes (FastAPI workers + Celery) share Chroma —
    # PersistentClient is not process-safe for concurrent writers.
    chromadb_host: str = ""
    # OCR_ALL_PDFS=true: every PDF is read by the OCR endpoint and nothing
    # else — no pdf-inspector/text-layer fast path and no PyMuPDF fallback.
    # A PDF's embedded text layer can be a stale prior OCR pass, glyph-ID
    # mojibake, or a flattened table, and nothing local can grade it. When OCR
    # cannot read a document it fails with a stated reason instead of storing
    # lower-quality text.
    ocr_all_pdfs: bool = False
    max_upload_size_mb: int = 500
    # The largest image (PNG/JPEG upload) that is decoded for OCR, in
    # megapixels. The file-size limit above does not bound this: a small file
    # can declare enormous dimensions. Reading an image at the bound costs a
    # document worker about 0.35 GB, and up to 0.5 GB for a file built to be
    # the worst case, so raise it only with memory to spare.
    max_image_megapixels: int = Field(default=25, ge=1, le=200)

    # SSRF allowlist: comma-separated hostnames that outbound requests may hit
    # even when they resolve to private/campus IP ranges. For trusted
    # deployment infrastructure only (e.g. an on-campus search proxy) — the
    # private-IP block still applies to every other host. Loopback, link-local,
    # and cloud-metadata addresses stay blocked regardless.
    ssrf_allowed_hosts: str = "mindrouter.uidaho.edu"
    # Where this process looks for model vocabularies, in the standard
    # HuggingFace cache layout (`<root>/hub/models--Org--Name/snapshots/<rev>/`).
    # Set it to your HF_HOME. Token counting reads `tokenizer.json` from here —
    # the vocabulary only, never the weights and never the GPU.
    #
    # Optional. When nothing is found the budget falls back to estimating with
    # tiktoken plus a safety margin, and says so in the log once per model. That
    # is the pre-existing behaviour, so leaving this unset costs accuracy for
    # self-hosted models but breaks nothing.
    tokenizer_cache_root: str = "/hf-cache"
    # Knowledge-base retrieval for chat: hybrid lexical+vector candidates, a
    # local cross-encoder, and a relevance cut that hands over no passage
    # rather than a wrong one (services/kb_retrieval.py). Off falls back to
    # the tuned vector pipeline.
    kb_precise_retrieval: bool = True
    # Where the cross-encoder's pinned model files live. Empty means
    # backend/models/ms-marco-MiniLM-L-6-v2 (baked into the image; fetched and
    # verified on first use otherwise).
    kb_reranker_dir: str = ""
    # onnxruntime threads per scoring call. Several Celery workers each score
    # in parallel, so this stays small.
    kb_reranker_threads: int = 4
    # Who the deployment serves. "ihe" (institutions of higher education)
    # keeps the cost-principle appendices written for other kinds of
    # recipient (2 CFR 200 Appendices IV-IX) out of retrieved passages; any
    # other value keeps them.
    kb_institution_type: str = "ihe"

    # Observability
    sentry_dsn: str = ""
    log_format: str = "json"  # "json" for structured logging, "text" for human-readable

    # Email provider: "smtp" or "resend"
    email_provider: str = "smtp"

    # SMTP email settings
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = False  # Implicit TLS (port 465)
    smtp_start_tls: bool = True  # STARTTLS upgrade (port 587)
    smtp_from_email: str = ""
    smtp_from_name: str = "Vandalizer"

    # Resend email settings (used when email_provider=resend)
    resend_api_key: str = ""
    resend_from_email: str = ""
    resend_from_name: str = "Vandalizer"

    # Landing-page demo-request form: where admin-notification emails go.
    # Falls back to resend_from_email / smtp_from_email if unset.
    demo_request_to_email: str = ""
    # Master switch for scheduled promotional email (demo recapture drips,
    # onboarding drips, inactivity nudges). Set false to silence all three
    # regardless of per-user preferences — transactional mail is unaffected.
    promotional_emails_enabled: bool = True

    # Encryption key for sensitive config values (API keys) stored in MongoDB.
    # Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    config_encryption_key: str = ""

    # File storage backend ("local" or "s3")
    storage_backend: str = "local"
    artifact_public_sharing_enabled: bool = True
    s3_bucket: str = ""
    s3_region: str = "us-east-1"
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_endpoint_url: str | None = None

    # Trial / demo system (disabled by default for self-hosters)
    enable_trial_system: bool = False
    # The trial IS the budget: a token-metered free tier, not a timed trial.
    # Lifetime LLM token budget (input + output) per trial account, enforced at
    # the metering chokepoint (services/trial_budget.py). Only applies while
    # the trial system is enabled; 0 disables the cap. Per-user overrides live
    # on User.trial_token_budget (raised by feedback-priced top-ups).
    trial_token_budget: int = 2_000_000
    # Tokens granted per self-serve top-up from the trial-end screen.
    trial_topup_tokens: int = 2_000_000
    # Fleet-wide ceiling on trial spend per calendar month (UTC). The per-account
    # budget bounds one signup; this bounds the bill when many sign up at once —
    # the job the old 50-concurrent-trials cap was quietly doing. Recomputed by
    # the hourly sweep and cached in Redis, so the hot path is one GET.
    # 0 disables the fleet ceiling.
    trial_global_monthly_tokens: int = 100_000_000

    # Upstream update check — hits api.github.com once per hour (cached in Redis)
    # to surface an "update available" banner to admins. Set to True to opt out
    # for air-gapped or privacy-strict deployments.
    disable_update_check: bool = False

    # Anonymous deployment telemetry — OPT-IN, OFF by default.
    #
    # When enabled, a once-daily heartbeat lets the maintainers see how many
    # deployments exist and roughly how heavily they're used. It sends ONLY:
    #   - a stable random instance UUID (generated locally, no link to identity)
    #   - the running version and coarse environment (production / non-production)
    #   - usage as COARSE BUCKETS ("11-50 users", not exact counts)
    # It NEVER sends document content, filenames, titles, user identities,
    # emails, API keys, team names, or any free text.
    #
    # Trust guarantees baked into the implementation:
    #   - The single master gate is enablement (off by default); nothing is sent
    #     until an admin opts in (via setup.sh or the in-app banner).
    #   - Every payload is logged locally (telemetry_log_payload) so an admin can
    #     read exactly what was sent.
    #   - Self-hosters can point telemetry_endpoint at their OWN collector.
    #
    # telemetry_enabled here is only the INITIAL/default state. The durable
    # runtime decision lives in SystemConfig.telemetry_config (DB) once an admin
    # decides via the in-app banner — so it can be toggled without an env edit or
    # restart. See telemetry_service.resolve_runtime_config for the precedence.
    telemetry_enabled: bool = False
    # Defaulted so an admin who enables via the in-app banner on an existing
    # install (whose .env predates telemetry) still has somewhere to send to.
    # Override to self-host the collector, or blank it to hard-disable sending.
    telemetry_endpoint: str = "https://vandalizer.nkn.uidaho.edu/api/telemetry/heartbeat"
    telemetry_log_payload: bool = True
    # Set true by setup.sh once it has asked about telemetry (yes OR no), so the
    # in-app banner never re-asks someone the installer already prompted.
    telemetry_prompted: bool = False

    # Optional SECOND tier on top of the anonymous heartbeat: voluntary identity.
    # If an admin chooses to fill these in (typically at deploy time via
    # setup.sh), the heartbeat additionally reports who the deployment is, so the
    # maintainers can see *named* adoption rather than just counts. Empty by
    # default — a blank organization keeps the heartbeat fully anonymous (the
    # identity block is omitted from the payload entirely). NEVER auto-derived
    # from email domains, IPs, or licenses; self-declared only.
    telemetry_organization: str = ""
    telemetry_contact_email: str = ""

    # RECEIVER role — turns THIS deployment into the fleet telemetry collector.
    # Off by default, so every other deployment running this same codebase keeps
    # the ingest route and the admin analytics screen completely hidden. Only the
    # maintainers' own instance (the heartbeat's default endpoint) sets this True.
    telemetry_collector_enabled: bool = False

    # Web fetcher — controls Playwright fallback for JS-rendered pages.
    # When True (default), pages whose static HTML yields too little text are
    # re-fetched in a headless Chromium so client-rendered SPAs (Next.js,
    # Nuxt, etc.) produce usable content for chat / workflow / KB ingestion.
    web_fetcher_browser_enabled: bool = True
    web_fetcher_min_chars: int = 500
    # Cap on the *extracted* main-content text kept from a page.
    web_fetcher_max_chars: int = 500_000
    # Cap on the *raw HTML* parsed before extraction. This must be much larger
    # than web_fetcher_max_chars: HTML markup (nav, inline styles, deeply nested
    # tables, scripts) dwarfs the readable text, so long .gov/.edu pages routinely
    # exceed 500 KB of HTML well before the document body ends. Capping raw HTML at
    # the *text* limit silently drops the tail of the page before it is ever
    # parsed (e.g. a reg page cut off mid-document, losing later subparts).
    web_fetcher_max_html_chars: int = 8_000_000
    # Cap on extracted text for a *knowledge base* URL source, which is much
    # higher than web_fetcher_max_chars because the two limits protect against
    # different things. 500 KB exists to keep a fetched page from swamping an
    # LLM prompt (chat's "attach link", the workflow Fetch step) — a real
    # constraint, since that text is sent whole to a model. KB ingestion sends
    # nothing to a model: the text is chunked and embedded, so length costs
    # embedding time and nothing else, and capping it silently drops the tail
    # of exactly the documents a research administrator works from. The
    # Federal Register's "Guidance for Federal Financial Assistance" (the 2 CFR
    # 200 rewrite) extracts to ~1.1 M characters, so 500 KB lost 54% of it,
    # including four whole subparts, behind a warning the user could do
    # nothing about (support ticket).
    #
    # 5 M is roughly 4x the longest federal regulation we have measured, and
    # ~6,250 chunks — see DocumentManager._add_in_batches for why the number of
    # chunks, not the number of characters, is the thing that actually breaks.
    # Past it the old truncation warning still fires, as the genuine extreme
    # case it was written for.
    kb_url_max_chars: int = 5_000_000
    web_fetcher_timeout_seconds: int = 30

    # Minimum characters of extracted content for an auto-discovered crawl page
    # to be kept as a KB source. Pages below it are site navigation (Home,
    # Topics, Agencies) — still followed for their links, never embedded. Does
    # not apply to a URL the user pasted themselves; that is always kept.
    kb_crawl_min_content_chars: int = 1200

    # Per-request read timeout (seconds) for the dedicated httpx client used by
    # workflow LLM calls. Reasoning models (e.g. gpt-oss) can think for a while
    # over a large document before emitting the first token, so this is set
    # generously above httpx's 5s default.
    workflow_llm_timeout_seconds: int = 120

    # Total seconds one non-streaming LLM call may take across every retry and
    # backoff before it fails with a clear error. The limit above bounds a
    # single request; without this one, a provider that never answers was
    # retried for 30 minutes per call (#1295). Never less than twice the
    # model's own request limit, so a model given a long one keeps room for a
    # second attempt. 0 switches the budget off.
    llm_call_deadline_seconds: int = 600

    # The most model calls an extraction may plan for one sheet of a
    # spreadsheet that is too large for the model and is read in parts of
    # rows (#1280). A part costs one call per pass (two with the default
    # two-pass strategy), times the field chunks, times up to three with
    # repetition on. A sheet that needs more fails before any call is made,
    # with a message naming the sheet. 0 switches the limit off.
    extraction_spreadsheet_max_calls_per_sheet: int = 60
    # The same limit for a whole file, so a workbook of many sheets that each
    # stay under the per-sheet limit is still bounded. Neither limit counts
    # the calls a failed answer adds when it is asked for again. 0 switches
    # it off.
    extraction_spreadsheet_max_calls_per_document: int = 120

    # How many of a workflow step's tasks run at once. 0 keeps the historical
    # sizing (one per CPU the worker host reports), which on a small host runs
    # a ten-prompt step two at a time. The calls are network-bound, so raise
    # this when the model gateway has the capacity.
    workflow_step_max_parallel_tasks: int = 0

    # A document whose extracted text has a non-letter ratio above this is
    # treated as a garbled extraction (broken font encoding / CID-mangled text
    # layer) and chat over it carries a low-quality warning. Clean extractions
    # measure ≤0.01 and garbled ones ~0.5, so anywhere in between works; 0.25
    # leaves wide margin on both sides and tolerates notation-heavy documents.
    extraction_max_nonletter_ratio: float = 0.25

    # Hostnames that server-side HTTP (workflow API Call and Fetch steps,
    # automation callbacks, credential token endpoints) may reach even though
    # they resolve to a private, loopback or link-local address. Comma-
    # separated, exact hostnames, matched case-insensitively -- no wildcards
    # and no CIDR, so each exception is one named service an operator chose.
    # Everything else keeps the SSRF block. Typical use: an on-campus API
    # such as an institutional LLM router that only has an RFC 1918 address.
    outbound_url_allowed_hosts: str = ""

    @model_validator(mode="after")
    def _resolve_paths(self) -> "Settings":
        # Resolve relative paths against the backend directory (parent of app/)
        # so Celery workers and FastAPI resolve identically regardless of cwd.
        backend_dir = Path(__file__).resolve().parent.parent
        upload = Path(self.upload_dir)
        chroma = Path(self.chromadb_persist_dir)
        self.upload_dir = str(upload if upload.is_absolute() else (backend_dir / upload).resolve())
        self.chromadb_persist_dir = str(chroma if chroma.is_absolute() else (backend_dir / chroma).resolve())
        # Ensure directories exist on startup
        Path(self.upload_dir).mkdir(parents=True, exist_ok=True)
        Path(self.chromadb_persist_dir).mkdir(parents=True, exist_ok=True)
        return self

    @model_validator(mode="after")
    def _resolve_frontend_url(self) -> "Settings":
        # Support ticket: .ics deadline links on vandalizer-dev pointed at
        # http://localhost:5173. The deploy docs name VANDALIZER_BASE_URL, but
        # every link builder read FRONTEND_URL, which fell back to localhost.
        # backend/.env.example ships FRONTEND_URL=http://localhost:5173, so
        # "unset" is rare: also take a real VANDALIZER_BASE_URL over a local
        # FRONTEND_URL. Never the template's placeholder.
        self.frontend_url = self.frontend_url.strip().rstrip("/") or "http://localhost:5173"
        base = self.vandalizer_base_url.strip().rstrip("/")
        if base and not is_local_url(base) and not is_placeholder_url(base) and (
            "frontend_url" not in self.model_fields_set or self.frontend_url_is_local
        ):
            self.frontend_url = base
        return self

    @property
    def frontend_url_is_local(self) -> bool:
        """Whether links would point at this machine rather than the site."""
        return is_local_url(self.frontend_url)

    @model_validator(mode="after")
    def _check_jwt_secret(self) -> "Settings":
        if self.jwt_secret_key == "change-me" and self.environment != "development":
            raise ValueError(
                "jwt_secret_key must be changed from the default 'change-me' "
                "in non-development environments. Generate one with: "
                "python -c \"import secrets; print(secrets.token_urlsafe(64))\""
            )
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def use_secure_cookies(self) -> bool:
        """Whether auth/CSRF cookies should carry the Secure attribute.

        COOKIE_SECURE, when set, always wins. Otherwise: Secure in production
        unless frontend_url says the site is served over plain HTTP (an
        air-gapped / intranet box without TLS) — Secure cookies never reach
        the server there, which breaks login silently.
        """
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production and not self.frontend_url.lower().startswith(
            "http://"
        )
