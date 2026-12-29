"""Local synthetic comparisons. No notes, cloud models or paid endpoints."""

import argparse
import asyncio
import hashlib
import json
import math
import statistics
import uuid
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from evals.study_cases import cases
from services.agent.gateway import Gateway
from services.agent.observations import client, event, send, trace_events
from services.agent.runtime import run

DATASET = "study-lessons-v1"


def local(url):
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or u.hostname not in (
        "localhost",
        "127.0.0.1",
    ):
        raise ValueError("Use loopback endpoints for this benchmark")


def grade(case, r, retrieved):
    expected = case.expected
    citations = set(r.citations)
    status = (
        ("draft" if case.task.mode == "cards" else "completed")
        if expected
        else "needs_input"
    )
    ok = status == r.status and expected == citations and case.term in r.answer
    tools = [s.tool for s in r.steps]
    return {
        "case": case.key,
        "split": case.split,
        "category": case.category,
        "status": r.status,
        "expected": sorted(expected),
        "cited": sorted(citations),
        "term_present": case.term in r.answer if expected else None,
        "passed": ok,
        "retrieved": retrieved,
        "tools": tools,
        "ms": r.duration_ms,
        "tokens": r.usage["reported_tokens"],
        "calls": r.usage["requests"],
    }


def summarize(rows):
    total = sum(len(r["expected"]) for r in rows)
    retrieved = sum(len(set(r["expected"]) & set(r["retrieved"][:3])) for r in rows)
    correct = sum(len(set(r["expected"]) & set(r["cited"])) for r in rows)
    cited = sum(len(r["cited"]) for r in rows)
    missing = [x for x in rows if not x["expected"]]
    times = sorted(r["ms"] for r in rows)
    return {
        "checks": [sum(r["passed"] for r in rows), len(rows)],
        "recall_at_3": [retrieved, total],
        "citation_precision": [correct, cited],
        "abstain": [sum(x["passed"] for x in missing), len(missing)],
        "p50_ms": statistics.median(times),
        "p95_ms": times[math.ceil(0.95 * len(times)) - 1],
        "reported_tokens": sum(r["tokens"] for r in rows),
        "calls": sum(r["calls"] for r in rows),
        "fallback": sum("source_fallback" in r["tools"] for r in rows),
        "categories": {
            k: [sum(r["passed"] for r in rows if r["category"] == k), n]
            for k, n in sorted(Counter(r["category"] for r in rows).items())
        },
    }


def publish(http, name, case, result, row):
    item = (
        http.post(
            "dataset-items",
            json={
                "id": DATASET + "-" + case.key,
                "datasetName": DATASET,
                "input": {
                    "split": case.split,
                    "mode": case.task.mode,
                    "query": case.task.query,
                },
                "expectedOutput": {
                    "required": sorted(case.expected),
                    "term": case.term,
                },
            },
        )
        .raise_for_status()
        .json()
    )
    events = trace_events(result, case.key, row["passed"])
    events.append(
        event(
            "score-create",
            {
                "traceId": result.run_id,
                "id": str(uuid.uuid4()),
                "name": "source-match",
                "value": int(row["expected"] == row["cited"]),
            },
        )
    )
    send(http, events)
    http.post(
        "dataset-run-items",
        json={"datasetItemId": item["id"], "traceId": result.run_id, "runName": name},
    ).raise_for_status()


async def benchmark(strategy, split, out, http=None):
    model = Gateway()
    if strategy != "lexical":
        local(model.url)
        local(model.embedding_url)
        if not model.model or not model.embedding or not model.local_json:
            raise ValueError("Set local chat and embedding providers and LLAMA_JSON=1")
    name = f"{strategy}-{split}-{uuid.uuid4().hex[:8]}"
    items = [c for c in cases() if split == "all" or c.split == split]
    signature = hashlib.sha256(
        json.dumps(
            [(c.task.model_dump(), sorted(c.expected), c.term) for c in items],
            ensure_ascii=False,
            sort_keys=True,
        ).encode()
    ).hexdigest()
    rows = []
    report = {
        "strategy": strategy,
        "run": name,
        "fixture_sha256": signature,
        "model": model.model if strategy != "lexical" else None,
        "embedding": model.embedding if strategy != "lexical" else None,
        "rows": rows,
    }
    out.mkdir(parents=True, exist_ok=True)
    target = out / (name + ".json")
    last = None
    for i, c in enumerate(items):
        g = Gateway()
        if strategy == "lexical":
            g.model = g.embedding = ""
            g.local_json = g.planning = False
        else:
            g.planning = strategy == "planned"
            texts = [s.text for s in c.task.sources]
            if last != texts:
                model = Gateway()
                vectors = await model.embed(texts)
                last = texts
            g.cached_rows = vectors
        result = await run(c.task, gateway=g)
        row = grade(c, result, g.first_retrieval or [])
        rows.append(row)
        if http:
            publish(http, name, c, result, row)
        if (i + 1) % 6 == 0:
            print(name, i + 1, sum(r["passed"] for r in rows), flush=True)
            target.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
            )
    report["metrics"] = {
        s: summarize([r for r in rows if r["split"] == s])
        for s in sorted({r["split"] for r in rows})
    }
    if http:
        run_info = http.get(f"datasets/{DATASET}/runs/{name}").raise_for_status().json()
        if len(run_info["datasetRunItems"]) != len(rows):
            raise RuntimeError("Incomplete upload")
    target.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    print(json.dumps(report["metrics"]), flush=True)


def main():
    import os
    from contextlib import nullcontext

    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--strategy", choices=["lexical", "generative", "planned"], default="lexical"
    )
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--out", type=Path, default=Path(".local/study"))
    args = parser.parse_args()
    if args.publish:
        local(os.environ["LANGFUSE_BASE_URL"])
    with client() if args.publish else nullcontext() as http:
        if http:
            status = http.get("datasets/" + DATASET)
            if status.status_code == 404:
                http.post("datasets", json={"name": DATASET}).raise_for_status()
            else:
                status.raise_for_status()
        asyncio.run(benchmark(args.strategy, args.split, args.out, http))


if __name__ == "__main__":
    main()
