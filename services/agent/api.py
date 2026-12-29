import asyncio
import hashlib
import hmac
import os
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from .gateway import Gateway
from .knowledge import attach
from .plans import attach_plans
from .runtime import run
from .schema import Result, Strict, Task
from .store import Store
from .tracing import record


class Approval(Strict):
    version: str = Field(pattern="^[0-9a-f]{64}$")
    confirm: bool = Field(strict=True)


def create_app():
    tokens = [k.strip() for k in os.getenv("AGENT_TOKENS", "").split(",") if k.strip()]
    if not tokens or any(len(k) < 16 or not k.isascii() for k in tokens):
        raise RuntimeError(
            "Set AGENT_TOKENS to private random ASCII access codes (16+ characters)."
        )
    Gateway()
    store = Store(os.getenv("DATABASE_URL", "sqlite:///agent.sqlite"))

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await asyncio.to_thread(store.engine.dispose)

    app = FastAPI(title="StudyNote Agent", version="0.4.0", lifespan=lifespan)
    limit = asyncio.Semaphore(4)

    def identity(authorization: Annotated[str, Header()] = ""):
        for code in tokens:
            if hmac.compare_digest(authorization.encode(), ("Bearer " + code).encode()):
                return hashlib.sha256(code.encode()).hexdigest()
        raise HTTPException(401, "Invalid access code")

    Owner = Annotated[str, Depends(identity)]

    @app.get("/health")
    def health():
        return {"ok": True, "policy": "model" if os.getenv("MODEL") else "offline"}

    @app.post("/demo/run", response_model=Result)
    async def preview(task: Task):
        # Anonymous demo has no model, database, knowledge or telemetry access.
        if len(task.sources) > 5 or sum(len(s.text) for s in task.sources) > 6000:
            raise HTTPException(413, "Small demos only")
        gateway = Gateway()
        gateway.model = gateway.embedding = ""
        gateway.planning = gateway.local_json = False
        gateway.preview_scope = True
        async with limit:
            return await run(task, gateway=gateway)

    @app.middleware("http")
    async def cap(request: Request, call_next):
        from fastapi.responses import JSONResponse

        if request.method in ("POST", "PUT", "PATCH"):
            n = request.headers.get("content-length", "")
            if len(n) > 7 or not n.isascii() or not n.isdigit() or int(n) > 450000:
                return JSONResponse({"detail": "Request size"}, 413)
        return await call_next(request)

    async def execute(task, owner, emit=None, keep=False, gateway=None):
        async with limit:
            ans = await run(task, emit=emit, gateway=gateway)
            if keep and ans.status == "draft":
                await asyncio.to_thread(store.put, owner, ans)
            await asyncio.to_thread(record, ans)
            return ans

    @app.post("/v1/runs", response_model=Result)
    async def invoke(task: Task, owner: Owner, keep_draft: bool = False):
        return await execute(task, owner, keep=keep_draft)

    @app.post("/v1/stream")
    async def stream(task: Task, owner: Owner):
        async def events():
            queue = asyncio.Queue()

            async def job():
                try:
                    answer = await execute(task, owner, queue.put)
                    await queue.put(answer)
                finally:
                    await queue.put(None)

            future = asyncio.create_task(job())
            try:
                while (msg := await queue.get()) is not None:
                    name = "result" if isinstance(msg, Result) else "step"
                    yield f"event: {name}\ndata: {msg.model_dump_json()}\n\n"
                await future
            finally:
                future.cancel()
                with suppress(asyncio.CancelledError):
                    await future

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/cards/{run_id}/approve")
    def approve(run_id: str, body: Approval, owner: Owner):
        if not body.confirm:
            raise HTTPException(409, "Explicit confirmation required")
        if not store.approve(owner, run_id, body.version):
            raise HTTPException(404, "No matching draft")
        return {"id": run_id, "status": "saved"}

    @app.get("/v1/cards")
    def cards(owner: Owner):
        return store.saved(owner)

    @app.delete("/v1/cards/{run_id}")
    def remove(run_id: str, owner: Owner):
        if not store.remove(owner, run_id):
            raise HTTPException(404, "Card missing")
        return {"removed": True}

    attach(app, store, identity, execute)
    attach_plans(app, store, identity, execute, limit)
    app.mount(
        "/demo",
        StaticFiles(directory=Path(__file__).with_name("web"), html=True),
        name="demo",
    )
    return app
