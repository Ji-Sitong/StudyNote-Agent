import os
import secrets

import pytest
from fastapi.testclient import TestClient

from services.agent.api import create_app
from services.agent.gateway import Gateway


@pytest.fixture
def group(tmp_path, monkeypatch):
    for key in ["MODEL", "MODEL_KEY", "TRACE_ENABLED", "EMBEDDING_MODEL"]:
        monkeypatch.delenv(key, raising=False)
    keys = [secrets.token_hex(16), secrets.token_hex(16)]
    monkeypatch.setenv(
        "DATABASE_URL",
        os.getenv("TEST_PG_URL", "sqlite:///" + (tmp_path / "books.sqlite").as_posix()),
    )
    monkeypatch.setenv("AGENT_TOKENS", ",".join(keys))
    with TestClient(create_app()) as c:
        yield c, *[{"Authorization": "Bearer " + k} for k in keys]


U = "/v1/knowledge"


def doc(text, kind="note"):
    return {
        "sources": [{"id": "sameid", "page": "page123", "kind": kind, "text": text}]
    }


def test_books(group):
    c, auth, other = group
    a = c.put(U + "/math", headers=auth, json=doc("质量与惯性")).json()
    assert a["book"] == "math"
    assert c.get(U, headers=other).json() == []
    assert (
        c.put(U + "/math", headers=auth, json=doc("missing prior")).status_code == 409
    )
    assert (
        c.put(
            U + "/lecture",
            headers=auth,
            json=doc("质量与惯性有关。物体的质量越大，惯性越大。", "pdf"),
        ).status_code
        == 200
    )
    q = {"query": "质量", "books": ["math", "lecture"], "mode": "compare"}
    assert c.post(U + "/ask", headers=other, json=q).status_code == 404
    result = c.post(U + "/ask", headers=auth, json=q).json()
    assert result["status"] == "completed"
    assert {x["book"] for x in result["locations"]} == {"math", "lecture"}
    assert len(set(result["citations"])) == 2
    b = c.put(
        U + "/math", headers=auth, json={**doc("静摩擦"), "prior": a["revision"]}
    ).json()
    assert c.post(U + "/ask", headers=auth, json=q).json()["status"] == "needs_input"
    assert (
        c.delete(
            U + "/math", headers=auth, params={"revision": a["revision"]}
        ).status_code
        == 409
    )
    assert (
        c.delete(
            U + "/math", headers=auth, params={"revision": b["revision"]}
        ).status_code
        == 200
    )
    assert c.post(U + "/ask", headers=auth, json=q).status_code == 404


def test_persistence(group):
    c, auth, other = group
    c.put(U + "/book", headers=auth, json=doc("二分查找依赖有序数据"))
    with TestClient(create_app()) as c2:
        assert c2.get(U, headers=auth).json()[0]["book"] == "book"
        assert c2.get(U, headers=other).json() == []


def test_embeddings(group, monkeypatch):
    c, auth, _ = group
    calls = []

    async def vectors(self, texts):
        calls.append(texts)
        return [[1, 0] for _ in texts]

    monkeypatch.setattr(Gateway, "embed", vectors)
    monkeypatch.setenv("MODEL_BASE", "http://127.0.0.1")
    monkeypatch.setenv("EMBEDDING_MODEL", "fixture")
    first = c.put(U + "/notes", headers=auth, json=doc("惯性物体")).json()
    second = c.put(
        U + "/notes", headers=auth, json={**doc("惯性物体"), "prior": first["revision"]}
    ).json()
    assert first["embedded"] == 1 and second["embedded"] == 0
    c.post(U + "/ask", headers=auth, json={"books": ["notes"], "query": "惯性"})
    assert calls == [["惯性物体"], ["惯性"]]


def test_embedding_failure_preserves_index(group, monkeypatch):
    c, auth, _ = group
    first = c.put(U + "/kb", headers=auth, json=doc("旧版本")).json()

    async def broken(self, strings):
        raise TimeoutError()

    monkeypatch.setenv("EMBEDDING_MODEL", "fixture")
    monkeypatch.setenv("EMBEDDING_BASE", "http://127.0.0.1")
    monkeypatch.setattr(Gateway, "embed", broken)
    assert (
        c.put(
            U + "/kb",
            headers=auth,
            json={**doc("索引失败"), "prior": first["revision"]},
        ).status_code
        == 502
    )
    assert c.get(U, headers=auth).json()[0]["revision"] == first["revision"]


def test_separate_embedding_credentials(monkeypatch):
    monkeypatch.setenv("MODEL_BASE", "https://model.example/v1")
    monkeypatch.setenv("MODEL_KEY", "dummy-private")
    monkeypatch.delenv("EMBEDDING_KEY", raising=False)
    monkeypatch.setenv("EMBEDDING_BASE", "http://127.0.0.1:18182/v1")
    assert not Gateway().embedding_key


def test_redaction_and_scoring():
    import asyncio

    from services.agent.observations import trace_events
    from services.agent.runtime import run
    from services.agent.schema import Task

    gateway = Gateway()
    gateway.model = gateway.embedding = ""
    result = asyncio.run(
        run(Task(query="private", sources=doc("my private note")["sources"]), gateway)
    )
    events = trace_events(result, "case-1", True)
    assert "my private note" not in str(events)
    assert [event["type"] for event in events[:2]] == ["trace-create", "span-create"]
    assert events[-1]["type"] == "score-create"
    for i, step in enumerate(result.steps, 1):
        step.elapsed_ms = i * 20
    result.duration_ms = 100
    events = trace_events(result)
    assert [event["body"]["name"] for event in events[2:]] == [
        s.tool for s in result.steps
    ]
    assert all(
        child["body"]["parentObservationId"] == events[1]["body"]["id"]
        for child in events[2:]
    )
    assert "my private note" not in str(events)
