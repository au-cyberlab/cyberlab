from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from state.models import AttackPhase, AttackState
from .types import (
    ActionRecord,
    ExecutionResult,
    NextStepDecision,
    PlannerOutput,
    PlannerReadyContext,
    ReflectionSummary,
)


class LLMProvider(Protocol):

    provider_name: str

    async def generate(
        self,
        prompt: str,
        context: Mapping[str, Any],
    ) -> str:
        ...


class Executor(Protocol):

    executor_name: str

    async def execute(
        self,
        actions: Sequence[ActionRecord],
        state: AttackState,
    ) -> list[ExecutionResult]:
        ...


class StateStore(Protocol):

    store_name: str

    async def load(self, attack_id: str) -> AttackState | None:
        ...

    async def save(self, state: AttackState) -> None:
        ...


class StateEvaluator(Protocol):

    evaluator_name: str

    async def evaluate(self, state: AttackState) -> AttackPhase:
        ...


class Planner(Protocol):

    planner_name: str

    async def decide_with_context(
        self,
        state: AttackState,
        phase: AttackPhase,
        planner_context: PlannerReadyContext,
    ) -> NextStepDecision:
        ...

    async def plan_from_decision(
        self,
        state: AttackState,
        phase: AttackPhase,
        decision: NextStepDecision,
        planner_context: PlannerReadyContext | None = None,
    ) -> PlannerOutput:
        ...


class ContextBuilder(Protocol):

    builder_name: str

    async def build(
        self,
        state: AttackState,
        phase: AttackPhase,
        recent_reflection: ReflectionSummary | None = None,
    ) -> PlannerReadyContext:
        ...


class Reflector(Protocol):

    reflector_name: str

    async def reflect(
        self,
        state: AttackState,
        decision: NextStepDecision,
        results: Sequence[ExecutionResult],
        feedback_event: Mapping[str, Any] | None = None,
    ) -> ReflectionSummary:
        ...