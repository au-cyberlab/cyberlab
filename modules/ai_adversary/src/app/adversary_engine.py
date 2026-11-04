from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
from typing import Any, Mapping, Protocol, Sequence
from uuid import uuid4
import json
from core.interfaces import ContextBuilder, Executor, Planner, Reflector, StateEvaluator, StateStore
from core.types import (
    ActionRecord,
    ExecutionResult,
    PlannerOutput,
    ReflectionSummary,
)
from core.constants.actions import ActionFamily
from state.models import AttackPhase, AttackState

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class GoalInput:
    """Normalized goal payload used to start an adversary session."""
    attack_id: str
    objective: str
    objective_type: str = "generic"
    objective_constraints: dict[str, Any] = field(
        default_factory=lambda: {
            "no_rescan_after_target_selected": True,
            "prioritize_access_after_scan": True,
        }
    )
    seed_facts: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


class PlanValidator(Protocol):
    """Validation boundary for planner output before execution."""

    validator_name: str

    async def validate(
        self,
        plan: PlannerOutput,
        state: AttackState | None = None,
    ) -> list[ActionRecord]:
        ...


class FeedbackProcessor(Protocol):
    """Feedback boundary for normalizing execution outcomes."""

    processor_name: str

    async def process(
        self,
        state: AttackState,
        result: ExecutionResult,
    ) -> dict[str, Any]:
        ...


