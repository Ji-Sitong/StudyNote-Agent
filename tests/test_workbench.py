import asyncio
import os

import pytest
from fastapi.testclient import TestClient

from evals.study import summarize
from evals.study_cases import cases
from services.agent.api import create_app
from services.agent.gateway import Gateway
from services.agent.plans import requested_steps, route
from services.agent.schema import Source
from services.agent.search import scoped_rank
from services.agent.vectors import validate_vector


def test_demo_uses_no_credentials_or_model(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "sqlite:///" + (tmp_path / "demo.db").as_posix())
    monkeypatch.setenv("VECTOR_BACKEND", "python")
    monkeypatch.setenv("MODEL_BASE", "http://localhost:1")
    monkeypatch.setenv("MODEL", "unused")
    monkeypatch.setenv("TRACE_ENABLED", "1")
    monkeypatch.setenv("AGENT_TOKENS", "test-access-personal")

    async def forbidden(*a, **kw):
        raise AssertionError("external call")

    monkeypatch.setattr(Gateway, "post", forbidden)
    with TestClient(create_app()) as c:
        for file in ("", "studio.js", "studio.css"):
            assert c.get("/demo/" + file).is_success
        assert c.get("/demo/../api.py").status_code == 404
        payload = next(cases()).task.model_dump()
        assert c.post("/v1/runs", json=payload).status_code == 401
        assert c.post("/demo/run", json=payload).json()["policy"] == "offline"
        assert not c.get("/v1/plans").is_success


def test_explicit_routing(monkeypatch):
    monkeypatch.setenv("MODEL", "mock")
    monkeypatch.setenv("MODEL_BASE", "http://localhost:1")
    monkeypatch.setenv("LLAMA_JSON", "1")
    monkeypatch.setenv("LOCAL_PLANNER", "1")
    assert asyncio.run(route("先解释再查漏最后制作复习卡", asyncio.Semaphore(1))) == (
        ["ask", "compare", "cards"],
        "requested",
    )
    assert requested_steps("先查漏，然后总结，不要制作复习卡")[0] == ["compare", "ask"]


def test_scope_ambiguity():
    docs = {"p": Source(id="p", kind="pdf", text="冒泡排序的时间复杂度。", page="1")}
    assert scoped_rank(["p"], docs, "时间复杂度", "ask", ["p"]) == ["p"]
    assert scoped_rank(["p"], docs, "排序的上课时间", "ask", ["p"]) == []


@pytest.mark.parametrize(
    "row", [[False, 1], [float("nan"), 1], [], [0, 0], ["2"], [1e30]]
)
def test_bad_vector(row):
    with pytest.raises(ValueError):
        validate_vector(row)


def test_fixture_separation_and_metrics():
    items = list(cases())
    dev = {x.text for c in items if c.split == "dev" for x in c.task.sources}
    held = {x.text for c in items if c.split == "holdout" for x in c.task.sources}
    assert not dev.intersection(held)
    assert len({c.key for c in items}) == 60
    report = summarize(
        [
            {
                "expected": ["a"],
                "cited": ["b"],
                "retrieved": ["a"],
                "ms": 42,
                "passed": False,
                "tokens": 10,
                "calls": 2,
                "tools": [],
                "category": "direct",
            }
        ]
    )
    assert report["checks"] == [0, 1] and report["citation_precision"] == [0, 1]


@pytest.mark.skipif(
    os.getenv("VECTOR_BACKEND") != "pgvector", reason="pgvector database required"
)
def test_native_pgvector(monkeypatch):
    import secrets

    monkeypatch.setenv("DATABASE_URL", os.environ["TEST_PG_URL"])
    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.setenv("EMBEDDING_MODEL", "synthetic")
    monkeypatch.setenv("EMBEDDING_BASE", "http://localhost:1")
    monkeypatch.delenv("TRACE_ENABLED", raising=False)
    ids = [secrets.token_hex(18) for _ in range(2)]
    monkeypatch.setenv("AGENT_TOKENS", ",".join(ids))

    async def embed(self, texts):
        return [
            [1.0, 0.0] if txt in ("问题", "甲", "乙") else [0.0, 1.0] for txt in texts
        ]

    monkeypatch.setattr(Gateway, "embed", embed)
    with TestClient(create_app()) as c:
        for key, txt in zip(ids, ("甲", "乙"), strict=True):
            c.headers["Authorization"] = "Bearer " + key
            res = c.put(
                "/v1/knowledge/book",
                json={
                    "sources": [
                        {"id": "a", "kind": "pdf", "page": "A", "text": txt},
                        {"id": "b", "kind": "note", "page": "B", "text": "丙"},
                    ]
                },
            )
            assert res.status_code == 200
        for key, txt in zip(ids, ("甲", "乙"), strict=True):
            c.headers["Authorization"] = "Bearer " + key
            res = c.post(
                "/v1/knowledge/ask", json={"query": "问题", "books": ["book"]}
            ).json()
            assert "pgvector" in [s["tool"] for s in res["steps"]]
            assert [l["excerpt"] for l in res["locations"]] == [txt]
            rev = c.get("/v1/knowledge").json()[0]["revision"]
            assert c.delete("/v1/knowledge/book", params={"revision": rev}).is_success


@pytest.mark.parametrize("q", ["百分比", "页数", "具体日期", "助教邮箱"])
def test_unknown_details_require_evidence(q):
    docs = {
        "p": Source(id="p", kind="pdf", text="矩阵乘法练习有 15 个例子。", page="1")
    }
    assert not scoped_rank(["p"], docs, "矩阵乘法练习的" + q, "ask", ["p"])
