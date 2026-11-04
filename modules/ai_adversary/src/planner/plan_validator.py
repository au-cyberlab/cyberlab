from __future__ import annotations


from core.types import ActionRecord, PlannerOutput
from state.models import AttackState
from core.constants.actions import ActionFamily


class PlanValidator:
    """
    Validation rules:
    - Reject empty action lists.
    - Reject actions with unknown action types.
    - Allow only predefined safe abstract action families.
    """

    validator_name = "simple-plan-validator"

    # Only allow canonical ActionFamily constants
    _SAFE_ACTIONS = frozenset(
        {
            ActionFamily.SCAN_ENVIRONMENT,
            ActionFamily.BRUTEFORCE_LOGIN,
            ActionFamily.SELECT_TARGET,
            ActionFamily.NEED_MORE_EVIDENCE,
            ActionFamily.WAIT_FOR_CALDERA_AGENT,
            ActionFamily.CHECK_CALDERA_AGENT,
            ActionFamily.DEPLOY_CALDERA_AGENT,
            ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY,
            ActionFamily.LAUNCH_CALDERA_OPERATION,
            ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
        }
    )

    async def validate(
        self,
        plan: PlannerOutput,
        state: AttackState | None = None,
    ) -> list[ActionRecord]:
        """Return validated actions or an empty list when validation fails."""

        if not plan.candidate_actions:
            return []

        if plan.decision.recommended_action_family not in self._SAFE_ACTIONS:
            return []

        validated: list[ActionRecord] = []
        for action in plan.candidate_actions:
            if action.action_family not in self._SAFE_ACTIONS:
                return []
            validated.append(action)

        return validated