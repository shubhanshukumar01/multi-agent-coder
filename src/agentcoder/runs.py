"""Run manager: creates, tracks, persists and cancels runs, and fans out live events."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import secrets
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .agents import load_custom_agents
from .brd import extract_text
from .config import KEYLESS_TYPES, ConfigStore, ModelChoice
from .events import Event, EventBus
from .hitl import HumanGateway, Responder
from .llm import LLMError, OllamaProvider, create_provider, load_custom_providers, normalize_model_name
from .orchestrator import Orchestrator
from .state import ACTIVE_STATUSES, RunOptions, SharedState
from .workspace import Workspace, rmtree

log = logging.getLogger("agentcoder.runs")
RUN_ID = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
GLOBAL_TYPES = {"run.status", "human.request", "human.resolved"}


class Run:
    def __init__(self, directory: Path, state: SharedState, bus: EventBus) -> None:
        self.dir = directory
        self.state = state
        self.bus = bus
        self.human = HumanGateway(state, bus, self._save_keys)
        self.workspace = Workspace(directory / "workspace")
        self.task: asyncio.Task[None] | None = None

    @property
    def active(self) -> bool:
        return self.task is not None and not self.task.done()

    def save(self) -> None:
        path = self.dir / "state.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(self.state.model_dump_json(indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def _save_keys(self, *keys: str) -> None:
        self.state.updated_at = time.time()
        self.save()
        if keys:
            patch = self.state.model_dump(mode="json", include=set(keys) | {"updated_at"})
            self.bus.emit("state.patch", persist=False, patch=patch)

    def summary(self) -> dict[str, Any]:
        state = self.state
        return {
            "id": state.run_id,
            "name": state.display_name,
            "status": state.status,
            "phase": state.phase,
            "created_at": state.created_at,
            "updated_at": state.updated_at,
            "pending_human": bool(state.pending_requests),
            "model": state.model_label,
            "brd_filename": state.brd_filename,
            "merged": state.merged,
            "error": state.error,
        }


class RunManager:
    def __init__(self, config: ConfigStore) -> None:
        self.config = config
        self.runs: dict[str, Run] = {}
        self._global: set[asyncio.Queue[dict[str, Any]]] = set()
        load_custom_providers(config.settings.custom_providers)
        load_custom_agents(config.settings.custom_agents)

    @property
    def runs_dir(self) -> Path:
        path = self.config.data_dir / "runs"
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ------------------------------------------------------------------ lifecycle
    def load_existing(self) -> None:
        for directory in sorted(self.runs_dir.iterdir()):
            state_file = directory / "state.json"
            if not state_file.exists() or directory.name in self.runs:
                continue
            try:
                state = SharedState.model_validate_json(state_file.read_text(encoding="utf-8"))
            except Exception as exc:
                log.warning("Skipping unreadable run %s: %s", directory.name, exc)
                continue
            bus = EventBus(state.run_id, directory / "events.jsonl", forward=self._forward)
            run = Run(directory, state, bus)
            if state.status in ACTIVE_STATUSES:
                state.status = "interrupted"
                state.error = state.error or "The server stopped while this run was in progress."
                for request in state.human_requests:
                    if request.status == "pending":
                        request.status = "cancelled"
                run.save()
            self.runs[state.run_id] = run

    async def shutdown(self) -> None:
        tasks = [run.task for run in self.runs.values() if run.active and run.task]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def list(self) -> list[dict[str, Any]]:
        return sorted((run.summary() for run in self.runs.values()), key=lambda r: r["created_at"], reverse=True)

    def get(self, run_id: str) -> Run:
        run = self.runs.get(run_id)
        if run is None:
            raise KeyError(run_id)
        return run

    # ------------------------------------------------------------------ creating runs
    def _effective_models(self, options: RunOptions) -> list[ModelChoice]:
        workflow = self.config.settings.workflow
        agents = ["supervisor", *workflow.task_pipeline, *workflow.gates]
        seen: dict[tuple[str, str], ModelChoice] = {}
        for agent in agents:
            choice = self.config.resolve_model(agent, options.model)
            seen[(choice.provider, choice.model)] = choice
        return list(seen.values())

    async def preflight(self, options: RunOptions) -> None:
        """Fail fast with a clear message instead of failing minutes into a run."""
        for choice in self._effective_models(options):
            if not choice.model:
                raise ValueError("No model selected. Choose one in Settings.")
            try:
                provider_settings = self.config.provider_settings(choice.provider)
            except KeyError as exc:
                raise ValueError(str(exc)) from exc
            kind = provider_settings.type or choice.provider
            if kind not in KEYLESS_TYPES and not provider_settings.api_key:
                raise ValueError(f"{provider_settings.label} needs an API key. Add it in Settings.")
            if kind == "ollama":
                provider = create_provider(choice.provider, provider_settings)
                assert isinstance(provider, OllamaProvider)
                try:
                    installed = await provider.is_installed(choice.model)
                except LLMError as exc:
                    raise ValueError(str(exc)) from exc
                if not installed:
                    raise ValueError(
                        f"The Ollama model '{choice.model}' isn't installed. Install it in Settings → Ollama "
                        f"or run: ollama pull {normalize_model_name(choice.model)}"
                    )

    async def create(
        self,
        *,
        brd_filename: str,
        brd_bytes: bytes,
        options: RunOptions,
        responder: Responder | None = None,
        skip_preflight: bool = False,
    ) -> Run:
        text = extract_text(brd_filename, brd_bytes)
        if options.seed_path and not Path(options.seed_path).expanduser().is_dir():
            raise ValueError(f"Existing project folder not found: {options.seed_path}")
        if not skip_preflight:
            await self.preflight(options)

        run_id = f"{datetime.now():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        directory = self.runs_dir / run_id
        (directory / "brd").mkdir(parents=True)
        safe_name = re.sub(r"[^\w.\- ]", "_", Path(brd_filename or "brd.md").name) or "brd.md"
        (directory / "brd" / safe_name).write_bytes(brd_bytes)

        default = self.config.resolve_model(None, options.model)
        state = SharedState(
            run_id=run_id, brd_filename=safe_name, brd_text=text, options=options,
            model_label=f"{self.config.provider_label(default.provider)} · {default.model}",
        )
        bus = EventBus(run_id, directory / "events.jsonl", forward=self._forward)
        run = Run(directory, state, bus)
        run.human.responder = responder
        run.save()
        self.runs[run_id] = run
        orchestrator = Orchestrator(
            state=state, config=self.config, workspace=run.workspace, bus=bus, human=run.human, persist=run.save
        )
        run.task = asyncio.create_task(orchestrator.execute(), name=f"run-{run_id}")
        run.task.add_done_callback(lambda _t: self._broadcast_summary(run))
        self._broadcast({"type": "run.created", "run_id": run_id, "data": {"run": run.summary()}})
        return run

    # ------------------------------------------------------------------ control
    def respond(self, run_id: str, request_id: str, response: dict[str, Any]) -> bool:
        return self.get(run_id).human.answer(request_id, response)

    async def cancel(self, run_id: str) -> None:
        run = self.get(run_id)
        if run.active and run.task:
            run.task.cancel()
            try:
                await run.task
            except (asyncio.CancelledError, Exception):
                pass

    async def delete(self, run_id: str) -> None:
        run = self.get(run_id)
        await self.cancel(run_id)
        self.runs.pop(run_id, None)
        await asyncio.to_thread(rmtree, run.dir)
        self._broadcast({"type": "run.deleted", "run_id": run_id, "data": {}})

    # ------------------------------------------------------------------ global event fan-out
    def subscribe_global(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._global.add(queue)
        return queue

    def unsubscribe_global(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._global.discard(queue)

    def _broadcast(self, message: dict[str, Any]) -> None:
        for queue in list(self._global):
            queue.put_nowait(message)

    def _broadcast_summary(self, run: Run) -> None:
        self._broadcast({"type": "run.summary", "run_id": run.state.run_id, "data": {"run": run.summary()}})

    def _forward(self, event: Event) -> None:
        run = self.runs.get(event["run_id"])
        if run is None:
            return
        if event["type"] in GLOBAL_TYPES:
            self._broadcast_summary(run)
        if event["type"] == "human.request":
            self._broadcast({"type": "human.request", "run_id": run.state.run_id,
                             "data": {"run": run.summary(), "request": event["data"].get("request")}})
        if event["type"] == "state.patch" and {"requirements", "merged"} & set(event["data"].get("patch", {})):
            self._broadcast_summary(run)
