from services.agent.grounded import grounded, sentences
from services.agent.schema import Source
from services.agent.search import dense


def test_sentence_relevance():
    assert sentences("查找需要有序。栈遵循后进先出。", "栈的原则") == "栈遵循后进先出。"


def test_numbers_and_unsupported_script():
    state = {
        "query": "加速度",
        "mode": "ask",
        "read": [{"id": "1", "text": "加速度为 3 米每二次方秒。", "kind": "caption"}],
    }
    for text in ("加速度为 7 米每二次方秒。", "مز加速度为 3 米每二次方秒。"):
        action = grounded(state, text, "stop")
        assert action.answer == "原文核对：加速度为 3 米每二次方秒。"


def test_dense_margin():
    docs = [Source(id=k, kind="pdf", page="p1", text="物理") for k in ("a", "b", "c")]
    assert dense(docs, [[1, 0], [1, 0], [0.6, 0.8], [0, 1]], margin=0.065) == ["a"]


def test_missing_evidence():
    assert grounded({"read": []}, "just guess", "stop").action == "clarify"


def test_card_front():
    state = {
        "query": "生成一张卡片",
        "mode": "cards",
        "read": [{"id": "1", "text": "动量：质量与速度的乘积。", "kind": "note"}],
    }
    result = grounded(state, "动量：质量与速度的乘积。", "stop")
    assert "动量的要点是什么" in result.answer and "生成一张卡片" not in result.answer
