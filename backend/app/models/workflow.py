"""Workflow models matching existing MongoDB collections."""

import datetime
from typing import Optional

from beanie import Document, PydanticObjectId
from pydantic import Field


class WorkflowStepTask(Document):
    """A task within a workflow step."""

    name: str
    data: dict = {}

    class Settings:
        name = "workflow_step_task"


class WorkflowStep(Document):
    """A step within a workflow."""

    name: str
    tasks: list[PydanticObjectId] = []
    data: dict = {}
    is_output: bool = False

    class Settings:
        name = "workflow_step"


class WorkflowAttachment(Document):
    """An attachment within a workflow."""

    attachment: str

    class Settings:
        name = "workflow_attachment"


class Workflow(Document):
    """A complete workflow."""

    name: str
    description: Optional[str] = None
    user_id: str
    team_id: Optional[str] = None
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc))
    updated_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc))
    steps: list[PydanticObjectId] = []
    attachments: list[PydanticObjectId] = []
    num_executions: int = 0
    verified: bool = False
    created_by_user_id: Optional[str] = None
    input_config: dict = {}
    output_config: dict = {}
    resource_config: dict = {}
    stats: dict = {}
    version: int = 1
    parent_version_id: Optional[str] = None
    validation_plan: list[dict] = []
    # SHA256 of the workflow definition (steps/tasks/output_config) at the time
    # the plan was last generated or saved. Mismatch with the current
    # definition means the plan may reference steps or fields that no longer
    # exist — surfaced as a stale-plan warning in the Validate tab.
    validation_plan_definition_hash: Optional[str] = None
    validation_plan_updated_at: Optional[datetime.datetime] = None
    validation_inputs: list[dict] = []
    # Random opaque token that grants view-only access to anyone holding it.
    # Minted lazily the first time the owner copies a share link.
    share_token: Optional[str] = None
    # Optimizer-applied per-step overrides. The workflow engine consults this
    # at build time to swap per-step ``model`` and prompt variant without
    # rewriting the underlying WorkflowStep/WorkflowStepTask documents — so
    # a one-click revert restores the authored config.
    # Shape:
    #   {
    #     "step_overrides": {step_name: {"model": str, "prompt_variant": str | None}},
    #     "from_run_uuid": str,
    #   }
    config_override: Optional[dict] = None
    config_override_set_at: Optional[datetime.datetime] = None

    class Settings:
        name = "workflow"
        indexes = [
            "user_id",
            "team_id",
        ]


class WorkflowVersion(Document):
    """A saved definition of a workflow: one entry in its version history.

    Each edit made through chat, each restore, and editor changes captured
    before one of those (or saved by hand) records the full definition as it
    stood afterwards, tagged with what changed. Restoring applies a version's
    definition and records a new version, so history is never rewritten.
    """

    workflow_id: str
    number: int
    note: str
    # "original" | "chat" | "editor" | "restore"
    source: str
    created_by_user_id: Optional[str] = None
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc))
    definition: dict = {}
    definition_hash: str = ""
    restored_from: Optional[int] = None

    class Settings:
        name = "workflow_version"
        indexes = [
            [("workflow_id", 1), ("number", -1)],
        ]


