from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass(slots=True)
class BruteforceTierConfig:
    usernames: list[str] = field(default_factory=list)
    passwords: list[str] = field(default_factory=list)


@dataclass(slots=True)
class BruteforceSshConfig:
    port: int = 22
    service: str = "ssh"
    tier1: BruteforceTierConfig = field(default_factory=BruteforceTierConfig)
    tier2: BruteforceTierConfig = field(default_factory=BruteforceTierConfig)


@dataclass(slots=True)
class BruteforceConfig:
    ssh: BruteforceSshConfig = field(default_factory=BruteforceSshConfig)


@dataclass(slots=True)
class LabEnvironmentConfig:
    environment_name: str
    attack_id: str
    objective: str
    artifacts_directory: Path
    objective_type: str = "generic"
    objective_constraints: dict[str, Any] = field(
        default_factory=lambda: {
            "no_rescan_after_target_selected": True,
            "prioritize_access_after_scan": True,
        }
    )
    candidate_targets: list[str] = field(default_factory=list)
    bruteforce: BruteforceConfig = field(default_factory=BruteforceConfig)


def load_lab_environment(config_path: str | Path) -> LabEnvironmentConfig:
    """Load and normalize the lab environment configuration from YAML."""

    path = Path(config_path).resolve()
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle) or {}

    if not isinstance(payload, dict):
        raise ValueError("Lab environment configuration must be a mapping.")

    base_dir = path.parent.parent
    # target_payload = payload.get("target", {})
    bruteforce_payload = payload.get("bruteforce", {})
    ssh_payload = bruteforce_payload.get("ssh", {})
    tier1_payload = ssh_payload.get("tier1", {})
    tier2_payload = ssh_payload.get("tier2", {})
    objective_constraints = payload.get("objective_constraints")
    if not isinstance(objective_constraints, dict):
        objective_constraints = {
            "no_rescan_after_target_selected": True,
            "prioritize_access_after_scan": True,
        }

    return LabEnvironmentConfig(
        environment_name=str(payload["environment_name"]),
        attack_id=str(payload["attack_id"]),
        objective=str(payload["objective"]),
        objective_type=str(payload.get("objective_type") or "generic"),
        objective_constraints=objective_constraints,
        artifacts_directory=_resolve_repo_path(base_dir, payload["artifacts_directory"]),
        candidate_targets=_normalize_targets(payload.get("candidate_targets", [])),
        bruteforce=BruteforceConfig(
            ssh=BruteforceSshConfig(
                port=_normalize_int(ssh_payload.get("port"), 22),
                service=str(ssh_payload.get("service") or "ssh"),
                tier1=BruteforceTierConfig(
                    usernames=_normalize_string_list(tier1_payload.get("usernames")),
                    passwords=_normalize_string_list(tier1_payload.get("passwords")),
                ),
                tier2=BruteforceTierConfig(
                    usernames=_normalize_string_list(tier2_payload.get("usernames")),
                    passwords=_normalize_string_list(tier2_payload.get("passwords")),
                ),
            ),
        ),
    )


def _resolve_repo_path(base_dir: Path, raw_path: Any) -> Path:
    if not isinstance(raw_path, str):
        raise ValueError("Configured lab path values must be strings.")
    return (base_dir / raw_path).resolve()


def _normalize_targets(raw_targets: Any) -> list[str]:
    if raw_targets is None:
        return []
    if isinstance(raw_targets, str):
        return [raw_targets]
    if isinstance(raw_targets, list):
        return [str(item) for item in raw_targets if item]
    raise ValueError("candidate_targets must be a list or string.")


def _normalize_string_list(raw_items: Any) -> list[str]:
    if raw_items is None:
        return []
    if isinstance(raw_items, str):
        return [raw_items]
    if isinstance(raw_items, list):
        return [str(item) for item in raw_items if item]
    raise ValueError("List values must be a list or string.")


def _normalize_int(raw_value: Any, default: int) -> int:
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return default
