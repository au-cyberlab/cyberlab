from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


from core.types import ActionRecord, ExecutionResult, HostRecord

# Import canonical AttackPhase from constants
from core.constants.phases import AttackPhase


# Canonical AttackPhase remains here for compatibility, but imported for consistency


class AttackState(BaseModel):
    """Canonical factual state for an adversary session.
    The `phase` field stores the latest interpreted stage label, but the complete state is
    the union of all observed facts, discovered assets, candidate actions, and recorded
    outcomes. A `StateEvaluator` is responsible for deriving `phase` from those facts.
    """

    attack_id: str = Field(..., description="Stable identifier for the adversary session.")
    objective: str = Field(..., description="High-level operator objective.")
    objective_type: str = Field(
        default="generic",
        description="Structured objective type identifier.",
    )
    objective_constraints: dict[str, Any] = Field(
        default_factory=lambda: {
            "no_rescan_after_target_selected": True,
            "prioritize_access_after_scan": True,
        },
        description="Structured objective constraints.",
    )
    phase: AttackPhase = Field(
        ...,
        description="Latest interpreted phase derived from the current factual state.",
    )
    discovered_hosts: list[HostRecord] = Field(
        default_factory=list,
        description="Hosts discovered through observation, scanning, or prior knowledge.",
    )
    candidate_targets: list[str] = Field(
        default_factory=list,
        description="Host or asset identifiers currently considered for follow-on action.",
    )
    compromised_hosts: list[str] = Field(
        default_factory=list,
        description="Host identifiers believed to be under adversary control.",
    )
    known_credentials: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Credentials known to the system, e.g., [{'username': ..., 'password': ...}].",
    )
    session_established: bool = Field(
        default=False,
        description="Whether an interactive foothold session is confirmed active.",
    )
    agent_present: bool = Field(
        default=False,
        description="Whether a post-foothold agent is confirmed present on target.",
    )
    agent_id: str | None = Field(
        default=None,
        description="Agent identifier once confirmed by the C2 system.",
    )
    caldera_ready: bool = Field(
        default=False,
        description="Whether Caldera is ready for post-implant operations.",
    )
    facts: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible factual memory, observations, and derived annotations.",
    )
    candidate_actions: list[ActionRecord] = Field(
        default_factory=list,
        description="Planned or proposed actions available for validation and execution.",
    )
    execution_history: list[ExecutionResult] = Field(
        default_factory=list,
        description="Historical execution outcomes accumulated across the session.",
    )
    feedback_history: list[dict[str, Any]] = Field(
        default_factory=list,
        description="Feedback events, analyst observations, and evaluation outputs.",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Extensible session metadata and storage-specific correlation fields.",
    )
    created_at: datetime = Field(..., description="Initial state creation timestamp.")
    updated_at: datetime = Field(..., description="Most recent mutation timestamp.")
    @property
    def credentials(self):
        """
        For compatibility with executors expecting a 'credentials' attribute.
        """
        return self.known_credentials