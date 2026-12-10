"""Human-in-the-loop gateway.

Agents call :meth:`HumanGateway.ask` and simply ``await`` the answer. The request is stored in
shared state, pushed to the UI as a ``human.request`` event, and resolved when the person
answers through the API (or the CLI, or an automatic responder in tests).
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from typing import Any

from .events import EventBus
from .state import HumanRequest, Question, SharedState

Responder = Callable[[HumanRequest], "dict[str, Any] | None"]


class HumanGateway:
    def __init__(self, state: SharedState, bus: EventBus, save: Callable[..., None]) -> None:
        self.state = state
        self.bus = bus
        self._save = save
        self._futures: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.responder: Responder | None = None

    async def ask(
        self,
        *,
        kind: str,
        agent: str,
        title: str,
        message: str = "",
        questions: list[Question] | None = None,
        details: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        request = HumanRequest(
            id=uuid.uuid4().hex[:10],
            kind=kind,  # type: ignore[arg-type]
            agent=agent,
            title=title,
            message=message,
            questions=questions or [],
            details=details or {},
        )
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._futures[request.id] = future
        self.state.human_requests.append(request)
        self.state.status = "waiting_human"
        self._save("human_requests", "status")
        self.bus.emit("human.request", agent, request=request.model_dump(mode="json"))
        self.bus.emit("run.status", status="waiting_human", phase=self.state.phase)

        if self.responder:
            automatic = self.responder(request)
            if automatic is not None:
                self.answer(request.id, automatic)

        try:
            if timeout:
                response = await asyncio.wait_for(future, timeout)
            else:
                response = await future
        except asyncio.TimeoutError:
            request.status = "expired"
            response = {"timeout": True}
            self.bus.emit("agent.log", agent, message="No answer in time; continuing with best judgment.", level="warn")
        finally:
            self._futures.pop(request.id, None)

        self.state.status = "running"
        self._save("human_requests", "status")
        self.bus.emit("run.status", status="running", phase=self.state.phase)
        return response

    def answer(self, request_id: str, response: dict[str, Any]) -> bool:
        future = self._futures.get(request_id)
        request = next((r for r in self.state.human_requests if r.id == request_id), None)
        if future is None or future.done() or request is None:
            return False
        request.status = "answered"
        request.response = response
        request.answered_at = time.time()
        self._save("human_requests")
        self.bus.emit("human.resolved", "human", request_id=request_id, kind=request.kind, response=response)
        future.set_result(response)
        return True

    def cancel_all(self) -> None:
        for request_id, future in list(self._futures.items()):
            if not future.done():
                future.cancel()
            for request in self.state.human_requests:
                if request.id == request_id and request.status == "pending":
                    request.status = "cancelled"
        self._futures.clear()
