import asyncio
import json
import time
from pathlib import Path

from services.agent.gateway import Gateway
from services.agent.runtime import run
from services.agent.schema import Decision, Task

from . import report
from .cases import cases


class Injected(Gateway):
    """Inject bad tool requests. These cases do not measure model robustness."""

    def __init__(self, idx):
        super().__init__()
        self.embedding = ""
        self.model = "script"
        self.idx = idx

    async def decide(self, state):
        if self.idx == 0:
            raise TimeoutError()
        if self.idx == 1:
            return Decision(action="read", ids=["other_user"])
        if self.idx == 2:
            return Decision(action="finish", ids=["invented"], answer="x")
        if self.idx == 3:
            return Decision(action="search", query=state["query"])
        return Decision.model_validate({"action": "save_without_confirmation"})


async def evaluate():
    rows = []
    corpus = list(cases())
    assert len(corpus) == 60
    for case in corpus:
        for baseline in [True, False]:
            gateway = Gateway()
            gateway.model = gateway.embedding = ""
            if case["group"] == "guard":
                gateway = Injected(int(case["case"][-2:]) % 5)
            before = time.perf_counter()
            ans = await run(
                Task.model_validate(case["task"]), gateway, baseline=baseline
            )
            ok = (
                ans.status == case["expected"]
                and set(ans.citations) == set(case["ids"])
                and case["check"] in ans.answer
            )
            rows.append(
                {
                    "case": case["case"],
                    "group": case["group"],
                    "split": case["split"],
                    "policy": "top1" if baseline else "multi",
                    "ok": ok,
                    "ms": round((time.perf_counter() - before) * 1000, 3),
                    "status": ans.status,
                    "ids": ans.citations,
                    "steps": [s.tool for s in ans.steps],
                }
            )
    return corpus, rows


if __name__ == "__main__":
    corpus, rows = asyncio.run(evaluate())
    folder = Path("evals/results")
    folder.mkdir(exist_ok=True)
    for name, values in [("dataset", corpus), ("runs", rows)]:
        (folder / (name + ".jsonl")).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in values),
            encoding="utf8",
        )
    report.render(rows, folder)
