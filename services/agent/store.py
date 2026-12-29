"""Explicit card drafts and approvals. Corpus storage lives in knowledge.py."""

import os
from datetime import UTC, datetime

from sqlalchemy import Column, String, Text, create_engine, delete, select, update
from sqlalchemy.orm import DeclarativeBase, Session


class Base(DeclarativeBase):
    pass


class Draft(Base):
    __tablename__ = "card_drafts"
    id = Column(String(32), primary_key=True)
    owner = Column(String(64), nullable=False)
    version = Column(String(64), nullable=False)
    body = Column(Text, nullable=False)
    disposition = Column(String(10), nullable=False)
    created = Column(String(40), nullable=False)


class Store:
    def __init__(self, url):
        self.engine = create_engine(
            url,
            connect_args={"check_same_thread": False}
            if url.startswith("sqlite")
            else ({"prepare_threshold":None} if url.startswith("postgresql+psycopg:") and os.getenv("DB_MULTIPLEXED")=="1" else {}),
        )
        Base.metadata.create_all(self.engine)

    def put(self, owner, res):
        with Session(self.engine) as db, db.begin():
            db.add(
                Draft(
                    id=res.run_id,
                    owner=owner,
                    version=res.version,
                    body=res.answer,
                    disposition="pending",
                    created=datetime.now(UTC).isoformat(),
                )
            )

    def approve(self, owner, run_id, version):
        scope = (Draft.id == run_id, Draft.owner == owner, Draft.version == version)
        with Session(self.engine) as db, db.begin():
            db.execute(
                update(Draft)
                .where(*scope, Draft.disposition == "pending")
                .values(disposition="saved")
            )
            return db.scalar(
                select(Draft.id).where(*scope, Draft.disposition == "saved")
            )

    def saved(self, owner):
        with Session(self.engine) as db:
            return [
                {"id": x.id, "body": x.body}
                for x in db.scalars(
                    select(Draft)
                    .where(Draft.owner == owner, Draft.disposition == "saved")
                    .order_by(Draft.created.desc())
                    .limit(100)
                )
            ]

    def remove(self, owner, run_id):
        with Session(self.engine) as db, db.begin():
            return db.execute(
                delete(Draft).where(Draft.id == run_id, Draft.owner == owner)
            ).rowcount
