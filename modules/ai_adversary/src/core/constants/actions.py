from enum import StrEnum

class ActionFamily(StrEnum):
    DISCOVER_SUBNET = "discover_subnet"
    SCAN_ENVIRONMENT = "scan_environment"
    IDENTIFY_CANDIDATE_HOSTS = "identify_candidate_hosts"
    SELECT_TARGET = "select_target"
    BRUTEFORCE_LOGIN = "bruteforce_login"
    WAIT_FOR_CALDERA_AGENT = "wait_for_caldera_agent"
    CHECK_CALDERA_AGENT = "check_caldera_agent"
    DEPLOY_CALDERA_AGENT = "deploy_caldera_agent"
    CREATE_OR_REUSE_CUSTOM_ADVERSARY = "create_or_reuse_custom_adversary"
    LAUNCH_CALDERA_OPERATION = "launch_caldera_operation"
    PARSE_CALDERA_OPERATION_RESULT = "parse_caldera_operation_result"
    COMPLETE = "complete"
    NEED_MORE_EVIDENCE = "need_more_evidence"
