from __future__ import annotations

"""Database models and persistence helpers.

This module stores both classic app state (sessions, users, metadata) and the
tabular source data that complements the pgvector embedding index.
"""

import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, JSON, String, Text, create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from src.config import get_settings

settings = get_settings()
engine = create_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
Base = declarative_base()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class DocumentMetadata(Base):
    __tablename__ = "document_metadata"

    id = Column(String, primary_key=True)
    title = Column(String, nullable=False)
    doc_type = Column(String, nullable=False)
    schema_info = Column(Text)
    updated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    rows = relationship("DocumentRow", back_populates="document", cascade="all, delete-orphan")

    __table_args__ = (Index("ix_document_metadata_doc_type", "doc_type"),)


class DocumentRow(Base):
    __tablename__ = "document_rows"

    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset_id = Column(String, ForeignKey("document_metadata.id"), nullable=False)
    row_data = Column(JSON, nullable=False)

    document = relationship("DocumentMetadata", back_populates="rows")

    __table_args__ = (Index("ix_document_rows_dataset_id", "dataset_id"),)


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(String(64), primary_key=True)
    username = Column(String(120), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    chat_mode = Column(String(20), nullable=False, default="rag")
    selected_model = Column(String(120), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    messages = relationship("ChatMessage", back_populates="session", cascade="all, delete-orphan")


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String(64), ForeignKey("chat_sessions.id"), nullable=False)
    role = Column(String(20), nullable=False)
    content = Column(Text, nullable=False)
    metadata_json = Column(Text)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    session = relationship("ChatSession", back_populates="messages")

    __table_args__ = (Index("ix_chat_messages_session_id", "session_id"),)

    def metadata_dict(self) -> dict:
        if not self.metadata_json:
            return {}
        try:
            return json.loads(self.metadata_json)
        except json.JSONDecodeError:
            return {}


class AppState(Base):
    __tablename__ = "app_state"

    key = Column(String(100), primary_key=True)
    value_json = Column(Text, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)


def init_db(retries: int = 20, delay_seconds: int = 2) -> None:
    last_error = None
    for _ in range(retries):
        try:
            with engine.begin() as conn:
                # pgvector is required for the embedding store used by RAG.
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
            Base.metadata.create_all(bind=engine)
            with engine.begin() as conn:
                # Keep lightweight schema evolution local to startup so older
                # databases still work without a dedicated migration framework.
                conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS chat_mode VARCHAR(20) DEFAULT 'rag';"))
                conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS selected_model VARCHAR(120) DEFAULT '';"))
            return
        except OperationalError as exc:
            last_error = exc
            time.sleep(delay_seconds)

    if last_error:
        raise last_error


@contextmanager
def session_scope():
    # Small transactional helper used by write paths throughout the app.
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def get_state(key: str) -> dict | None:
    with SessionLocal() as db:
        row = db.get(AppState, key)
        if not row:
            return None
        try:
            return json.loads(row.value_json)
        except json.JSONDecodeError:
            return None


def set_state(key: str, payload: dict) -> None:
    with session_scope() as db:
        row = db.get(AppState, key)
        serialized = json.dumps(payload, ensure_ascii=False)
        if row:
            row.value_json = serialized
            row.updated_at = utcnow()
        else:
            db.add(AppState(key=key, value_json=serialized, updated_at=utcnow()))


def get_chat_history(session_id: str):
    with SessionLocal() as db:
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.id.asc())
            .all()
        )

        history = []
        for row in rows:
            # LangChain expects typed chat message objects, so the ORM rows are
            # converted here once and reused by the RAG prompt builder.
            if row.role == "assistant":
                history.append(AIMessage(content=row.content))
            else:
                history.append(HumanMessage(content=row.content))
        return history


def list_documents() -> list[dict]:
    with SessionLocal() as db:
        rows = db.query(DocumentMetadata).order_by(DocumentMetadata.title.asc()).all()
        return [
            {
                "id": row.id,
                "title": row.title,
                "relative_path": row.id,
                "doc_type": row.doc_type,
                "schema_info": row.schema_info,
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
            for row in rows
        ]
