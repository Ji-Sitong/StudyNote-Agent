import asyncio
import hashlib
import json
import re
import time
import uuid

import httpx

from .gateway import Gateway
from .planner import choose
from .schema import Decision, Result, Step, Task
from .search import bm25, dense, diversify, rrf, scoped_rank


def draft(mode, seen, query):
    """An extractive offline policy. It never pretends to be a language model."""
    ids = list(seen)[:3]
    if not ids:
        return Decision(
            action="clarify", answer="资料不足，请补充相关段落或换个关键词。"
        )
    if mode == "compare":
        note = next((s for s in seen.values() if s.kind == "note"), None)
        refs = [s for s in seen.values() if s.kind != "note"]
        if not note or not refs:
            return Decision(
                action="clarify", answer="请同时提供与问题相关的笔记及讲义或字幕。"
            )
        ids = [note.id] + [r.id for r in refs[:2]]
        gaps = [
            x.strip()
            for r in refs[:2]
            for x in re.split("[。；\n]", r.text)
            if x.strip() and x.strip() not in note.text
        ]
        message = (
            "待核对的原文（逐句比对）\n" + "\n".join(gaps)
            if gaps
            else "未发现逐字遗漏。"
        )
    elif mode == "cards":
        message = "\n\n".join(
            f"卡片 {n} · {query[:80]}\n背面：{seen[i].text[:450]} [{i}]"
            for n, i in enumerate(ids, 1)
        )
    else:
        message = "\n".join(f"[{i}] {seen[i].text[:520]}" for i in ids)
    return Decision(action="finish", answer=message[:3900], ids=ids)


