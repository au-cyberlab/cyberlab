from __future__ import annotations

import logging

from core.interfaces import StateEvaluator
from .models import AttackPhase, AttackState
from core.constants.facts import FactKey

logger = logging.getLogger(__name__)


class SimpleStateEvaluator(StateEvaluator):
    """Deterministic, evidence-based evaluator for deriving AttackPhase."""

    evaluator_name = "simple-state-evaluator"


    async def evaluate(self, state: AttackState) -> AttackPhase:
        """Evaluate phase from confirmed facts without mutating state."""

        privilege_confirmed = self._is_privilege_confirmed(state)
        objective_achieved = self._is_objective_achieved(state)

        if objective_achieved:
            next_phase = AttackPhase.OBJECTIVE
        elif privilege_confirmed:
            next_phase = AttackPhase.PRIVILEGED
        elif self._has_confirmed_foothold(state):
            logger.debug("[PHASE] FOOTHOLD")
            next_phase = AttackPhase.FOOTHOLD
        else:
            tier_status = state.facts.get("tier_status")
            bruteforce_state = state.facts.get("bruteforce")
            if not isinstance(tier_status, dict) and isinstance(bruteforce_state, dict):
                tier_status = bruteforce_state.get("tier_status")

            scan_completed = bool(
                state.facts.get(FactKey.SCAN_COMPLETED)
                or state.facts.get(FactKey.ENVIRONMENT_SCANNED_CONFIRMED)
            )
            if tier_status:
                next_phase = AttackPhase.ACCESS_ATTEMPTED
            elif state.facts.get(FactKey.SELECTED_TARGET):
                next_phase = AttackPhase.TARGET_SELECTED
            elif state.facts.get(FactKey.CANDIDATE_HOSTS) or scan_completed:
                next_phase = AttackPhase.DISCOVERED
            else:
                next_phase = AttackPhase.NO_ACCESS

        current_phase = state.phase
        final_phase = self._enforce_monotonic_phase(current_phase, next_phase)
        if final_phase != current_phase:
            logger.info("[PHASE] transition %s -> %s", current_phase.value, final_phase.value)
        return final_phase

    @staticmethod
    def _enforce_monotonic_phase(current: AttackPhase, candidate: AttackPhase) -> AttackPhase:
        order = {
            AttackPhase.NO_ACCESS: 0,
            AttackPhase.DISCOVERED: 1,
            AttackPhase.TARGET_SELECTED: 2,
            AttackPhase.ACCESS_ATTEMPTED: 3,
            AttackPhase.FOOTHOLD: 4,
            AttackPhase.PRIVILEGED: 5,
            AttackPhase.LATERAL: 6,
            AttackPhase.OBJECTIVE: 7,
        }
        if order.get(candidate, 0) < order.get(current, 0):
            return current
        return candidate

    @staticmethod
    def _is_privilege_confirmed(state: AttackState) -> bool:
        return bool(state.facts.get(FactKey.PRIVILEGE_CONFIRMED, False))

    @staticmethod
    def _is_objective_achieved(state: AttackState) -> bool:
        return bool(state.facts.get(FactKey.OBJECTIVE_ACHIEVED, False))

    @staticmethod
    def _has_confirmed_foothold(state: AttackState) -> bool:
        return bool(
            state.facts.get(FactKey.SESSION_ESTABLISHED_CONFIRMED)
            or state.facts.get(FactKey.FOOTHOLD_ESTABLISHED)
            or state.facts.get(FactKey.FOOTHOLD_HOST)
            or state.facts.get("has_foothold")
            or state.session_established
        )