from __future__ import annotations

from dataclasses import dataclass

from core.types import PlannerReadyContext, ReflectionSummary
from state.models import AttackPhase, AttackState


@dataclass(slots=True)
class ContextBuilderSettings:
    max_list_items: int = 6


class SimpleContextBuilder:
    """Build planner context from current state and reflection only."""

    builder_name = "simple-context-builder"

    def __init__(self, settings: ContextBuilderSettings | None = None) -> None:
        self._settings = settings or ContextBuilderSettings()

    async def build(
        self,
        state: AttackState,
        phase: AttackPhase,
        recent_reflection: ReflectionSummary | None = None,
    ) -> PlannerReadyContext:
        missing_information: list[str] = []
        if recent_reflection is not None:
            missing_information.extend(recent_reflection.unresolved_questions)

        return PlannerReadyContext(
            situation_summary=self._situation_summary(state, phase, recent_reflection),
            confirmed_environment_facts=self._confirmed_facts(state),
            strategy_hints=self._strategy_hints(state, phase, recent_reflection),
            constraints=self._constraints_from_state(state),
            missing_information=self._dedupe_list(missing_information),
            supporting_evidence=[],
        )

    def _situation_summary(
        self,
        state: AttackState,
        phase: AttackPhase,
        reflection: ReflectionSummary | None,
    ) -> str:
        summary = [
            f"phase={phase.value}",
            f"objective={state.objective}",
        ]
        if state.candidate_targets:
            summary.append(f"candidate_targets={', '.join(state.candidate_targets)}")
        selected_target = state.facts.get("selected_target")
        if selected_target:
            summary.append(f"selected_target={selected_target}")
        if reflection is not None and reflection.what_was_attempted:
            summary.append(f"last_attempt={reflection.what_was_attempted}")
        return " | ".join(summary)

    def _confirmed_facts(self, state: AttackState) -> list[str]:
        facts = []
        for key in (
            "subnet",
            "environment_scanned_confirmed",
            "candidate_hosts",
            "selected_target",
            "session_established_confirmed",
            "objective_achieved",
        ):
            if key in state.facts:
                facts.append(f"{key}={state.facts.get(key)}")
        return facts

    def _constraints_from_state(self, state: AttackState) -> list[str]:
        constraints: list[str] = []
        for key in ("scan_scope", "artifacts_directory", "target_selection_mode"):
            value = state.facts.get(key)
            if value:
                constraints.append(f"{key}={value}")
        return constraints

    def _strategy_hints(
        self,
        state: AttackState,
        phase: AttackPhase,
        reflection: ReflectionSummary | None,
    ) -> list[str]:
        hints: list[str] = []
        if reflection is not None:
            hints.extend(reflection.recommended_next_focus)
            hints.extend(reflection.avoid_repeating)
        if phase.value in {"no_access", "foothold"} and state.facts.get("caldera_enabled"):
            hints.append("caldera optional; only if agent is available")
        return self._dedupe_list(hints)

    @staticmethod
    def _dedupe_list(items: list[str]) -> list[str]:
        seen: set[str] = set()
        output: list[str] = []
        for item in items[:]:
            normalized = str(item).strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            output.append(normalized)
        return output