async def run(task: Task, gateway=None, emit=None, baseline=False):
    gateway = gateway or Gateway()
    start = time.monotonic()
    run_id = uuid.uuid4().hex
    steps = []
    sources = {s.id: s for s in task.sources}
    seen = {}
    ranking = []
    performed = set()
    searched = set()
    planned_ids = None
    policy = "fixed" if baseline else ("model" if gateway.model else "offline")

    async def log(name, count=0):
        step = Step(
            tool=name, hits=count, elapsed_ms=int((time.monotonic() - start) * 1000)
        )
        steps.append(step)
        if emit:
            await emit(step)

    def result(status, message, ids=None):
        ids = ids or []
        version = hashlib.sha256(
            json.dumps([run_id, task.mode, message, ids], ensure_ascii=False).encode()
        ).hexdigest()
        return Result(
            status=status,
            answer=message,
            citations=ids,
            steps=steps,
            policy=policy,
            usage=gateway.usage,
            first_retrieval=(gateway.first_retrieval or [])[:5],
            run_id=run_id,
            version=version,
            duration_ms=int((time.monotonic() - start) * 1000),
        )

    def next_decision():
        if ranking and not seen:
            return Decision(action="read", ids=ranking[: 1 if baseline else 5])
        return draft(task.mode, seen, task.query)

    action = Decision(action="search", query=task.query[:300])
    try:
        async with asyncio.timeout(50):
            for _ in range(8):
                key = action.model_dump_json()
                if key in performed:
                    await log("repeat_guard")
                    break
                performed.add(key)
                if action.action == "search":
                    if not action.query:
                        break
                    canonical = " ".join(action.query.casefold().split())
                    if canonical in searched or len(searched) >= 2:
                        await log("repeat_guard")
                        break
                    searched.add(canonical)
                    ranking = bm25(task.sources, action.query)
                    lexical = ranking
                    if gateway.embedding and not baseline:
                        try:
                            margin = (
                                (0.145 if gateway.planning else 0.065)
                                if gateway.local_json
                                else None
                            )
                            if gateway.vector_reader:
                                query_row = (await gateway.embed([action.query]))[0]
                                semantic = await asyncio.to_thread(
                                    gateway.vector_reader, query_row, margin
                                )
                                await log("pgvector", len(semantic))
                            else:
                                if gateway.cached_rows:
                                    rows = (
                                        await gateway.embed([action.query])
                                        + gateway.cached_rows
                                    )
                                else:
                                    rows = await gateway.embed(
                                        [action.query] + [s.text for s in task.sources]
                                    )
                                semantic = dense(task.sources, rows, margin=margin)
                            if gateway.local_json:
                                ranking = [
                                    k
                                    for k in ranking
                                    if k in semantic
                                    or action.query.lower() in sources[k].text.lower()
                                ]
                            ranking = rrf(ranking, semantic)
                            await log("rrf", len(ranking))
                        except (
                            httpx.HTTPError,
                            ValueError,
                            KeyError,
                            IndexError,
                            TypeError,
                        ):
                            await log("lexical_fallback", len(ranking))
                    if not baseline:
                        if gateway.planning or getattr(gateway, "preview_scope", False):
                            ranking = scoped_rank(
                                ranking, sources, task.query, task.mode, lexical
                            )
                            await log("scope_filter", len(ranking))
                        context = getattr(gateway, "context_ids", ())
                        prior = [sid for sid in context if sid in ranking[:5]]
                        if prior:
                            ranking = rrf(ranking, prior)
                            await log("recall_evidence", len(prior))
                        ranking = diversify(ranking, sources, task.mode)
                    ranking = ranking[:10]
                    if gateway.first_retrieval is None:
                        gateway.first_retrieval = ranking[:5]
                    await log("search", len(ranking))
                    if ranking:
                        if (
                            gateway.local_json
                            and gateway.planning
                            and len(searched) > 1
                            and ranking[:5] == list(seen)
                        ):
                            await log("no_new_evidence")
                            return result(
                                "needs_input",
                                "重查没有找到新的依据，请补充相关资料或明确要查的内容。",
                            )
                        action = Decision(
                            action="read", ids=ranking[: 1 if baseline else 5]
                        )
                        continue
                elif action.action == "read":
                    if (
                        not action.ids
                        or len(set(action.ids)) != len(action.ids)
                        or any(i not in ranking for i in action.ids)
                    ):
                        await log("scope_guard")
                        break
                    if gateway.planning and len(searched) > 1:
                        # A narrower query may change which passage ranks first,
                        # even if it does not introduce any new source IDs.
                        seen = {}
                    for i in action.ids:
                        seen[i] = sources[i]
                    await log("read", len(action.ids))
                elif action.action == "clarify":
                    await log("clarify")
                    return result("needs_input", action.answer or "请补充资料。")
                elif action.action == "finish":
                    if (
                        not action.answer
                        or not action.ids
                        or not set(action.ids)
                        <= set(planned_ids if planned_ids is not None else seen)
                        or not set(re.findall(r"\[([a-zA-Z0-9_-]+)\]", action.answer))
                        <= set(action.ids)
                    ):
                        await log("citation_guard")
                        break
                    if task.mode == "compare" and {
                        seen[i].kind == "note" for i in action.ids
                    } != {True, False}:
                        return result("needs_input", "请补充笔记和另一份资料。")
                    await log("validate_sources", len(action.ids))
                    return result(
                        "draft" if task.mode == "cards" else "completed",
                        action.answer,
                        action.ids,
                    )
                if not gateway.model or (baseline and not seen):
                    action = next_decision()
                else:
                    state = {
                        "query": task.query,
                        "mode": task.mode,
                        "ranked": ranking,
                        "read": [s.model_dump() for s in list(seen.values())[-6:]],
                    }
                    if gateway.local_json and (not seen or not ranking):
                        await log("insufficient_evidence")
                        return result(
                            "needs_input",
                            "未找到足够相关的资料，请调整提问或补充内容。",
                        )
                    if gateway.local_json:
                        # Keep excerpt IDs short for small local models.
                        all_ids = list(dict.fromkeys(list(seen) + ranking))
                        back = {str(i + 1): sid for i, sid in enumerate(all_ids)}
                        alias = {v: k for k, v in back.items()}
                        state["ranked"] = [alias[s] for s in ranking]
                        for item in state["read"]:
                            item["id"] = alias[item["id"]]
                            if not gateway.planning:
                                item["text"] = item["text"][:700]
                        if gateway.planning and not baseline:
                            choice = await choose(gateway, state, len(searched) > 1)
                            await log("plan_" + choice.action)
                            if getattr(gateway, "reranked", False):
                                await log(
                                    getattr(gateway, "rerank_reason", "source_rerank")
                                )
                            if choice.action == "search":
                                action = Decision(action="search", query=choice.keyword)
                                continue
                            if choice.action == "clarify":
                                action = Decision(
                                    action="clarify",
                                    answer="当前资料无法支持回答，请补充原文。",
                                )
                                continue
                            selected = [
                                s for s in state["read"] if s["id"] == choice.source
                            ]
                            if task.mode == "compare":
                                notes = [
                                    s for s in state["read"] if s["kind"] == "note"
                                ]
                                if not notes:
                                    action = Decision(
                                        action="clarify",
                                        answer="请同时选中笔记和其他资料。",
                                    )
                                    continue
                                selected += notes[:1]
                            state["read"] = selected
                            planned_ids = [back[s["id"]] for s in selected]
                            await log("select_evidence", len(selected))
                        action = await gateway.decide(state)
                        action.ids = list(dict.fromkeys(back[k] for k in action.ids))
                    else:
                        action = await gateway.decide(state)
                    await log("model")
                    if gateway.local_json and "原文核对：" in action.answer:
                        await log("source_fallback")
                    elif gateway.planning and action.action == "finish":
                        await log("verified_quote")
                    if baseline and action.action in ("search", "read"):
                        break
    except (TimeoutError, httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        await log("provider_error")
    return result("stopped", "未能生成可核对的结果，请检查服务或调整问题。")
