from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from core.types import ExecutionResult, NextStepDecision, ReflectionSummary
from state.models import AttackState


@dataclass(slots=True)
class ReflectorSettings:
    max_list_items: int = 6


class SimpleReflector:
    """Generate a reflection summary from execution outcomes."""

    reflector_name = "simple-reflector"

    def __init__(self, settings: ReflectorSettings | None = None) -> None:
        self._settings = settings or ReflectorSettings()

    async def reflect(
        self,
        state: AttackState,
        decision: NextStepDecision,
        results: Sequence[ExecutionResult],
        feedback_event: Mapping[str, object] | None = None,
    ) -> ReflectionSummary:
        succeeded: list[str] = []
        failed: list[str] = []
        newly_confirmed: list[str] = []
        unresolved: list[str] = []
        avoid_repeating: list[str] = []

        for result in results:
            status = str(result.status).lower()
            summary = result.summary
            if status in {"success", "ok", "completed"}:
                succeeded.append(summary)
            elif status:
                failed.append(summary)
                avoid_repeating.append(decision.recommended_action_family)

            for key, value in (result.observations or {}).items():
                if value is None:
                    continue
                newly_confirmed.append(f"{key}={value}")

        if decision.missing_information:
            unresolved.extend(decision.missing_information)

        rationale = "Derived from execution results and decision context."
        what_attempted = decision.recommended_action_family
        if decision.target_host_id:
            what_attempted = f"{what_attempted} on {decision.target_host_id}"

        recommended_next = []
        if decision.expected_evidence:
            recommended_next.append("confirm_expected_evidence")

        return ReflectionSummary(
            what_was_attempted=what_attempted,
            what_succeeded=self._cap_list(succeeded),
            what_failed=self._cap_list(failed),
            newly_confirmed_facts=self._cap_list(newly_confirmed),
            unresolved_questions=self._cap_list(unresolved),
            recommended_next_focus=self._cap_list(recommended_next),
            avoid_repeating=self._cap_list(avoid_repeating),
            rationale=rationale,
        )

    def _cap_list(self, items: list[str]) -> list[str]:
        return items[: self._settings.max_list_items]
