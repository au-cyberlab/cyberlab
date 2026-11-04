from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from core.types import ExecutionResult, HostRecord
from state.models import AttackState
from core.constants.facts import FactKey

logger = logging.getLogger(__name__)


class FeedbackProcessor:
    """State-updating feedback processor gated by confirmed evidence."""

    processor_name = "simple-feedback-processor"

    async def process(self, state: AttackState, result: ExecutionResult) -> dict[str, Any]:
        observations = dict(result.observations)

        # Always update privilege facts if present (decoupled from credentials)
        if FactKey.PRIVILEGE_CONFIRMED in observations:
            self._maybe_update_privilege_confirmed(state, observations)
        if FactKey.PERSISTENCE_ESTABLISHED_USER in observations:
            state.facts[FactKey.PERSISTENCE_ESTABLISHED_USER] = observations[
                FactKey.PERSISTENCE_ESTABLISHED_USER
            ]
        if FactKey.PERSISTENCE_METHOD in observations:
            state.facts[FactKey.PERSISTENCE_METHOD] = observations[FactKey.PERSISTENCE_METHOD]
        if FactKey.PERSISTENCE_PATH in observations:
            state.facts[FactKey.PERSISTENCE_PATH] = observations[FactKey.PERSISTENCE_PATH]

        if FactKey.LOCAL_HOST_IP in observations and observations.get(FactKey.LOCAL_HOST_IP):
            state.facts[FactKey.LOCAL_HOST_IP] = observations[FactKey.LOCAL_HOST_IP]
        environment_scanned = self._mark_environment_scanned(state, observations)
        if FactKey.SUBNET in observations and observations.get(FactKey.SUBNET):
            state.facts[FactKey.SUBNET] = observations[FactKey.SUBNET]
        discovered_updates = self._merge_discovered_hosts(state, observations)
        candidate_updates = self._update_candidate_hosts(state, observations)
        target_updates = self._update_selected_target(state, observations)
        session_updates = self._update_session(state, observations)
        bruteforce_updates = self._update_bruteforce_facts(state, observations)
        linux_state_updates = self._update_linux_state(state, observations)
        privilege_info_updated = self._update_privilege_info(state, observations)
        objective_marked = self._mark_objective_progress(state, observations)

        self._prune_runtime_facts(state)

        state.updated_at = self._utc_now()

        if environment_scanned:
            logger.debug(
                "[STATE AFTER SCAN] discovered_hosts_count=%s candidate_targets_count=%s subnet=%s",
                len(getattr(state, "discovered_hosts", []) or []),
                len(getattr(state, "candidate_targets", []) or []),
                state.facts.get(FactKey.SUBNET),
            )

        return {
            "execution_id": result.execution_id,
            "action_id": result.action_id,
            "status": result.status,
            "updates": {
                "environment_scanned": environment_scanned,
                "discovered_hosts_added": discovered_updates,
                "candidate_targets_added": candidate_updates,
                "selected_target_updated": target_updates,
                "compromised_hosts_added": session_updates,
                "bruteforce_facts_updated": bruteforce_updates,
                "linux_state_updated": linux_state_updates,
                "privilege_info_updated": privilege_info_updated,
                "credentials_added": self._update_credentials(state, observations),
                "caldera_status_updated": self._update_caldera_status(state, observations),
                "caldera_integration_updated": self._update_caldera_integration(state, result, observations),
                "caldera_adversary_updated": self._update_caldera_adversary_facts(state, observations),
                "objective_marked": objective_marked,
            },
            "observations": observations,
            "processor": self.processor_name,
            "processed_at": state.updated_at.isoformat(),
        }

    def _update_candidate_hosts(self, state: AttackState, observations: dict[str, Any]) -> int:
        candidates = observations.get(FactKey.CANDIDATE_HOSTS) or observations.get("candidate_hosts")
        local_ip = observations.get(FactKey.LOCAL_HOST_IP) or state.facts.get(FactKey.LOCAL_HOST_IP)
        if not candidates:
            discovered_hosts = observations.get("discovered_hosts")
            if isinstance(discovered_hosts, list):
                candidates = []
                for host in discovered_hosts:
                    host_id = host.get("host_id")
                    if not host_id:
                        addresses = host.get("addresses")
                        if isinstance(addresses, list) and addresses:
                            host_id = addresses[0]
                    if host_id and not self._is_self_host(str(host_id), local_ip):
                        candidates.append(host_id)
                    elif host_id:
                        logger.debug("[SCAN] Skipping self host in candidate update: %s", host_id)
        if candidates:
            filtered_candidates = []
            for item in candidates:
                if isinstance(item, dict):
                    host_id = item.get("host_id") or (item.get("addresses") or [None])[0]
                else:
                    host_id = item
                if host_id and self._is_self_host(str(host_id), local_ip):
                    logger.debug("[SCAN] Skipping self host in candidate update: %s", host_id)
                    continue
                filtered_candidates.append(item)
            state.facts[FactKey.CANDIDATE_HOSTS] = filtered_candidates
            candidate_targets: list[str] = []
            for item in filtered_candidates:
                if isinstance(item, dict):
                    host_id = item.get("host_id")
                    if not host_id:
                        addresses = item.get("addresses")
                        if isinstance(addresses, list) and addresses:
                            host_id = addresses[0]
                    if host_id and not self._is_self_host(str(host_id), local_ip):
                        candidate_targets.append(str(host_id))
                    elif host_id:
                        logger.debug("[SCAN] Skipping self host in candidate update: %s", host_id)
                else:
                    if not self._is_self_host(str(item), local_ip):
                        candidate_targets.append(str(item))
                    else:
                        logger.debug("[SCAN] Skipping self host in candidate update: %s", item)
            state.candidate_targets = candidate_targets
            return len(filtered_candidates)
        return 0

    def _update_selected_target(self, state: AttackState, observations: dict[str, Any]) -> bool:
        selected = observations.get(FactKey.SELECTED_TARGET)
        if selected:
            state.facts[FactKey.SELECTED_TARGET] = selected
            state.facts[FactKey.TARGET_SELECTED_CONFIRMED] = True
            return True
        return False

    def _mark_environment_scanned(self, state: AttackState, observations: dict[str, Any]) -> bool:
        if not bool(observations.get(FactKey.ENVIRONMENT_SCANNED_CONFIRMED, False)):
            return False

        state.facts[FactKey.ENVIRONMENT_SCANNED_CONFIRMED] = True
        state.facts[FactKey.SCAN_COMPLETED] = True
        return True

    def _merge_discovered_hosts(self, state: AttackState, observations: dict[str, Any]) -> int:
        if not bool(observations.get(FactKey.ENVIRONMENT_SCANNED_CONFIRMED, False)):
            return 0

        discovered_hosts = observations.get("discovered_hosts")
        if not isinstance(discovered_hosts, list):
            return 0

        existing_ids = {getattr(host, "host_id", None) for host in state.discovered_hosts}
        added = 0
        for host_payload in discovered_hosts:
            if not isinstance(host_payload, dict):
                continue
            host = HostRecord.model_validate(host_payload)
            host_id = getattr(host, "host_id", None)
            if host_id in existing_ids:
                continue
            state.discovered_hosts.append(host)
            existing_ids.add(host_id)
            added += 1
        return added



    def _update_session(self, state: AttackState, observations: dict[str, Any]) -> int:
        has_session_evidence = (
            FactKey.SESSION_ESTABLISHED_CONFIRMED in observations
            or FactKey.FOOTHOLD_HOST in observations
        )
        if not has_session_evidence:
            logger.debug("[SESSION] No session evidence in observations; preserving state")
            return 0

        session_confirmed = bool(observations.get(FactKey.SESSION_ESTABLISHED_CONFIRMED, False))
        foothold_host = observations.get(FactKey.FOOTHOLD_HOST)
        if session_confirmed and foothold_host:
            if foothold_host not in state.compromised_hosts:
                state.compromised_hosts.append(foothold_host)
            state.facts[FactKey.SESSION_ESTABLISHED_CONFIRMED] = True
            state.facts[FactKey.FOOTHOLD_ESTABLISHED] = True
            state.facts[FactKey.FOOTHOLD_HOST] = foothold_host
            foothold_method = observations.get(FactKey.FOOTHOLD_METHOD) or "ssh_bruteforce"
            state.facts[FactKey.FOOTHOLD_METHOD] = foothold_method
            state.facts["has_foothold"] = True
            state.session_established = True
            logger.info("[STATE] Confirmed foothold on %s via %s", foothold_host, foothold_method)
            logger.debug("[SESSION] Session confirmed; state set to established")
            return 1

        if FactKey.SESSION_ESTABLISHED_CONFIRMED in observations and not session_confirmed:
            state.facts[FactKey.SESSION_ESTABLISHED_CONFIRMED] = False
            state.session_established = False
            logger.debug("[SESSION] Explicit session loss evidence; state set to not established")
            return 0

        logger.debug("[SESSION] Evidence present but not definitive; preserving state")
        return 0

    def _update_bruteforce_facts(self, state: AttackState, observations: dict[str, Any]) -> bool:
        updated = False
        bruteforce_state = state.facts.get("bruteforce")
        if not isinstance(bruteforce_state, dict):
            bruteforce_state = {}
        attempt_history = bruteforce_state.get("attempt_history")
        if not isinstance(attempt_history, list):
            attempt_history = []
        tier_status = bruteforce_state.get("tier_status")
        if not isinstance(tier_status, dict):
            tier_status = {}
        for key in (
            "bruteforce_exhausted",
        ):
            if key in observations:
                state.facts[key] = observations[key]
                updated = True

        bruteforce_attempts = observations.get("bruteforce_attempts")
        if isinstance(bruteforce_attempts, list) and bruteforce_attempts:
            attempt_history.extend(bruteforce_attempts)
            bruteforce_state["attempt_history"] = attempt_history
            updated = True

        tier_value = observations.get("bruteforce_tier")
        if isinstance(tier_value, int):
            tier_entry = tier_status.get(str(tier_value), {})
            if not isinstance(tier_entry, dict):
                tier_entry = {}
            tier_entry["attempted"] = True
            tier_entry["exhausted"] = bool(observations.get("tier_exhausted"))
            tier_status[str(tier_value)] = tier_entry
            bruteforce_state["tier_status"] = tier_status
            updated = True

        if observations.get("valid_credential"):
            state.facts["valid_credential"] = observations.get("valid_credential")
            bruteforce_state["valid_credential"] = observations.get("valid_credential")
            updated = True

        exhausted_host = observations.get("exhausted_ssh_host")
        if exhausted_host:
            exhausted = state.facts.get("exhausted_ssh_hosts")
            if not isinstance(exhausted, list):
                exhausted = []
            if exhausted_host not in exhausted:
                exhausted.append(exhausted_host)
                state.facts["exhausted_ssh_hosts"] = exhausted
                updated = True
        state.facts["bruteforce"] = bruteforce_state
        return updated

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
    def _prune_runtime_facts(state: AttackState) -> None:
        for key in (
            "current_target",
            "used_username",
            "used_password",
            "attempted_username",
            "attempted_password",
            "bruteforce_tier",
            "bruteforce_tier_failed",
            "session",
            "session_established",
        ):
            if key in state.facts:
                state.facts.pop(key, None)

    def _update_linux_state(self, state: AttackState, observations: dict[str, Any]) -> bool:
        if not bool(observations.get(FactKey.LINUX_STATE_ENUMERATED_CONFIRMED, False)):
            return False

        linux_state = observations.get(FactKey.LINUX_STATE)
        if not isinstance(linux_state, dict):
            return False

        state.facts[FactKey.LINUX_STATE_ENUMERATED_CONFIRMED] = True
        state.facts[FactKey.LINUX_STATE] = linux_state
        return True

    def _update_privilege_info(self, state: AttackState, observations: dict[str, Any]) -> bool:
        if not bool(observations.get(FactKey.PRIVILEGE_ENUMERATED_CONFIRMED, False)):
            return False

        privilege_info = observations.get(FactKey.PRIVILEGE_INFO)
        if not isinstance(privilege_info, dict):
            return False

        state.facts[FactKey.PRIVILEGE_ENUMERATED_CONFIRMED] = True
        state.facts[FactKey.PRIVILEGE_INFO] = privilege_info
        # Always update privilege facts if present
        if FactKey.PRIVILEGE_CONFIRMED in observations:
            self._maybe_update_privilege_confirmed(state, observations)
        return True

    def _update_credentials(self, state: AttackState, observations: dict[str, Any]) -> int:
        # Only update credentials, do not set privilege facts here
        credential = observations.get("credential")
        if not isinstance(credential, dict):
            return 0

        if credential in state.known_credentials:
            return 0

        state.known_credentials.append(credential)  # Ensure known_credentials is a list of dicts
        return 1

    def _update_caldera_status(self, state: AttackState, observations: dict[str, Any]) -> bool:
        updated = False
        requested = observations.get(FactKey.CALDERA_OPERATION_REQUESTED_CONFIRMED)
        available = observations.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED)

        if isinstance(requested, bool):
            state.facts[FactKey.CALDERA_OPERATION_REQUESTED_CONFIRMED] = requested
            updated = True

        if isinstance(available, bool):
            state.facts[FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED] = available
            updated = True
        return updated

    @staticmethod
    def _maybe_update_privilege_confirmed(state: AttackState, observations: dict[str, Any]) -> None:
        requested_value = observations.get(FactKey.PRIVILEGE_CONFIRMED)
        if not isinstance(requested_value, bool):
            return

        privilege_value = observations.get("privilege")
        if privilege_value is None:
            privilege_info = observations.get(FactKey.PRIVILEGE_INFO)
            if isinstance(privilege_info, dict):
                privilege_value = privilege_info.get("privilege") or privilege_info.get("level")

        logger.debug(
            "[STATE][PRIV] evaluating privilege evidence privilege=%s",
            privilege_value,
        )

        if requested_value is True:
            high_privilege_markers = {"root", "admin", "administrator", "system", "high"}
            privilege_token = str(privilege_value).strip().lower() if privilege_value is not None else ""
            explicit_flags = (
                observations.get("privilege_escalation_succeeded") is True
                or observations.get("high_privilege_session") is True
                or observations.get("root_shell") is True
                or observations.get("sudo_confirmed") is True
            )
            if privilege_token in high_privilege_markers or explicit_flags:
                state.facts[FactKey.PRIVILEGE_CONFIRMED] = True
                logger.info("[STATE][PRIV] privilege_confirmed set to True")
            else:
                logger.debug(
                    "[STATE][PRIV] evidence insufficient; leaving privilege_confirmed unchanged"
                )
            return

        state.facts[FactKey.PRIVILEGE_CONFIRMED] = False

    def _update_caldera_integration(
        self,
        state: AttackState,
        result: ExecutionResult,
        observations: dict[str, Any],
    ) -> bool:
        updated = False
        expected_paw = observations.get("expected_caldera_agent_paw")
        paw = observations.get("caldera_agent_paw")
        if expected_paw:
            state.facts["expected_caldera_agent_paw"] = expected_paw
            updated = True
        if paw:
            existing_paw = state.facts.get("caldera_agent_paw")
            if not existing_paw or existing_paw == paw:
                state.facts["caldera_agent_paw"] = paw
                updated = True
            else:
                logger.debug(
                    "[CALDERA][STATE] skip caldera_agent_paw overwrite existing=%s new=%s",
                    existing_paw,
                    paw,
                )
        if expected_paw or paw:
            logger.debug("[CALDERA][STATE] expected_paw=%s paw=%s", expected_paw, paw)
        agent_available = observations.get("caldera_agent_available")
        if isinstance(agent_available, bool):
            state.facts["caldera_agent_available"] = agent_available
            logger.debug("[CALDERA] Agent availability recorded: %s", agent_available)
            paw = observations.get("caldera_agent_paw")
            host = observations.get("caldera_agent_host")
            if paw:
                state.facts["caldera_agent_paw"] = paw
            if host:
                state.facts["caldera_agent_host"] = host
            updated = True

        agent_available_confirmed = observations.get(FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED)
        if isinstance(agent_available_confirmed, bool):
            state.facts[FactKey.CALDERA_AGENT_AVAILABLE_CONFIRMED] = agent_available_confirmed
            updated = True

        deploy_attempted = observations.get("caldera_agent_deploy_attempted")
        if isinstance(deploy_attempted, bool):
            state.facts["caldera_agent_deploy_attempted"] = deploy_attempted
            updated = True

        deploy_success = observations.get("caldera_agent_deploy_success")
        if isinstance(deploy_success, bool):
            state.facts["caldera_agent_deploy_success"] = deploy_success
            updated = True

        agent_payload = observations.get("caldera_agent")
        if isinstance(agent_payload, dict):
            paw = agent_payload.get("paw")
            host = agent_payload.get("host")
            if paw:
                state.facts["caldera_agent_paw"] = paw
            if host:
                state.facts["caldera_agent_host"] = host
            updated = True

        if observations.get("caldera_deploy_command_generated") is True:
            state.facts["caldera_deploy_command_generated"] = True
            updated = True

        if observations.get("caldera_deploy_requested") is True:
            state.facts["caldera_deploy_requested"] = True
            updated = True

        deploy_command = observations.get("caldera_deploy_command")
        if deploy_command:
            state.facts["caldera_deploy_command"] = deploy_command
            updated = True

        deploy_target = observations.get("caldera_deploy_target")
        if deploy_target:
            state.facts["caldera_deploy_target"] = deploy_target
            updated = True

        if "caldera_agent_stale" in observations:
            state.facts["caldera_agent_stale"] = bool(observations.get("caldera_agent_stale"))
            updated = True

        if "stale_caldera_agent_paw" in observations:
            state.facts["stale_caldera_agent_paw"] = observations.get("stale_caldera_agent_paw")
            updated = True

        if "caldera_operation_running" in observations:
            state.facts["caldera_operation_running"] = bool(observations.get("caldera_operation_running"))
            updated = True

        operation_id = observations.get("caldera_operation_id")
        if operation_id:
            state.facts["caldera_operation_id"] = operation_id
            state.facts["caldera_takeover_complete"] = True
            updated = True

        if observations.get("caldera_operation_failed") is False:
            state.facts["caldera_operation_failed"] = False
            active_operation_id = observations.get("caldera_operation_id") or state.facts.get(
                "caldera_operation_id"
            )
            if (
                active_operation_id
                and state.facts.get("caldera_last_failed_operation_id") == active_operation_id
            ):
                state.facts.pop("caldera_last_failed_operation_id", None)
            updated = True

        if observations.get("caldera_operation_failed") is True:
            state.facts["caldera_operation_failed"] = True
            failed_operation_id = observations.get("caldera_operation_id") or state.facts.get(
                "caldera_operation_id"
            )
            if failed_operation_id:
                state.facts["caldera_last_failed_operation_id"] = failed_operation_id
            if "caldera_operation_id" in state.facts:
                state.facts.pop("caldera_operation_id", None)
            updated = True

        operation = observations.get("caldera_operation")
        if isinstance(operation, dict):
            operation_name = operation.get("name")
            operation_state = operation.get("state")
            if operation_name:
                state.facts["caldera_operation_name"] = operation_name
            if operation_state:
                state.facts["caldera_operation_state"] = operation_state
            updated = True

        return updated

    def _update_caldera_adversary_facts(
        self,
        state: AttackState,
        observations: dict[str, Any],
    ) -> bool:
        updated = False

        adversary_created = observations.get(FactKey.CALDERA_ADVERSARY_CREATED)
        if isinstance(adversary_created, bool):
            state.facts[FactKey.CALDERA_ADVERSARY_CREATED] = adversary_created
            updated = True

        adversary_id = observations.get(FactKey.CALDERA_ADVERSARY_ID)
        if adversary_id:
            state.facts[FactKey.CALDERA_ADVERSARY_ID] = adversary_id
            state.facts["caldera_adversary_id"] = adversary_id
            updated = True

        ability_ids = observations.get(FactKey.CALDERA_ABILITY_IDS)
        if isinstance(ability_ids, list) and ability_ids:
            state.facts[FactKey.CALDERA_ABILITY_IDS] = ability_ids
            state.facts["caldera_ability_ids"] = ability_ids
            updated = True

        chain_generated = observations.get(FactKey.ABILITY_CHAIN_GENERATED)
        if isinstance(chain_generated, bool):
            state.facts[FactKey.ABILITY_CHAIN_GENERATED] = chain_generated
            state.facts["ability_chain_generated"] = chain_generated
            updated = True

        safe_demo_chain_used = observations.get(FactKey.SAFE_DEMO_CHAIN_USED)
        if isinstance(safe_demo_chain_used, bool):
            state.facts[FactKey.SAFE_DEMO_CHAIN_USED] = safe_demo_chain_used
            state.facts["safe_demo_chain_used"] = safe_demo_chain_used
            updated = True

        return updated

    def _mark_objective_progress(self, state: AttackState, observations: dict[str, Any]) -> bool:
        objective_completed = bool(observations.get(FactKey.OBJECTIVE_ACHIEVED, False))
        if not objective_completed:
            return False
        state.facts[FactKey.OBJECTIVE_ACHIEVED] = True
        marker = observations.get(FactKey.OBJECTIVE_MARKER)
        if marker is not None:
            state.facts[FactKey.OBJECTIVE_MARKER] = str(marker)
        return True

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(tz=timezone.utc)