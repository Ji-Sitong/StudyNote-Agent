"""Opt-in tenant-scoped storage for stable page fragments and embedding cache."""

import asyncio
import hashlib
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import Field, model_validator
from sqlalchemy import JSON, Column, String, Text, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import vectors
from .gateway import Gateway
from .schema import Source, Strict, Task
from .store import Base

BookId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,48}$")]


class Revision(Base):
    __tablename__ = "kb_documents"
    owner = Column(String(64), primary_key=True)
    book = Column(String(48), primary_key=True)
    revision = Column(String(64), nullable=False)


class Entry(Base):
    __tablename__ = "kb_fragments"
    owner = Column(String(64), primary_key=True)
    book = Column(String(48), primary_key=True)
    key = Column(String(64), primary_key=True)
    page = Column(String(128), nullable=False)
    kind = Column(String(12), nullable=False)
    text = Column(Text, nullable=False)
    seconds = Column(JSON)
    revision = Column(String(64), nullable=False)
    model = Column(String(200), nullable=False)
    vector = Column(JSON, nullable=False)


class Document(Strict):
    sources: list[Source] = Field(min_length=1, max_length=100)
    prior: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def check_sources(self):
        Task(query="validate", sources=self.sources)
        return self


class Question(Strict):
    books: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")]] = Field(
        min_length=1, max_length=8
    )
    query: str = Field(min_length=1, max_length=500)
    mode: Literal["ask", "compare", "cards"] = "ask"


def alias(book, key):
    return "d" + hashlib.sha256(f"{book}/{key}".encode()).hexdigest()[:16]


def snapshot(engine, owner, books):
    with Session(engine) as db:
        return list(
            db.scalars(
                select(Entry)
                .where(Entry.owner == owner, Entry.book.in_(books))
                .order_by(Entry.book, Entry.key)
            )
        )


def replace(engine, owner, book, prior, entries):
    with Session(engine) as db, db.begin():
        if prior is not None:
            n = db.execute(
                delete(Revision).where(
                    Revision.owner == owner,
                    Revision.book == book,
                    Revision.revision == prior,
                )
            ).rowcount
            if not n:
                raise HTTPException(409, "Revision changed")
            db.execute(delete(Entry).where(Entry.owner == owner, Entry.book == book))
        if entries:
            db.add(Revision(owner=owner, book=book, revision=entries[0].revision))
            db.add_all(entries)


def model_tag(gateway):
    if not gateway.embedding:
        return ""
    return hashlib.sha256(
        (gateway.embedding_url + "#" + gateway.embedding).encode()
    ).hexdigest()


def attach(app, store, identity, execute):
    store.vector_backend = vectors.configure(store.engine)
    router = APIRouter(prefix="/v1/knowledge")
    Owner = Annotated[str, Depends(identity)]

    @router.put("/{book}")
    async def ingest(book: BookId, document: Document, owner: Owner):
        old = await asyncio.to_thread(snapshot, store.engine, owner, [book])
        if (old[0].revision if old else None) != document.prior:
            raise HTTPException(409, "Provide the current revision for replacement")
        gateway = Gateway()
        tag = model_tag(gateway)
        rev = hashlib.sha256(
            (tag + document.model_dump_json(exclude={"prior"})).encode()
        ).hexdigest()
        cache = {s.text: s.vector for s in old if s.model == tag and s.vector}
        missing = (
            list(dict.fromkeys(s.text for s in document.sources if s.text not in cache))
            if tag
            else []
        )
        # Bound each embedding request independently of document size.
        batches = []
        for text in missing:
            if (
                not batches
                or sum(len(t.encode()) for t in batches[-1]) + len(text.encode()) > 5700
                or len(batches[-1]) >= 20
            ):
                batches.append([])
            batches[-1].append(text)
        try:
            async with asyncio.timeout(50):
                for batch in batches:
                    rows = await Gateway().embed(batch)
                    if len(rows) != len(batch) or not all(
                        vectors.validate_vector(row) for row in rows
                    ):
                        raise ValueError("Missing embeddings")
                    cache.update(zip(batch, rows, strict=True))
                    if len({len(v) for v in cache.values()}) > 1:
                        raise ValueError("Embedding dimension mismatch")
        except (
            TimeoutError,
            httpx.HTTPError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
        ):
            raise HTTPException(
                502, "Embedding service unavailable; stored snapshot unchanged"
            ) from None
        entries = [
            Entry(
                owner=owner,
                book=book,
                key=s.id,
                page=s.page,
                kind=s.kind,
                text=s.text,
                seconds=s.seconds,
                revision=rev,
                model=tag,
                vector=cache.get(s.text, []),
            )
            for s in document.sources
        ]
        try:
            await asyncio.to_thread(
                replace, store.engine, owner, book, document.prior, entries
            )
        except IntegrityError:
            raise HTTPException(409, "Concurrent update") from None
        return {
            "book": book,
            "revision": rev,
            "fragments": len(entries),
            "embedded": len(missing),
        }

    @router.get("")
    def books(owner: Owner):
        with Session(store.engine) as db:
            rows = db.execute(
                select(Entry.book, Entry.revision)
                .where(Entry.owner == owner)
                .distinct()
                .order_by(Entry.book)
            )
            return [{"book": b, "revision": r} for b, r in rows]

    @router.delete("/{book}")
    def purge(book: BookId, owner: Owner, revision: str):
        replace(store.engine, owner, book, revision, [])
        return {"removed": True}

    @router.post("/ask")
    async def ask(question: Question, owner: Owner):
        rows = await load_scope(store, owner, question.books)
        return await answer(store, rows, question, owner, execute)

    app.include_router(router)


async def load_scope(store, owner, books):
    if len(books) != len(set(books)):
        raise HTTPException(422, "Select each notebook only once")
    rows = await asyncio.to_thread(snapshot, store.engine, owner, books)
    if {s.book for s in rows} != set(books):
        raise HTTPException(404, "Unknown book")
    if len(rows) > 100 or sum(len(s.text) for s in rows) > 50000:
        raise HTTPException(413, "Choose a smaller group of notebooks")
    return rows


async def answer(store, rows, question, owner, execute, context=()):
    sources = [
        Source(
            id=alias(s.book, s.key),
            kind=s.kind,
            page=s.page,
            text=s.text,
            seconds=s.seconds,
        )
        for s in rows
    ]
    gateway = Gateway()
    gateway.context_ids = tuple(context)
    if gateway.embedding and all(
        s.model == model_tag(gateway) and s.vector for s in rows
    ):
        if store.vector_backend == "pgvector":
            gateway.vector_reader = vectors.reader(
                store.engine, Entry, owner, rows, alias
            )
        else:
            gateway.cached_rows = [s.vector for s in rows]
    result = await execute(
        Task(query=question.query, mode=question.mode, sources=sources),
        owner,
        gateway=gateway,
    )
    locators = [
        {
            "id": alias(s.book, s.key),
            "book": s.book,
            "key": s.key,
            "page": s.page,
            "seconds": s.seconds,
            "revision": s.revision,
            "excerpt": s.text,
        }
        for s in rows
        if alias(s.book, s.key) in result.citations
    ]
    return {**result.model_dump(), "locations": locators}
