import asyncio

import pytest

from services.agent.gateway import Gateway
from services.agent.planner import choose, rule_evidence
from services.agent.runtime import run
from services.agent.schema import Task

rows = [
    {
        "id": "1",
        "kind": "pdf",
        "text": "当设备留出备用通道时，可用通道数为总通道数减一。",
    },
    {"id": "2", "kind": "caption", "text": "例题中的总通道数是 40。"},
]


def test_general_quantity():
    assert rule_evidence("留出备用通道后还能接入几台设备？", rows, "2") == (
        "1",
        "quantity_rule",
    )


@pytest.mark.parametrize(
    "question",
    [
        "例题中留出备用通道后还能接入几台设备？",
        "总数为 8 时留出备用通道后还能接入几台设备？",
        "字幕中留出备用通道后还能接入几台设备？",
        "通道初始数值为多少？",
    ],
)
def test_specific_questions(question):
    assert rule_evidence(question, rows, "2") is None


def test_not_always_pdf():
    q = "按什么次序处理任务"
    items = [
        {"id": "1", "kind": "pdf", "text": "课堂先签到再上课"},
        {"id": "2", "kind": "note", "text": "按到达次序处理任务"},
    ]
    assert rule_evidence(q, items, "2") is None
    items[0]["text"] = "按入队次序先到先服务"
    items[1]["text"] = "逐一处理"
    assert rule_evidence(q, items, "2") == ("1", "order_rule")


def test_no_repeat_read(monkeypatch):
    g = Gateway()
    g.local_json = g.planning = True
    g.model = "mock"
    g.embedding = ""

    async def rewrite(*args, **kwargs):
        return {"关键词": "序列"} if "关键词" in args[1] else {"选择": "重查"}

    monkeypatch.setattr("services.agent.planner.structured", rewrite)
    task = Task(
        query="序列长度？",
        sources=[
            {"id": "p", "page": "p1", "kind": "pdf", "text": "这里讨论序列的排序"}
        ],
    )
    result = asyncio.run(run(task, g))
    assert result.first_retrieval == ["p"]
    assert result.status == "needs_input" and not result.citations
    assert result.steps[-1].tool == "no_new_evidence"


@pytest.mark.parametrize(
    "topic,action", [("线程同步", "use"), ("线程同步的局限", "search")]
)
def test_explicit_card(monkeypatch, topic, action):
    async def rewrite(*args, **kwargs):
        return {"关键词": "线程同步"} if "关键词" in args[1] else {"选择": "重查"}

    monkeypatch.setattr("services.agent.planner.structured", rewrite)
    state = {
        "mode": "cards",
        "query": f"就{topic}的讲义内容生成一张复习卡。",
        "read": [{"id": "1", "kind": "pdf", "text": "讲解线程同步的几种方法。"}],
    }
    assert asyncio.run(choose(Gateway(), state, False)).action == action


def test_order_not_keyword_in_title():
    items = [
        {"id": "1", "kind": "pdf", "text": "广度优先搜索用先进先出的队列。"},
        {"id": "2", "kind": "note", "text": "广度优先搜索逐层遍历。"},
    ]
    assert rule_evidence("按什么次序访问？", items, "2") == ("1", "order_rule")


@pytest.mark.parametrize(
    "text,expect",
    [
        ("电阻实验测量值为 6 欧。", "single_example_value"),
        ("电阻实验测量值为 6 欧和 8 欧。", None),
        ("电压实验测量值为 6 伏。", None),
    ],
)
def test_value_guard(text, expect):
    from services.agent.planner import explicit_topic

    assert (
        explicit_topic("电阻实验的例子中，字幕给出了哪个数值？", "ask", text) == expect
    )
