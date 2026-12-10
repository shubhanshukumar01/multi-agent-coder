"""HTTP + WebSocket API and the web UI."""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import anyio
import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .agents import AGENT_REGISTRY
from .brd import BRDError
from .config import PACKAGE_DIR, ConfigStore, ModelChoice
from .llm import LLMError, OllamaProvider, create_provider
from .runs import RunManager
from .state import RunOptions

WEB_DIR = PACKAGE_DIR / "web"
SAMPLES_DIR = PACKAGE_DIR / "samples"
MODEL_NAME = re.compile(r"^[A-Za-z0-9._\-/:@]{1,200}$")
UI_KINDS = {"none", "streamlit", "gradio", "fastapi"}


class ProviderProbe(BaseModel):
    api_key: str | None = None
    base_url: str | None = None


class ProviderTest(ProviderProbe):
    provider: str
    model: str


class PullRequest(BaseModel):
    model: str
    base_url: str | None = None


class HumanResponse(BaseModel):
    response: dict[str, Any]


def create_app(config: ConfigStore | None = None) -> FastAPI:
    config = config or ConfigStore()
    manager = RunManager(config)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        manager.load_existing()
        yield
        await manager.shutdown()

    app = FastAPI(title="Multi-Agent Coder", version=__version__, lifespan=lifespan)
    app.state.config = config
    app.state.manager = manager

    @app.middleware("http")
    async def no_cache_assets(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/assets/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    def run_or_404(run_id: str):  # type: ignore[no-untyped-def]
        try:
            return manager.get(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found") from None

    def probe_provider(name: str, probe: ProviderProbe):  # type: ignore[no-untyped-def]
        try:
            settings = config.provider_settings(name)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from None
        if probe.api_key:
            settings.api_key = probe.api_key.strip()
        if probe.base_url:
            settings.base_url = probe.base_url.strip()
        try:
            return create_provider(name, settings)
        except KeyError as exc:
            raise HTTPException(400, str(exc)) from None

    # ------------------------------------------------------------------ meta & settings
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        return config.public()

    @app.put("/api/settings")
    async def put_settings(patch: dict[str, Any]) -> dict[str, Any]:
        try:
            config.update(patch)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        return config.public()

    @app.get("/api/agents")
    async def agents() -> list[dict[str, str]]:
        workflow = config.settings.workflow
        names = list(dict.fromkeys(["supervisor", *workflow.task_pipeline, *workflow.gates]))
        items = [{**AGENT_REGISTRY[name].info(), "name": name} for name in names if name in AGENT_REGISTRY]
        items.append({
            "name": "human", "title": "You", "icon": "user", "color": "orange",
            "description": "Answers questions when needed and approves the merge.",
        })
        return items

    @app.get("/api/samples")
    async def samples() -> list[dict[str, str]]:
        items = []
        for path in sorted(SAMPLES_DIR.glob("*.md")):
            text = path.read_text(encoding="utf-8")
            title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")), path.stem)
            items.append({"id": path.stem, "title": title, "filename": path.name, "text": text})
        return items

    # ------------------------------------------------------------------ providers & models
    @app.post("/api/providers/{name}/models")
    async def provider_models(name: str, probe: ProviderProbe) -> dict[str, Any]:
        provider = probe_provider(name, probe)
        try:
            return {"models": await provider.list_models()}
        except (LLMError, httpx.HTTPError) as exc:
            message = str(exc) if isinstance(exc, LLMError) else provider.connection_error(exc)
            return {"models": [{"id": m} for m in provider.settings.models], "error": message}

    @app.post("/api/providers/test")
    async def provider_test(body: ProviderTest) -> dict[str, Any]:
        provider = probe_provider(body.provider, body)
        started = time.monotonic()
        try:
            response = await asyncio.wait_for(provider.health(body.model), timeout=120)
        except (LLMError, asyncio.TimeoutError) as exc:
            return {"ok": False, "error": str(exc) or "Timed out", "seconds": round(time.monotonic() - started, 1)}
        return {"ok": True, "reply": response.text.strip()[:200], "seconds": round(time.monotonic() - started, 1)}

    @app.get("/api/ollama/models")
    async def ollama_models(base_url: str | None = None) -> dict[str, Any]:
        provider = probe_provider("ollama", ProviderProbe(base_url=base_url))
        assert isinstance(provider, OllamaProvider)
        try:
            return {"ok": True, "base_url": provider.base_url, "models": await provider.list_models()}
        except LLMError as exc:
            return {"ok": False, "base_url": provider.base_url, "models": [], "error": str(exc)}

    @app.post("/api/ollama/pull")
    async def ollama_pull(body: PullRequest) -> StreamingResponse:
        model = body.model.strip()
        if not MODEL_NAME.match(model):
            raise HTTPException(400, "Invalid model name")
        provider = probe_provider("ollama", ProviderProbe(base_url=body.base_url))
        assert isinstance(provider, OllamaProvider)

        async def stream() -> AsyncIterator[str]:
            async for progress in provider.pull(model):
                yield json.dumps(progress) + "\n"

        return StreamingResponse(stream(), media_type="application/x-ndjson")

    # ------------------------------------------------------------------ runs
    @app.get("/api/runs")
    async def list_runs() -> list[dict[str, Any]]:
        return manager.list()

    @app.post("/api/runs")
    async def create_run(
        brd: UploadFile | None = File(None),
        brd_text: str = Form(""),
        project_name: str = Form(""),
        ui: str = Form("streamlit"),
        notes: str = Form(""),
        provider: str = Form(""),
        model: str = Form(""),
        seed_path: str = Form(""),
    ) -> dict[str, Any]:
        if brd is not None and brd.filename:
            filename, data = brd.filename, await brd.read()
        elif brd_text.strip():
            filename, data = "brd.md", brd_text.encode("utf-8")
        else:
            raise HTTPException(400, "Upload a BRD file or paste its text.")
        if ui not in UI_KINDS:
            raise HTTPException(400, f"Unknown interface '{ui}'")
        choice = None
        if provider and model:
            base = config.settings.default_model
            choice = ModelChoice(provider=provider, model=model, temperature=base.temperature, max_tokens=base.max_tokens)
        options = RunOptions(
            project_name=project_name.strip()[:80], ui=ui, notes=notes.strip()[:4000],  # type: ignore[arg-type]
            model=choice, seed_path=seed_path.strip() or None,
        )
        try:
            run = await manager.create(brd_filename=filename, brd_bytes=data, options=options)
        except (BRDError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from None
        return run.summary()

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str) -> dict[str, Any]:
        return run_or_404(run_id).state.model_dump(mode="json")

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel_run(run_id: str) -> dict[str, Any]:
        run_or_404(run_id)
        await manager.cancel(run_id)
        return manager.get(run_id).summary()

    @app.delete("/api/runs/{run_id}")
    async def delete_run(run_id: str) -> dict[str, bool]:
        run_or_404(run_id)
        await manager.delete(run_id)
        return {"ok": True}

    @app.post("/api/runs/{run_id}/respond/{request_id}")
    async def respond(run_id: str, request_id: str, body: HumanResponse) -> dict[str, bool]:
        run_or_404(run_id)
        if not manager.respond(run_id, request_id, body.response):
            raise HTTPException(409, "This request is no longer waiting for an answer.")
        return {"ok": True}

    @app.get("/api/runs/{run_id}/files")
    async def run_files(run_id: str) -> dict[str, Any]:
        run = run_or_404(run_id)
        return {"files": await asyncio.to_thread(run.workspace.file_infos), "commits": await asyncio.to_thread(run.workspace.log)}

    @app.get("/api/runs/{run_id}/file")
    async def run_file(run_id: str, path: str) -> dict[str, Any]:
        run = run_or_404(run_id)
        if not run.workspace.exists(path):
            raise HTTPException(404, "File not found")
        target = run.workspace.safe_path(path)
        if target.stat().st_size > 1_000_000:
            return {"path": path, "content": None, "note": "File is larger than 1 MB"}
        raw = target.read_bytes()
        if b"\x00" in raw[:4096]:
            return {"path": path, "content": None, "note": "Binary file"}
        return {"path": path, "content": raw.decode("utf-8", errors="replace")}

    @app.get("/api/runs/{run_id}/download")
    async def download(run_id: str) -> FileResponse:
        run = run_or_404(run_id)
        name = run.state.plan.package_name if run.state.plan else "project"
        archive = await asyncio.to_thread(run.workspace.zip, run.dir / f"{name}.zip")
        return FileResponse(archive, filename=f"{name}.zip", media_type="application/zip")

    # ------------------------------------------------------------------ live events
    async def _serve(websocket: WebSocket, queue: asyncio.Queue) -> None:  # type: ignore[type-arg]
        """Forward bus events to the socket until either side is done.

        Runs in an anyio task group (as Starlette does) so a server shutdown or test-client exit
        cancels both loops cleanly instead of leaking asyncio cancellations.
        """
        async with anyio.create_task_group() as group:

            async def pump() -> None:
                with contextlib.suppress(WebSocketDisconnect, RuntimeError, OSError):
                    while (item := await queue.get()) is not None:
                        await websocket.send_text(json.dumps(item, default=str))
                group.cancel_scope.cancel()

            async def listen() -> None:
                with contextlib.suppress(WebSocketDisconnect, RuntimeError, OSError):
                    while True:
                        await websocket.receive_text()
                group.cancel_scope.cancel()

            group.start_soon(pump)
            group.start_soon(listen)

    @app.websocket("/api/runs/{run_id}/ws")
    async def run_events(websocket: WebSocket, run_id: str) -> None:
        await websocket.accept()
        try:
            run = manager.get(run_id)
        except KeyError:
            await websocket.close(code=4404)
            return
        history, queue = run.bus.subscribe()
        try:
            snapshot = {"type": "snapshot", "state": run.state.model_dump(mode="json"), "history": history}
            await websocket.send_text(json.dumps(snapshot, default=str))
            await _serve(websocket, queue)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            run.bus.unsubscribe(queue)

    @app.websocket("/api/ws")
    async def global_events(websocket: WebSocket) -> None:
        await websocket.accept()
        queue = manager.subscribe_global()
        try:
            await websocket.send_text(json.dumps({"type": "runs", "runs": manager.list()}, default=str))
            await _serve(websocket, queue)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            manager.unsubscribe_global(queue)

    # ------------------------------------------------------------------ web UI
    @app.exception_handler(LLMError)
    async def llm_error(_request: Request, exc: LLMError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=502)

    app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    return app
