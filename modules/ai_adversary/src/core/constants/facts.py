from enum import StrEnum

class FactKey(StrEnum):
    CALDERA_AGENT_AVAILABLE_CONFIRMED = "caldera_agent_available_confirmed"
    CALDERA_OPERATION_REQUESTED_CONFIRMED = "caldera_operation_requested_confirmed"
    CALDERA_ADVERSARY_CREATED = "caldera_adversary_created"
    CALDERA_ADVERSARY_ID = "caldera_adversary_id"
    CALDERA_ABILITY_IDS = "caldera_ability_ids"
    ABILITY_CHAIN_GENERATED = "ability_chain_generated"
    SAFE_DEMO_CHAIN_USED = "safe_demo_chain_used"
    SUBNET_DISCOVERED = "subnet_discovered"
    SUBNET = "subnet"
    LOCAL_HOST_IP = "local_host_ip"
    ENVIRONMENT_SCANNED_CONFIRMED = "environment_scanned_confirmed"
    ENVIRONMENT_SCAN_RESULT = "environment_scan_result"
    SCAN_COMPLETED = "scan_completed"
    CANDIDATE_HOSTS = "candidate_hosts"
    TARGET_SELECTED_CONFIRMED = "target_selected_confirmed"
    SELECTED_TARGET = "selected_target"
    SESSION_ESTABLISHED_CONFIRMED = "session_established_confirmed"
    FOOTHOLD_ESTABLISHED = "foothold_established"
    FOOTHOLD_HOST = "foothold_host"
    FOOTHOLD_METHOD = "foothold_method"
    LINUX_STATE_ENUMERATED_CONFIRMED = "linux_state_enumerated_confirmed"
    LINUX_STATE = "linux_state"
    PRIVILEGE_ENUMERATED_CONFIRMED = "privilege_enumerated_confirmed"
    PRIVILEGE_INFO = "privilege_info"
    PRIVILEGE_CONFIRMED = "privilege_confirmed"
    PERSISTENCE_ESTABLISHED_USER = "persistence_established_user"
    PERSISTENCE_METHOD = "persistence_method"
    PERSISTENCE_PATH = "persistence_path"
    ARTIFACT_PATHS = "artifact_paths"
    OBJECTIVE_ACHIEVED = "objective_achieved"
    OBJECTIVE_MARKER = "objective_marker"

    @staticmethod
    def port_22_open(host: str) -> str:
        return f"port_22_open_{host}"

    @staticmethod
    def open_ports(host: str) -> str:
        return f"open_ports_{host}"
