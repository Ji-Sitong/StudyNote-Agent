import asyncio

import pytest

from services.agent.gateway import Gateway
from services.agent.runtime import run
from services.agent.schema import Decision, Task


@pytest.fixture
def task(monkeypatch):
    monkeypatch.delenv("MODEL", raising=False)
    monkeypatch.delenv("EMBEDDING_MODEL", raising=False)
    return Task.model_validate_json(
        open("examples/physics.json", encoding="utf8").read()
    )


def test_no_inline_fake_citation(task):
    class Bad(Gateway):
        async def decide(self, state):
            return Decision(action="finish", ids=["n1", "p1"], answer="fake [secret]")

    provider = Bad()
    provider.model = "script"
    result = asyncio.run(run(task, provider))
    assert result.status == "stopped" and result.steps[-1].tool == "citation_guard"


def test_embedding_error_fallback(task):
    class Bad(Gateway):
        async def embed(self, strings):
            raise ValueError("mock service")

    provider = Bad()
    provider.embedding = "bad"
    result = asyncio.run(run(task, provider))
    assert result.status == "completed"
    assert "lexical_fallback" in [s.tool for s in result.steps]


def test_long_scope(task):
    item = task.sources[0]
    with pytest.raises(ValueError):
        Task(
            query="q",
            sources=[
                item.model_copy(update={"id": str(i), "text": "x" * 1500})
                for i in range(40)
            ],
        )
