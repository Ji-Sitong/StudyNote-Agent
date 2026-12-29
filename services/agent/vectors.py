"""Optional exact pgvector search over only the requested, versioned snapshots."""

import json
import math
import os

from pgvector.sqlalchemy import Vector
from sqlalchemy import String, bindparam, cast, column, select, tuple_
from sqlalchemy.exc import SQLAlchemyError

from .search import cutoff


def configure(engine):
    backend = os.getenv("VECTOR_BACKEND", "python")
    if backend == "python":
        return backend
    if backend != "pgvector" or engine.dialect.name != "postgresql":
        raise RuntimeError("VECTOR_BACKEND must be python or pgvector on PostgreSQL")
    with engine.begin() as db:
        if not db.exec_driver_sql(
            "SELECT 1 FROM pg_extension WHERE extname='vector'"
        ).scalar():
            raise RuntimeError(
                "Enable extension vector in this database before starting the API"
            )
        # Bound to a snapshot's JSON cache. Updates and deletion cannot leave an orphan embedding.
        db.exec_driver_sql("""ALTER TABLE kb_fragments ADD COLUMN IF NOT EXISTS
            embedding vector GENERATED ALWAYS AS
            (CASE WHEN vector::text='[]' THEN NULL ELSE (vector::text)::vector END) STORED""")
    return backend


def validate_vector(row):
    if (
        not isinstance(row, list)
        or not 0 < len(row) <= 16000
        or not all(
            type(v) in (int, float) and -1e15 < v < 1e15 and math.isfinite(v)
            for v in row
        )
        or not any(row)
    ):
        raise ValueError("Invalid embedding")
    return row


def reader(engine, entry, owner, rows, alias):
    versions = sorted({(r.book, r.revision) for r in rows})
    scoped = {(r.book, r.key): alias(r.book, r.key) for r in rows}

    def rank(query, margin):
        payload = json.dumps(validate_vector(query), allow_nan=False)
        distance = column("embedding").op("<=>")(
            cast(bindparam("q", type_=String), Vector)
        )
        stmt = (
            select(entry.book, entry.key, distance.label("distance"))
            .where(
                entry.owner == owner, tuple_(entry.book, entry.revision).in_(versions)
            )
            .order_by(entry.book, entry.key)
        )
        try:
            with engine.connect() as conn:
                hits = conn.execute(stmt, {"q": payload}).all()
        except SQLAlchemyError:
            raise ValueError("Vector store unavailable") from None
        if len(hits) != len(scoped) or any(
            (b, k) not in scoped or d is None or not math.isfinite(d)
            for b, k, d in hits
        ):
            raise ValueError("Vector snapshot changed or invalid")
        return cutoff({scoped[b, k]: 1 - float(d) for b, k, d in hits}, 0.45, margin)

    return rank
