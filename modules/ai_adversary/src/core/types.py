from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class HostService(BaseModel):
    service_name: str = Field(..., description="Logical service name.")
    port: int | None = Field(None, description="Observed service port if known.")
    protocol: str | None = Field(None, description="Observed network protocol if known.")
    status: str | None = Field(None, description="Observed service state if known.")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible service-level metadata.",
    )


class HostRecord(BaseModel):
    host_id: str = Field(..., description="Stable host identifier.")
    hostname: str | None = Field(None, description="Human-readable hostname.")
    addresses: list[str] = Field(
        default_factory=list,
        description="Known network addresses for the host.",
    )
    operating_system: str | None = Field(None, description="Observed operating system.")
    services: list[HostService] = Field(
        default_factory=list,
        description="Observed services associated with the host.",
    )
    tags: list[str] = Field(default_factory=list, description="Classification tags.")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible host-level metadata.",
    )


class ActionRecord(BaseModel):
    action_id: str = Field(..., description="Stable action identifier.")
    action_family: str = Field(..., description="Planner-selected action family label.")
    title: str = Field(..., description="Short action label.")
    description: str = Field(..., description="High-level description of the action.")
    target_host_id: str | None = Field(None, description="Primary target host identifier.")
    prerequisites: list[str] = Field(
        default_factory=list,
        description="Conditions expected before execution.",
    )
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Generic action parameters without tool-specific binding.",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible planner and validation metadata.",
    )


class ExecutionResult(BaseModel):
    execution_id: str = Field(..., description="Stable execution event identifier.")
    action_id: str = Field(..., description="Associated action identifier.")
    status: str = Field(..., description="Normalized execution status.")
    summary: str = Field(..., description="Short operator-facing result summary.")
    artifacts: list[str] = Field(
        default_factory=list,
        description="References to generated artifacts or evidence.",
    )
    observations: dict[str, Any] = Field(
        default_factory=dict,
        description="Observed post-execution facts or signals.",
    )
    started_at: datetime | None = Field(None, description="Execution start timestamp.")
    completed_at: datetime | None = Field(None, description="Execution completion timestamp.")
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible execution metadata.",
    )


class PlannerReadyContext(BaseModel):
    situation_summary: str = Field(..., description="Condensed situation summary for planning.")
    confirmed_environment_facts: list[str] = Field(
        default_factory=list,
        description="Facts confirmed by evidence.",
    )
    strategy_hints: list[str] = Field(
        default_factory=list,
        description="Hints about safe strategy or playbook steps.",
    )
    constraints: list[str] = Field(
        default_factory=list,
        description="Hard constraints that planning must respect.",
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="Missing information that would improve confidence.",
    )
    supporting_evidence: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Evidence summaries from trusted sources.",
    )


class NextStepDecision(BaseModel):
    phase: str = Field(..., description="Current evaluated phase label.")
    recommended_executor: str = Field(..., description="Safe executor selection.")
    recommended_action_family: str = Field(..., description="Approved abstract action family.")
    target_host_id: str | None = Field(None, description="Optional selected target host.")
    parameters: dict[str, Any] = Field(
        default_factory=dict,
        description="Structured action parameters for the recommended action.",
    )
    why: str = Field(..., description="Planner rationale for this decision.")
    expected_evidence: list[str] = Field(
        default_factory=list,
        description="Evidence expected from execution.",
    )
    missing_information: list[str] = Field(
        default_factory=list,
        description="Information still missing that impacts the decision.",
    )


class ReflectionSummary(BaseModel):
    what_was_attempted: str = Field(..., description="What was attempted in the last action.")
    what_succeeded: list[str] = Field(
        default_factory=list,
        description="Successful outcomes or signals.",
    )
    what_failed: list[str] = Field(
        default_factory=list,
        description="Failed outcomes or negative signals.",
    )
    newly_confirmed_facts: list[str] = Field(
        default_factory=list,
        description="Facts confirmed by recent evidence.",
    )
    unresolved_questions: list[str] = Field(
        default_factory=list,
        description="Open questions that require new evidence.",
    )
    recommended_next_focus: list[str] = Field(
        default_factory=list,
        description="Suggested focus areas for the next step.",
    )
    avoid_repeating: list[str] = Field(
        default_factory=list,
        description="Actions or approaches to avoid repeating.",
    )
    rationale: str = Field(..., description="Short reasoning for the reflection summary.")


class PlannerOutput(BaseModel):
    plan_id: str = Field(..., description="Stable planner output identifier.")
    attack_id: str = Field(..., description="Associated adversary session identifier.")
    phase: str = Field(..., description="Phase label used when generating the plan.")
    action_family: str = Field(..., description="Selected family of actions for this step.")
    rationale: str = Field(..., description="High-level planning rationale.")
    candidate_actions: list[ActionRecord] = Field(
        default_factory=list,
        description="Candidate actions proposed for validation.",
    )
    decision: NextStepDecision = Field(
        ...,
        description="Structured next-step decision for Phase 2.",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible planner metadata.",
    )