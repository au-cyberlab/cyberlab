from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from core.interfaces import LLMProvider, Planner
from core.types import (
    ActionRecord,
    NextStepDecision,
    PlannerOutput,
    PlannerReadyContext,
)

from state.models import AttackPhase, AttackState
from core.constants.actions import ActionFamily
from core.constants.facts import FactKey

logger = logging.getLogger(__name__)


class InvalidLLMDecision(RuntimeError):
    def __init__(self, message: str, *, action: str | None = None, reason: str = "invalid") -> None:
        super().__init__(message)
        self.action = action
        self.reason = reason


class SimplePlanner(Planner):
    """Unified planner with configurable LLM and guardrails."""

    planner_name = "simple-phase-planner"

    _APPROVED_ACTION_FAMILIES = frozenset(
        {
            ActionFamily.SELECT_TARGET,
            ActionFamily.BRUTEFORCE_LOGIN,
            ActionFamily.SCAN_ENVIRONMENT,
            ActionFamily.NEED_MORE_EVIDENCE,
            ActionFamily.WAIT_FOR_CALDERA_AGENT,
            ActionFamily.CHECK_CALDERA_AGENT,
            ActionFamily.DEPLOY_CALDERA_AGENT,
            ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY,
            ActionFamily.LAUNCH_CALDERA_OPERATION,
            ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
        }
    )

    def __init__(
        self,
        *,
        llm_provider: LLMProvider | None = None,
        prompts_dir: Path | None = None,
    ) -> None:
        if llm_provider is None:
            raise ValueError("LLM provider must be configured.")
        self._llm_provider = llm_provider
        self._prompts_dir = prompts_dir

    async def decide(
        self,
        state: AttackState,
        phase: AttackPhase,
    ) -> NextStepDecision:
        planner_context = self._minimal_context(state, phase)
        return await self.decide_with_context(state, phase, planner_context)

    async def plan(
        self,
        state: AttackState,
        phase: AttackPhase,
    ) -> PlannerOutput:
        planner_context = self._minimal_context(state, phase)
        decision = await self.decide_with_context(state, phase, planner_context)
        return await self.plan_from_decision(
            state,
            phase,
            decision,
            planner_context,
        )

    async def decide_with_context(
        self,
        state: AttackState,
        phase: AttackPhase,
        planner_context: PlannerReadyContext,
    ) -> NextStepDecision:
        logger.debug("[PLANNER] evaluated phase=%s", phase.value)
        allowed_actions = self._allowed_actions_for_phase(state, phase)
        forced_decision = self._apply_hard_constraints(state, phase, allowed_actions)
        if forced_decision is not None:
            return forced_decision

        logger.debug(
            "[PLANNER] allowed actions for phase %s: %s",
            phase.value,
            [str(action) for action in allowed_actions],
        )
        if not allowed_actions:
            return self._decision(
                phase,
                "kali",
                ActionFamily.NEED_MORE_EVIDENCE,
                state,
                "No legal actions for the current phase; request more evidence.",
                ["additional_confirmed_evidence"],
            )

        # if len(allowed_actions) == 1:
        #     print("[PLANNER] only one allowed action, skipping LLM")
        #     return self._decision_for_action(state, phase, allowed_actions[0])
        allowed_action_values = [str(action) for action in allowed_actions]
        for attempt in range(2):
            try:
                llm_decision = await self._llm_decision(
                    state,
                    phase,
                    planner_context,
                    allowed_actions,
                )
                return llm_decision
            except InvalidLLMDecision as exc:
                if exc.reason == "invalid_action":
                    action = exc.action or "<unknown>"
                    logger.warning(
                        "[LLM] invalid action %s allowed=%s",
                        action,
                        allowed_action_values,
                    )
                else:
                    logger.warning("[LLM] invalid decision: %s", exc)
            except Exception as exc:
                logger.warning("[LLM] decision failed: %s", exc)

            if attempt == 0:
                continue

        return self._decision_for_action(state, phase, allowed_actions[0])

    async def plan_from_decision(
        self,
        state: AttackState,
        phase: AttackPhase,
        decision: NextStepDecision,
        planner_context: PlannerReadyContext | None = None,
    ) -> PlannerOutput:

        action = ActionRecord(
            action_id=str(uuid4()),
            action_family=decision.recommended_action_family,
            title=decision.recommended_action_family,
            description=decision.why,
            target_host_id=decision.target_host_id,
            parameters=decision.parameters or {},
            metadata={
                "planner": self.planner_name,
                "safe_abstract_action": True,
                "recommended_executor": decision.recommended_executor,
                "expected_evidence": decision.expected_evidence,
            },
        )

        metadata = {
            "planner": self.planner_name,
            "strategy": "unified-structured",
            "llm_enabled": True,
            "rag_enabled": False,
        }
        if planner_context is not None:
            metadata["planner_context_summary"] = planner_context.situation_summary
            metadata["planner_missing_information"] = planner_context.missing_information

        return PlannerOutput(
            plan_id=str(uuid4()),
            attack_id=state.attack_id,
            phase=phase.value,
            action_family=decision.recommended_action_family,
            rationale=decision.why,
            candidate_actions=[action],
            decision=decision,
            metadata=metadata,
        )

    def _apply_hard_constraints(
        self,
        state: AttackState,
        phase: AttackPhase,
        allowed_actions: list[ActionFamily],
    ) -> NextStepDecision | None:
        if self._has_foothold_evidence(state) or self._is_session_established(state):
            if ActionFamily.BRUTEFORCE_LOGIN in allowed_actions:
                logger.debug("[PLANNER] Foothold evidence present; removing bruteforce from allowed actions")
                allowed_actions.remove(ActionFamily.BRUTEFORCE_LOGIN)

        if ActionFamily.BRUTEFORCE_LOGIN in allowed_actions and self._is_tier_exhausted(state, 2):
            logger.debug("[PLANNER] tier2 exhausted; requesting more evidence")
            return self._decision(
                phase,
                "kali",
                ActionFamily.NEED_MORE_EVIDENCE,
                state,
                "Tier 2 exhausted; request more evidence.",
                ["additional_confirmed_evidence"],
            )

        if (
            ActionFamily.BRUTEFORCE_LOGIN in allowed_actions
            and self._is_tier_exhausted(state, 1)
            and not self._is_session_established(state)
        ):
            target_host_id = self._resolve_target_host_id(state)
            parameters = {}
            if target_host_id:
                parameters = self._get_bruteforce_parameters_for_tier(state, 2, target_host_id)
            logger.debug("[PLANNER] forcing tier2 bruteforce due to tier1 exhaustion")
            return self._decision(
                phase,
                "kali",
                ActionFamily.BRUTEFORCE_LOGIN,
                state,
                "Tier 1 exhausted; force Tier 2 brute force attempt.",
                ["session_established", "valid_credential"],
                target_host_id=target_host_id,
                parameters=parameters,
            )

        return None

    def _allowed_actions_for_phase(
        self,
        state: AttackState,
        phase: AttackPhase,
    ) -> list[ActionFamily]:
        if phase == AttackPhase.NO_ACCESS:
            scan_completed = self._scan_completed(state)
            env_scanned = state.facts.get(FactKey.ENVIRONMENT_SCANNED_CONFIRMED) is True
            has_candidates = self._has_candidate_hosts(state)
            if not scan_completed and not env_scanned and not has_candidates:
                return [ActionFamily.SCAN_ENVIRONMENT]
            logger.debug("[PLANNER] bootstrap scan already completed; scan_environment not allowed")
            return []

        if phase == AttackPhase.DISCOVERED:
            selected_target = state.selected_target if hasattr(state, "selected_target") else None
            if not selected_target and not state.facts.get("selected_target"):
                return [ActionFamily.SELECT_TARGET]
            return [ActionFamily.BRUTEFORCE_LOGIN]

        if phase == AttackPhase.TARGET_SELECTED:
            return [ActionFamily.BRUTEFORCE_LOGIN]

        if phase == AttackPhase.ACCESS_ATTEMPTED:
            return [ActionFamily.BRUTEFORCE_LOGIN]

        if phase == AttackPhase.FOOTHOLD:
            agent_stale = state.facts.get("caldera_agent_stale") is True
            if agent_stale:
                if self._caldera_deploy_attempted(state):
                    return [ActionFamily.WAIT_FOR_CALDERA_AGENT]
                return [ActionFamily.DEPLOY_CALDERA_AGENT]

            if state.facts.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED) is not True:
                if self._caldera_deploy_attempted(state):
                    return [ActionFamily.WAIT_FOR_CALDERA_AGENT]
                return [ActionFamily.DEPLOY_CALDERA_AGENT]

            if (
                state.facts.get("caldera_operation_id")
                and state.facts.get("objective_achieved") is not True
                and state.facts.get(FactKey.OBJECTIVE_ACHIEVED) is not True
                and state.facts.get("caldera_operation_failed") is not True
            ):
                return [ActionFamily.PARSE_CALDERA_OPERATION_RESULT]
            if not state.facts.get("caldera_agent_paw"):
                return [ActionFamily.CHECK_CALDERA_AGENT]
            if not self._runtime_adversary_ready(state):
                return [ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY]
            if not state.facts.get("caldera_operation_id"):
                return [ActionFamily.LAUNCH_CALDERA_OPERATION]
            return [ActionFamily.PARSE_CALDERA_OPERATION_RESULT]

        return []

    def _decision_for_action(
        self,
        state: AttackState,
        phase: AttackPhase,
        action_family: ActionFamily,
    ) -> NextStepDecision:
        if action_family == ActionFamily.SCAN_ENVIRONMENT:
            return self._decision(
                phase,
                "kali",
                ActionFamily.SCAN_ENVIRONMENT,
                state,
                "No access yet; scan environment.",
                [FactKey.CANDIDATE_HOSTS, FactKey.ENVIRONMENT_SCANNED_CONFIRMED],
            )

        if action_family == ActionFamily.SELECT_TARGET:
            return self._decision(
                phase,
                "kali",
                ActionFamily.SELECT_TARGET,
                state,
                "Hosts discovered; select a target.",
                [FactKey.SELECTED_TARGET, FactKey.TARGET_SELECTED_CONFIRMED],
                target_host_id=self._select_target(state),
            )

        if action_family == ActionFamily.BRUTEFORCE_LOGIN:
            tier = 1
            if phase == AttackPhase.ACCESS_ATTEMPTED and self._is_tier_exhausted(state, 1):
                tier = 2
                logger.debug("[PLANNER] forcing tier2 bruteforce due to tier1 exhaustion")
            return self._bruteforce_decision(state, phase, tier=tier)

        if action_family == ActionFamily.PARSE_CALDERA_OPERATION_RESULT:
            target_host_id = self._resolve_target_host_id(state)
            operation_id = state.facts.get("caldera_operation_id")
            verification_path = state.facts.get("verification_path", "/tmp/test/demo")
            return NextStepDecision(
                phase=phase.value or str(phase),
                recommended_executor="caldera",
                recommended_action_family=ActionFamily.PARSE_CALDERA_OPERATION_RESULT.value,
                target_host_id=target_host_id,
                parameters={
                    "caldera_operation_id": operation_id,
                    "verification_path": verification_path,
                    "objective": state.objective,
                    "attack_id": state.attack_id,
                },
                why=(
                    "A Caldera operation already exists; parse and verify the result "
                    "instead of launching a new operation."
                ),
                expected_evidence=["operation_links_collected", "objective_verified"],
                missing_information=[],
            )

        if action_family in {
            ActionFamily.CHECK_CALDERA_AGENT,
            ActionFamily.DEPLOY_CALDERA_AGENT,
            ActionFamily.WAIT_FOR_CALDERA_AGENT,
            ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY,
            ActionFamily.LAUNCH_CALDERA_OPERATION,
            ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
        }:
            return self._foothold_caldera_decision(state, phase)

        return self._decision(
            phase,
            "kali",
            ActionFamily.NEED_MORE_EVIDENCE,
            state,
            "No deterministic action available; request more evidence.",
            ["additional_confirmed_evidence"],
        )

    def _merge_llm_decision(
        self,
        base_decision: NextStepDecision,
        llm_decision: NextStepDecision,
        phase: AttackPhase,
        state: AttackState,
    ) -> NextStepDecision:
        if (
            (self._has_foothold_evidence(state) or self._is_session_established(state))
            and base_decision.recommended_action_family != ActionFamily.BRUTEFORCE_LOGIN
            and llm_decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN
        ):
            logger.debug("[PLANNER] Ignoring LLM bruteforce suggestion because foothold already exists")
            return base_decision
        if llm_decision.recommended_action_family != base_decision.recommended_action_family:
            logger.debug(
                "[PLANNER] LLM action family overridden llm=%s forced=%s",
                llm_decision.recommended_action_family,
                base_decision.recommended_action_family,
            )
            return base_decision

        merged_params = dict(base_decision.parameters or {})
        for key, value in (llm_decision.parameters or {}).items():
            if key not in merged_params:
                merged_params[key] = value

        target_host_id = base_decision.target_host_id or llm_decision.target_host_id
        if base_decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN:
            target_host_id = base_decision.target_host_id or self._resolve_target_host_id(state)

        return base_decision.model_copy(
            update={
                "phase": phase.value,
                "target_host_id": target_host_id,
                "parameters": merged_params,
            }
        )

    def _foothold_caldera_decision(
        self,
        state: AttackState,
        phase: AttackPhase,
    ) -> NextStepDecision:
        if state.facts.get("caldera_agent_stale") is True:
            if not self._caldera_deploy_attempted(state):
                logger.debug("[PLANNER] Caldera agent stale; scheduling deploy")
                logger.info("[PLANNER][CALDERA] guard=deploy_stale_agent")
                return self._decision(
                    phase,
                    "caldera",
                    ActionFamily.DEPLOY_CALDERA_AGENT,
                    state,
                    "Caldera agent stale; redeploy Caldera agent.",
                    ["caldera_agent_deploy_attempted"],
                    parameters=self._caldera_deploy_parameters(state, self._resolve_target_host_id(state)),
                )
            logger.debug("[PLANNER] Caldera agent stale; waiting for new agent")
            logger.info("[PLANNER][CALDERA] guard=wait_for_agent_stale")
            group = state.facts.get("caldera_agent_group") or state.facts.get("caldera_group", "red")
            return self._decision(
                phase,
                "caldera",
                ActionFamily.WAIT_FOR_CALDERA_AGENT,
                state,
                "Waiting for Caldera agent to report in.",
                ["caldera_agent_available"],
                parameters={
                    "host": self._resolve_target_host_id(state),
                    "group": group,
                    "platform": state.facts.get("caldera_platform", "linux"),
                },
            )

        if state.facts.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED) is not True:
            if not self._caldera_deploy_attempted(state):
                logger.debug("[PLANNER] Caldera agent not confirmed; scheduling deploy")
                logger.info("[PLANNER][CALDERA] guard=deploy_agent_not_confirmed")
                return self._decision(
                    phase,
                    "caldera",
                    ActionFamily.DEPLOY_CALDERA_AGENT,
                    state,
                    "Caldera agent not confirmed; deploy Caldera agent.",
                    ["caldera_agent_deploy_attempted"],
                    parameters=self._caldera_deploy_parameters(state, self._resolve_target_host_id(state)),
                )
            logger.debug("[PLANNER] Caldera agent not confirmed; waiting")
            logger.info("[PLANNER][CALDERA] guard=wait_for_agent_not_confirmed")
            group = state.facts.get("caldera_agent_group") or state.facts.get("caldera_group", "red")
            return self._decision(
                phase,
                "caldera",
                ActionFamily.WAIT_FOR_CALDERA_AGENT,
                state,
                "Waiting for Caldera agent to report in.",
                ["caldera_agent_available"],
                parameters={
                    "host": self._resolve_target_host_id(state),
                    "group": group,
                    "platform": state.facts.get("caldera_platform", "linux"),
                },
            )

        if (
            state.facts.get("caldera_operation_id")
            and state.facts.get("objective_achieved") is not True
            and state.facts.get(FactKey.OBJECTIVE_ACHIEVED) is not True
            and state.facts.get("caldera_operation_failed") is not True
        ):
            return self._decision_for_action(
                state,
                phase,
                ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
            )
        if (
            state.facts.get("caldera_operation_started") is True
            and state.facts.get("caldera_operation_running") is True
            and not state.facts.get(FactKey.OBJECTIVE_ACHIEVED)
            and state.facts.get("caldera_operation_failed") is not True
        ):
            return self._decision(
                phase,
                "caldera",
                ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
                state,
                "Caldera operation started; parse results for objective completion.",
                [FactKey.OBJECTIVE_ACHIEVED, "caldera_operation_failed"],
                parameters={
                    "operation_id": state.facts.get("caldera_operation_id"),
                    "verification_path": "/tmp/test/demo",
                    "verify_ability_id": state.facts.get("caldera_verify_ability_id"),
                },
            )

        if state.facts.get(FactKey.OBJECTIVE_ACHIEVED) is True:
            return self._decision(
                phase,
                "caldera",
                ActionFamily.NEED_MORE_EVIDENCE,
                state,
                "Objective achieved; no further foothold actions required.",
                [FactKey.OBJECTIVE_ACHIEVED],
            )

        agent_confirmed = state.facts.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED) is True
        if agent_confirmed:
            logger.debug("[PLANNER] Caldera agent confirmed; continuing operation path")

        if self._is_caldera_agent_missing(state):
            if not self._caldera_deploy_attempted(state):
                logger.debug("[PLANNER] Caldera agent missing; scheduling deploy")
                logger.info("[PLANNER][CALDERA] guard=deploy_agent")
                return self._decision(
                    phase,
                    "caldera",
                    ActionFamily.DEPLOY_CALDERA_AGENT,
                    state,
                    "Caldera agent missing; deploy Caldera agent.",
                    ["caldera_agent_deploy_attempted"],
                    parameters=self._caldera_deploy_parameters(state, self._resolve_target_host_id(state)),
                )
            logger.debug("[PLANNER] Caldera agent deploy already attempted; waiting for callback")
            logger.info("[PLANNER][CALDERA] guard=wait_for_agent")
            group = state.facts.get("caldera_agent_group") or state.facts.get("caldera_group", "red")
            expected_paw = state.facts.get("expected_caldera_agent_paw")
            return self._decision(
                phase,
                "caldera",
                ActionFamily.WAIT_FOR_CALDERA_AGENT,
                state,
                "Caldera deploy attempted; waiting for agent to appear.",
                ["caldera_agent_available"],
                parameters={
                    "host": self._resolve_target_host_id(state),
                    "group": group,
                    "platform": state.facts.get("caldera_platform", "linux"),
                    "caldera_agent_paw": expected_paw,
                },
            )

        if state.facts.get("caldera_agent_available") is True and not state.facts.get("caldera_agent_paw"):
            logger.debug("[PLANNER] Caldera agent available without paw; re-checking agent")
            logger.info("[PLANNER][CALDERA] guard=check_agent_missing_paw")
            expected_paw = state.facts.get("expected_caldera_agent_paw")
            return self._decision(
                phase,
                "caldera",
                ActionFamily.CHECK_CALDERA_AGENT,
                state,
                "Caldera agent available but missing paw; re-check agent.",
                ["caldera_agent_paw"],
                parameters={
                    "host": state.facts.get(FactKey.FOOTHOLD_HOST) or self._resolve_target_host_id(state),
                    "group": state.facts.get("caldera_group", "red"),
                    "platform": state.facts.get("caldera_platform", "linux"),
                    "caldera_agent_paw": expected_paw,
                },
            )

        if (
            self._runtime_adversary_ready(state)
            and state.facts.get("caldera_agent_paw")
            and state.facts.get("caldera_agent_available") is True
            and (
                state.facts.get("caldera_operation_started") is not True
                or state.facts.get("caldera_operation_failed") is True
            )
        ):
            logger.info("[PLANNER][CALDERA] guard=launch_operation")
            logger.debug("[PLANNER] runtime adversary ready; launching operation")
            adversary_id = state.facts.get(FactKey.CALDERA_ADVERSARY_ID) or state.facts.get("caldera_adversary_id")
            agent_paw = state.facts.get("caldera_agent_paw")
            if not agent_paw:
                return self._decision(
                    phase,
                    "caldera",
                    ActionFamily.NEED_MORE_EVIDENCE,
                    state,
                    "missing caldera_agent_paw",
                    ["caldera_agent_paw"],
                )
            if not adversary_id:
                return self._decision(
                    phase,
                    "caldera",
                    ActionFamily.NEED_MORE_EVIDENCE,
                    state,
                    "missing caldera_adversary_id",
                    ["caldera_adversary_id"],
                )
            parameters = {
                "caldera_adversary_id": adversary_id,
                "caldera_agent_paw": agent_paw,
                "attack_id": state.attack_id,
                "objective": state.objective,
                "verification_path": "/tmp/test/demo",
            }
            return self._decision(
                phase,
                "caldera",
                ActionFamily.LAUNCH_CALDERA_OPERATION,
                state,
                "Caldera adversary ready; launching Caldera operation.",
                ["operation_requested"],
                parameters=parameters,
            )

        if (
            state.facts.get("caldera_agent_available") is True
            and state.facts.get("caldera_agent_paw")
            and not self._runtime_adversary_ready(state)
        ):
            logger.info("[PLANNER][CALDERA] guard=create_or_reuse_adversary")
            logger.debug("[PLANNER] runtime adversary not ready; creating/updating custom adversary")
            return self._decision(
                phase,
                "caldera",
                ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY,
                state,
                "Caldera agent available; create or reuse custom adversary.",
                ["caldera_adversary_id"],
                parameters={
                    "objective": state.objective,
                    "attack_id": state.attack_id,
                    "verification_path": "/tmp/test/demo",
                },
            )

        if state.facts.get("caldera_agent_available") is True and not state.facts.get("caldera_agent_paw"):
            logger.debug("[PLANNER] FOOTHOLD selecting CHECK_CALDERA_AGENT")
            logger.info("[PLANNER][CALDERA] guard=check_agent")
            expected_paw = state.facts.get("expected_caldera_agent_paw")
            return self._decision(
                phase,
                "caldera",
                ActionFamily.CHECK_CALDERA_AGENT,
                state,
                "Foothold confirmed; check for Caldera agent.",
                ["caldera_agent_available"],
                parameters={
                    "host": state.facts.get(FactKey.FOOTHOLD_HOST) or self._resolve_target_host_id(state),
                    "group": state.facts.get("caldera_group", "red"),
                    "platform": state.facts.get("caldera_platform", "linux"),
                    "caldera_agent_paw": expected_paw,
                },
            )

        logger.debug("[PLANNER] FOOTHOLD waiting for Caldera agent")
        logger.info("[PLANNER][CALDERA] guard=wait_for_agent")
        group = state.facts.get("caldera_agent_group") or state.facts.get("caldera_group", "red")
        expected_paw = state.facts.get("expected_caldera_agent_paw")
        return self._decision(
            phase,
            "caldera",
            ActionFamily.WAIT_FOR_CALDERA_AGENT,
            state,
            "Waiting for Caldera agent to report in.",
            ["caldera_agent_available"],
            parameters={
                "host": self._resolve_target_host_id(state),
                "group": group,
                "platform": state.facts.get("caldera_platform", "linux"),
                "caldera_agent_paw": expected_paw,
            },
        )

    @staticmethod
    def _runtime_adversary_ready(state: AttackState) -> bool:
        adversary_created = state.facts.get(FactKey.CALDERA_ADVERSARY_CREATED) is True
        chain_generated = state.facts.get(FactKey.ABILITY_CHAIN_GENERATED) is True
        ability_ids = state.facts.get(FactKey.CALDERA_ABILITY_IDS) or state.facts.get("caldera_ability_ids")
        adversary_id = state.facts.get(FactKey.CALDERA_ADVERSARY_ID) or state.facts.get("caldera_adversary_id")
        return (
            adversary_created
            and chain_generated
            and isinstance(ability_ids, list)
            and bool(ability_ids)
            and bool(adversary_id)
        )

    async def _llm_decision(
        self,
        state: AttackState,
        phase: AttackPhase,
        planner_context: PlannerReadyContext,
        allowed_actions: Sequence[ActionFamily],
    ) -> NextStepDecision | None:
        if self._llm_provider is None:
            raise RuntimeError("LLM provider not configured.")

        base_prompt = self._load_prompt("planner.txt")
        allowed_action_values = [str(action) for action in allowed_actions]
        constraint_block = (
            "\n\nCurrent evaluated phase: "
            f"{phase.value}\n"
            "Allowed action families for this phase:\n"
            + "\n".join(f"- {action}" for action in allowed_action_values)
            + "\nRules:\n"
            "- Choose exactly one action family from the allowed list above.\n"
            "- You must choose recommended_action_family from allowed_actions only.\n"
            "- If allowed_actions contains exactly one item, return exactly that item.\n"
            "- Do not choose future-stage actions before guards allow them.\n"
            "- Do not invent a new action family.\n"
            "- Do not choose any action outside the allowed list.\n"
            "- Keep the phase equal to the current evaluated phase.\n"
            "- Do not skip ahead to later phases.\n"
            "- Use only the current state and evidence.\n"
            "- Bootstrap scan has already been completed when candidate_hosts, scan_completed, or environment_scanned_confirmed are present.\n"
            "- Do not choose scan_environment again unless there are no scan results at all."
        )
        prompt = f"{base_prompt}{constraint_block}"
        planner_state = self._build_planner_state_summary(state, phase, planner_context)
        logger.debug(
            "[DEBUG][PLANNER LLM INPUT] phase=%s planner_context=%s prompt=%s prompt_repr=%r planner_state=%s",
            phase.value,
            planner_context.model_dump(),
            prompt,
            prompt,
            planner_state,
        )
        try:
            llm_context = {
                "phase": phase.value,
                "facts": state.facts,
                "target_host_id": state.candidate_targets[0] if state.candidate_targets else None,
                "planner_context": planner_context.model_dump(),
                "planner_state": planner_state,
                "allowed_action_families": allowed_action_values,
            }
            logger.debug("[DEBUG][PLANNER LLM INPUT] llm_context=%s", llm_context)
            response = await self._llm_provider.generate(
                prompt=prompt,
                context=llm_context,
            )
        except Exception as exc:
            raise RuntimeError(f"LLM decision generation failed: {exc}")

        logger.debug(
            "[DEBUG][PLANNER LLM RAW RESPONSE] response=%s response_repr=%r",
            response,
            response,
        )

        logger.debug("[LLM_DECISION_RAW] %s", response)

        payload: dict[str, object] | None = None
        try:
            logger.debug("[DEBUG][PLANNER JSON PARSE INPUT] response=%s", response)
            payload = json.loads(response)
            if isinstance(payload, dict):
                raw_phase_value = payload.get("phase")
                phase_value = payload.get("phase")
                if isinstance(phase_value, str):
                    normalized = phase_value.strip().lower()
                    phase_map = {
                        "no_access": AttackPhase.NO_ACCESS.value,
                        "discovered": AttackPhase.DISCOVERED.value,
                        "target_selected": AttackPhase.TARGET_SELECTED.value,
                        "access_attempted": AttackPhase.ACCESS_ATTEMPTED.value,
                        "foothold": AttackPhase.FOOTHOLD.value,
                        "privileged": AttackPhase.PRIVILEGED.value,
                        "lateral": AttackPhase.LATERAL.value,
                        "objective": AttackPhase.OBJECTIVE.value,
                    }
                    if normalized in phase_map:
                        payload["phase"] = phase_map[normalized]
                normalized_phase = payload.get("phase")
                if raw_phase_value and normalized_phase != phase.value:
                    logger.debug(
                        "[LLM] phase mismatch %s -> %s overwritten to %s",
                        phase.value,
                        normalized_phase,
                        phase.value,
                    )
                payload["phase"] = phase.value
                rationale = payload.get("rationale")
                if rationale is not None and payload.get("why") is None:
                    payload["why"] = rationale
                if payload.get("missing_information") is None:
                    payload["missing_information"] = []
            decision = NextStepDecision.model_validate(payload)
        except (json.JSONDecodeError, ValueError) as exc:
            logger.debug(
                "[DEBUG][PLANNER JSON PARSE INPUT] parse_error=%s response_repr=%r",
                exc,
                response,
            )
            logger.warning(
                "[LLM_DECISION_PARSE_FAILED] error=%s response=%r",
                exc,
                response,
            )
            action_value = None
            if isinstance(payload, dict):
                action_value = payload.get("recommended_action_family")
            raise InvalidLLMDecision(
                "Invalid LLM decision payload",
                action=str(action_value) if action_value else None,
                reason="parse_error",
            ) from exc

        if decision.recommended_action_family not in self._APPROVED_ACTION_FAMILIES:
            raise InvalidLLMDecision(
                "LLM chose unapproved action family",
                action=str(decision.recommended_action_family),
                reason="invalid_action",
            )

        if decision.recommended_action_family not in allowed_actions:
            raise InvalidLLMDecision(
                "LLM chose action outside allowed actions",
                action=str(decision.recommended_action_family),
                reason="invalid_action",
            )

        if decision.recommended_executor not in {"kali", "caldera"}:
            raise RuntimeError(
                "LLM chose unsupported executor: "
                f"{decision.recommended_executor!r} (allowed: 'kali', 'caldera')"
            )

        if decision.recommended_action_family in {
            ActionFamily.WAIT_FOR_CALDERA_AGENT,
            ActionFamily.CHECK_CALDERA_AGENT,
            ActionFamily.DEPLOY_CALDERA_AGENT,
            ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY,
            ActionFamily.LAUNCH_CALDERA_OPERATION,
            ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
        } and decision.recommended_executor != "caldera":
            logger.debug(
                "[PLANNER] Caldera action requires caldera executor; overriding executor=%s",
                decision.recommended_executor,
            )
            decision.recommended_executor = "caldera"

        if (
            decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN
            and decision.recommended_executor != "kali"
        ):
            logger.debug(
                "[PLANNER] BRUTEFORCE_LOGIN requires kali executor; overriding executor=%s",
                decision.recommended_executor,
            )
            decision.recommended_executor = "kali"

        if decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN:
            if not decision.target_host_id:
                decision.target_host_id = self._resolve_target_host_id(state)

        if not self._validate_llm_decision(state, phase, decision):
            logger.debug("[LLM_DECISION_VALIDATION_FAILED] LLM decision failed validation")
            raise InvalidLLMDecision(
                "LLM decision failed validation",
                action=str(decision.recommended_action_family),
                reason="validation_failed",
            )

        if decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN:
            target_host_id = decision.target_host_id or self._resolve_target_host_id(state)
            if not target_host_id:
                raise RuntimeError("LLM decision missing target_host_id for BRUTEFORCE_LOGIN.")
            tier = self._get_current_tier(state)
            parameters = self._get_bruteforce_parameters_for_tier(state, tier, target_host_id)
            decision.target_host_id = target_host_id
            decision.parameters = parameters
            logger.debug("[PLANNER] selected action BRUTEFORCE_LOGIN tier=%s", tier)

        logger.debug("[LLM] constrained action choice: %s", decision.recommended_action_family)

        return decision

    def _load_prompt(self, prompt_name: str) -> str:
        if self._prompts_dir is None:
            return "Return structured safe decision JSON only."
        prompt_path = self._prompts_dir / prompt_name
        if not prompt_path.is_file():
            return "Return structured safe decision JSON only."
        return prompt_path.read_text(encoding="utf-8")

    @staticmethod
    def _decision(
        phase: AttackPhase,
        recommended_executor: str,
        action_family: ActionFamily,
        state: AttackState,
        why: str,
        expected_evidence: list[str],
        target_host_id: str | None = None,
        parameters: dict[str, object] | None = None,
    ) -> NextStepDecision:
        return NextStepDecision(
            phase=phase.value,
            recommended_executor=recommended_executor,
            recommended_action_family=action_family,
            target_host_id=target_host_id or (state.candidate_targets[0] if state.candidate_targets else None),
            parameters=parameters or {},
            why=why,
            expected_evidence=expected_evidence,
            missing_information=[],
        )

    def _scan_block_reason(self, state: AttackState) -> str | None:
        constraints = state.objective_constraints or {}
        no_rescan = constraints.get("no_rescan_after_target_selected", True)
        if no_rescan and state.facts.get(FactKey.TARGET_SELECTED_CONFIRMED, False):
            return "target already selected"
        if self._scan_completed(state) and self._has_candidate_hosts(state) and not self._scan_reset_requested(state):
            return "scan completed with existing candidates"
        return None

    @staticmethod
    def _has_candidate_hosts(state: AttackState) -> bool:
        return bool(state.facts.get(FactKey.CANDIDATE_HOSTS) or state.candidate_targets)

    @staticmethod
    def _scan_completed(state: AttackState) -> bool:
        return bool(
            state.facts.get(FactKey.SCAN_COMPLETED)
            or state.facts.get(FactKey.ENVIRONMENT_SCANNED_CONFIRMED)
            or state.facts.get("scan_completed")
        )

    @staticmethod
    def _scan_reset_requested(state: AttackState) -> bool:
        return bool(
            state.facts.get("scan_reset_requested")
            or state.facts.get("scan_reset")
            or state.facts.get("force_rescan")
        )

    @staticmethod
    def _get_tier_status(state: AttackState) -> dict[str, object]:
        direct_status = state.facts.get("tier_status")
        if isinstance(direct_status, dict):
            return direct_status
        bruteforce_state = state.facts.get("bruteforce")
        if not isinstance(bruteforce_state, dict):
            return {}
        tier_status = bruteforce_state.get("tier_status")
        if isinstance(tier_status, dict):
            return tier_status
        return {}

    @staticmethod
    def _is_tier_exhausted(state: AttackState, tier: int) -> bool:
        tier_status = SimplePlanner._get_tier_status(state)
        tier_entry = tier_status.get(str(tier)) or tier_status.get(tier)
        return bool(isinstance(tier_entry, dict) and tier_entry.get("exhausted"))

    def _bruteforce_decision(
        self,
        state: AttackState,
        phase: AttackPhase,
        tier: int,
    ) -> NextStepDecision:
        target_host_id = self._resolve_target_host_id(state)
        if not target_host_id:
            return self._decision(
                phase,
                "kali",
                ActionFamily.NEED_MORE_EVIDENCE,
                state,
                "Missing target for brute force; request target selection.",
                [FactKey.SELECTED_TARGET, FactKey.TARGET_SELECTED_CONFIRMED],
            )
        parameters = self._get_bruteforce_parameters_for_tier(state, tier, target_host_id)
        return self._decision(
            phase,
            "kali",
            ActionFamily.BRUTEFORCE_LOGIN,
            state,
            f"Brute force SSH credentials using tier {tier}.",
            ["session_established", "valid_credential"],
            target_host_id=target_host_id,
            parameters=parameters,
        )

    @staticmethod
    def _is_session_established(state: AttackState) -> bool:
        return bool(
            state.facts.get(FactKey.SESSION_ESTABLISHED_CONFIRMED)
            or state.facts.get(FactKey.FOOTHOLD_ESTABLISHED)
            or state.facts.get(FactKey.FOOTHOLD_HOST)
            or state.facts.get("has_foothold")
        )

    @staticmethod
    def _has_foothold_evidence(state: AttackState) -> bool:
        return bool(
            state.facts.get(FactKey.SESSION_ESTABLISHED_CONFIRMED)
            or state.facts.get(FactKey.FOOTHOLD_ESTABLISHED)
            or state.facts.get(FactKey.FOOTHOLD_HOST)
            or SimplePlanner._has_valid_credential(state)
        )

    @staticmethod
    def _has_valid_credential(state: AttackState) -> bool:
        if state.facts.get("valid_credential"):
            return True
        bruteforce_state = state.facts.get("bruteforce")
        if isinstance(bruteforce_state, dict) and bruteforce_state.get("valid_credential"):
            return True
        return False

    @staticmethod
    def _is_caldera_agent_missing(state: AttackState) -> bool:
        return (
            state.facts.get("caldera_agent_available") is False
            or state.facts.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED) is False
        )

    @staticmethod
    def _caldera_deploy_attempted(state: AttackState) -> bool:
        return bool(
            state.facts.get("caldera_agent_deploy_attempted") is True
            or state.facts.get("caldera_deploy_requested") is True
        )

    @staticmethod
    def _is_self_host(host_id: str | None, local_ip: str | None) -> bool:
        if not host_id:
            return False
        normalized = str(host_id).strip().lower()
        if normalized in {"127.0.0.1", "localhost", "::1"}:
            return True
        if local_ip and normalized == str(local_ip).strip().lower():
            return True
        return False

    @staticmethod
    def _local_host_ip(state: AttackState) -> str | None:
        local_ip = state.facts.get(FactKey.LOCAL_HOST_IP)
        return str(local_ip) if local_ip else None

    @staticmethod
    def _scan_host_ids(state: AttackState) -> set[str]:
        host_ids: set[str] = set()
        for host in state.discovered_hosts or []:
            if isinstance(host, dict):
                host_id = host.get("host_id")
                addresses = host.get("addresses") or []
            else:
                host_id = getattr(host, "host_id", None)
                addresses = getattr(host, "addresses", []) or []
            if host_id:
                host_ids.add(str(host_id))
            for address in addresses:
                if address:
                    host_ids.add(str(address))
        return host_ids

    @staticmethod
    def _resolve_target_host_id(state: AttackState) -> str | None:
        scan_host_ids = SimplePlanner._scan_host_ids(state)
        if not scan_host_ids:
            return None
        local_ip = SimplePlanner._local_host_ip(state)
        selected = state.facts.get(FactKey.SELECTED_TARGET)
        if isinstance(selected, dict):
            host_id = selected.get("host_id") or (selected.get("addresses") or [None])[0]
            if SimplePlanner._is_self_host(host_id, local_ip):
                return None
            if scan_host_ids and host_id and str(host_id) not in scan_host_ids:
                return None
            return host_id
        if isinstance(selected, str):
            if SimplePlanner._is_self_host(selected, local_ip):
                return None
            if scan_host_ids and selected not in scan_host_ids:
                return None
            return selected
        if state.candidate_targets:
            for candidate in state.candidate_targets:
                if SimplePlanner._is_self_host(candidate, local_ip):
                    continue
                if scan_host_ids and candidate not in scan_host_ids:
                    continue
                return candidate
        return None

    @staticmethod
    def _is_ssh_open(state: AttackState, host_id: str | None) -> bool:
        if not host_id:
            return False
        if state.facts.get(FactKey.port_22_open(host_id)):
            return True
        candidate_hosts = state.facts.get(FactKey.CANDIDATE_HOSTS) or []
        if isinstance(candidate_hosts, list):
            for host in candidate_hosts:
                if not isinstance(host, dict):
                    continue
                if host.get("host_id") != host_id:
                    continue
                service = host.get("service")
                if service and service.get("port") == 22 and service.get("status") == "open":
                    return True
                for svc in host.get("services", []):
                    if svc.get("port") == 22 and svc.get("status") == "open":
                        return True
        return False

    @staticmethod
    def _get_current_tier(state: AttackState) -> int:
        bruteforce_state = SimplePlanner._get_bruteforce_state(state)
        tier_status = bruteforce_state.get("tier_status", {}) if isinstance(bruteforce_state, dict) else {}
        if isinstance(tier_status, dict):
            tier1 = tier_status.get("1") or tier_status.get(1)
            if isinstance(tier1, dict) and tier1.get("exhausted"):
                return 2
        return 1

    def _should_escalate_tier(self, state: AttackState, tier: int) -> bool:
        if self._is_session_established(state):
            return False
        if self._is_bruteforce_exhausted(state):
            return False
        bruteforce_state = self._get_bruteforce_state(state)
        tier_status = bruteforce_state.get("tier_status", {}) if isinstance(bruteforce_state, dict) else {}
        if not isinstance(tier_status, dict):
            return False
        tier_entry = tier_status.get(str(tier)) or tier_status.get(tier)
        return bool(isinstance(tier_entry, dict) and tier_entry.get("exhausted"))

    @staticmethod
    def _get_bruteforce_parameters_for_tier(
        state: AttackState,
        tier: int,
        target_host_id: str,
    ) -> dict[str, object]:
        base = {
            "tier": tier,
            "service": "ssh",
            "port": 22,
        }
        config = SimplePlanner._load_bruteforce_config(state)
        ssh_config = config.get("ssh", {}) if isinstance(config, dict) else {}
        if isinstance(ssh_config, dict):
            base["service"] = ssh_config.get("service", "ssh")
            base["port"] = ssh_config.get("port", 22)
        if tier == 2:
            bruteforce_state = SimplePlanner._get_bruteforce_state(state)
            tier_status = bruteforce_state.get("tier_status", {}) if isinstance(bruteforce_state, dict) else {}
            if isinstance(tier_status, dict):
                tier1 = tier_status.get("1") or tier_status.get(1)
                if isinstance(tier1, dict) and tier1.get("exhausted"):
                    logger.debug("[PLANNER] Tier 1 failed; escalating to Tier 2")
        tier_key = "tier1" if tier == 1 else "tier2"
        usernames = SimplePlanner._normalize_bruteforce_list(
            ssh_config.get(tier_key, {}).get("usernames") if isinstance(ssh_config, dict) else None
        )
        passwords = SimplePlanner._normalize_bruteforce_list(
            ssh_config.get(tier_key, {}).get("passwords") if isinstance(ssh_config, dict) else None
        )
        max_attempts = 25 if tier == 1 else 50
        usernames, passwords, truncation = SimplePlanner._cap_bruteforce_lists(
            usernames, passwords, max_attempts
        )

        total_attempts = len(usernames) * len(passwords)
        logger.debug(
            "[PLANNER] BRUTEFORCE_LOGIN tier settings tier=%s usernames=%s passwords=%s total_attempts=%s truncated=%s",
            tier,
            len(usernames),
            len(passwords),
            total_attempts,
            truncation,
        )

        base.update({
            "usernames": usernames,
            "passwords": passwords,
            "max_attempts": max_attempts,
        })
        return base

    @staticmethod
    def _select_target(state: AttackState) -> str | None:
        candidates = SimplePlanner._candidate_host_ids(state)
        if not candidates:
            return None
        return candidates[0]

    def _minimal_context(self, state: AttackState, phase: AttackPhase) -> PlannerReadyContext:
        constraints = []
        for key, value in (state.objective_constraints or {}).items():
            constraints.append(f"{key}={value}")
        return PlannerReadyContext(
            situation_summary=(
                f"phase={phase.value} | objective={state.objective} | "
                f"objective_type={state.objective_type}"
            ),
            confirmed_environment_facts=[],
            strategy_hints=[],
            constraints=constraints,
            missing_information=[],
            supporting_evidence=[],
        )

    def _build_planner_state_summary(
        self,
        state: AttackState,
        phase: AttackPhase,
        planner_context: PlannerReadyContext,
    ) -> dict[str, object]:
        candidate_hosts = self._candidate_host_ids(state)
        selected_target = self._resolve_target_host_id(state)
        target_selected_confirmed = bool(state.facts.get(FactKey.TARGET_SELECTED_CONFIRMED, False))
        service_candidates = []
        for host_id in candidate_hosts:
            ssh_exhausted = self._is_ssh_exhausted(state, host_id)
            open_ports = self._collect_open_ports(state, host_id)
            service_candidates.append({
                "host_id": host_id,
                "open_ports": open_ports,
                "ssh_open": self._is_ssh_open(state, host_id) and not ssh_exhausted,
            })

        bruteforce_state = self._get_bruteforce_state(state)

        return {
            "phase": phase.value,
            "objective": state.objective,
            "objective_type": state.objective_type,
            "objective_constraints": state.objective_constraints,
            "candidate_targets": candidate_hosts,
            "selected_target": selected_target,
            "target_selected_confirmed": target_selected_confirmed,
            "session_established": self._is_session_established(state),
            "service_candidates": service_candidates,
            "bruteforce": bruteforce_state,
            "bruteforce_exhausted": self._is_bruteforce_exhausted(state),
            "scan_completed": self._scan_completed(state),
            "planner_context": planner_context.model_dump(),
        }

    @staticmethod
    def _candidate_host_ids(state: AttackState) -> list[str]:
        candidate_hosts = state.facts.get(FactKey.CANDIDATE_HOSTS) or state.candidate_targets or []
        if not isinstance(candidate_hosts, list):
            candidate_hosts = [candidate_hosts]
        host_ids: list[str] = []
        scan_host_ids = SimplePlanner._scan_host_ids(state)
        if not scan_host_ids:
            return host_ids
        local_ip = SimplePlanner._local_host_ip(state)
        for host in candidate_hosts:
            if isinstance(host, dict):
                host_id = host.get("host_id") or (host.get("addresses") or [None])[0]
            else:
                host_id = host
            if not host_id:
                continue
            host_id_str = str(host_id)
            if SimplePlanner._is_self_host(host_id_str, local_ip):
                continue
            if scan_host_ids and host_id_str not in scan_host_ids:
                continue
            host_ids.append(host_id_str)
        return host_ids

    @staticmethod
    def _collect_open_ports(state: AttackState, host_id: str) -> list[int]:
        open_ports: set[int] = set()
        port_key = FactKey.open_ports(host_id)
        ports_value = state.facts.get(port_key)
        if isinstance(ports_value, (list, tuple, set)):
            for port in ports_value:
                try:
                    open_ports.add(int(port))
                except (TypeError, ValueError):
                    continue
        elif ports_value is not None:
            try:
                open_ports.add(int(ports_value))
            except (TypeError, ValueError):
                pass

        candidate_hosts = state.facts.get(FactKey.CANDIDATE_HOSTS) or []
        if isinstance(candidate_hosts, list):
            for host in candidate_hosts:
                if not isinstance(host, dict):
                    continue
                if host.get("host_id") != host_id:
                    continue
                service = host.get("service")
                if isinstance(service, dict):
                    port = service.get("port")
                    status = service.get("status")
                    if status == "open":
                        try:
                            open_ports.add(int(port))
                        except (TypeError, ValueError):
                            pass
                for svc in host.get("services", []):
                    if not isinstance(svc, dict):
                        continue
                    if svc.get("status") != "open":
                        continue
                    try:
                        open_ports.add(int(svc.get("port")))
                    except (TypeError, ValueError):
                        continue

        return sorted(open_ports)

    def _validate_llm_decision(
        self,
        state: AttackState,
        phase: AttackPhase,
        decision: NextStepDecision,
    ) -> bool:
        candidate_hosts = set(self._candidate_host_ids(state))
        local_ip = self._local_host_ip(state)
        if decision.target_host_id and decision.target_host_id not in candidate_hosts:
            return False
        if decision.target_host_id and self._is_self_host(decision.target_host_id, local_ip):
            return False

        if phase == AttackPhase.NO_ACCESS and decision.phase != AttackPhase.NO_ACCESS.value:
            if not self._has_foothold_evidence(state):
                return False

        if decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN:
            if self._is_session_established(state):
                return False
            target = decision.target_host_id or self._resolve_target_host_id(state)
            if (
                not target
                or self._is_ssh_exhausted(state, target)
                or self._is_bruteforce_exhausted(state)
                or not self._is_ssh_open(state, target)
            ):
                return False

        if decision.recommended_action_family == ActionFamily.NEED_MORE_EVIDENCE:
            params = decision.parameters or {}
            if params.get("target_host_id") and params.get("target_host_id") not in candidate_hosts:
                return False

        if decision.recommended_action_family == ActionFamily.DEPLOY_CALDERA_AGENT:
            if not self._should_attempt_caldera_deploy(state):
                return False

        return True

    @staticmethod
    def _should_attempt_caldera_deploy(state: AttackState) -> bool:
        if state.facts.get("caldera_agent_available") is True:
            return False
        if state.facts.get("caldera_deploy_requested") is True:
            return False
        if state.facts.get("can_deploy_caldera_agent") is True:
            return True
        if state.facts.get("command_execution_available") is True:
            return True
        if state.facts.get("remote_command_execution") is True:
            return True
        return bool(
            state.facts.get(FactKey.SESSION_ESTABLISHED_CONFIRMED)
            or state.facts.get(FactKey.FOOTHOLD_ESTABLISHED)
            or state.facts.get(FactKey.FOOTHOLD_HOST)
            or state.facts.get("has_foothold")
        )

    @staticmethod
    def _caldera_deploy_parameters(
        state: AttackState,
        target_host_id: str | None,
    ) -> dict[str, object]:
        return {
            "platform": state.facts.get("caldera_platform", "linux"),
            "group": state.facts.get("caldera_group", "red"),
            "host": target_host_id,
        }

    @staticmethod
    def _is_ssh_exhausted(state: AttackState, host_id: str | None) -> bool:
        if not host_id:
            return False
        if state.facts.get("bruteforce_exhausted") is True:
            return True
        exhausted = state.facts.get("exhausted_ssh_hosts")
        if not isinstance(exhausted, list):
            return False
        return host_id in exhausted

    @staticmethod
    def _mark_ssh_exhausted(state: AttackState, host_id: str) -> None:
        exhausted = state.facts.get("exhausted_ssh_hosts")
        if not isinstance(exhausted, list):
            exhausted = []
        if host_id not in exhausted:
            exhausted.append(host_id)
        state.facts["exhausted_ssh_hosts"] = exhausted

    @staticmethod
    def _mark_bruteforce_exhausted(state: AttackState, host_id: str | None) -> None:
        state.facts["bruteforce_exhausted"] = True
        if host_id:
            SimplePlanner._mark_ssh_exhausted(state, host_id)

    @staticmethod
    def _is_bruteforce_exhausted(state: AttackState) -> bool:
        bruteforce_state = SimplePlanner._get_bruteforce_state(state)
        if isinstance(bruteforce_state, dict) and bruteforce_state.get("tier_status"):
            tier_status = bruteforce_state.get("tier_status", {})
            tier2 = tier_status.get("2") or tier_status.get(2)
            if isinstance(tier2, dict) and tier2.get("exhausted"):
                return True
        return bool(state.facts.get("bruteforce_exhausted"))

    @staticmethod
    def _load_bruteforce_config(state: AttackState) -> dict[str, dict[str, list[str]]]:
        config = state.facts.get("bruteforce")
        if not isinstance(config, dict):
            return {}
        return config

    @staticmethod
    def _get_bruteforce_state(state: AttackState) -> dict[str, object]:
        bruteforce_state = state.facts.get("bruteforce")
        if not isinstance(bruteforce_state, dict):
            return {}
        return bruteforce_state

    @staticmethod
    def _normalize_bruteforce_list(raw_items: object) -> list[str]:
        if raw_items is None:
            return []
        if isinstance(raw_items, str):
            return [raw_items]
        if isinstance(raw_items, list):
            return [str(item) for item in raw_items if item]
        return []

    @staticmethod
    def _cap_bruteforce_lists(
        usernames: list[str],
        passwords: list[str],
        max_attempts: int,
    ) -> tuple[list[str], list[str], bool]:
        if not usernames or not passwords:
            return usernames, passwords, False
        total_attempts = len(usernames) * len(passwords)
        if total_attempts <= max_attempts:
            return usernames, passwords, False

        truncation = True
        max_passwords = max_attempts // max(1, len(usernames))
        if max_passwords == 0:
            return usernames[:max_attempts], passwords[:1], truncation
        return usernames, passwords[:max_passwords], truncation
