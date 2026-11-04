from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone

from core.interfaces import Executor
from core.types import ActionRecord, ExecutionResult
from integrations.caldera_agent_client import (
    CalderaAgentClient,
    CalderaConfig,
    load_caldera_config_from_env,
)
from state.models import AttackState
from executor.caldera_executor_adapter import CalderaExecutorAdapter


class CalderaExecutor(Executor):
    """Caldera executor that delegates to the Caldera HTTP adapter."""

    executor_name = "caldera"

    def __init__(
        self,
        *,
        client: CalderaAgentClient | None = None,
        config: CalderaConfig | None = None,
        deployer: object | None = None,
    ) -> None:
        if client is None:
            config = config or self._load_config_from_env()
            client = CalderaAgentClient(config)
        self._adapter = CalderaExecutorAdapter(client, deployer=deployer)

    async def execute(
        self,
        actions: Sequence[ActionRecord],
        state: AttackState,
    ) -> list[ExecutionResult]:
        results: list[ExecutionResult] = []
        for action in actions:
            parameters = dict(action.parameters or {})
            parameters["action_id"] = action.action_id
            results.append(self._adapter.execute(action.action_family, parameters, state=state))
        return results

    @staticmethod
    def _load_config_from_env() -> CalderaConfig:
        return load_caldera_config_from_env()

    @staticmethod
    def _utc_now() -> datetime:
        return datetime.now(tz=timezone.utc)