class AdversaryEngine:

    def __init__(
        self,
        *,
        state_evaluator: StateEvaluator,
        planner: Planner,
        context_builder: ContextBuilder,
        validator: PlanValidator,
        executors: Mapping[str, Executor],
        feedback_processor: FeedbackProcessor,
        reflector: Reflector,
        state_store: StateStore,
    ) -> None:
        self._state_evaluator = state_evaluator
        self._planner = planner
        self._context_builder = context_builder
        self._validator = validator
        self._executors = dict(executors)
        self._feedback_processor = feedback_processor
        self._reflector = reflector
        self._state_store = state_store

    async def run(self, goal_input: GoalInput, max_steps: int = 0) -> AttackState:
        """Execute an adversary loop for the provided goal. Will stop if objective is achieved or no actions remain."""

        from core.constants.facts import FactKey

        bootstrap_state = await self._state_store.load(goal_input.attack_id)
        state = await self._initialize_state(goal_input)
        if bootstrap_state is not None:
            self._merge_bootstrap_scan_results(bootstrap_state, state)
        await self._state_store.save(state)

        logger.debug(
            "[MAIN LOOP INIT] discovered_hosts_count=%s candidate_targets_count=%s subnet=%s",
            len(getattr(state, "discovered_hosts", []) or []),
            len(getattr(state, "candidate_targets", []) or []),
            state.facts.get(FactKey.SUBNET),
        )

        step = 1
        last_feedback: dict[str, Any] | None = None
        last_reflection: ReflectionSummary | None = None
        while True:
            previous_phase = state.phase
            logger.debug("Step %s: evaluating state phase", step)
            state.phase = await self._evaluate_phase(state)
            stop_after_update = False

            if previous_phase != state.phase and state.phase == AttackPhase.FOOTHOLD:
                logger.info("Foothold established; continuing into Caldera phase")

            logger.debug("Step %s: building planner context", step)
            planner_context = await self._context_builder.build(
                state=state,
                phase=state.phase,
                recent_reflection=last_reflection,
            )
            logger.debug(
                "Step %s: planner context summary=%s",
                step,
                planner_context.situation_summary,
            )

            decision = await self._planner.decide_with_context(
                state=state,
                phase=state.phase,
                planner_context=planner_context,
            )
            # --- Deterministic target resolution for FOOTHOLD/Caldera actions ---
            if self._is_caldera_action(decision.recommended_action_family):
                from core.constants.facts import FactKey
                resolved_target = self._resolve_caldera_target(state)
                llm_target = decision.target_host_id
                # Always override for FOOTHOLD actions
                if decision.recommended_action_family == ActionFamily.DEPLOY_CALDERA_AGENT or state.phase == AttackPhase.FOOTHOLD:
                    if resolved_target:
                        if llm_target != resolved_target:
                            logger.info("[PLANNER] corrected invalid target %s -> %s", llm_target, resolved_target)
                        decision.target_host_id = resolved_target
                        # Inject required parameters for deploy_caldera_agent
                        if decision.recommended_action_family == ActionFamily.DEPLOY_CALDERA_AGENT:
                            decision.parameters["host"] = resolved_target
                            decision.parameters["target_host"] = resolved_target
                            decision.parameters["group"] = "red"
                            decision.parameters["platform"] = "linux"
                    else:
                        logger.warning("[PLANNER] could not resolve valid target for deploy_caldera_agent; LLM target was %s", llm_target)
                else:
                    # For other Caldera actions, only override if missing
                    if not llm_target and resolved_target:
                        decision.target_host_id = resolved_target
            logger.info(
                "Planner selected action: step=%s action=%s target=%s",
                step,
                decision.recommended_action_family,
                decision.target_host_id,
            )
            logger.info(
                "[AI][PLANNER_DECISION_JSON] %s",
                json.dumps(
                    {
                        "step": step,
                        "phase": str(state.phase),
                        "recommended_executor": decision.recommended_executor,
                        "recommended_action_family": decision.recommended_action_family,
                        "target_host_id": decision.target_host_id,
                        "parameters": decision.parameters,
                        "why": getattr(decision, "why", None),
                    },
                    indent=2,
                    default=str,
                ),
            )
            logger.debug(
                "Decision details: target=%s parameters=%s",
                decision.target_host_id,
                self._mask_parameters(decision.parameters),
            )
            if decision.recommended_action_family == ActionFamily.BRUTEFORCE_LOGIN:
                tier = decision.parameters.get("tier")
                usernames = decision.parameters.get("usernames")
                passwords = decision.parameters.get("passwords")
                strategy = decision.parameters.get("password_strategy")
                user_count = len(usernames) if isinstance(usernames, list) else 0
                pass_count = len(passwords) if isinstance(passwords, list) else 0
                logger.info(
                    "Bruteforce tier %s started: usernames=%s passwords=%s strategy=%s",
                    tier,
                    user_count,
                    pass_count,
                    strategy,
                )

            logger.debug("Step %s: generating plan", step)
            plan = await self._planner.plan_from_decision(
                state=state,
                phase=state.phase,
                decision=decision,
                planner_context=planner_context,
            )

            logger.debug("Step %s: validating plan", step)
            approved_actions = await self._validate_plan(plan, state)
            logger.debug(
                "Step %s: validated action families=%s",
                step,
                [action.action_family for action in approved_actions],
            )

            if not approved_actions:
                logger.info("Step %s: no approved actions; stopping loop", step)
                logger.info(
                    "Step %s | phase=%s | action=%s | executor=%s | target=%s | status=%s",
                    step,
                    state.phase.value,
                    decision.recommended_action_family,
                    decision.recommended_executor,
                    decision.target_host_id,
                    "no_actions",
                )
                state.updated_at = self._utc_now()
                await self._state_store.save(state)
                break

            logger.debug("Step %s: executing approved actions", step)
            execution_results = await self._execute_plan(
                approved_actions,
                state,
                decision.recommended_executor,
            )
            logger.debug(
                "Step %s: execution summaries=%s",
                step,
                [result.summary for result in execution_results],
            )
            failed_results = [
                result
                for result in execution_results
                if str(result.status).lower() not in {"success", "ok", "completed"}
            ]
            if failed_results:
                action_lookup = {action.action_id: action.action_family for action in approved_actions}
                failed_action_families = {
                    action_lookup.get(result.action_id)
                    for result in failed_results
                }
                only_bruteforce_failed = failed_action_families.issubset({ActionFamily.BRUTEFORCE_LOGIN})
                if only_bruteforce_failed:
                    logger.info("Bruteforce failed; allowing planner to pivot")
                else:
                    logger.info(
                        "Execution failure detected; stopping loop statuses=%s",
                        [result.status for result in failed_results],
                    )
                    stop_after_update = True

            logger.debug("Step %s: processing feedback", step)
            feedback_event = await self._process_feedback(state, execution_results)

            logger.debug("Step %s: generating reflection", step)
            reflection = await self._reflector.reflect(
                state=state,
                decision=decision,
                results=execution_results,
                feedback_event=feedback_event,
            )
            logger.debug(
                "Step %s: reflection summary=%s",
                step,
                reflection.what_was_attempted,
            )

            logger.debug("Step %s: updating state", step)
            state = self._update_state(
                state=state,
                plan=plan,
                execution_results=execution_results,
                feedback_event=feedback_event,
                reflection=reflection,
            )
            await self._state_store.save(state)

            last_feedback = feedback_event
            last_reflection = reflection

            status = self._summarize_step_status(execution_results)
            logger.info(
                "Step %s | phase=%s | action=%s | executor=%s | target=%s | status=%s",
                step,
                state.phase.value,
                decision.recommended_action_family,
                decision.recommended_executor,
                decision.target_host_id,
                status,
            )

            logger.info(
                    "[AI][STATE_JSON] %s",
                    json.dumps(
                        {
                            "step": step,
                            "phase": str(state.phase),
                            "selected_target": state.facts.get("selected_target"),
                            "foothold_host": state.facts.get("foothold_host"),
                            "foothold_established": state.facts.get("foothold_established"),
                            "caldera_agent_paw": state.facts.get("caldera_agent_paw"),
                            "caldera_operation_id": state.facts.get("caldera_operation_id"),
                            "objective_achieved": state.facts.get("objective_achieved"),
                        },
                        indent=2,
                        default=str,
                    ),
                )

            if decision.recommended_action_family == ActionFamily.LAUNCH_CALDERA_OPERATION:
                logger.info("[CALDERA][OPERATION] launched; result pending")

            if self._objective_achieved(state):
                logger.info("Objective achieved; stopping loop")
                break

            if max_steps > 0 and step >= max_steps:
                logger.info("Reached max_steps=%s, stopping loop", max_steps)
                break

            if stop_after_update:
                logger.info("Stopped after failure")
                break

            step += 1

        logger.info("Adversary loop complete")
        return state

    async def _initialize_state(self, goal_input: GoalInput) -> AttackState:
        """Construct a new state from goal input and evaluate phase using 'state_evaluator'."""

        now = self._utc_now()
        logger.info("Creating new state for %s", goal_input.attack_id)
        known_credentials = []

        state = AttackState(
            attack_id=goal_input.attack_id,
            objective=goal_input.objective,
            objective_type=goal_input.objective_type,
            objective_constraints=dict(goal_input.objective_constraints),
            phase=AttackPhase.NO_ACCESS,  # 临时初始值
            facts=dict(goal_input.seed_facts),
            metadata=dict(goal_input.metadata),
            known_credentials=known_credentials,
            created_at=now,
            updated_at=now,
        )
        # 用state_evaluator评估实际phase
        state.phase = await self._state_evaluator.evaluate(state)
        return state

    @staticmethod
    def _merge_bootstrap_scan_results(source_state: AttackState, target_state: AttackState) -> None:
        from core.constants.facts import FactKey

        source_ids = {getattr(host, "host_id", None) for host in target_state.discovered_hosts}
        for host in source_state.discovered_hosts:
            host_id = getattr(host, "host_id", None)
            if host_id and host_id not in source_ids:
                target_state.discovered_hosts.append(host)
                source_ids.add(host_id)

        if source_state.candidate_targets:
            merged_targets = list(target_state.candidate_targets)
            for target in source_state.candidate_targets:
                if target not in merged_targets:
                    merged_targets.append(target)
            target_state.candidate_targets = merged_targets

        scan_keys = {
            FactKey.CANDIDATE_HOSTS,
            FactKey.ENVIRONMENT_SCANNED_CONFIRMED,
            FactKey.ENVIRONMENT_SCAN_RESULT,
            FactKey.SCAN_COMPLETED,
            FactKey.SUBNET,
            FactKey.SUBNET_DISCOVERED,
        }
        for key, value in source_state.facts.items():
            if key in scan_keys or str(key).startswith("open_ports_") or str(key).startswith("port_22_open_"):
                target_state.facts[key] = value

    async def _evaluate_phase(self, state: AttackState) -> AttackPhase:
        phase = await self._state_evaluator.evaluate(state)
        logger.debug("Evaluated phase: %s", phase)
        return phase

    async def _validate_plan(self, plan: PlannerOutput, state: AttackState) -> list[ActionRecord]:
        approved_actions = await self._validator.validate(plan, state)
        logger.debug("Validation approved %s action(s)", len(approved_actions))
        return approved_actions

    async def _execute_plan(
        self,
        approved_actions: Sequence[ActionRecord],
        state: AttackState,
        executor_name: str,
    ) -> list[ExecutionResult]:
        """Execute approved actions through the planner-selected executor.

        The engine itself remains execution-agnostic and does not invoke tools directly.
        """

        noop_actions = [
            action
            for action in approved_actions
            if action.action_family == ActionFamily.NEED_MORE_EVIDENCE
        ]
        exec_actions = [
            action
            for action in approved_actions
            if action.action_family != ActionFamily.NEED_MORE_EVIDENCE
        ]

        # Ensure target_host_id is always in parameters['host'] for Caldera actions
        for action in exec_actions:
            if self._is_caldera_action(action.action_family):
                if action.target_host_id:
                    action.parameters["host"] = action.target_host_id

        results: list[ExecutionResult] = []
        if noop_actions:
            logger.debug("need_more_evidence is non-executable; returning no-op result")
            now = self._utc_now()
            for action in noop_actions:
                results.append(
                    ExecutionResult(
                        execution_id=str(uuid4()),
                        action_id=action.action_id,
                        status="success",
                        summary="No executable action available; more evidence required.",
                        observations={
                            "handled": True,
                            "need_more_evidence": True,
                        },
                        started_at=now,
                        completed_at=now,
                    )
                )

        if exec_actions:
            executor = self._executors.get(executor_name)
            if executor is None:
                raise RuntimeError(
                    f"Unknown executor requested: {executor_name!r}. "
                    f"Available executors: {sorted(self._executors)}"
                )
            logger.debug("Dispatching action to executor=%s", executor_name)
            exec_results = await executor.execute(list(exec_actions), state)
            results.extend(exec_results)
            logger.debug("Executor returned %s result(s)", len(exec_results))

        return results

    async def _process_feedback(
        self,
        state: AttackState,
        results: Sequence[ExecutionResult],
    ) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        for result in results:
            events.append(await self._feedback_processor.process(state, result))

        event = {
            "event_count": len(events),
            "events": events,
        }
        logger.debug("Feedback processor returned %s normalized event(s)", len(events))
        return event

    def _update_state(
        self,
        *,
        state: AttackState,
        plan: PlannerOutput,
        execution_results: Sequence[ExecutionResult],
        feedback_event: dict[str, Any],
        reflection: ReflectionSummary,
    ) -> AttackState:
        state.candidate_actions = list(plan.candidate_actions)
        state.execution_history.extend(execution_results)
        state.feedback_history.append(feedback_event)


        # --- 自动同步所有 observations 里的 FactKey.* 字段到 state.facts ---
        from core.constants.facts import FactKey
        factkey_values = set(FactKey._value2member_map_.keys())
        logger.debug("Executor results observations syncing")
        for idx, result in enumerate(execution_results):
            obs = getattr(result, "observations", {})
            if isinstance(obs, dict):
                logger.debug(
                    "Result %s observation keys=%s",
                    idx,
                    list(obs.keys()),
                )
                for k, v in obs.items():
                    if k in factkey_values:
                        if k == FactKey.PRIVILEGE_CONFIRMED:
                            continue
                        logger.debug("Sync FactKey: %s", k)
                        state.facts[k] = v
        logger.debug("State facts count=%s", len(state.facts))

        # --- 修复 candidate_targets 类型污染 ---
        candidate_targets = None
        candidate_targets_found = False
        for result in reversed(execution_results):
            obs = getattr(result, "observations", {})
            if isinstance(obs, dict) and "candidate_targets" in obs:
                candidate_targets = obs["candidate_targets"]
                candidate_targets_found = True
                break
        # 仅在明确包含 candidate_targets 且类型为 list 时更新
        if candidate_targets_found and isinstance(candidate_targets, list):
            state.candidate_targets = candidate_targets

        state.metadata["last_plan_id"] = plan.plan_id
        state.metadata["last_reflection"] = reflection.model_dump()
        state.metadata["last_loop_token"] = str(uuid4())
        state.updated_at = self._utc_now()
        return state

    @staticmethod
    def _summarize_step_status(results: Sequence[ExecutionResult]) -> str:
        if not results:
            return "no_results"
        normalized = [str(result.status).lower() for result in results]
        if any(status in {"failed", "error"} for status in normalized):
            return "failed"
        if any(status in {"ok", "completed"} for status in normalized):
            return "ok"
        return "success"

    @staticmethod
    def _mask_parameters(parameters: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(parameters, dict):
            return parameters
        masked: dict[str, Any] = {}
        for key, value in parameters.items():
            key_lower = str(key).lower()
            if "password" in key_lower:
                if isinstance(value, list):
                    masked[key] = ["***" for _ in value]
                else:
                    masked[key] = "***"
            else:
                masked[key] = value
        return masked

    @staticmethod
    def _is_caldera_action(action_family: str | ActionFamily) -> bool:
        return action_family in {
            ActionFamily.DEPLOY_CALDERA_AGENT,
            ActionFamily.WAIT_FOR_CALDERA_AGENT,
            ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY,
            ActionFamily.LAUNCH_CALDERA_OPERATION,
            ActionFamily.PARSE_CALDERA_OPERATION_RESULT,
        }

    @staticmethod
    def _resolve_caldera_target(state: AttackState) -> str | None:
        from core.constants.facts import FactKey

        foothold = state.facts.get(FactKey.FOOTHOLD_HOST)
        if isinstance(foothold, dict):
            host_id = foothold.get("host_id") or (foothold.get("addresses") or [None])[0]
            if host_id:
                return str(host_id)
        if isinstance(foothold, str) and foothold:
            return foothold

        selected = state.facts.get(FactKey.SELECTED_TARGET) or state.facts.get("selected_target")
        if isinstance(selected, dict):
            host_id = selected.get("host_id") or (selected.get("addresses") or [None])[0]
            if host_id:
                return str(host_id)
        if isinstance(selected, str) and selected:
            return selected

        if state.candidate_targets:
            return str(state.candidate_targets[0])

        candidates = state.facts.get(FactKey.CANDIDATE_HOSTS) or []
        if isinstance(candidates, list):
            for item in candidates:
                if isinstance(item, dict):
                    host_id = item.get("host_id") or (item.get("addresses") or [None])[0]
                    if host_id:
                        return str(host_id)
                elif isinstance(item, str) and item:
                    return item
        return None

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(tz=timezone.utc)

    @staticmethod
    def _objective_achieved(state: AttackState) -> bool:
        from core.constants.facts import FactKey

        return bool(
            state.facts.get("objective_achieved") is True
            or state.facts.get(FactKey.OBJECTIVE_ACHIEVED) is True
        )
