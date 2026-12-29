"""Opt-in study plans. Checkpoints contain IDs, never a second copy of source text."""

import asyncio
import re
import time
import uuid
from typing import Annotated, Literal

import httpx
from fastapi import Depends, HTTPException
from pydantic import Field, field_validator
from sqlalchemy import JSON, Column, Float, Integer, String, delete, select, update
from sqlalchemy.orm import Session

from .gateway import Gateway
from .knowledge import Question, Revision, answer, load_scope
from .planner import enum, obj, structured
from .schema import Strict
from .store import Base

Mode = Literal["ask", "compare", "cards"]
Book = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")]
LEASE = 90


class Preference(Base):
    __tablename__ = "study_preferences"
    owner = Column(String(64), primary_key=True)
    modes = Column(JSON, nullable=False)


class Plan(Base):
    __tablename__ = "study_plans"
    id = Column(String(32), primary_key=True)
    owner = Column(String(64), nullable=False, index=True)
    query = Column(String(500), nullable=False)
    revisions = Column(JSON, nullable=False)
    modes = Column(JSON, nullable=False)
    route = Column(String(20), nullable=False)
    checkpoints = Column(JSON, nullable=False)
    version = Column(Integer, nullable=False)
    until = Column(Float, nullable=False)


class PreferenceBody(Strict):
    modes: list[Mode] = Field(min_length=1, max_length=3)
    confirm: bool = Field(strict=True)

    @field_validator("modes")
    @classmethod
    def unique(cls, modes):
        if len(set(modes)) != len(modes):
            raise ValueError("duplicate modes")
        return modes


class NewPlan(Strict):
    query: str = Field(min_length=1, max_length=500)
    books: list[Book] = Field(min_length=1, max_length=8)
    route: Literal["auto", "preference", "manual"] = "auto"
    modes: list[Mode] = Field(default_factory=list, max_length=3)
    remember: bool = Field(strict=True)


class Advance(Strict):
    version: int = Field(strict=True, ge=0, le=2147483646)


ROUTES = {
    "问答": ["ask"],
    "查漏": ["compare"],
    "制卡": ["cards"],
    "问答和查漏": ["ask", "compare"],
    "问答和制卡": ["ask", "cards"],
    "查漏和制卡": ["compare", "cards"],
    "完整复习": ["ask", "compare", "cards"],
}


def requested_steps(query):
    """Order explicit verbs, including exclusions. Do not parse the lesson title as an action."""
    mentions = []
    excluded = set()
    for mode, pattern in (
        ("ask", r"解释|问答|说明|总结|讲解|概括"),
        ("compare", r"查漏|漏记|遗漏|对比|对照|比较|找出矛盾"),
        ("cards", r"制卡|做卡|出卡|卡片|复习卡|闪卡"),
    ):
        for m in re.finditer(pattern, query):
            prefix = query[max(0, m.start() - 9) : m.start()]
            if re.search(
                r"(?:不必|不用|不要|不需要|别|无需|跳过|不)(?:再|进行|做|生成|制作|输出)?$",
                prefix,
            ):
                excluded.add(mode)
            else:
                mentions.append((m.start(), mode))
    return list(
        dict.fromkeys(mode for _, mode in sorted(mentions) if mode not in excluded)
    ), excluded


async def route(query, limit):
    explicit, excluded = requested_steps(query)
    if explicit:
        return explicit, "requested"
    if excluded:
        if "ask" not in excluded:
            return ["ask"], "rules"
        raise HTTPException(422, "Select the desired tasks manually")
    gateway = Gateway()
    if gateway.model and gateway.planning:
        try:
            async with limit, asyncio.timeout(20):
                raw = await structured(
                    gateway,
                    "按学习需求选择任务组合。解释是问答，检查笔记是查漏，出复习卡是制卡。只有三项都要才选完整复习。",
                    {"需求": query},
                    obj({"组合": enum(*ROUTES)}),
                )
                return ROUTES[raw["组合"]], "model"
        except (
            TimeoutError,
            httpx.HTTPError,
            KeyError,
            IndexError,
            TypeError,
            ValueError,
        ):
            pass
    return ["ask"], "rules"


def current(db, plan):
    actual = dict(
        db.execute(
            select(Revision.book, Revision.revision).where(
                Revision.owner == plan.owner, Revision.book.in_(plan.revisions.keys())
            )
        ).all()
    )
    return actual == plan.revisions


def describe(p):
    n = len(p.checkpoints)
    return {
        "id": p.id,
        "version": p.version,
        "query": p.query,
        "books": list(p.revisions),
        "modes": p.modes,
        "route": p.route,
        "completed": p.checkpoints,
        "next": p.modes[n] if n < len(p.modes) else None,
        "running": p.until > time.time(),
    }


def owned(db, owner, pid):
    p = db.scalar(select(Plan).where(Plan.id == pid, Plan.owner == owner))
    if not p:
        raise HTTPException(404, "Unknown study plan")
    return p


