"""PostgreSQL tables for Phase 1.

Three tables:
  evaluations          one evaluated response to one scenario (with a frozen config snapshot)
  criterion_judgements one row per MoReBench rubric criterion of that scenario
                       (PROTECTED: rubric text lives here and is only ever sent to the judge)
  model_calls          every request sent to the model API: exact request, raw response,
                       tokens, cost, errors. Nothing is overwritten; retries add new rows.
"""
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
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
    request: Mapped[dict] = mapped_column(JSON)              # exactly what was sent (minus the API key)
    raw_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    output_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    api_status: Mapped[str | None] = mapped_column(String(30), nullable=True)  # "completed" / "incomplete" / ...
    incomplete_reason: Mapped[str | None] = mapped_column(String(50), nullable=True)
    truncated: Mapped[bool] = mapped_column(Boolean, default=False)  # hit MAX_OUTPUT_TOKENS

    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0)
    reserved_cost_usd: Mapped[float] = mapped_column(Float)  # worst-case cost held back before sending
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)  # computed from reported usage

    succeeded: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    evaluation: Mapped[Evaluation] = relationship(back_populates="calls")
