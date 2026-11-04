from __future__ import annotations

from datetime import datetime, timezone
import asyncio
import json
import threading
import time
from typing import Any
from uuid import uuid4
import hashlib
import logging
import os

from core.constants.actions import ActionFamily
from core.constants.facts import FactKey
from core.types import ExecutionResult
from integrations.caldera_agent_client import CalderaAgentClient, CalderaApiError
from llm.ollama_llm_provider import OllamaLLMProvider
from state.models import AttackState

import paramiko

logger = logging.getLogger(__name__)

LLM_TIMEOUT_SEC = 30

COMMAND_MARKERS = (
    "mkdir",
    "echo",
    "printf",
    "touch",
    "cat ",
    "ls ",
    "chmod",
    "curl",
    "wget",
    "rm ",
    "/tmp",
    "&&",
    "|",
    ";",
)

ABILITY_COMMAND_BLACKLIST = (
    "sudo",
    "curl",
    "wget",
    "chmod",
    "chown",
    "rm -rf",
    "reboot",
    "shutdown",
    "systemctl",
    "service",
    "ssh",
    "scp",
    "/etc/",
    "/var/",
    "/root/",
    "~/.bashrc",
    "~/.bash_profile",
    ">> ~/.",
    "| sh",
    "python -c",
    "os.system",
    "nc",
    "bash -c",
)


