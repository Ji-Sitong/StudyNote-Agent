import asyncio
import os
import secrets
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm import Session

from services.agent.api import create_app
from services.agent.gateway import Gateway
from services.agent.grounded import exact_quote
from services.agent.plans import Plan, reserve
from services.agent.runtime import run
from services.agent.schema import Task

SAMPLE = Task.model_validate_json(Path("examples/physics.json").read_bytes())
BOOK = "/v1/knowledge/test"
URL = "/v1/plans"
PREF = "/v1/preferences"
REQUEST = {"query": "牛顿第二定律", "books": ["test"], "remember": True}
DOC = {"sources": SAMPLE.model_dump()["sources"]}


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in [
        "MODEL",
        "EMBEDDING_MODEL",
        "TRACE_ENABLED",
        "LLAMA_JSON",
        "LOCAL_PLANNER",
    ]:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(
        "DATABASE_URL",
        os.getenv("TEST_PG_URL", "sqlite:///" + (tmp_path / "tmp.sqlite").as_posix()),
    )
    keys = [secrets.token_hex(16) for _ in range(2)]
    monkeypatch.setenv("AGENT_TOKENS", ",".join(keys))
    with TestClient(create_app()) as c:
        c.headers["Authorization"] = "Bearer " + keys[0]
        assert c.put(BOOK, json=DOC).status_code == 200
        yield c, {"Authorization": "Bearer " + keys[1]}


def test_memory_confirm_resume_and_isolation(env):
    c, other = env
    assert c.get(PREF).json() == {"modes": []}
    assert c.put(PREF, json={"modes": ["ask"], "confirm": False}).status_code == 409
    assert (
        c.put(PREF, json={"modes": ["ask", "ask"], "confirm": True}).status_code == 422
    )
    assert c.put(PREF, json={"modes": ["compare", "cards"], "confirm": True}).is_success
    assert not c.get(PREF, headers=other).json()["modes"]
    assert c.post(URL, json={**REQUEST, "remember": False}).status_code == 409
    plan = c.post(URL, json={**REQUEST, "route": "preference"}).json()
    assert plan["next"] == "compare"
    url = URL + "/" + plan["id"]
    assert c.get(url, headers=other).status_code == 404
    assert c.get(URL, headers=other).json() == []
    assert c.delete(url, headers=other).status_code == 404
    assert c.post(url + "/next", headers=other, json={"version": 0}).status_code == 404
    step = c.post(url + "/next", json={"version": 0}).json()
    assert step["result"]["status"] == "completed" and step["plan"]["next"] == "cards"
    assert "惯性参考系" not in str(c.get(url).json())
    with TestClient(create_app(), headers=dict(c.headers)) as resumed:
        assert resumed.get(PREF).json()["modes"] == ["compare", "cards"]
        assert resumed.delete(PREF).is_success
        assert resumed.get(PREF).json()["modes"] == []
        assert resumed.post(url + "/next", json={"version": 0}).status_code == 409
        final = resumed.post(url + "/next", json={"version": 1}).json()
        assert not final["plan"]["next"] and final["result"]["status"] == "draft"
        assert "recall_evidence" in [x["tool"] for x in final["result"]["steps"]]
        assert resumed.get("/v1/cards").json() == []
        assert resumed.post(url + "/next", json={"version": 2}).status_code == 409
        assert resumed.delete(url).is_success
        assert resumed.get(url).status_code == 404


def test_source_change(env):
    c, _ = env
    plan = c.post(URL, json={**REQUEST, "query": "查漏，生成卡片"}).json()
    assert plan["modes"] == ["compare", "cards"]
    url = URL + "/" + plan["id"]
    old = c.get("/v1/knowledge").json()[0]
    assert c.put(
        BOOK, json={"prior": old["revision"], "sources": DOC["sources"][:1]}
    ).is_success
    assert not c.get(url).json()["sources_current"]
    assert c.post(url + "/next", json={"version": 0}).status_code == 409


def test_failed_step_keeps_cursor(env):
    c, _ = env
    plan = c.post(URL, json={**REQUEST, "query": "火星轨道"}).json()
    url = URL + "/" + plan["id"]
    res = c.post(url + "/next", json={"version": 0}).json()
    assert res["result"]["status"] == "needs_input"
    assert res["plan"]["next"] == "ask" and not res["plan"]["running"]
    assert not res["plan"]["completed"] and res["plan"]["version"] == 1


def test_recover_expired_lease(env):
    import hashlib

    c, _ = env
    engine = create_engine(os.environ["DATABASE_URL"])
    pid = c.post(URL, json=REQUEST).json()["id"]
    owner = hashlib.sha256(c.headers["Authorization"].split()[1].encode()).hexdigest()
    reserve(engine, owner, pid, 0)
    assert c.post(URL + "/" + pid + "/next", json={"version": 1}).status_code == 409
    with Session(engine) as db, db.begin():
        db.execute(update(Plan).where(Plan.id == pid).values(until=1))
    assert (
        c.post(URL + "/" + pid + "/next", json={"version": 1}).json()["plan"]["next"]
        is None
    )
    engine.dispose()


def test_structured_replan_and_blocked_argument(env):
    class Local(Gateway):
        model = "fake"

        def __init__(self, steps):
            super().__init__()
            self.model = "fake"
            self.planning = self.local_json = True
            self.steps = iter(steps)

        async def post(self, path, **kwargs):
            return {
                "choices": [
                    {"finish_reason": "stop", "message": {"content": next(self.steps)}}
                ]
            }

    q = SAMPLE.model_copy(update={"mode": "ask", "query": "牛顿第二定律的适用范围"})
    rewrite = [
        '{"选择":"重查"}',
        '{"关键词":"牛顿第二定律"}',
        '{"选择":"1"}',
        '{"原文":"整段"}',
    ]
    r = asyncio.run(run(q, Local(rewrite)))
    assert r.status == "completed" and "plan_search" in [s.tool for s in r.steps]
    bad = asyncio.run(run(q, Local([rewrite[0], '{"关键词":"外部未知资料"}'])))
    assert bad.status == "needs_input" and not bad.citations
    foreign = asyncio.run(run(q, Local(['{"选择":"999"}'])))
    assert foreign.status == "stopped" and not foreign.citations


def test_no_truncated_negation():
    state = {
        "read": [{"id": "1", "text": "溢出时不允许写入。", "kind": "note"}],
        "query": "溢出",
        "mode": "ask",
    }
    assert exact_quote(state, "允许写入。").answer == "原文核对：溢出时不允许写入。"
    assert exact_quote(state, "溢出时不允许写入。").answer == "溢出时不允许写入。"
