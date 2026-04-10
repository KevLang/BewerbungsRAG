from datetime import datetime
import time

from langchain_core.messages import AIMessage, HumanMessage
from sqlalchemy import create_engine, Column, Integer, String, Text, JSON, Index, text, DateTime, ForeignKey
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import declarative_base, sessionmaker
from src.config import DATABASE_URL

engine = create_engine(DATABASE_URL)
SessionLocal = sessionmaker(bind=engine)
Base = declarative_base()

class DocumentMetadata(Base):
    __tablename__ = "document_metadata"
    id = Column(String, primary_key=True) # Dateipfad
    title = Column(String)
    doc_type = Column(String) # 'structured' oder 'unstructured'
    schema_info = Column(Text) # Spaltennamen für CSV/Excel

    __table_args__ = (
        Index("ix_document_metadata_doc_type", "doc_type"),
    )

class DocumentRow(Base):
    __tablename__ = "document_rows"
    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset_id = Column(String, ForeignKey("document_metadata.id"))
    row_data = Column(JSON) # Hier liegen die exakten SQL-Daten

    __table_args__ = (
        Index("ix_document_rows_dataset_id", "dataset_id"),
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(String, nullable=False)
    type = Column(String, nullable=False)  # 'user' or 'ai'
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)

    __table_args__ = (
        Index("ix_chat_messages_session_id", "session_id"),
    )

def init_db(retries: int = 20, delay_seconds: int = 2):
    last_error = None
    for _ in range(retries):
        try:
            # Sicherstellen, dass die pgvector-Extension verfügbar ist.
            with engine.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))

            Base.metadata.create_all(bind=engine)
            return
        except OperationalError as exc:
            last_error = exc
            time.sleep(delay_seconds)

    if last_error:
        raise last_error


def save_chat_message(session_id: str, type: str, content: str) -> None:
    db = SessionLocal()
    try:
        db.add(ChatMessage(session_id=session_id, type=type, content=content))
        db.commit()
    finally:
        db.close()


def get_chat_history(session_id: str):
    db = SessionLocal()
    try:
        messages = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.id.asc())
            .all()
        )

        history = []
        for m in messages:
            if m.type == "ai":
                history.append(AIMessage(content=m.content))
            else:
                history.append(HumanMessage(content=m.content))
        return history
    finally:
        db.close()


def list_chat_sessions(limit: int = 25):
    db = SessionLocal()
    try:
        rows = db.execute(
            text(
                "SELECT cm.session_id, MAX(cm.created_at) AS last_at, "
                "(SELECT c2.content FROM chat_messages c2 "
                " WHERE c2.session_id = cm.session_id "
                " ORDER BY c2.id DESC LIMIT 1) AS preview "
                "FROM chat_messages cm "
                "GROUP BY cm.session_id "
                "ORDER BY last_at DESC "
                "LIMIT :limit;"
            ),
            {"limit": limit},
        ).mappings().all()

        return [
            {
                "session_id": r["session_id"],
                "last_at": r["last_at"],
                "preview": r["preview"] or "",
            }
            for r in rows
        ]
    finally:
        db.close()