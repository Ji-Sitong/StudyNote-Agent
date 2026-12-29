import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from evals.benchmark import evaluate
from services.agent import tracing
from services.agent.runtime import run
from services.agent.schema import Task

EXAMPLE = Path("examples/physics.json")


def test_stdio():
    async def test():
        spec = StdioServerParameters(
            command=sys.executable,
            args=["-m", "services.agent.mcp_server", "--input", str(EXAMPLE)],
        )
        async with (
            stdio_client(spec) as (read, write),
            ClientSession(read, write) as client,
        ):
            await client.initialize()
            tools = await client.list_tools()
            assert {t.name for t in tools.tools} == {
                "read_source",
                "search_notes",
                "search_transcript",
                "study_from_sources",
            }
            wanted = await client.call_tool(
                "search_transcript", {"query": "加速度", "start_seconds": 35}
            )
            assert not wanted.isError and "t1" in str(wanted.content)
            later = await client.call_tool(
                "search_transcript", {"query": "加速度", "start_seconds": 36}
            )
            assert not later.isError and "t1" not in str(later.content)
            compare = {"mode": "compare", "source_ids": ["n1", "p1"], "query": "牛顿"}
            gaps = await client.call_tool("study_from_sources", compare)
            assert not gaps.isError and "惯性参考系" in str(gaps.content)
            assert (
                await client.call_tool(
                    "study_from_sources", {**compare, "source_ids": ["other"]}
                )
            ).isError
            assert not (
                await client.call_tool("search_notes", {"query": "牛顿"})
            ).isError
            assert not (
                await client.call_tool("read_source", {"source_id": "t1"})
            ).isError
            assert (
                await client.call_tool("read_source", {"source_id": "../../outside"})
            ).isError

    asyncio.run(test())


def test_gateway_protocol(monkeypatch):
    hits = []

    class Local(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            hits.append(self.path)
            assert self.headers["Authorization"] == "Bearer dummy"
            if len(hits) == 1:
                self.send_error(429)
                return
            if self.path.endswith("/embeddings"):
                res = {
                    "data": [
                        {"index": i, "embedding": [1, 0]}
                        for i in range(len(req["input"]))
                    ]
                }
            else:
                assert "n1" in req["messages"][-1]["content"]
                act = {"action": "finish", "ids": ["n1", "p1"], "answer": "惯性参考系"}
                res = {
                    "choices": [{"message": {"content": json.dumps(act)}}],
                    "usage": {"total_tokens": 27},
                }
            data = json.dumps(res).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(data)

    svc = ThreadingHTTPServer(("127.0.0.1", 0), Local)
    threading.Thread(target=svc.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("MODEL_BASE", f"http://127.0.0.1:{svc.server_port}/v1")
        monkeypatch.setenv("MODEL", "test-chat")
        monkeypatch.setenv("MODEL_KEY", "dummy")
        monkeypatch.setenv("EMBEDDING_MODEL", "test-embedding")
        result = asyncio.run(run(Task.model_validate_json(EXAMPLE.read_bytes())))
        assert result.status == "completed"
        assert hits == ["/v1/embeddings", "/v1/embeddings", "/v1/chat/completions"]
        assert result.usage == {"requests": 3, "reported_tokens": 27}
    finally:
        svc.shutdown()
        svc.server_close()


def test_redacted_telemetry(monkeypatch):
    calls = []

    class Span:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def start_as_current_span(self, **kwargs):
            calls.append(kwargs)
            return self

    monkeypatch.setenv("TRACE_ENABLED", "1")
    monkeypatch.setattr(tracing, "client", lambda: Span())
    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    tracing.record(asyncio.run(run(Task.model_validate_json(EXAMPLE.read_bytes()))))
    assert len(calls) >= 3 and "牛顿" not in str(calls)
    assert "physics-4" not in str(calls)


def test_offline_regression(monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    cases, rows = asyncio.run(evaluate())
    assert len(cases) == 60 and len(rows) == 120
    assert all(r["ok"] for r in rows if r["policy"] == "multi")
