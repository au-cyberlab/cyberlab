from __future__ import annotations

from core.interfaces import StateStore
from .models import AttackState


class InMemoryStateStore(StateStore):
    """Dictionary-backed in-memory state store for AttackState snapshots."""

    store_name = "in-memory-state-store"

    def __init__(self) -> None:
        self._states: dict[str, AttackState] = {}

    async def load(self, attack_id: str) -> AttackState | None:
        state = self._states.get(attack_id)
        if state is None:
            return None
        return state.model_copy(deep=True)

    async def save(self, state: AttackState) -> None:
        self._states[state.attack_id] = state.model_copy(deep=True)

    async def update(self, state: AttackState) -> None:
        """Upsert the provided state by attack_id."""

        await self.save(state)