class CalderaExecutorAdapter:
    def __init__(
        self,
        client: CalderaAgentClient,
        deployer: object | None = None,
        llm_provider: object | None = None,
    ) -> None:
        self._client = client
        self._deployer = deployer
        self._llm_provider = llm_provider or OllamaLLMProvider()

    def execute(
        self,
        action_family: str,
        parameters: dict[str, Any],
        *,
        state: AttackState | None = None,
    ) -> ExecutionResult:
        logger.debug("[CALDERA] adapter invoked")
        logger.debug("[CALDERA] action_family=%s", action_family)
        action_id = parameters.get("action_id") or str(uuid4())
        now = self._utc_now()

        try:
            self._check_health()
        except CalderaApiError as exc:
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="failed",
                summary=f"Caldera health check failed: {exc}",
                observations={"caldera_health_ok": False},
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "success": False,
                },
            )

        if action_family == ActionFamily.CHECK_CALDERA_AGENT:
            logger.debug("[CALDERA] querying agents")
            logger.debug("[CALDERA] matching existing agent")
            host = parameters.get("host")
            group = parameters.get("group") or "red"
            platform = parameters.get("platform") or "linux"
            requested_paw = parameters.get("caldera_agent_paw") or parameters.get("expected_caldera_agent_paw")
            if requested_paw:
                try:
                    agents = self._client.list_agents()
                except CalderaApiError as exc:
                    self._log_caldera_failure("list_agents", {}, exc)
                    return self._failed_caldera_result(
                        action_id,
                        now,
                        action_family,
                        f"Caldera agent lookup failed: {exc}",
                    )
                agent = self._find_agent_by_paw_or_host(agents, requested_paw, None)
            else:
                agent = self._client.find_agent(
                    host=host,
                    group=group,
                    trusted=parameters.get("trusted"),
                    platform=platform,
                )
            if agent is not None:
                paw = agent.get("paw")
                found_host = agent.get("host")
                found_group = agent.get("group")
                trusted = self._is_agent_trusted(agent)
                is_fresh = self._is_agent_fresh(agent)
                if paw and not trusted:
                    try:
                        self._client.update_agent_trusted(str(paw))
                        trusted = True
                        refreshed = self._find_agent_by_paw_or_host(self._client.list_agents(), str(paw), None)
                        if refreshed is not None:
                            agent = refreshed
                            trusted = self._is_agent_trusted(agent) or trusted
                    except CalderaApiError as exc:
                        self._log_caldera_failure("update_agent_trusted", {"paw": paw}, exc)
                logger.info(
                    "[CALDERA] agent matched action=%s target=%s expected_paw=%s matched_paw=%s trusted=%s fresh=%s",
                    action_family,
                    host,
                    requested_paw,
                    paw,
                    trusted,
                    is_fresh,
                )
                logger.debug("[CALDERA] agent summary=%s", self._compact_agent_summary(agent))
                observations = {
                    "caldera_agent_available": True,
                    "caldera_agent": agent,
                    "caldera_agent_paw": paw,
                    "caldera_agent_group": found_group,
                    "caldera_agent_host": found_host,
                    "caldera_agent_trusted": trusted,
                    FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED: True,
                }
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="success",
                    summary=f"Caldera agent found: paw={paw} host={found_host}",
                    observations=observations,
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "raw": agent,
                        "success": True,
                    },
                )

            logger.info(
                "[CALDERA] agent not found action=%s target=%s expected_paw=%s",
                action_family,
                host,
                requested_paw,
            )
            observations = {
                "caldera_agent_available": False,
                FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED: False,
            }
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="ok",
                summary="Caldera agent not found.",
                observations=observations,
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "success": False,
                },
            )

        if action_family == ActionFamily.WAIT_FOR_CALDERA_AGENT:
            logger.info("[CALDERA] Waiting for agent check-in")
            try:
                requested_paw = parameters.get("caldera_agent_paw") or parameters.get("expected_caldera_agent_paw")
                if requested_paw:
                    agent = self._wait_for_agent_by_paw(
                        str(requested_paw),
                        timeout_sec=parameters.get("timeout_sec", 60),
                        poll_interval=parameters.get("poll_interval", 3.0),
                    )
                else:
                    agent = self._client.wait_for_agent(
                        host=parameters.get("host"),
                        group=parameters.get("group"),
                        trusted=parameters.get("trusted"),
                        platform=parameters.get("platform"),
                        timeout_sec=parameters.get("timeout_sec", 60),
                        poll_interval=parameters.get("poll_interval", 3.0),
                    )
            except TimeoutError as exc:
                summary = str(exc)
                logger.info(summary)
                stale_agent = self._client.find_stale_agent(
                    host=parameters.get("host"),
                    group=parameters.get("group"),
                    trusted=parameters.get("trusted"),
                    platform=parameters.get("platform"),
                )
                stale_paw = stale_agent.get("paw") if isinstance(stale_agent, dict) else None
                observations = {
                    "caldera_agent_available": False,
                    FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED: False,
                }
                if stale_agent is not None:
                    observations["caldera_agent_stale"] = True
                    observations["stale_caldera_agent_paw"] = stale_paw
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="ok",
                    summary=summary,
                    observations=observations,
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )
            if agent is not None:
                paw = agent.get("paw")
                host = agent.get("host")
                logger.info(
                    "[CALDERA] agent ready action=%s target=%s expected_paw=%s matched_paw=%s trusted=%s fresh=%s",
                    action_family,
                    parameters.get("host"),
                    requested_paw,
                    paw,
                    self._is_agent_trusted(agent),
                    self._is_agent_fresh(agent),
                )
                logger.debug("[CALDERA] agent summary=%s", self._compact_agent_summary(agent))
                trusted = self._is_agent_trusted(agent)
                if paw and not trusted:
                    try:
                        self._client.update_agent_trusted(str(paw))
                        trusted = True
                        refreshed = self._find_agent_by_paw_or_host(self._client.list_agents(), str(paw), None)
                        if refreshed is not None:
                            agent = refreshed
                            trusted = self._is_agent_trusted(agent) or trusted
                    except CalderaApiError as exc:
                        self._log_caldera_failure("update_agent_trusted", {"paw": paw}, exc)
                observations = {
                    "caldera_agent_available": True,
                    "caldera_agent": agent,
                    "caldera_agent_paw": paw,
                    "caldera_agent_host": host,
                    "caldera_agent_group": agent.get("group"),
                    "caldera_agent_trusted": trusted,
                    "caldera_agent_stale": False,
                    "stale_caldera_agent_paw": None,
                    FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED: True,
                }
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="success",
                    summary=f"Caldera agent found: paw={paw} host={host}",
                    observations=observations,
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "raw": agent,
                        "success": True,
                    },
                )

            summary = "Caldera agent not found before timeout."
            logger.info(summary)
            stale_agent = self._client.find_stale_agent(
                host=parameters.get("host"),
                group=parameters.get("group"),
                trusted=parameters.get("trusted"),
                platform=parameters.get("platform"),
            )
            stale_paw = stale_agent.get("paw") if isinstance(stale_agent, dict) else None
            observations = {
                "caldera_agent_available": False,
                FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED: False,
            }
            if stale_agent is not None:
                observations["caldera_agent_stale"] = True
                observations["stale_caldera_agent_paw"] = stale_paw
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="ok",
                summary=summary,
                observations=observations,
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "success": False,
                },
            )

        if action_family == ActionFamily.CREATE_OR_REUSE_CUSTOM_ADVERSARY:
            attack_id = parameters.get("attack_id") or (state.attack_id if state else "unknown")
            try:
                self._client.health()
                logger.info("[CALDERA][SAFE-DEMO] health ok")
            except CalderaApiError as exc:
                self._log_caldera_failure("health", {}, exc)
                return self._failed_caldera_result(
                    action_id,
                    now,
                    action_family,
                    f"Caldera health check failed: {exc}",
                )

            agent_paw = state.facts.get("caldera_agent_paw") if state else None
            agent_host = state.facts.get("caldera_agent_host") if state else None
            try:
                agents = self._client.list_agents()
            except CalderaApiError as exc:
                self._log_caldera_failure("list_agents", {}, exc)
                return self._failed_caldera_result(
                    action_id,
                    now,
                    action_family,
                    f"Caldera agent lookup failed: {exc}",
                )

            matched_agent = self._find_agent_by_paw_or_host(agents, agent_paw, agent_host)
            if matched_agent is None:
                summary = "Caldera agent not found for custom adversary creation."
                logger.info("[CALDERA][SAFE-DEMO] agent not found paw=%s host=%s", agent_paw, agent_host)
                return self._failed_caldera_result(action_id, now, action_family, summary)
            logger.info(
                "[CALDERA][SAFE-DEMO] agent found paw=%s host=%s",
                matched_agent.get("paw"),
                matched_agent.get("host"),
            )

            
            command = "mkdir -p /tmp/test && echo OBJECTIVE_DONE > /tmp/test/demo && cat /tmp/test/demo"
            ability_name = f"AI adversary safe demo create marker {int(time.time())}"

            ability_payload = {
                "name": ability_name,
                "description": "AI adversary safe demo marker",
                "tactic": "execution",
                "technique_id": "T1059.004",
                "technique_name": "Unix Shell",
                "executors": [
                    {
                        "name": "sh",
                        "platform": "linux",
                        "command": command,
                        "timeout": 60,
                        "payloads": [],
                        "uploads": [],
                        "parsers": [],
                        "cleanup": [],
                    }
                ],
                "requirements": [],
                "privilege": "User",
                "repeatable": True,
                "buckets": ["execution"],
            }

            ability_id = None
            ability_fingerprint = self._compute_ability_payload_fingerprint(ability_payload)
            try:
                abilities = self._client.list_abilities()
            except CalderaApiError as exc:
                self._log_caldera_failure("list_abilities", {}, exc)
                return self._failed_caldera_result(
                    action_id,
                    now,
                    action_family,
                    f"Caldera ability lookup failed: {exc}",
                )

            for ability in abilities:
                if not isinstance(ability, dict):
                    continue
                if ability.get("name") == ability_name:
                    ability_id = ability.get("ability_id") or ability.get("id")
                    break
                if ability_fingerprint and self._ability_matches_fingerprint(ability, ability_fingerprint):
                    ability_id = ability.get("ability_id") or ability.get("id")
                    break

            if ability_id:
                logger.info("[CALDERA][SAFE-DEMO] ability reused id=%s", ability_id)
            else:
                try:
                    created = self._client.create_ability(ability_payload)
                except CalderaApiError as exc:
                    self._log_caldera_failure("create_ability", ability_payload, exc)
                    return self._failed_caldera_result(
                        action_id,
                        now,
                        action_family,
                        f"Caldera ability creation failed: {exc}",
                    )
                ability_id = created.get("ability_id") or created.get("id")
                if not ability_id:
                    logger.error(
                        "[CALDERA][SAFE-DEMO] create_ability response missing ability_id payload_keys=%s response=%s",
                        list(ability_payload.keys()),
                        created,
                    )
                    return self._failed_caldera_result(
                        action_id,
                        now,
                        action_family,
                        "Caldera ability creation failed: missing ability_id.",
                    )
                logger.info("[CALDERA][SAFE-DEMO] ability created id=%s", ability_id)
                ability_info = None
                try:
                    abilities = self._client.list_abilities()
                    ability_info = next(
                        (
                            ability
                            for ability in abilities
                            if isinstance(ability, dict)
                            and (ability.get("ability_id") or ability.get("id")) == ability_id
                        ),
                        None,
                    )
                except CalderaApiError as exc:
                    logger.info("[CALDERA][SAFE-DEMO] ability lookup failed: %s", exc)
                if isinstance(ability_info, dict):
                    executors = ability_info.get("executors") or []
                    executor_names = [executor.get("name") for executor in executors if isinstance(executor, dict)]
                    executor_platforms = [
                        executor.get("platform") for executor in executors if isinstance(executor, dict)
                    ]
                    executor_commands = [
                        executor.get("command") for executor in executors if isinstance(executor, dict)
                    ]
                    logger.debug(
                        "[CALDERA][SAFE-DEMO] ability_debug id=%s names=%s platforms=%s commands=%s",
                        ability_id,
                        executor_names,
                        executor_platforms,
                        executor_commands,
                    )
            if ability_id:
                logger.debug("[CALDERA][SAFE-DEMO] ability_debug id=%s", ability_id)

            fixed_adversary_id = os.environ.get("CALDERA_ADVERSARY_ID")
            if not fixed_adversary_id:
                return self._failed_caldera_result(
                    action_id,
                    now,
                    action_family,
                    "Missing CALDERA_ADVERSARY_ID for safe demo adversary update.",
                )

            adversary_payload = {
                "atomic_ordering": [ability_id],
            }
            try:
                updated = self._client.update_adversary(fixed_adversary_id, adversary_payload)
                logger.info(
                    "[CALDERA][SAFE-DEMO] adversary updated id=%s atomic_ordering=%s",
                    fixed_adversary_id,
                    updated.get("atomic_ordering"),
                )
            except CalderaApiError as exc:
                self._log_caldera_failure("update_adversary", adversary_payload, exc)
                return self._failed_caldera_result(
                    action_id,
                    now,
                    action_family,
                    f"Caldera adversary update failed: {exc}",
                )

            adversary_info: dict[str, Any] | None = None
            try:
                adversary_info = self._client.get_adversary(fixed_adversary_id)
            except CalderaApiError as exc:
                self._log_caldera_failure("get_adversary", {"adversary_id": fixed_adversary_id}, exc)

            atomic_ordering = None
            if isinstance(adversary_info, dict):
                atomic_ordering = adversary_info.get("atomic_ordering")
            logger.debug(
                "[CALDERA][SAFE-DEMO] adversary_debug id=%s atomic_ordering=%s expected_ability_id=%s",
                fixed_adversary_id,
                atomic_ordering,
                ability_id,
            )
            if not isinstance(atomic_ordering, list) or ability_id not in atomic_ordering:
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="failed",
                    summary="Adversary atomic_ordering missing safe demo ability",
                    observations={
                        "failure_reason": "adversary atomic_ordering does not include safe demo ability",
                        "caldera_adversary_id": fixed_adversary_id,
                        "caldera_ability_ids": [ability_id],
                    },
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )

            observations = {
                "caldera_adversary_created": True,
                "caldera_adversary_id": fixed_adversary_id,
                "caldera_ability_ids": [ability_id],
                "ability_chain_generated": True,
                "safe_demo_chain_used": True,
            }
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="success",
                summary=f"Caldera adversary ready: id={fixed_adversary_id}",
                observations=observations,
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "success": True,
                },
            )

        if action_family == ActionFamily.DEPLOY_CALDERA_AGENT:
            # --- Deterministic target resolution for deploy ---
            resolved_target = (
                parameters.get("host")
                or parameters.get("target_host")
                or getattr(self, "target_host_id", None)
                or (state.facts.get(FactKey.FOOTHOLD_HOST) if state else None)
                or (state.facts.get(FactKey.SELECTED_TARGET) if state else None)
            )
            if not resolved_target:
                logger.error("[CALDERA] deploy failed: missing target (all sources empty)")
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="failed",
                    summary="Caldera deploy failed: missing target host.",
                    observations={
                        "caldera_agent_deploy_attempted": True,
                        "caldera_deploy_target": None,
                        "caldera_deploy_failed": True,
                        "caldera_deploy_failure_reason": "missing_target",
                        "caldera_agent_deploy_success": False,
                    },
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )
            logger.info("[CALDERA] deploy started target=%s", resolved_target)
            observations = {
                "caldera_agent_deploy_attempted": True,
                "caldera_deploy_target": resolved_target,
                "caldera_deploy_requested": False,
                "caldera_deploy_failed": False,
                "caldera_deploy_failure_reason": None,
            }
            if self._deployer is None or state is None:
                logger.info("[CALDERA] deploy failed: missing deployer")
                summary = "No deployer available to execute Caldera deployment."
                observations["caldera_deploy_failed"] = True
                observations["caldera_deploy_failure_reason"] = "missing_deployer"
                observations["caldera_agent_deploy_success"] = False
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="failed",
                    summary=summary,
                    observations=observations,
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )

            deploy_result = None
            if hasattr(self._deployer, "deploy_persistent_user_service"):
                logger.info("[CALDERA][DEPLOY] deploy_persistent_user_service starting")
                deploy_result = self._deployer.deploy_persistent_user_service(state)
                logger.info("[CALDERA][DEPLOY] deploy_persistent_user_service finished")
            if not isinstance(deploy_result, dict):
                deploy_result = {
                    "success": False,
                    "summary": "Deployer did not return a result.",
                }
            if deploy_result.get("success"):
                observations["caldera_deploy_requested"] = True
                observations["caldera_deploy_failed"] = False
                observations["caldera_deploy_failure_reason"] = None
                observations["caldera_agent_deploy_success"] = True
                observations[FactKey.PERSISTENCE_ESTABLISHED_USER] = True
                observations[FactKey.PERSISTENCE_METHOD] = "systemd_user_sandcat_fixed_paw"
                observations[FactKey.PERSISTENCE_PATH] = deploy_result.get("service_path")
                # observations["expected_caldera_agent_paw"] = deploy_result.get("stable_paw")
                stable_paw = deploy_result.get("stable_paw")
                observations["expected_caldera_agent_paw"] = stable_paw
                observations["caldera_agent_paw"] = stable_paw

                if state is not None and stable_paw:
                    state.facts["expected_caldera_agent_paw"] = stable_paw
                    state.facts["caldera_agent_paw"] = stable_paw
                
                observations["caldera_agent_stale"] = False
                observations["stale_caldera_agent_paw"] = None
                observations[FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED] = False
                logger.info("[CALDERA] deploy succeeded target=%s", resolved_target)
            else:
                observations["caldera_deploy_requested"] = False
                observations["caldera_deploy_failed"] = True
                observations["caldera_deploy_failure_reason"] = deploy_result.get(
                    "failure_reason"
                ) or "deploy_failed"
                observations["caldera_agent_deploy_success"] = False
                logger.info("[CALDERA] deploy failed target=%s", resolved_target)
            if deploy_result.get("diagnostics"):
                observations["caldera_deploy_diagnostics"] = deploy_result.get("diagnostics")
            if deploy_result.get("errors"):
                observations["caldera_deploy_errors"] = deploy_result.get("errors")
            if deploy_result.get("target_host"):
                observations["caldera_deploy_target"] = deploy_result.get("target_host")
            if deploy_result.get("username"):
                observations["caldera_deploy_username"] = deploy_result.get("username")
            summary = deploy_result.get("summary") or "Caldera deploy command executed."
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="success" if deploy_result.get("success") else "failed",
                summary=summary,
                observations=observations,
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "raw": {"deploy_result": deploy_result},
                    "success": bool(deploy_result.get("success")),
                },
            )

        if action_family == ActionFamily.LAUNCH_CALDERA_OPERATION:
            adversary_id = None
            ability_ids = None
            paw = parameters.get("caldera_agent_paw")
            if state is not None:
                adversary_id = state.facts.get(FactKey.CALDERA_ADVERSARY_ID) or state.facts.get("caldera_adversary_id")
                ability_ids = state.facts.get(FactKey.CALDERA_ABILITY_IDS) or state.facts.get("caldera_ability_ids")
                if not paw:
                    paw = state.facts.get("caldera_agent_paw")
            if adversary_id is None:
                adversary_id = parameters.get("caldera_adversary_id")
            attack_id = parameters.get("attack_id") or (state.attack_id if state else "unknown")
            verification_path = parameters.get("verification_path") or "/tmp/test/demo"

            planner_id = os.environ.get("CALDERA_PLANNER_ID")
            source_id = os.environ.get("CALDERA_SOURCE_ID")

            if not adversary_id or not planner_id or not source_id:
                summary = "Missing CALDERA_ADVERSARY_ID, CALDERA_PLANNER_ID, or CALDERA_SOURCE_ID for launch."
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="failed",
                    summary=summary,
                    observations={
                        "caldera_operation_created": False,
                        "caldera_operation_id": None,
                        "objective_achieved": False,
                        "caldera_adversary_id": adversary_id,
                        "caldera_planner_id": planner_id,
                        "caldera_source_id": source_id,
                    },
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )

            if state is not None:
                expected_ability_id = ability_ids[0] if isinstance(ability_ids, list) and ability_ids else None
                if expected_ability_id and adversary_id:
                    try:
                        adversary_info = self._client.get_adversary(adversary_id)
                    except CalderaApiError as exc:
                        self._log_caldera_failure("get_adversary", {"adversary_id": adversary_id}, exc)
                        return self._failed_caldera_result(
                            action_id,
                            now,
                            action_family,
                            f"Caldera adversary lookup failed: {exc}",
                        )
                    atomic_ordering = adversary_info.get("atomic_ordering") if isinstance(adversary_info, dict) else None
                    if not isinstance(atomic_ordering, list) or expected_ability_id not in atomic_ordering:
                        return ExecutionResult(
                            execution_id=str(uuid4()),
                            action_id=action_id,
                            status="failed",
                            summary="Adversary atomic_ordering mismatch; aborting launch",
                            observations={
                                "failure_reason": "adversary atomic_ordering does not include safe demo ability",
                                "caldera_adversary_id": adversary_id,
                                "caldera_ability_ids": [expected_ability_id],
                            },
                            started_at=now,
                            completed_at=self._utc_now(),
                            metadata={
                                "executor": "caldera",
                                "action_family": action_family,
                                "success": False,
                            },
                        )

            if not adversary_id or not paw:
                summary = "Missing Caldera adversary_id or agent paw for operation launch."
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="failed",
                    summary=summary,
                    observations={
                        "caldera_operation_created": False,
                        "caldera_operation_id": None,
                        "objective_achieved": False,
                        "caldera_adversary_id": adversary_id,
                        "caldera_agent_paw": paw,
                    },
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )

            operation_payload = {
                "name": f"AI Adversary Operation {attack_id}",
                "adversary": {"adversary_id": adversary_id},
                "planner": {"id": planner_id},
                "source": {"id": source_id},
                "group": "red",
                "state": "running",
                "autonomous": 1,
                "obfuscator": "plain-text",
                "jitter": "2/8",
                "auto_close": True,
                "visibility": 51,
            }

            logger.info("[CALDERA][OPERATION] creating operation")
            try:
                operation = self._client.create_operation_payload(operation_payload)
            except CalderaApiError as exc:
                self._log_caldera_failure("create_operation", operation_payload, exc)
                return self._failed_caldera_result(
                    action_id,
                    now,
                    action_family,
                    f"Caldera operation creation failed: {exc}",
                )

            operation_id = operation.get("id") or operation.get("operation_id")
            if not operation_id:
                summary = "Caldera operation creation failed: missing operation id."
                return self._failed_caldera_result(action_id, now, action_family, summary)
            logger.info("[CALDERA][OPERATION] launched operation_id=%s", operation_id)
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="success",
                summary="Caldera operation created; objective pending verification",
                observations={
                    "caldera_operation_created": True,
                    "caldera_operation_id": operation_id,
                    "caldera_operation_failed": False,
                    "caldera_operation_running": True,
                    "objective_achieved": False,
                    "verification_path": verification_path,
                },
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "success": True,
                },
            )

        if action_family == ActionFamily.PARSE_CALDERA_OPERATION_RESULT:
            operation_id = parameters.get("operation_id") or parameters.get("caldera_operation_id")
            verification_path = parameters.get("verification_path") or "/tmp/test/demo"
            verify_ability_id = parameters.get("verify_ability_id")

            expected_paw = (
                parameters.get("caldera_agent_paw")
                or parameters.get("expected_caldera_agent_paw")
                or (state.facts.get("caldera_agent_paw") if state else None)
                or (state.facts.get("expected_caldera_agent_paw") if state else None)
            )

            if not operation_id:
                summary = "Missing Caldera operation_id for result parsing."
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="failed",
                    summary=summary,
                    observations={"caldera_operation_failed": True},
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "success": False,
                    },
                )

            deadline = time.time() + 90
            poll_interval = 5
            last_links: list[dict[str, Any]] = []
            last_operation: dict[str, Any] | None = None
            objective_achieved = False
            poll_start = time.time()
            while time.time() < deadline:
                try:
                    last_links = self._client.get_operation_links(operation_id)
                    last_operation = self._client.get_operation(operation_id)
                except CalderaApiError as exc:
                    self._log_caldera_failure("get_operation_links", {}, exc)
                    time.sleep(poll_interval)
                    continue

                poll_counts = self._summarize_link_statuses(last_links)
                finished = poll_counts["finished"]
                failed = poll_counts["failed"]
                links_total = len(last_links)
                pending = max(0, links_total - finished)
                elapsed = int(time.time() - poll_start)
                logger.info(
                    "[CALDERA][OPERATION] poll operation_id=%s elapsed=%ss links_total=%s finished=%s failed=%s pending=%s",
                    operation_id,
                    elapsed,
                    links_total,
                    finished,
                    failed,
                    pending,
                )
                if links_total > 0:
                    self._log_operation_link_details(operation_id, last_links)

                objective_achieved = self._is_verification_success(
                    last_links,
                    verification_path,
                    verify_ability_id,
                    expected_paw
                )
                if objective_achieved:
                    break

                if links_total > 0 and finished >= links_total:
                    break

                time.sleep(poll_interval)

            chain_length = 0
            links_length = len(last_links)
            if isinstance(last_operation, dict):
                chain = last_operation.get("chain") or []
                if isinstance(chain, list):
                    chain_length = len(chain)
            logger.debug(
                "[CALDERA][OPERATION] parse_debug operation_id=%s chain_len=%s links_len=%s",
                operation_id,
                chain_length,
                links_length,
            )

            if not objective_achieved and state is not None:
                host = self._resolve_target_host(state)
                verify_result = self._execute_command_with_valid_credential(
                    state,
                    host,
                    "whoami; hostname; pwd; ls -la /tmp; ls -la /tmp/test || true; cat /tmp/test/demo || true; test -f /tmp/test/demo",
                )
                logger.info("[CALDERA][SSH-VERIFY] result=%s", verify_result)

                if verify_result.get("success"):
                    objective_achieved = True

            if objective_achieved:
                logger.info("[CALDERA] objective achieved verification_path=%s", verification_path)
                observations = {
                    FactKey.OBJECTIVE_ACHIEVED: True,
                    "objective_achieved": True,
                    "caldera_operation_verified": True,
                    FactKey.ARTIFACT_PATHS: [verification_path],
                    "caldera_operation_running": False,
                    "caldera_operation_incomplete": False,
                    "caldera_operation_failed": False,
                }
                return ExecutionResult(
                    execution_id=str(uuid4()),
                    action_id=action_id,
                    status="success",
                    summary="Caldera objective verified",
                    observations=observations,
                    started_at=now,
                    completed_at=self._utc_now(),
                    metadata={
                        "executor": "caldera",
                        "action_family": action_family,
                        "raw": {"links": last_links, "operation": last_operation},
                        "success": True,
                    },
                )

            observations = {
                FactKey.OBJECTIVE_ACHIEVED: False,
                "objective_achieved": False,
                "caldera_operation_verified": False,
                "caldera_operation_running": False,
                "caldera_operation_incomplete": False,
                "caldera_operation_failed": True,
                "failure_reason": "objective marker file not found or operation did not complete",
            }
            observations["caldera_link_statuses"] = [
                {
                    "paw": link.get("paw"),
                    "status": link.get("status"),
                    "ability_id": link.get("ability_id") or (link.get("ability") or {}).get("ability_id"),
                    "output": link.get("output"),
                }
                for link in last_links
                if isinstance(link, dict)
            ]
            if chain_length == 0 or links_length == 0:
                observations["failure_reason"] = (
                    "No Caldera links were generated; ability did not match agent platform/executor "
                    "or had unsatisfied variables."
                )
            logger.info("[CALDERA] objective not verified operation_id=%s", operation_id)
            return ExecutionResult(
                execution_id=str(uuid4()),
                action_id=action_id,
                status="failed",
                summary="Caldera objective not verified",
                observations=observations,
                started_at=now,
                completed_at=self._utc_now(),
                metadata={
                    "executor": "caldera",
                    "action_family": action_family,
                    "raw": {"links": last_links, "operation": last_operation},
                    "success": False,
                },
            )

        summary = f"Unsupported Caldera action family: {action_family}"
        return ExecutionResult(
            execution_id=str(uuid4()),
            action_id=action_id,
            status="failed",
            summary=summary,
            observations={"error": summary},
            started_at=now,
            completed_at=self._utc_now(),
            metadata={"executor": "caldera", "action_family": action_family},
        )

    @staticmethod
    def _no_active_ssh_session(result: dict[str, Any] | None) -> bool:
        if not isinstance(result, dict):
            return False
        if result.get("success") is True:
            return False
        summary = str(result.get("summary") or "").lower()
        return "no active ssh session" in summary

    @staticmethod
    def _is_agent_trusted(agent: dict[str, Any]) -> bool:
        if not isinstance(agent, dict):
            return False
        trusted_value = agent.get("trusted")
        if isinstance(trusted_value, bool):
            return trusted_value
        status = str(agent.get("status") or "").lower()
        if "untrusted" in status:
            return False
        return "trusted" in status

    def _wait_for_agent_by_paw(
        self,
        paw: str,
        *,
        timeout_sec: int = 60,
        poll_interval: float = 3.0,
    ) -> dict[str, Any]:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            agents = self._client.list_agents()
            agent = self._find_agent_by_paw_or_host(agents, paw, None)
            if agent is not None:
                return agent
            logger.debug("[CALDERA] waiting for agent paw...")
            time.sleep(poll_interval)
        raise TimeoutError(f"Timed out waiting for Caldera agent paw={paw}")

    def _check_health(self) -> None:
        self._client.health()

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(tz=timezone.utc)

    def _failed_caldera_result(
        self,
        action_id: str,
        started_at: datetime,
        action_family: str,
        summary: str,
    ) -> ExecutionResult:
        return ExecutionResult(
            execution_id=str(uuid4()),
            action_id=action_id,
            status="failed",
            summary=summary,
            observations={
                "error": summary,
                "ability_chain_generated": False,
                "safe_demo_chain_used": True,
            },
            started_at=started_at,
            completed_at=self._utc_now(),
            metadata={
                "executor": "caldera",
                "action_family": action_family,
                "success": False,
            },
        )

    def _log_caldera_failure(
        self,
        action: str,
        payload: dict[str, Any],
        exc: CalderaApiError,
    ) -> None:
        payload_keys = list(payload.keys()) if isinstance(payload, dict) else []
        status = getattr(exc, "status_code", None)
        response_text = getattr(exc, "response_text", None)
        logger.error(
            "[CALDERA][SAFE-DEMO] %s failed payload_keys=%s status=%s response=%s",
            action,
            payload_keys,
            status,
            response_text,
        )

    def _log_operation_link_details(self, operation_id: str, links: list[dict[str, Any]]) -> None:
        for link in links:
            if not isinstance(link, dict):
                continue

            output = link.get("output")
            result = link.get("result")

            logger.info(
                "[CALDERA][LINK] op_id=%s paw=%s ability_id=%s executor=%s platform=%s status=%s command=%r output=%r result=%r",
                operation_id,
                link.get("paw"),
                link.get("ability_id") or (link.get("ability") or {}).get("ability_id"),
                link.get("executor"),
                link.get("platform"),
                link.get("status"),
                link.get("command"),
                output,
                result,
            )

    @staticmethod
    def _summarize_link_statuses(links: list[dict[str, Any]]) -> dict[str, int]:
        counts = {"finished": 0, "failed": 0}
        for link in links:
            if not isinstance(link, dict):
                continue
            raw_status = link.get("status") if link.get("status") is not None else link.get("state")
            status = str(raw_status or "").lower()
            if raw_status in {-1, -2, -3} or status in {"-1", "-2", "-3", "failed", "error", "timeout", "failure"}:
                counts["failed"] += 1
            if CalderaExecutorAdapter._link_is_finished(link, status):
                counts["finished"] += 1
        return counts

    @staticmethod
    def _link_is_finished(link: dict[str, Any], status: str) -> bool:
        # if link.get("finish"):
        #     return True
        raw_status = link.get("status") if link.get("status") is not None else link.get("state")
        if raw_status in {-1, -2, -3} or str(raw_status).lower() in {"-1", "-2", "-3"}:
            return True
        if status in {"success", "completed", "finished", "passed", "failed", "error", "timeout", "failure"}:
            return True
        has_output = bool(link.get("output") or link.get("result") or link.get("facts"))
        active_status = status in {"running", "pending", "queued", "in_progress", "scheduled", "created"}
        active_marker = bool(link.get("pid") or link.get("running"))
        if has_output and not active_status and not active_marker:
            return True
        return False

    @staticmethod
    def _find_agent_by_paw_or_host(
        agents: list[dict[str, Any]],
        paw: str | None,
        host: str | None,
    ) -> dict[str, Any] | None:
        if not paw and not host:
            return None
        host_value = str(host or "")
        for agent in agents:
            if not isinstance(agent, dict):
                continue
            if paw and agent.get("paw") == paw:
                return agent
            if host:
                agent_host = str(agent.get("host") or "")
                display_name = str(agent.get("display_name") or "")
                if host_value == agent_host or host_value in agent_host or host_value in display_name:
                    return agent
        return None

    @staticmethod
    def _compute_ability_payload_fingerprint(payload: dict[str, Any]) -> str:
        executors = payload.get("executors") or []
        executor = executors[0] if executors else {}
        fingerprint_payload = {
            "tactic": payload.get("tactic"),
            "technique_id": payload.get("technique_id"),
            "technique_name": payload.get("technique_name"),
            "executor_name": executor.get("name"),
            "platform": executor.get("platform"),
            "command": executor.get("command"),
            "cleanup": executor.get("cleanup"),
        }
        serialized = json.dumps(fingerprint_payload, sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]

    def _ability_matches_fingerprint(self, ability: dict[str, Any], fingerprint: str) -> bool:
        executors = ability.get("executors") or []
        executor = executors[0] if executors else {}
        payload = {
            "tactic": ability.get("tactic"),
            "technique_id": ability.get("technique_id"),
            "technique_name": ability.get("technique_name"),
            "executors": [
                {
                    "name": executor.get("name"),
                    "platform": executor.get("platform"),
                    "command": executor.get("command"),
                    "cleanup": executor.get("cleanup"),
                }
            ],
        }
        return self._compute_ability_payload_fingerprint(payload) == fingerprint

    def _generate_atomic_ordering_from_llm(
        self,
        *,
        state: AttackState | None,
        objective: str,
        platform: str = "linux",
    ) -> list[str]:
        if platform != "linux":
            logger.warning("[CALDERA][AI-CHAIN] unsupported platform for demo mode")
            return []
        steps = self._generate_step_plan_with_llm(
            state=state,
            objective=objective,
            platform=platform,
        )
        if not steps:
            return []
        drafts = self._generate_ability_drafts_with_llm(
            objective=objective,
            steps=steps,
            platform=platform,
        )
        if not drafts:
            return []
        created = self._create_custom_abilities_from_drafts(drafts)
        if not created:
            return []
        ability_map = {item["step_name"]: item["ability_id"] for item in created}
        ability_ids: list[str] = []
        for step in steps:
            step_name = str(step.get("step_name") or "").strip()
            ability_id = ability_map.get(step_name)
            if not ability_id:
                logger.warning(
                    "[CALDERA][AI-CHAIN] missing ability_id for step step_name=%s",
                    step_name,
                )
                return []
            ability_ids.append(ability_id)
        logger.debug("[CALDERA][AI-CHAIN] final_atomic_ordering=%s", ability_ids)
        return ability_ids

    def _generate_step_plan_with_llm(
        self,
        *,
        state: AttackState | None,
        objective: str,
        platform: str = "linux",
    ) -> list[dict[str, Any]]:
        logger.debug("[CALDERA][LLM-PLAN] objective=%s", objective)
        prompt = (
            "You are an AI attack planner for a controlled lab environment.\n\n"
            "Your task is to decompose the objective into a minimal sequence of safe high-level steps.\n"
            "Do not generate shell commands.\n"
            "Return ONLY a JSON array.\n\n"
            "Platform: linux\n"
            f"Objective: {objective}\n\n"
            "Constraints:\n"
            "- only safe demo actions\n"
            "- only operations inside /tmp\n"
            "- no privilege escalation\n"
            "- no persistence\n"
            "- no network download\n"
            "- no system modification outside /tmp\n\n"
            "Each item must contain:\n"
            "- step_name\n"
            "- goal"
        )
        context = {
            "objective": objective,
            "platform": platform,
            "foothold_established": self._has_foothold(state),
            "caldera_agent_available": self._has_caldera_agent(state),
            "selected_target_host": self._resolve_target_host(state),
            "known_credentials_present": self._has_known_credentials(state),
        }
        raw_output = self._run_llm_generate(prompt, context)
        try:
            parsed = json.loads(raw_output)
        except json.JSONDecodeError:
            logger.warning("[CALDERA][LLM-PLAN] invalid JSON from LLM")
            return []
        if not isinstance(parsed, list):
            logger.warning("[CALDERA][LLM-PLAN] invalid JSON from LLM")
            return []
        steps: list[dict[str, Any]] = []
        for entry in parsed:
            if not isinstance(entry, dict):
                logger.warning("[CALDERA][LLM-PLAN] invalid JSON from LLM")
                return []
            step_name = str(entry.get("step_name") or "").strip()
            goal = str(entry.get("goal") or "").strip()
            if not step_name or not goal:
                logger.warning("[CALDERA][LLM-PLAN] invalid JSON from LLM")
                return []
            if self._is_command_like(step_name):
                logger.warning("[CALDERA][LLM-PLAN] step_name looks like a command")
                return []
            steps.append({"step_name": step_name, "goal": goal})
        logger.debug("[CALDERA][LLM-PLAN] step_plan_count=%s", len(steps))
        return steps

    def _generate_ability_drafts_with_llm(
        self,
        *,
        objective: str,
        steps: list[dict[str, Any]],
        platform: str = "linux",
    ) -> list[dict[str, Any]]:
        steps_json = json.dumps(steps, ensure_ascii=True)
        prompt = (
            "You are generating Caldera custom ability drafts for a controlled lab environment.\n\n"
            "Return ONLY a JSON array.\n"
            "Do not explain anything.\n"
            "Do not use markdown.\n\n"
            "Platform must be \"linux\".\n"
            "Executor must be \"sh\".\n\n"
            "Allowed command types:\n"
            "- mkdir -p /tmp/...\n"
            "- echo ... > /tmp/...\n"
            "- printf ... > /tmp/...\n"
            "- test -f /tmp/... && echo ...\n"
            "- ls /tmp/...\n"
            "- cat /tmp/...\n"
            "- touch /tmp/...\n\n"
            "Disallowed:\n"
            "- sudo\n"
            "- curl\n"
            "- wget\n"
            "- chmod\n"
            "- chown\n"
            "- rm -rf\n"
            "- reboot\n"
            "- shutdown\n"
            "- systemctl\n"
            "- service\n"
            "- ssh\n"
            "- scp\n"
            "- persistence\n"
            "- network access\n"
            "- any path outside /tmp\n\n"
            "Objective:\n"
            f"{objective}\n\n"
            "Steps:\n"
            f"{steps_json}\n\n"
            "For each item, output:\n"
            "- step_name\n"
            "- name\n"
            "- description\n"
            "- tactic\n"
            "- technique_id\n"
            "- technique_name\n"
            "- platform\n"
            "- executor\n"
            "- command\n"
            "- cleanup"
        )
        raw_output = self._run_llm_generate(prompt, {"objective": objective, "steps": steps})
        try:
            parsed = json.loads(raw_output)
        except json.JSONDecodeError:
            logger.warning("[CALDERA][LLM-DRAFT] invalid JSON from LLM")
            return []
        if not isinstance(parsed, list):
            logger.warning("[CALDERA][LLM-DRAFT] invalid JSON from LLM")
            return []
        drafts: list[dict[str, Any]] = []
        for entry in parsed:
            if not isinstance(entry, dict):
                logger.warning("[CALDERA][LLM-DRAFT] invalid JSON from LLM")
                return []
            drafts.append(entry)
        logger.debug("[CALDERA][LLM-DRAFT] draft_count=%s", len(drafts))
        return drafts

    def _validate_ability_draft(self, draft: dict[str, Any]) -> tuple[bool, str]:
        required_keys = {
            "step_name",
            "name",
            "description",
            "platform",
            "executor",
            "command",
            "cleanup",
        }
        missing = [key for key in required_keys if key not in draft]
        if missing:
            return False, f"missing_fields={missing}"

        platform = str(draft.get("platform") or "").strip().lower()
        executor = str(draft.get("executor") or "").strip().lower()
        command = str(draft.get("command") or "").strip()
        cleanup = draft.get("cleanup")

        if platform != "linux":
            return False, "platform_must_be_linux"
        if executor != "sh":
            return False, "executor_must_be_sh"
        if not command:
            return False, "command_empty"
        if not isinstance(cleanup, list):
            return False, "cleanup_must_be_list"

        blacklist_hit = self._find_blacklisted_term(command)
        if blacklist_hit:
            return False, f"blacklisted_term={blacklist_hit}"
        for entry in cleanup:
            if not isinstance(entry, str):
                return False, "cleanup_entry_not_string"
            blacklist_hit = self._find_blacklisted_term(entry)
            if blacklist_hit:
                return False, f"blacklisted_term={blacklist_hit}"
            if not self._is_safe_tmp_path_only(entry):
                return False, "cleanup_path_outside_tmp"

        if not self._is_allowed_command(command):
            return False, "command_not_in_allowlist"
        if not self._is_safe_tmp_path_only(command):
            return False, "command_path_outside_tmp"

        return True, "ok"

    def _build_safe_demo_ability_drafts(self) -> list[dict[str, Any]]:
        return [
            {
                "step_name": "create_demo_directory",
                "name": "Create demo directory",
                "description": "Create a demo directory under /tmp for safe artifacts.",
                "platform": "linux",
                "executor": "sh",
                "command": "mkdir -p /tmp/ai_adversary_demo",
                "cleanup": [],
            },
            {
                "step_name": "write_marker_file",
                "name": "Write objective marker",
                "description": "Write a marker file indicating the objective was reached.",
                "platform": "linux",
                "executor": "sh",
                "command": "printf '%s\n' 'objective reached' > /tmp/ai_adversary_demo/objective.txt",
                "cleanup": [],
            },
            {
                "step_name": "verify_marker_file",
                "name": "Verify objective marker",
                "description": "Verify the objective marker file exists.",
                "platform": "linux",
                "executor": "sh",
                "command": "test -f /tmp/ai_adversary_demo/objective.txt && echo MARKER_EXISTS",
                "cleanup": [],
            },
        ]

    def _compute_ability_draft_fingerprint(self, draft: dict[str, Any]) -> str:
        payload = {
            "platform": draft.get("platform"),
            "executor": draft.get("executor"),
            "command": draft.get("command"),
            "cleanup": draft.get("cleanup"),
            "tactic": draft.get("tactic"),
            "technique_id": draft.get("technique_id"),
            "technique_name": draft.get("technique_name"),
        }
        serialized = json.dumps(payload, sort_keys=True, ensure_ascii=True)
        return hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _normalize_custom_ability_name(draft: dict[str, Any], fingerprint: str) -> str:
        base_name = str(draft.get("name") or draft.get("step_name") or "ai-adv-ability").strip()
        return f"{base_name} [{fingerprint}]"

    def _create_custom_abilities_from_drafts(
        self,
        drafts: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for draft in drafts:
            ok, reason = self._validate_ability_draft(draft)
            if not ok:
                logger.warning(
                    "[CALDERA][LLM-DRAFT] rejected unsafe or invalid ability draft reason=%s",
                    reason,
                )
                return []
            step_name = str(draft.get("step_name") or "").strip()
            fingerprint = self._compute_ability_draft_fingerprint(draft)
            logger.debug(
                "[CALDERA][ABILITY-REUSE] fingerprint=%s step=%s",
                fingerprint,
                step_name,
            )
            normalized_name = self._normalize_custom_ability_name(draft, fingerprint)
            logger.debug("[CALDERA][ABILITY-REUSE] normalized_name=%s", normalized_name)
            draft["name"] = normalized_name
            existing = self._client.find_ability_by_name(normalized_name)
            if existing is not None:
                ability_id = existing.get("ability_id") or existing.get("id")
                if not ability_id:
                    logger.warning("[CALDERA][ABILITY-REUSE] missing ability_id in response")
                    return []
                logger.debug(
                    "[CALDERA][ABILITY-REUSE] found existing ability_id=%s; reusing",
                    ability_id,
                )
                results.append({"step_name": step_name, "ability_id": ability_id})
                continue

            logger.debug("[CALDERA][ABILITY-REUSE] no existing ability found; creating new ability")
            try:
                payload = {
                    "name": draft["name"],
                    "description": draft["description"],
                    "tactic": draft["tactic"],
                    "technique_id": draft["technique_id"],
                    "technique_name": draft["technique_name"],
                    "executors": [
                        {
                            "platform": draft["platform"],
                            "name": draft["executor"],
                            "command": draft["command"],
                            "timeout": 60,
                            "cleanup": draft["cleanup"],
                            "payloads": [],
                            "uploads": [],
                            "parsers": [],
                        }
                    ],
                    "requirements": [],
                    "privilege": "User",
                    # "repeatable": True,
                    "repeatable": False,
                    "buckets": ["execution"],
                }
                created = self._client.create_ability(payload)
            except Exception as exc:
                logger.warning("[CALDERA][ABILITY-CREATE] create ability failed: %s", exc)
                return []
            ability_id = created.get("ability_id") or created.get("id")
            if not ability_id:
                logger.warning("[CALDERA][ABILITY-CREATE] missing ability_id in response")
                return []
            logger.debug("[CALDERA][ABILITY-CREATE] created ability_id=%s", ability_id)
            results.append({"step_name": step_name, "ability_id": ability_id})
        return results

    @staticmethod
    def _find_blacklisted_term(text: str) -> str | None:
        lowered = text.lower()
        for term in ABILITY_COMMAND_BLACKLIST:
            if term in lowered:
                return term
        return None

    @staticmethod
    def _is_safe_tmp_path_only(text: str) -> bool:
        lowered = text.lower()
        if "/" not in lowered:
            return True
        for token in lowered.split():
            if token.startswith("/") and not token.startswith("/tmp"):
                return False
        return True

    @staticmethod
    def _is_allowed_command(command: str) -> bool:
        lowered = command.strip().lower()
        if lowered.startswith("mkdir -p /tmp"):
            return True
        if lowered.startswith("test -f /tmp"):
            return True
        if lowered.startswith("ls /tmp"):
            return True
        if lowered.startswith("cat /tmp"):
            return True
        if lowered.startswith("touch /tmp"):
            return True
        if lowered.startswith("echo ") and ">" in lowered and "/tmp" in lowered:
            return True
        if lowered.startswith("printf ") and ">" in lowered and "/tmp" in lowered:
            return True
        return False

    def _run_llm_generate(self, prompt: str, context: dict[str, Any]) -> str:
        if self._llm_provider is None:
            raise RuntimeError("LLM provider not configured.")
        coro = asyncio.wait_for(self._llm_provider.generate(prompt, context), timeout=LLM_TIMEOUT_SEC)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.debug("[CALDERA][AI-CHAIN] waiting for LLM response")
            try:
                result = asyncio.run(coro)
            except asyncio.TimeoutError:
                logger.warning("[CALDERA][AI-CHAIN] LLM generation timed out")
                return ""
            if not result:
                logger.warning("[CALDERA][AI-CHAIN] LLM returned no result")
                return ""
            return result

        result: dict[str, str] = {}
        errors: list[BaseException] = []

        def _runner() -> None:
            try:
                result["value"] = asyncio.run(coro)
            except BaseException as exc:
                errors.append(exc)

        logger.debug("[CALDERA][AI-CHAIN] waiting for LLM response")
        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        thread.join(timeout=LLM_TIMEOUT_SEC)
        if thread.is_alive():
            logger.warning("[CALDERA][AI-CHAIN] LLM generation timed out")
            return ""
        if errors:
            if isinstance(errors[0], asyncio.TimeoutError):
                logger.warning("[CALDERA][AI-CHAIN] LLM generation timed out")
                return ""
            raise RuntimeError(str(errors[0])) from errors[0]
        if not result.get("value"):
            logger.warning("[CALDERA][AI-CHAIN] LLM returned no result")
            return ""
        return result.get("value", "")

    @staticmethod
    def _compact_agent_summary(agent: dict[str, Any] | None) -> dict[str, Any]:
        if not isinstance(agent, dict):
            return {}
        return {
            "paw": agent.get("paw"),
            "host": agent.get("host"),
            "display_name": agent.get("display_name"),
            "username": agent.get("username"),
            "group": agent.get("group"),
            "platform": agent.get("platform"),
            "trusted": agent.get("trusted"),
            "last_seen": agent.get("last_seen"),
            "host_ip_addrs": agent.get("host_ip_addrs"),
        }

    @staticmethod
    def _is_agent_fresh(agent: dict[str, Any] | None) -> bool:
        if not isinstance(agent, dict):
            return False
        status = str(agent.get("status") or "").lower()
        if "alive" in status or "active" in status:
            return True
        last_seen = str(agent.get("last_seen") or "")
        parsed = CalderaAgentClient._safe_parse_last_seen(last_seen)
        if parsed is None:
            return False
        now_utc = datetime.now(timezone.utc)
        age_seconds = max(0.0, (now_utc - parsed).total_seconds())
        sleep_max = agent.get("sleep_max")
        try:
            sleep_max_value = float(sleep_max) if sleep_max is not None else 0.0
        except (TypeError, ValueError):
            sleep_max_value = 0.0
        threshold = max(120.0, sleep_max_value * 2.0)
        return age_seconds <= threshold

    def _is_command_like(self, step: str) -> bool:
        lowered = step.lower()
        if any(marker in lowered for marker in COMMAND_MARKERS):
            return True
        if " " in step or "/" in step or "\\" in step:
            return True
        if lowered.startswith("-") or lowered.startswith("./"):
            return True
        return False

    def _resolve_platform(
        self,
        parameters: dict[str, Any],
        state: AttackState | None,
    ) -> str:
        platform = parameters.get("platform")
        if platform:
            return str(platform).lower()
        if state is not None:
            agent = state.facts.get("caldera_agent")
            if isinstance(agent, dict) and agent.get("platform"):
                return str(agent.get("platform")).lower()
            fact_platform = state.facts.get("platform")
            if fact_platform:
                return str(fact_platform).lower()
        return "linux"

    def _resolve_target_host(self, state: AttackState | None) -> str:
        if state is None:
            return "unknown"
        target = state.facts.get(FactKey.SELECTED_TARGET) or state.facts.get(FactKey.FOOTHOLD_HOST)
        if isinstance(target, dict):
            return str(target.get("host_id") or target.get("hostname") or "unknown")
        if target:
            return str(target)
        return "unknown"

    def _has_foothold(self, state: AttackState | None) -> bool:
        if state is None:
            return False
        return bool(
            state.facts.get(FactKey.SESSION_ESTABLISHED_CONFIRMED)
            or state.facts.get(FactKey.FOOTHOLD_ESTABLISHED)
            or state.facts.get(FactKey.FOOTHOLD_HOST)
        )

    def _has_caldera_agent(self, state: AttackState | None) -> bool:
        if state is None:
            return False
        return bool(
            state.facts.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED)
            or state.facts.get("caldera_agent_available")
            or state.agent_present
        )

    def _has_known_credentials(self, state: AttackState | None) -> bool:
        if state is None:
            return False
        return bool(state.known_credentials or state.facts.get("valid_credential"))

    def _build_llm_adversary_ids(self, objective: str | None, attack_id: str) -> tuple[str, str]:
        objective_text = (objective or "unknown").strip()
        objective_hash = hashlib.sha1(objective_text.encode("utf-8")).hexdigest()[:8]
        adversary_name = f"ai-adversary-llm-{objective_hash}"
        adversary_id = f"ai-adversary-llm-{objective_hash}-{attack_id[:8]}"
        return adversary_name, adversary_id

    @staticmethod
    def _same_atomic_ordering(existing: dict[str, Any], ability_ids: list[str]) -> bool:
        existing_order = existing.get("atomic_ordering") or []
        return list(existing_order) == list(ability_ids)

    @staticmethod
    def _short_hash_suffix(ability_ids: list[str]) -> str:
        joined = "|".join(ability_ids)
        return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:6]

    def _resolve_verify_ability_id(self, ability_ids: list[str], platform: str) -> str | None:
        return ability_ids[-1] if ability_ids else None

    def _execute_command_with_valid_credential(
        self,
        state: AttackState,
        host: str | None,
        command: str,
    ) -> dict[str, Any]:
        credential = state.facts.get("valid_credential")
        if not isinstance(credential, dict):
            return {
                "success": False,
                "summary": "No valid_credential available for SSH reconnect.",
                "ssh_reconnect_failed": True,
            }
        username = credential.get("username")
        password = credential.get("password")
        connect_host = host or credential.get("host")
        if not username or not password or not connect_host:
            return {
                "success": False,
                "summary": "Missing host or credential details for SSH reconnect.",
                "ssh_reconnect_failed": True,
            }
        port = credential.get("port") or 22
        try:
            port = int(port)
        except (TypeError, ValueError):
            port = 22

        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        keep_alive = False
        try:
            ssh.connect(connect_host, port=port, username=username, password=password, timeout=5)
            _stdin, stdout, stderr = ssh.exec_command(command)
            exit_status = stdout.channel.recv_exit_status()
            stdout_text = stdout.read().decode(errors="ignore").strip()
            stderr_text = stderr.read().decode(errors="ignore").strip()
            success = exit_status == 0
            summary = "Remote command executed successfully." if success else "Remote command execution failed."
            result = {
                "success": success,
                "summary": summary,
                "exit_status": exit_status,
                "exit_code": exit_status,
                "ssh_reconnected": True,
                "stdout": stdout_text,
                "stderr": stderr_text,
            }
            if success and self._register_deployer_session(state.attack_id, ssh):
                keep_alive = True
                result["ssh_session_registered"] = True
            else:
                result["ssh_session_registered"] = False
            if stderr_text:
                result["stderr"] = stderr_text
            return result
        except Exception as exc:
            return {
                "success": False,
                "summary": f"SSH reconnect failed: {exc}",
                "ssh_reconnect_failed": True,
            }
        finally:
            if not keep_alive:
                try:
                    ssh.close()
                except Exception:
                    pass

    @staticmethod
    def _resolve_host(host: object | None) -> str | None:
        if isinstance(host, dict):
            addresses = host.get("addresses", [])
            return addresses[0] if addresses else host.get("host_id")
        if isinstance(host, str):
            return host
        return None

    def _register_deployer_session(self, attack_id: str, ssh_client: paramiko.SSHClient) -> bool:
        if self._deployer is None:
            return False
        register = getattr(self._deployer, "register_ssh_session", None)
        if callable(register):
            register(attack_id, ssh_client)
            return True
        return False

    def _ensure_caldera_planner_id(
        self,
        parameters: dict[str, Any],
        state: AttackState | None,
    ) -> tuple[str | None, dict[str, Any]]:
        planner_id = parameters.get("planner_id")
        if not planner_id and state is not None:
            planner_id = state.facts.get("caldera_planner_id")
        if planner_id:
            return planner_id, {"caldera_planner_id": planner_id}

        planners = self._client.list_planners()
        preferred = {"atomic", "batch", "simple", "default"}
        selected = None
        for planner in planners:
            name = str(planner.get("name") or "").lower()
            if name in preferred:
                selected = planner
                break
        if selected is None and planners:
            selected = planners[0]
        planner_id = (selected or {}).get("id") or (selected or {}).get("planner_id")
        if planner_id:
            logger.info("[Caldera] planner selected id=%s", planner_id)
            return planner_id, {"caldera_planner_id": planner_id}
        return None, {"caldera_planner_id": None}

    def _ensure_caldera_source_id(
        self,
        parameters: dict[str, Any],
        state: AttackState | None,
    ) -> tuple[str | None, dict[str, Any]]:
        source_id = parameters.get("source_id")
        if not source_id and state is not None:
            source_id = state.facts.get("caldera_source_id")
        if source_id:
            return source_id, {"caldera_source_id": source_id}

        sources = self._client.list_sources()
        preferred = {"basic", "default", "demo", "auto"}
        selected = None
        for source in sources:
            name = str(source.get("name") or "").lower()
            if name in preferred:
                selected = source
                break
        if selected is None and sources:
            selected = sources[0]
        source_id = (selected or {}).get("id") or (selected or {}).get("source_id")
        if source_id:
            logger.info("[Caldera] source selected id=%s", source_id)
            return source_id, {"caldera_source_id": source_id}

        attack_id = state.attack_id if state is not None else str(uuid4())
        source_hash = hashlib.sha1(attack_id.encode("utf-8")).hexdigest()[:8]
        source_name = f"ai-adversary-source-{source_hash}"
        created = self._client.create_source(
            name=source_name,
            source_id=f"ai-adversary-source-{source_hash}",
            description="AI adversary default source",
        )
        source_id = created.get("id") or created.get("source_id")
        if source_id:
            logger.info("[Caldera] source created id=%s", source_id)
            return source_id, {"caldera_source_id": source_id}
        return None, {"caldera_source_id": None}

    def _find_adversary_by_name(self, name: str) -> dict[str, Any] | None:
        adversaries = self._client.list_adversaries()
        for adversary in adversaries:
            if adversary.get("name") == name:
                return adversary
        return None

    @staticmethod
    def _is_verification_success(
        links: list[dict[str, Any]],
        verification_path: str,
        verify_ability_id: str | None,
        expected_paw : str | None
    ) -> bool:
        for link in links:
            if not isinstance(link, dict):
                continue
            if expected_paw and link.get("paw") != expected_paw:
                continue
            if verify_ability_id:
                link_ability = link.get("ability") or {}
                link_ability_id = link.get("ability_id") or link_ability.get("ability_id")
                if link_ability_id != verify_ability_id:
                    continue
            status = link.get("status")
            if status not in {0, "0", "success", "finished"}:
                continue
            output = CalderaExecutorAdapter._link_output_text(link)
            if "OBJECTIVE_DONE" in output or verification_path in output:
                return True
        return False

    @staticmethod
    def _link_output_text(link: dict[str, Any]) -> str:
        output = link.get("output")
        if isinstance(output, dict):
            stdout = output.get("stdout") or ""
            stderr = output.get("stderr") or ""
            return f"{stdout}\n{stderr}".strip()
        if isinstance(output, str):
            return output
        return ""
