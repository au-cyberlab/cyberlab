from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from app.adversary_engine import AdversaryEngine, GoalInput
from config.lab_loader import load_lab_environment

from executor.caldera import CalderaExecutor
from executor.kali import KaliExecutor
from feedback.feedback_processor import FeedbackProcessor
from llm.ollama_llm_provider import OllamaLLMProvider
from planner.plan_validator import PlanValidator
from planner.simple_phase_planner import SimplePlanner
from core.context_builder import SimpleContextBuilder
from reflection.reflector import SimpleReflector
from state.in_memory_state_store import InMemoryStateStore
from state.simple_state_evaluator import SimpleStateEvaluator
from core.constants.actions import ActionFamily
from core.constants.facts import FactKey
from core.types import ActionRecord
from uuid import uuid4
from integrations.caldera_agent_client import (
    load_caldera_config_from_env,
    load_caldera_server_from_env,
)

logger = logging.getLogger(__name__)


def _load_env_file(root_dir: Path) -> None:
    env_path = root_dir / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"").strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _setup_logging() -> None:
    level_name = os.environ.get("LOG_LEVEL", "INFO").strip().upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    http_level = logging.DEBUG if level <= logging.DEBUG else logging.WARNING
    logging.getLogger("httpx").setLevel(http_level)
    logging.getLogger("httpcore").setLevel(http_level)


async def _run() -> None:
    root_dir = Path(__file__).resolve().parent.parent
    _load_env_file(root_dir)
    _setup_logging()
    config_path = root_dir / "config" / "lab_environment.yaml"
    lab_config = load_lab_environment(config_path)

    llm_provider = OllamaLLMProvider()
    await llm_provider.warmup()

    planner = SimplePlanner(
        llm_provider=llm_provider,
        prompts_dir=root_dir / "prompts",
    )

    context_builder = SimpleContextBuilder()
    reflector = SimpleReflector()

    caldera_config = load_caldera_config_from_env()
    caldera_server = load_caldera_server_from_env()
    kali_exec = KaliExecutor(caldera_server=caldera_server)
    caldera_exec = CalderaExecutor(config=caldera_config, deployer=kali_exec.agent_implanter)
    feedback_processor = FeedbackProcessor()
    state_store = InMemoryStateStore()

    goal_input = GoalInput(
        attack_id=lab_config.attack_id,
        objective=lab_config.objective,
        objective_type=lab_config.objective_type,
        objective_constraints=dict(lab_config.objective_constraints),
        seed_facts={
            "environment_name": lab_config.environment_name,
            "artifacts_directory": str(lab_config.artifacts_directory),
            "target_selection_mode": "dynamic",
            "scan_scope": "local_lab_network",
            "caldera_server": caldera_server,
            "caldera_adversary_id": os.environ.get("CALDERA_ADVERSARY_ID"),
            "caldera_planner_id": os.environ.get("CALDERA_PLANNER_ID"),
            "caldera_source_id": os.environ.get("CALDERA_SOURCE_ID"),
            "bruteforce": {
                "ssh": {
                    "port": lab_config.bruteforce.ssh.port,
                    "service": lab_config.bruteforce.ssh.service,
                    "tier1": {
                        "usernames": list(lab_config.bruteforce.ssh.tier1.usernames),
                        "passwords": list(lab_config.bruteforce.ssh.tier1.passwords),
                    },
                    "tier2": {
                        "usernames": list(lab_config.bruteforce.ssh.tier2.usernames),
                        "passwords": list(lab_config.bruteforce.ssh.tier2.passwords),
                    },
                }
            },
        },
    )

    engine = AdversaryEngine(
        state_evaluator=SimpleStateEvaluator(),
        planner=planner,
        context_builder=context_builder,
        validator=PlanValidator(),
        executors={
            "kali": kali_exec,
            "caldera": caldera_exec,
        },
        feedback_processor=feedback_processor,
        reflector=reflector,
        state_store=state_store,
    )

    logger.info("Modes: LLM=ON, RAG=OFF, CALDERA=INTEGRATED")

    logger.info("[BOOTSTRAP] scanning...")
    state = await engine._initialize_state(goal_input)
    bootstrap_actions = [
        ActionRecord(
            action_id=str(uuid4()),
            action_family=ActionFamily.DISCOVER_SUBNET,
            title=ActionFamily.DISCOVER_SUBNET,
            description="Bootstrap discover subnet.",
            target_host_id=None,
        ),
        ActionRecord(
            action_id=str(uuid4()),
            action_family=ActionFamily.SCAN_ENVIRONMENT,
            title=ActionFamily.SCAN_ENVIRONMENT,
            description="Bootstrap scan environment.",
            target_host_id=None,
        ),
    ]
    bootstrap_results = await kali_exec.execute(bootstrap_actions, state)
    for result in bootstrap_results:
        await feedback_processor.process(state, result)
    await state_store.save(state)
    candidate_hosts = state.facts.get(FactKey.CANDIDATE_HOSTS, [])
    candidate_ids = []
    for item in candidate_hosts:
        if isinstance(item, dict) and item.get("host_id"):
            candidate_ids.append(item.get("host_id"))
        elif isinstance(item, str):
            candidate_ids.append(item)
    logger.info("[BOOTSTRAP] scan completed: candidates=%s", candidate_ids)
    logger.debug(
        "[BOOTSTRAP] discovered_hosts_count=%s candidate_targets_count=%s subnet=%s",
        len(getattr(state, "discovered_hosts", []) or []),
        len(getattr(state, "candidate_targets", []) or []),
        state.facts.get(FactKey.SUBNET),
    )

    max_steps = int(os.environ.get("MAX_ATTACK_STEPS", "12"))
    logger.info("[MAIN] Using max_steps=%s", max_steps)
    final_state = await engine.run(goal_input=goal_input, max_steps=max_steps)
    if os.environ.get("PRINT_FINAL_STATE", "false").strip().lower() in {"1", "true", "yes"}:
        logger.info("Final state:\n%s", final_state.model_dump_json(indent=2))


def main() -> None:
    asyncio.run(_run())


if __name__ == "__main__":
    main()
