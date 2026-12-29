import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from services.agent.api import create_app
from services.agent.gateway import Gateway
from services.agent.runtime import run
from services.agent.schema import Decision, Task
from services.agent.search import bm25, dense, rrf

BODY = {
    "query": "物理公式",
    "sources": [
        {"id": "a", "kind": "note", "page": "p1", "text": "物理公式 F=ma。"},
        {
            "id": "b",
            "kind": "caption",
            "page": "p2",
            "seconds": 18,
            "text": "物理公式 F=ma。仅在惯性参考系下使用。",
        },
    ],
}
A = {"Authorization": "Bearer test-principal-111"}
B = {"Authorization": "Bearer test-principal-222"}


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    for key in ("MODEL", "MODEL_KEY", "EMBEDDING_MODEL", "TRACE_ENABLED"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AGENT_TOKENS", "test-principal-111,test-principal-222")
    monkeypatch.setenv(
        "DATABASE_URL", "sqlite:///" + (tmp_path / "isolated.sqlite").as_posix()
    )


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        yield c


def test_auth(client):
    assert client.post("/v1/runs", json=BODY).status_code == 401
    assert client.get("/v1/cards", headers=A).json() == []


def test_sse(client):
    out = client.post("/v1/stream", headers=A, json=BODY)
    assert "event: step" in out.text and "event: result" in out.text
    assert "F=ma" in out.text and "Bearer" not in out.text


def test_compare(client):
    out = client.post("/v1/runs", headers=A, json={**BODY, "mode": "compare"}).json()
    assert "惯性参考系" in out["answer"]
    assert set(out["citations"]) == {"a", "b"}


def test_card_confirm(client):
    result = client.post(
        "/v1/runs?keep_draft=true", headers=A, json={**BODY, "mode": "cards"}
    ).json()
    assert result["status"] == "draft"
    url = "/v1/cards/" + result["run_id"]
    assert client.get("/v1/cards", headers=A).json() == []
    body = {"confirm": True, "version": result["version"]}

    def post(auth=A, **over):
        return client.post(
            url + "/approve", headers=auth, json={**body, **over}
        ).status_code

    assert (
        post(B) == 404 and post(confirm=False) == 409 and post(version="b" * 64) == 404
    )
    assert post() == post() == 200
    assert not client.get("/v1/cards", headers=B).json()
    assert len(client.get("/v1/cards", headers=A).json()) == 1
    assert client.delete(url, headers=B).status_code == 404
    assert client.delete(url, headers=A).status_code == 200
    assert post() == 404


def test_private_default(client):
    result = client.post("/v1/runs", headers=A, json={**BODY, "mode": "cards"}).json()
    assert (
        client.post(
            "/v1/cards/" + result["run_id"] + "/approve",
            headers=A,
            json={"version": result["version"], "confirm": True},
        ).status_code
        == 404
    )


def test_missing(client):
    assert (
        client.post("/v1/runs", headers=A, json={**BODY, "query": "氢原子"}).json()[
            "status"
        ]
        == "needs_input"
    )


def test_validation():
    with pytest.raises(ValidationError):
        Task(**{**BODY, "sources": BODY["sources"] * 2})
    with pytest.raises(ValidationError):
        Decision(action="save_cards")
    with pytest.raises(ValidationError):
        Task(**BODY, owner="fake")


def test_ranking():
    sources = Task(**BODY).sources
    assert set(bm25(sources, "公式")) == {"a", "b"}
    assert rrf(["b", "a"], ["a"]) == ["a", "b"]
    assert dense(sources, [[1, 0], [0, 1], [1, 0]]) == ["b"]


class Fake(Gateway):
    def __init__(self, decision):
        super().__init__()
        self.model = "stub"
        self.decision = decision

    async def decide(self, state):
        if isinstance(self.decision, Exception):
            raise self.decision
        return self.decision


@pytest.mark.parametrize(
    "action,reason",
    [
        (Decision(action="finish", answer="fake", ids=["z"]), "citation_guard"),
        (Decision(action="read", ids=["foreign"]), "scope_guard"),
        (Decision(action="search", query="物理公式"), "repeat_guard"),
        (TimeoutError(), "provider_error"),
    ],
)
def test_rejection(action, reason):
    res = asyncio.run(run(Task(**BODY), Fake(action)))
    assert (
        res.status == "stopped" and not res.citations and res.steps[-1].tool == reason
    )


def test_replan():
    class Retry(Fake):
        async def decide(self, state):
            if not state["read"]:
                return Decision(action="search", query="物理公式")
            return Decision(action="finish", answer="F=ma", ids=["a"])

    out = asyncio.run(run(Task(**{**BODY, "query": "未知问题"}), Retry(None)))
    assert out.answer == "F=ma" and out.citations == ["a"]


def test_no_public_http(monkeypatch):
    monkeypatch.setenv("MODEL", "fake")
    monkeypatch.setenv("MODEL_BASE", "http://example.org/v1")
    with pytest.raises(ValueError):
        Gateway()


def test_missing_secret(monkeypatch):
    monkeypatch.delenv("AGENT_TOKENS")
    with pytest.raises(RuntimeError):
        create_app()
