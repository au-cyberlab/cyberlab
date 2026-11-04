from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
import logging
import os
import time

import httpx

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class CalderaConfig:
    base_url: str
    api_key: Optional[str] = None
    api_access: str = "red"
    verify_ssl: bool = False
    timeout: float = 15.0
    transport: httpx.BaseTransport | None = None


class CalderaApiError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response_text: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_text = response_text


def load_caldera_config_from_env() -> "CalderaConfig":
    base_url = os.environ.get("CALDERA_BASE_URL")
    if not base_url:
        server = os.environ.get("CALDERA_SERVER") or "localhost"
        port = os.environ.get("CALDERA_PORT") or "8888"
        base_url = f"http://{server}:{port}"

    api_access = os.environ.get("CALDERA_API_ACCESS", "red").strip().lower() or "red"
    api_key = os.environ.get("CALDERA_API_KEY")
    verify_ssl = os.environ.get("CALDERA_VERIFY_SSL", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    if not api_key:
        raise RuntimeError(
            "Caldera API key is not configured. Set CALDERA_API_KEY in the environment or .env file."
        )

    config = CalderaConfig(
        base_url=base_url,
        api_key=api_key,
        api_access=api_access,
        verify_ssl=verify_ssl,
    )
    _log_env_config_loaded(config)
    return config


def load_caldera_server_from_env() -> str | None:
    server = os.environ.get("CALDERA_SERVER")
    if server:
        return server
    base_url = os.environ.get("CALDERA_BASE_URL")
    if not base_url:
        return None
    url = httpx.URL(base_url)
    return url.host


def _log_env_config_loaded(config: "CalderaConfig") -> None:
    api_key = config.api_key or ""
    prefix = api_key[:4]
    access = (config.api_access or "red").strip().lower() or "red"
    logger.info("[CALDERA] Loaded config from environment")
    logger.info(
        "[CALDERA] base_url=%s access=%s api_key_prefix=%s...",
        config.base_url,
        access,
        prefix,
    )


class CalderaAgentClient:
    def __init__(self, config: CalderaConfig) -> None:
        self._config = config
        self._require_api_key(config.api_key)
        self._log_auth_configuration()
        self._client = httpx.Client(
            base_url=config.base_url.rstrip("/"),
            headers=self._auth_headers(),
            verify=config.verify_ssl,
            timeout=config.timeout,
            transport=config.transport,
        )

    def health(self) -> dict[str, Any]:
        try:
            payload = self._request("GET", "/api/v2/health")
            logger.info("Caldera health check ok.")
            return payload
        except CalderaApiError as exc:
            message = str(exc).lower()
            if "unauthorized" in message or "api key" in message:
                logger.warning(
                    "[CALDERA] health check failed: unauthorized (check API key/header configuration)"
                )
            logger.warning("Caldera health check failed.")
            raise

    def list_agents(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/v2/agents")
        if isinstance(payload, list):
            return payload
        return []

    def update_agent_trusted(self, paw: str) -> dict[str, Any]:
        if not paw:
            raise ValueError("paw is required to update agent trust")
        payload = {"trusted": True}
        response = self._request("PUT", f"/api/v2/agents/{paw}", json=payload)
        if isinstance(response, dict):
            return response
        return {}

    def list_planners(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/v2/planners")
        if isinstance(payload, list):
            return payload
        return []

    def list_sources(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/v2/sources")
        if isinstance(payload, list):
            return payload
        return []

    def list_adversaries(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/v2/adversaries")
        if isinstance(payload, list):
            return payload
        return []

    def list_abilities(self) -> list[dict[str, Any]]:
        payload = self._request("GET", "/api/v2/abilities")
        if isinstance(payload, list):
            return payload
        return []

    def find_ability_by_name(self, name: str) -> dict[str, Any] | None:
        abilities = self.list_abilities()
        for ability in abilities:
            if not isinstance(ability, dict):
                continue
            if ability.get("name") == name:
                return ability
        return None

    def find_agent(
        self,
        *,
        host: str | None = None,
        group: str | None = None,
        trusted: bool | None = None,
        platform: str | None = None,
        username: str | None = None,
    ) -> dict[str, Any] | None:
        agents = self.list_agents()
        candidates: list[dict[str, Any]] = []

        def _extract_username(agent: dict[str, Any]) -> str:
            raw = agent.get("username")
            if raw:
                return str(raw)
            display = str(agent.get("display_name") or "")
            if "$" in display:
                return display.split("$", 1)[-1]
            return ""

        for agent in agents:
            agent_host = str(agent.get("host") or "")
            display_name = str(agent.get("display_name") or "")
            paw = str(agent.get("paw") or "")
            host_str = str(host or "")
            status = str(agent.get("status") or "")
            last_seen = str(agent.get("last_seen") or "")
            agent_username = _extract_username(agent)
            logger.debug(
                "[CALDERA][MATCH] checking agent host=%s display=%s paw=%s",
                agent_host,
                display_name,
                paw,
            )
            age_seconds, now_utc = self._agent_age_seconds(last_seen)
            threshold = self._freshness_threshold(agent)
            logger.debug(
                "[CALDERA][FRESHNESS] paw=%s last_seen=%s now_utc=%s age_seconds=%s threshold=%s",
                paw,
                last_seen,
                now_utc,
                age_seconds,
                threshold,
            )
            if age_seconds is None and not self._is_status_active(status):
                logger.debug(
                    "[CALDERA][STALE-AGENT] paw=%s last_seen=%s age_seconds=%s",
                    paw,
                    last_seen,
                    age_seconds,
                )
                continue
            if age_seconds is not None and age_seconds > threshold:
                logger.debug(
                    "[CALDERA][STALE-AGENT] paw=%s last_seen=%s age_seconds=%s",
                    paw,
                    last_seen,
                    age_seconds,
                )
                continue
            if host is not None:
                if (
                    host_str != agent_host
                    and host_str not in agent_host
                    and host_str not in display_name
                ):
                    logger.debug(
                        "[CALDERA][HOST-SOFT-MISMATCH] requested_host=%s agent_host=%s display=%s",
                        host_str,
                        agent_host,
                        display_name,
                    )
            if group is not None and agent.get("group") != group:
                continue
            if platform is not None and agent.get("platform") != platform:
                continue
            if trusted is not None:
                status_lower = status.lower()
                is_trusted = "trusted" in status_lower and "untrusted" not in status_lower
                if trusted != is_trusted:
                    continue
            logger.debug(
                "[CALDERA][CANDIDATE] %s",
                self._compact_agent_summary(agent, username_hint=agent_username),
            )
            candidates.append(agent)

        if not candidates:
            return None

        logger.debug("[CALDERA][SELECT] candidates=%s", len(candidates))

        def _agent_sort_key(agent: dict[str, Any]) -> tuple[int, int, int, int, float]:
            status = str(agent.get("status") or "").lower()
            last_seen = str(agent.get("last_seen") or "")
            agent_username = _extract_username(agent).lower()
            requested_username = str(username or "").lower()
            is_alive = "alive" in status
            is_trusted = "trusted" in status and "untrusted" not in status
            username_match = bool(requested_username and agent_username == requested_username)
            parsed = self._safe_parse_last_seen(last_seen)
            missing_rank = 0 if parsed else 1
            timestamp = parsed.timestamp() if parsed else 0.0
            return (
                0 if is_alive else 1,
                0 if is_trusted else 1,
                0 if username_match else 1,
                missing_rank,
                -timestamp,
            )

        selected = sorted(candidates, key=_agent_sort_key)[0]
        selected_paw = str(selected.get("paw") or "")
        if host is not None:
            logger.debug("[CALDERA][MATCHED] agent paw=%s for host=%s", selected_paw, host_str)
        logger.debug("[CALDERA][SELECTED] paw=%s", selected_paw)
        return selected

    def find_stale_agent(
        self,
        *,
        host: str | None = None,
        group: str | None = None,
        trusted: bool | None = None,
        platform: str | None = None,
    ) -> dict[str, Any] | None:
        agents = self.list_agents()
        candidates: list[dict[str, Any]] = []

        for agent in agents:
            status = str(agent.get("status") or "")
            last_seen = str(agent.get("last_seen") or "")
            age_seconds, _ = self._agent_age_seconds(last_seen)
            threshold = self._freshness_threshold(agent)
            if age_seconds is None and self._is_status_active(status):
                continue
            if age_seconds is not None and age_seconds <= threshold:
                continue
            if group is not None and agent.get("group") != group:
                continue
            if platform is not None and agent.get("platform") != platform:
                continue
            if trusted is not None:
                status_lower = status.lower()
                is_trusted = "trusted" in status_lower and "untrusted" not in status_lower
                if trusted != is_trusted:
                    continue
            candidates.append(agent)

        if not candidates:
            return None

        return candidates[0]

    def wait_for_agent(
        self,
        *,
        host: str | None = None,
        group: str | None = None,
        trusted: bool | None = None,
        platform: str | None = None,
        timeout_sec: int = 60,
        poll_interval: float = 3.0,
    ) -> dict[str, Any]:
        deadline = time.time() + timeout_sec
        while time.time() < deadline:
            agent = self.find_agent(
                host=host,
                group=group,
                trusted=trusted,
                platform=platform,
            )
            if agent is not None:
                return agent
            logger.debug("[CALDERA] waiting for agent...")
            time.sleep(poll_interval)
        raise TimeoutError("Timed out waiting for Caldera agent")

    @staticmethod
    def _safe_parse_last_seen(value: str) -> datetime | None:
        if not value:
            return None
        normalized = value.strip()
        try:
            if normalized.endswith("Z"):
                normalized = normalized[:-1] + "+00:00"
            parsed = datetime.fromisoformat(normalized)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            pass
        try:
            parsed = datetime.strptime(normalized, "%d/%m/%Y, %H:%M:%S")
            return parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            pass
        return None

    @staticmethod
    def _is_status_active(value: str) -> bool:
        status_lower = value.strip().lower()
        return "alive" in status_lower or "active" in status_lower

    def _agent_age_seconds(self, last_seen: str) -> tuple[float | None, str]:
        parsed_last_seen = self._safe_parse_last_seen(last_seen)
        if parsed_last_seen is None:
            return None, datetime.now(timezone.utc).isoformat()
        now_utc = datetime.now(timezone.utc)
        age_seconds = (now_utc - parsed_last_seen).total_seconds()
        if age_seconds < 0:
            age_seconds = 0.0
        return age_seconds, now_utc.isoformat()

    @staticmethod
    def _freshness_threshold(agent: dict[str, Any]) -> float:
        sleep_max = agent.get("sleep_max")
        try:
            sleep_max_value = float(sleep_max) if sleep_max is not None else 0.0
        except (TypeError, ValueError):
            sleep_max_value = 0.0
        return max(120.0, sleep_max_value * 2.0)

    def create_operation(
        self,
        *,
        name: str,
        adversary_id: str,
        planner_id: str,
        source_id: str,
        group: str = "red",
        autonomous: int = 1,
        obfuscator: str = "plain-text",
    ) -> dict[str, Any]:
        payload = {
            "name": name,
            "group": group,
            "autonomous": autonomous,
            "obfuscator": obfuscator,
            "adversary": {"adversary_id": adversary_id},
            "planner": {"id": planner_id},
            "source": {"id": source_id},
        }
        return self._request("POST", "/api/v2/operations", json=payload)

    def create_operation_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v2/operations", json=payload)

    def create_adversary(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v2/adversaries", json=payload)

    def update_adversary(self, adversary_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("PUT", f"/api/v2/adversaries/{adversary_id}", json=payload)

    def get_adversary(self, adversary_id: str) -> dict[str, Any]:
        payload = self._request("GET", f"/api/v2/adversaries/{adversary_id}")
        if isinstance(payload, dict):
            return payload
        return {}

    def create_source(
        self,
        *,
        name: str,
        source_id: str,
        facts: list[dict[str, Any]] | None = None,
        rules: list[dict[str, Any]] | None = None,
        plugins: list[str] | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "name": name,
            "source_id": source_id,
            "facts": facts or [],
            "rules": rules or [],
            "plugins": plugins or [],
        }
        if description:
            payload["description"] = description
        return self._request("POST", "/api/v2/sources", json=payload)

    def create_ability(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/api/v2/abilities", json=payload)

    def get_operation(self, operation_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/v2/operations/{operation_id}")

    def get_operation_links(self, operation_id: str) -> list[dict[str, Any]]:
        payload = self._request("GET", f"/api/v2/operations/{operation_id}/links")
        if isinstance(payload, list):
            return payload
        return []

    def get_operation_link_result(self, operation_id: str, link_id: str) -> dict[str, Any]:
        payload = self._request(
            "GET",
            f"/api/v2/operations/{operation_id}/links/{link_id}/result",
        )
        if isinstance(payload, dict):
            return payload
        return {}

    def get_deploy_command(
        self,
        *,
        platform: str = "linux",
        server: str | None = None,
        group: str = "red",
    ) -> str:
        if not self._config.api_key:
            raise RuntimeError(
                "Caldera API key is not configured. Set CALDERA_API_KEY in the environment."
            )
        logger.info("[CALDERA] generating deploy command")
        resolved_server = server or self._derive_server()
        scheme = self._derive_scheme()
        server_url = f"{scheme}://{resolved_server}"
        download_url = f"{server_url}/file/download"
        logger.info("[CALDERA] deploy command includes KEY header")
        logger.info(
            "[CALDERA] deploy command prepared for platform=%s, group=%s, server=%s",
            platform,
            group,
            resolved_server,
        )
        return (
            "curl -skfS --connect-timeout 5 --max-time 20 -X POST "
            f"-H 'KEY: {self._config.api_key}' "
            f"-H 'file:sandcat.go' -H 'platform:{platform}' "
            f"-H 'server:{server_url}' -H 'group:{group}' "
            f"{download_url} -o sandcat && chmod +x sandcat"
        )

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        self._require_api_key(self._config.api_key)
        headers = kwargs.pop("headers", {})
        merged_headers = dict(self._auth_headers())
        if isinstance(headers, dict):
            merged_headers.update(headers)
        if "timeout" not in kwargs:
            if method.upper() == "GET":
                kwargs["timeout"] = 10
            elif method.upper() == "POST":
                kwargs["timeout"] = 15
        response = self._client.request(method, path, headers=merged_headers, **kwargs)
        if response.status_code < 200 or response.status_code >= 300:
            if response.status_code == 401:
                raise CalderaApiError(
                    f"Caldera API {method} {path} failed: 401 Unauthorized "
                    "(check api key / auth header).",
                    status_code=response.status_code,
                    response_text=response.text,
                )
            raise CalderaApiError(
                f"Caldera API {method} {path} failed: "
                f"{response.status_code} {response.text}",
                status_code=response.status_code,
                response_text=response.text,
            )
        try:
            return response.json()
        except ValueError as exc:
            raise CalderaApiError(
                f"Caldera API {method} {path} returned invalid JSON: {exc}",
                status_code=response.status_code,
                response_text=response.text,
            ) from exc

    def _derive_server(self) -> str:
        url = httpx.URL(self._config.base_url)
        if not url.host:
            raise CalderaApiError("Caldera base_url missing host.")
        if url.port:
            return f"{url.host}:{url.port}"
        return url.host

    def _derive_scheme(self) -> str:
        url = httpx.URL(self._config.base_url)
        return url.scheme or "http"

    def _auth_headers(self) -> dict[str, str]:
        return {
            "KEY": self._config.api_key or "",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _log_auth_configuration(self) -> None:
        api_key = self._config.api_key or ""
        access = (self._config.api_access or "red").strip().lower() or "red"
        prefix = api_key[:4]
        logger.info("[CALDERA] Using API key authentication for access=%s", access)
        logger.info("[CALDERA] API key loaded: prefix=%s... len=%s", prefix, len(api_key))

    @staticmethod
    def _require_api_key(api_key: str | None) -> None:
        if not api_key:
            raise RuntimeError(
                "Caldera API key is not configured. Set CALDERA_API_KEY in the environment."
            )

    @staticmethod
    def _compact_agent_summary(agent: dict[str, Any], *, username_hint: str | None = None) -> dict[str, Any]:
        if not isinstance(agent, dict):
            return {}
        return {
            "paw": agent.get("paw"),
            "host": agent.get("host"),
            "display_name": agent.get("display_name"),
            "username": username_hint or agent.get("username"),
            "group": agent.get("group"),
            "platform": agent.get("platform"),
            "trusted": agent.get("trusted"),
            "last_seen": agent.get("last_seen"),
            "host_ip_addrs": agent.get("host_ip_addrs"),
        }
