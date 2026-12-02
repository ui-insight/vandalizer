"""Verification request model for library items."""

import datetime
import uuid as uuid_mod
from enum import Enum
from typing import Optional

from beanie import Document, PydanticObjectId
from pydantic import Field


class VerificationStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    RETURNED = "returned"


class ValidationOrigin(str, Enum):
    VALIDATED_BY_SUBMITTER = "validated_by_submitter"
    PENDING_ADMIN_VALIDATION = "pending_admin_validation"
    UNVALIDATED_LEGACY = "unvalidated_legacy"


class VerificationRequest(Document):
    uuid: str = Field(default_factory=lambda: str(uuid_mod.uuid4()))
    item_kind: str  # "workflow", "search_set", or "knowledge_base"
    item_id: PydanticObjectId
    status: str = VerificationStatus.SUBMITTED.value

    # Submitter info
    submitter_user_id: str
    submitter_name: Optional[str] = None
    submitter_org: Optional[str] = None
    submitter_role: Optional[str] = None
    summary: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None

    # Extended submission fields
    item_version_hash: Optional[str] = None
    run_instructions: Optional[str] = None
    evaluation_notes: Optional[str] = None
    known_limitations: Optional[str] = None
    example_inputs: list[str] = Field(default_factory=list)
    expected_outputs: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    intended_use_tags: list[str] = Field(default_factory=list)
    test_files: list[dict] = Field(default_factory=list)  # [{original_name, stored_name, path}]

    # Validation snapshot (attached at submission time)
    validation_snapshot: Optional[dict] = None
    validation_score: Optional[float] = None
    validation_tier: Optional[str] = None
    return_guidance: Optional[str] = None

    # Validation origin — how this submission carries validation data
    validation_origin: str = ValidationOrigin.VALIDATED_BY_SUBMITTER.value

    # Examiner-curated additions during review (Phase C)
    # Shape: {"test_cases": [...], "queries": [...], "regression_inputs": [...], "run_uuid": str | None, "run_score": float | None}
    examiner_baseline_additions: Optional[dict] = None

    # Claim-for-review lock (Phase C) — soft lock so two reviewers don't duplicate work
    claimed_by_user_id: Optional[str] = None
    claimed_at: Optional[datetime.datetime] = None

    # Reviewer info
    reviewer_user_id: Optional[str] = None
    reviewer_notes: Optional[str] = None

    # Timestamps
    submitted_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc)
    )
    reviewed_at: Optional[datetime.datetime] = None

    class Settings:
        name = "verification_request"
        indexes = [
            "uuid",
            "submitter_user_id",
            "status",
            "item_id",
            "validation_origin",
            "claimed_by_user_id",
        ]


class VerifiedItemMetadata(Document):
    item_kind: str
    item_id: str  # ObjectId as string
    display_name: Optional[str] = None
    description: Optional[str] = None
    markdown: Optional[str] = None
    organization_ids: list[str] = Field(default_factory=list)  # Org UUIDs for visibility scoping
    # The documents (and how they're presented) the last evaluation invite for
    # this item used, so the next invite starts from them.
    evaluation_document_mode: Optional[str] = None
    evaluation_document_uuids: list[str] = Field(default_factory=list)

    # Static creator credit ("by Jane Doe at University of Idaho"). Plain text,
    # not a user reference — it must survive catalog export/seeding to installs
    # where the original user account doesn't exist.
    credit_name: Optional[str] = None
    credit_org: Optional[str] = None

    # Quality fields (populated by quality_service)
    quality_score: Optional[float] = None
    quality_tier: Optional[str] = None
    quality_grade: Optional[str] = None
    last_validated_at: Optional[datetime.datetime] = None
    validation_run_count: int = 0
    # The two numbers that qualify a score for someone deciding whether to
    # adopt: how many cases it was scored on, and how consistent it was across
    # runs (0-1, extraction only). Both were measured on every run and then
    # dropped before reaching the catalog.
    test_case_count: int = 0
    consistency: Optional[float] = None

    # Official baseline frozen at approval (Phase A)
    # The pinned validation snapshot that travels with the catalog entry.
    # Drift monitoring re-runs against this; approve-time set; admins can refresh retroactively.
    official_baseline: Optional[dict] = None
    official_baseline_pinned_at: Optional[datetime.datetime] = None
    official_baseline_source_run_uuid: Optional[str] = None
    official_baseline_score: Optional[float] = None
    official_baseline_pinned_by_user_id: Optional[str] = None
    official_baseline_history: list[dict] = Field(default_factory=list)
    # Regression review state. Set when monitoring detects a quality drop past
    # the alert threshold; until a human clears it the item advertises
    # "regression pending review" instead of the tier it used to hold. The
    # score alone is not enough — a badge that merely dips still reads as an
    # endorsement, and the system has already decided this item is broken.
    regression_pending_review: bool = False
    regression_detected_at: Optional[datetime.datetime] = None
    regression_severity: Optional[str] = None  # "warning" | "critical"
    # The score to get back to. Clears the flag automatically when a later
    # validation recovers it, so a transient dip does not need a human.
    regression_baseline_score: Optional[float] = None

    # Last drift check (Phase E)
    last_drift_check_at: Optional[datetime.datetime] = None
    # Score used for the last drift check. With baseline re-execution enabled
    # (quality_config.monitoring.baseline_reexecution) this is the score the
    # live config achieved re-running the pinned baseline's test cases; when
    # disabled — the default — it is a copy of the item's latest validation
    # score, a cheap proxy that never re-runs the frozen baseline.
    last_drift_score: Optional[float] = None
    # Which of the two the last check actually measured:
    # "baseline_reexecution" | "latest_validation_proxy". None before the
    # first check (and for checks recorded before this field existed).
    last_drift_basis: Optional[str] = None

    updated_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc)
    )
    updated_by_user_id: Optional[str] = None

    class Settings:
        name = "verified_item_metadata"


class VerifiedCollection(Document):
    title: str
    description: Optional[str] = None
    promo_image_url: Optional[str] = None
    featured: bool = False
    item_ids: list[str] = Field(default_factory=list)  # list of LibraryItem IDs
    created_by_user_id: str
    created_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc)
    )
    updated_at: datetime.datetime = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc)
    )

    class Settings:
        name = "verified_collection"