class WorkflowResult(Document):
    """Result of a workflow execution."""

    workflow: Optional[PydanticObjectId] = None
    num_steps_completed: int = 0
    num_steps_total: int = 0
    steps_output: dict = {}
    final_output: Optional[dict] = None
    # Sanitized step names marked is_output, snapshotted at run start.
    # Empty list means "no explicit selection" — fall back to the last step.
    output_step_names: list[str] = []
    start_time: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc))
    status: str = "running"
    # Claimed once, atomically, by whichever pass first reaches the post-run
    # side effects (library write, execution counter). Those sit after
    # execute() and outside the try, so a failure there retries the whole task;
    # the resume then skips every step and lands back on them. Missing on rows
    # written before this existed, which a `None` query matches.
    finalized_at: Optional[datetime.datetime] = None
    # Heartbeat, stamped when a worker picks the run up and on every progress
    # write during execution. The stale-run reaper
    # (tasks.activity.reap_stale_workflow_runs) uses it to tell a dead run
    # (worker OOM-killed, hard time limit) from one still making progress.
    # None means no worker has started the run yet — or the row predates the
    # field, which the reaper's never-started sweep treats gently.
    last_progress_at: Optional[datetime.datetime] = None
    # Incremented at every task pickup. Bounds the poison-message loop that
    # acks_late + reject_on_worker_lost makes possible (a run that OOM-kills
    # its worker is requeued with a fresh retry counter each time); see
    # MAX_DELIVERY_ATTEMPTS in workflow_tasks.
    delivery_attempts: int = 0
    error: Optional[str] = None
    # Outputs the run was configured to deliver that failed after completion
    # (library write, notification, webhook). A run with entries here
    # completed — its results exist — but is not fully done; the owner is
    # belled and the failures are kept for the run record (#810). Passive
    # runs record the same concept structurally as ``output_delivery`` on
    # their trigger events (models/passive.py); unifying the two vocabularies
    # is deliberate follow-up work, not an accident of this field.
    delivery_failures: list[str] = []
    hosted_artifact_uuid: Optional[str] = None
    # Machine-readable error payload set by the runner when the failure has a
    # suggested user action (e.g. oversize-context with a convert-to-KB hint).
    # Schema: {"code": "context_over_budget", "suggested_action": "convert_to_kb",
    #          "oversize_documents": [{"uuid": ..., "title": ..., "token_count": ...}]}
    error_payload: Optional[dict] = None
    # Every run created today gets one. Rows from before the field existed
    # (2025) don't have it, and a required field made any query that loaded
    # one of them raise, so they read back as "".
    session_id: str = ""
    # LLM model this run started on, snapshotted at dispatch. The model is
    # resolved once per run (user config → system default) and passed to the
    # execution task; a run that pauses at an approval gate loses that argument,
    # so the resume task reads it back from here to keep steps after the gate on
    # the same model. None for runs created before this field existed.
    model: Optional[str] = None
    # True when the run was started with an explicit model that every step
    # must use, including steps that name their own (chat's "run it on model
    # X" for comparing models). Read back by the resume task like ``model``.
    model_forced: bool = False
    # True for a trial run: one started in a catalog evaluation chat, where
    # someone is trying a catalog workflow on a sample or their own document.
    # It passes its Approval Gates instead of pausing (the review would go to
    # the catalog workflow's owner, so the person trying it could not move
    # on), and its workspace steps show what they would create instead of
    # creating it. Read back by the worker like ``model_forced``.
    trial_run: bool = False
    # The models the run's model-using steps actually ran on, in step order,
    # recorded when the engine is built (after step overrides, optimizer
    # swaps and a forced model). What the run views show as "Model".
    models_used: list[str] = []
    # Reproducibility record (services/run_metadata.py), returned by the
    # status endpoint as ``run_metadata``. ``run_config`` is the configuration
    # the first execution pass was built from; ``model_usage`` and
    # ``model_configs`` are appended by every pass with the models its calls
    # used, the settings each was sent with, and those models' System Config
    # entries. None / empty for runs created before these fields existed.
    run_config: Optional[dict] = None
    # The authored definition this run started from
    # (workflow_service.compute_workflow_definition_hash), so a validation
    # that grades this run can say which definition its score is about.
    authored_definition_hash: Optional[str] = None
    model_usage: list[dict] = []
    model_configs: list[dict] = []
    # Celery task id of the execution job, captured at enqueue time so a user
    # can cancel an in-flight run (revoke + terminate). None for runs created
    # before this field existed or for runs that never enqueued a task.
    celery_task_id: Optional[str] = None
    current_step_name: Optional[str] = None
    current_step_detail: Optional[str] = None
    current_step_preview: Optional[str] = None
    # When the step now running began, and where each of its tasks stands
    # (see workflow_engine.StepProgress). A caller polling a long step reads
    # these, with last_progress_at, to tell a step that is advancing from
    # one that has stopped (#1295). None on runs recorded before they existed.
    current_step_started_at: Optional[datetime.datetime] = None
    step_progress: Optional[dict] = None
    trigger_type: Optional[str] = None
    is_passive: bool = False
    # The automation (stringified ObjectId) and trigger event that produced a
    # passive run, recorded at insert so the stale-run reaper can bell the
    # person who set the schedule rather than whoever owns the workflow
    # (#835). None on manual runs and on passive runs written before these
    # fields existed — the reaper then falls back to input_context, where
    # the trigger context (and its automation_id) has always been copied.
    automation_id: Optional[str] = None
    trigger_event_id: Optional[str] = None
    input_context: Optional[dict] = None
    # Approval workflow fields
    paused_at_step_index: Optional[int] = None
    approval_request_id: Optional[str] = None
    # Batch run fields
    batch_id: Optional[str] = None
    document_title: Optional[str] = None
    # Citations aggregated from every KnowledgeBaseQuery step that ran. Each
    # entry: {document_id, document_title, page, sheet, chunk_id, score,
    # content_preview}. The frontend renders these as citation chips.
    retrieved_sources: list[dict] = []
    # Where each statement in the outputs came from: written after the run
    # completes by tasks/sourcing_tasks.py, never part of the output itself.
    # {"status": "pending"|"running"|"done"|"failed", "sources": [...],
    #  "targets": {"final"|"step:<key>": {"format", "statements", "summary"}}}
    sourcing: Optional[dict] = None

    class Settings:
        name = "workflow_result"
        indexes = [
            "session_id",
            "workflow",
            "batch_id",
            "status",
        ]


class WorkflowArtifact(Document):
    """Artifacts (files) created during workflow execution."""

    workflow_result_id: str
    artifact_type: Optional[str] = None
    filename: Optional[str] = None
    file_path: Optional[str] = None
    extracted_data: Optional[dict] = None
    created_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(tz=datetime.timezone.utc))

    class Settings:
        name = "workflow_artifacts"