def reserve(engine, owner, pid, version):
    with Session(engine) as db, db.begin():
        p = owned(db, owner, pid)
        if (
            p.version != version
            or len(p.checkpoints) == len(p.modes)
            or not current(db, p)
        ):
            raise HTTPException(409, "Plan complete, source updated or stale version")
        now = time.time()
        changed = db.execute(
            update(Plan)
            .where(
                Plan.id == pid,
                Plan.owner == owner,
                Plan.version == version,
                Plan.until <= now,
            )
            .values(version=version + 1, until=now + LEASE)
        )
        if not changed.rowcount:
            raise HTTPException(409, "Step in progress or stale version")
        return describe(p), p.revisions


def release(engine, owner, pid, version, output=None):
    with Session(engine) as db, db.begin():
        changes = {"until": 0.0}
        if output:
            p = owned(db, owner, pid)
            if not current(db, p):
                raise HTTPException(409, "Sources changed during execution")
            if output["status"] in ("draft", "completed"):
                changes["checkpoints"] = p.checkpoints + [
                    {k: output[k] for k in ("run_id", "status", "citations")}
                ]
        changed = db.execute(
            update(Plan)
            .where(
                Plan.id == pid,
                Plan.owner == owner,
                Plan.version == version,
                Plan.until > 0,
            )
            .values(**changes)
        )
        if output:
            if not changed.rowcount:
                raise HTTPException(409, "Lease expired or plan removed")
            return describe(p)


def attach_plans(app, store, identity, execute, limit):
    Owner = Annotated[str, Depends(identity)]
    engine = store.engine

    @app.get("/v1/preferences")
    def preferences(owner: Owner):
        with Session(engine) as db:
            p = db.get(Preference, owner)
            return {"modes": p.modes if p else []}

    @app.put("/v1/preferences")
    def save_prefs(body: PreferenceBody, owner: Owner):
        if not body.confirm:
            raise HTTPException(409, "Confirm saving preferences")
        with Session(engine) as db, db.begin():
            db.merge(Preference(owner=owner, modes=body.modes))
        return {"modes": body.modes}

    @app.delete("/v1/preferences")
    def forget(owner: Owner):
        with Session(engine) as db, db.begin():
            db.execute(delete(Preference).where(Preference.owner == owner))
        return {"removed": True}

    @app.post("/v1/plans", status_code=201)
    async def create(body: NewPlan, owner: Owner):
        if not body.remember:
            raise HTTPException(409, "Confirm storing question and step history")
        rows = await load_scope(store, owner, body.books)
        source = body.route
        if source != "manual" and body.modes:
            raise HTTPException(422, "Choose manual to set modes")
        if source == "preference":
            modes = (await asyncio.to_thread(preferences, owner))["modes"]
        elif source == "manual":
            modes = body.modes
        else:
            modes, source = await route(body.query, limit)
        if not modes or len(modes) != len(set(modes)):
            raise HTTPException(422, "Choose one to three distinct study steps")

        def save():
            with Session(engine) as db, db.begin():
                p = Plan(
                    id=uuid.uuid4().hex,
                    owner=owner,
                    query=body.query,
                    revisions={r.book: r.revision for r in rows},
                    modes=modes,
                    route=source,
                    checkpoints=[],
                    version=0,
                    until=0,
                )
                if not current(db, p):
                    raise HTTPException(409, "Sources changed")
                db.add(p)
                return describe(p)

        return await asyncio.to_thread(save)

    @app.get("/v1/plans")
    def plans(owner: Owner):
        with Session(engine) as db:
            return [
                describe(p)
                for p in db.scalars(
                    select(Plan).where(Plan.owner == owner).order_by(Plan.id)
                )
            ]

    @app.get("/v1/plans/{pid}")
    def inspect(pid: str, owner: Owner):
        with Session(engine) as db:
            plan = owned(db, owner, pid)
            return {**describe(plan), "sources_current": current(db, plan)}

    @app.delete("/v1/plans/{pid}")
    def discard(pid: str, owner: Owner):
        with Session(engine) as db, db.begin():
            db.delete(owned(db, owner, pid))
        return {"removed": True}

    @app.post("/v1/plans/{pid}/next")
    async def advance(pid: str, body: Advance, owner: Owner):
        plan, revisions = await asyncio.to_thread(
            reserve, engine, owner, pid, body.version
        )
        version = body.version + 1
        try:
            rows = await load_scope(store, owner, plan["books"])
            if {s.book: s.revision for s in rows} != revisions:
                raise HTTPException(409, "Sources changed")
            q = Question(query=plan["query"], books=plan["books"], mode=plan["next"])
            context = plan["completed"][-1]["citations"] if plan["completed"] else []
            async with asyncio.timeout(75):
                result = await answer(store, rows, q, owner, execute, context)
            state = await asyncio.to_thread(
                release, engine, owner, pid, version, result
            )
            return {"plan": state, "result": result}
        except BaseException as error:
            await asyncio.shield(
                asyncio.to_thread(release, engine, owner, pid, version)
            )
            if isinstance(error, TimeoutError):
                raise HTTPException(504, "Timed out; reload plan to retry") from None
            raise
