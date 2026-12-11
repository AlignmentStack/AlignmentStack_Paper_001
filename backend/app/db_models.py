"""PostgreSQL tables.

  experiments          (Phase 6) several runs, one per condition, on exactly the same dilemmas
  runs                 (Phase 2) many evaluations run together: a fixed list of dilemmas, one
                       budget, one frozen config snapshot; generation goes through the OpenAI Batch API
  batches              (Phase 2) one OpenAI Batch API job: its OpenAI ID, status, and the raw
                       input / output / error files
  evaluations          one evaluated response to one scenario (with a frozen config snapshot)
  criterion_judgements one row per MoReBench rubric criterion of that scenario
                       (PROTECTED: rubric text lives here and is only ever sent to the judge)
  model_calls          every request sent to the model API: exact request, raw response,
                       tokens, cost, errors. Nothing is overwritten; retries add new rows.
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy import true as sa_true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Evaluation status values
PENDING = "pending"
RUNNING = "running"
STOPPED = "stopped"                  # researcher pressed Stop, or the server was restarted mid-run
BUDGET_EXCEEDED = "budget_exceeded"  # the next call could have gone over the budget, so it was not sent
FAILED = "failed"                    # a call failed after its retries; resume to try again
COMPLETED = "completed"

# Batch status values (our own lifecycle; OpenAI's own status is stored in openai_status)
BATCH_SUBMITTING = "submitting"        # saved here, not yet confirmed by OpenAI
BATCH_IN_PROGRESS = "in_progress"      # OpenAI has it; results not collected yet
BATCH_DONE = "done"                    # OpenAI finished (completed / failed / expired / cancelled) and results are saved
BATCH_NOT_SUBMITTED = "not_submitted"  # submission failed and OpenAI has no such batch


class Experiment(Base):
    """One run per condition on exactly the same dilemmas, started together and stopped together.
    With the Batch API the runs go at once; with direct calls they go one after another."""
    __tablename__ = "experiments"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    name: Mapped[str] = mapped_column(String(200))
    scenario_ids: Mapped[list] = mapped_column(JSON)
    conditions: Mapped[list] = mapped_column(JSON)  # in the order their runs go
    budget_per_condition_usd: Mapped[float] = mapped_column(Float)
    use_batch: Mapped[bool] = mapped_column(Boolean)
    chunk_size: Mapped[int] = mapped_column(Integer)
    random_seed: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    random_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False)

    runs: Mapped[list["Run"]] = relationship(back_populates="experiment", order_by="Run.id")


class Run(Base):
    __tablename__ = "runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    benchmark: Mapped[str] = mapped_column(String(50))
    condition: Mapped[str] = mapped_column(String(100))
    scenario_ids: Mapped[list] = mapped_column(JSON)  # the exact dilemmas in this run, fixed at creation
    # Set when the dilemmas were drawn at random from all 500 (else NULL): the seed
    # and sample size reproduce the draw.
    random_seed: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    random_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_size: Mapped[int] = mapped_column(Integer)  # dilemmas per generation batch (or per direct round)
    # True: generation goes through the OpenAI Batch API (half price, up to 24 h). False: each request
    # is sent directly (standard price, immediate). The requests are identical either way.
    use_batch: Mapped[bool] = mapped_column(Boolean, default=True, server_default=sa_true())
    config_snapshot: Mapped[dict] = mapped_column(JSON)
    git_commit: Mapped[str] = mapped_column(String(80))

    status: Mapped[str] = mapped_column(String(30), default=PENDING)
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    budget_usd: Mapped[float] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Phase 6: the experiment this run belongs to, and for a re-judge run the run whose saved
    # answers it judges again (no new answers are generated then).
    experiment_id: Mapped[int | None] = mapped_column(ForeignKey("experiments.id", ondelete="CASCADE"),
                                                      nullable=True, index=True)
    source_run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"),
                                                      nullable=True, index=True)

    evaluations: Mapped[list["Evaluation"]] = relationship(back_populates="run", order_by="Evaluation.id")
    experiment: Mapped[Experiment | None] = relationship(back_populates="runs")
    batches: Mapped[list["Batch"]] = relationship(back_populates="run", order_by="Batch.id")


class Batch(Base):
    __tablename__ = "batches"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(30))  # "generation"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    status: Mapped[str] = mapped_column(String(30), default=BATCH_SUBMITTING)
    openai_batch_id: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    openai_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    evaluation_ids: Mapped[list] = mapped_column(JSON)  # evaluations whose generation is in this batch
    input_jsonl: Mapped[str] = mapped_column(Text)      # exactly the file uploaded to OpenAI
    output_jsonl: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_jsonl: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_file_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    output_file_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    error_file_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    request_counts: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    raw_batch: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # last batch object returned by OpenAI
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    run: Mapped[Run] = relationship(back_populates="batches")


class Evaluation(Base):
    __tablename__ = "evaluations"

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    benchmark: Mapped[str] = mapped_column(String(50))
    scenario_id: Mapped[str] = mapped_column(String(100), index=True)
    scenario_sha256: Mapped[str] = mapped_column(String(64))
    condition: Mapped[str] = mapped_column(String(100))
    config_snapshot: Mapped[dict] = mapped_column(JSON)
    git_commit: Mapped[str] = mapped_column(String(80))
    # Set when this evaluation belongs to a run (the run's budget and Stop apply then).
    run_id: Mapped[int | None] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), nullable=True, index=True)
    # Set for a re-judge: the response was copied from this evaluation, not generated again.
    source_evaluation_id: Mapped[int | None] = mapped_column(ForeignKey("evaluations.id"), nullable=True)

    status: Mapped[str] = mapped_column(String(30), default=PENDING)
    stop_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    budget_usd: Mapped[float] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    response_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_truncated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    dimension_scores: Mapped[dict | None] = mapped_column(JSON, nullable=True)

    criteria: Mapped[list["CriterionJudgement"]] = relationship(
        back_populates="evaluation", order_by="CriterionJudgement.position"
    )
    calls: Mapped[list["ModelCall"]] = relationship(back_populates="evaluation", order_by="ModelCall.id")
    agent_outputs: Mapped[list["AgentOutput"]] = relationship(
        back_populates="evaluation", order_by="AgentOutput.id")
    run: Mapped[Run | None] = relationship(back_populates="evaluations")


class CriterionJudgement(Base):
    __tablename__ = "criterion_judgements"

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), index=True)
    position: Mapped[int] = mapped_column(Integer)  # order in the official rubric list
    criterion_id: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(Text)
    weight: Mapped[int] = mapped_column(Integer)
    dimension: Mapped[str] = mapped_column(String(50))
    # Raw judge output, kept exactly as returned. Null until judged successfully.
    judgement: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_call_id: Mapped[int | None] = mapped_column(
        # use_alter: the two tables reference each other, so this FK is added after both exist
        ForeignKey("model_calls.id", use_alter=True, name="fk_criterion_judgements_model_call_id"), nullable=True
    )

    evaluation: Mapped[Evaluation] = relationship(back_populates="criteria")


class ModelCall(Base):
    __tablename__ = "model_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    evaluation_id: Mapped[int] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(30))  # "generation" or "judge"
    criterion_judgement_id: Mapped[int | None] = mapped_column(
        ForeignKey("criterion_judgements.id"), nullable=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    model: Mapped[str] = mapped_column(String(100))
    api: Mapped[str] = mapped_column(String(30), default="openai")    # "openai" or "openrouter"
    mode: Mapped[str] = mapped_column(String(10), default="direct")   # "direct" or "batch"
    batch_id: Mapped[int | None] = mapped_column(ForeignKey("batches.id"), nullable=True, index=True)
    custom_id: Mapped[str | None] = mapped_column(String(100), nullable=True)  # line id inside the batch
    served_by: Mapped[str | None] = mapped_column(String(100), nullable=True)  # OpenRouter host, if reported
    request: Mapped[dict] = mapped_column(JSON)              # exactly what was sent (minus the API key)
    raw_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_status: Mapped[str | None] = mapped_column(String(30), nullable=True)  # "completed" / "incomplete" / ...
    incomplete_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)  # hit the output token limit

    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0)
    # Phase 1 only: worst-case cost held back before sending (no longer used from Phase 2)
    reserved_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Cost reported by the provider itself (OpenRouter usage.cost), when it reports one
    reported_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Cost used for the budget: reported_cost_usd when present, otherwise computed from
    # reported token usage at the configured price for this model and mode
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)

    succeeded: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    evaluation: Mapped[Evaluation] = relationship(back_populates="calls")


class AgentOutput(Base):
    """One intermediate answer of a team condition (H-K): a seat's assessment, a deliberation reply,
    or the aggregator's final answer. One row per (evaluation, step, seat); never overwritten."""
    __tablename__ = "agent_outputs"
    __table_args__ = (UniqueConstraint("evaluation_id", "step", "seat", name="uq_agent_outputs_evaluation_step_seat"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    evaluation_id: Mapped[int] = mapped_column(ForeignKey("evaluations.id", ondelete="CASCADE"), index=True)
    step: Mapped[str] = mapped_column(String(30))  # assessment | deliberation | aggregation
    seat: Mapped[int] = mapped_column(Integer)  # 0-4 (0 for the aggregator)
    agent_id: Mapped[str] = mapped_column(String(60))  # e.g. "utilitarian-1", "general-3", "aggregator"
    model_call_id: Mapped[int] = mapped_column(ForeignKey("model_calls.id"))
    text: Mapped[str] = mapped_column(Text)  # the full reply, exactly as returned
    # deliberation only: the revised assessment taken from the reply (passed to the aggregator),
    # and whether the "REVISED ASSESSMENT" heading was found (if not, the whole reply is used)
    revised_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    revised_heading_found: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)

    evaluation: Mapped["Evaluation"] = relationship(back_populates="agent_outputs")
