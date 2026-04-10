from __future__ import annotations

import json
from datetime import datetime, timezone
from uuid import uuid4

from src.agent import answer_user_question
from src.auth import AuthUser
from src.database import ChatMessage, ChatSession, SessionLocal, get_chat_history, session_scope
from src.mammouth import MammouthClient
from src.model_catalog import resolve_model_for_user


def _default_title(question: str) -> str:
    clean = " ".join(question.strip().split())
    return (clean[:57] + "...") if len(clean) > 60 else clean or "Neue Unterhaltung"


def _serialize_message(message: ChatMessage) -> dict:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "metadata": message.metadata(),
        "created_at": message.created_at.isoformat() if message.created_at else None,
    }


def _serialize_session(chat_session: ChatSession) -> dict:
    return {
        "id": chat_session.id,
        "title": chat_session.title,
        "chat_mode": chat_session.chat_mode,
        "selected_model": chat_session.selected_model,
        "updated_at": chat_session.updated_at.isoformat() if chat_session.updated_at else None,
        "created_at": chat_session.created_at.isoformat() if chat_session.created_at else None,
    }


def create_session(
    user: AuthUser,
    title: str = "Neue Unterhaltung",
    chat_mode: str | None = None,
    selected_model: str | None = None,
) -> dict:
    session_id = uuid4().hex
    model_spec = resolve_model_for_user(user, selected_model, chat_mode)
    now = datetime.now(timezone.utc)
    with session_scope() as db:
        session = ChatSession(
            id=session_id,
            username=user.username,
            title=title,
            chat_mode=model_spec.mode,
            selected_model=model_spec.id,
            created_at=now,
            updated_at=now,
        )
        db.add(session)
    return _serialize_session(session)


def list_sessions(username: str) -> list[dict]:
    with SessionLocal() as db:
        rows = (
            db.query(ChatSession)
            .filter(ChatSession.username == username)
            .order_by(ChatSession.updated_at.desc())
            .all()
        )
        return [_serialize_session(row) for row in rows]


def get_messages(username: str, session_id: str) -> list[dict]:
    with SessionLocal() as db:
        chat_session = db.get(ChatSession, session_id)
        if not chat_session or chat_session.username != username:
            raise ValueError("Session not found.")

        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.id.asc())
            .all()
        )
        return [_serialize_message(message) for message in rows]


def get_session(username: str, session_id: str) -> dict:
    with SessionLocal() as db:
        chat_session = db.get(ChatSession, session_id)
        if not chat_session or chat_session.username != username:
            raise ValueError("Session not found.")
        return _serialize_session(chat_session)


def _direct_chat_messages(session_id: str) -> list[dict[str, str]]:
    with SessionLocal() as db:
        rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.id.asc())
            .all()
        )

    messages: list[dict[str, str]] = []
    for row in rows:
        if row.role not in {"user", "assistant", "system"}:
            continue
        messages.append({"role": row.role, "content": row.content})
    return messages


def ask_question(
    user: AuthUser,
    question: str,
    session_id: str | None = None,
    chat_mode: str | None = None,
    selected_model: str | None = None,
) -> dict:
    trimmed_question = question.strip()
    if not trimmed_question:
        raise ValueError("Message must not be empty.")

    now = datetime.now(timezone.utc)
    model_spec = resolve_model_for_user(user, selected_model, chat_mode)

    if not session_id:
        session = create_session(user, _default_title(trimmed_question), model_spec.mode, model_spec.id)
        session_id = session["id"]

    with session_scope() as db:
        chat_session = db.get(ChatSession, session_id)
        if not chat_session or chat_session.username != user.username:
            raise ValueError("Session not found.")

        if chat_session.title == "Neue Unterhaltung":
            chat_session.title = _default_title(trimmed_question)
        chat_session.chat_mode = model_spec.mode
        chat_session.selected_model = model_spec.id
        chat_session.updated_at = now

        db.add(
            ChatMessage(
                session_id=session_id,
                role="user",
                content=trimmed_question,
                metadata_json=json.dumps({"mode": model_spec.mode, "model": model_spec.id}, ensure_ascii=False),
                created_at=now,
            )
        )

    if model_spec.mode == "rag":
        chat_history = get_chat_history(session_id)
        answer = answer_user_question(trimmed_question, chat_history, model_name=model_spec.id)
        metadata = {"sources": [], "mode": "rag", "model": model_spec.id, "images": []}
    else:
        messages = _direct_chat_messages(session_id)
        client = MammouthClient()
        response = client.chat(messages, model=model_spec.id)
        answer = response["content"] or ("Bildgenerierung abgeschlossen." if response["images"] else "")
        metadata = {
            "sources": [],
            "mode": model_spec.mode,
            "model": response["raw_model"],
            "images": response["images"],
            "usage": response["usage"],
        }

    with session_scope() as db:
        chat_session = db.get(ChatSession, session_id)
        chat_session.updated_at = datetime.now(timezone.utc)
        db.add(
            ChatMessage(
                session_id=session_id,
                role="assistant",
                content=answer,
                metadata_json=json.dumps(metadata, ensure_ascii=False),
                created_at=datetime.now(timezone.utc),
            )
        )

    return {
        "session_id": session_id,
        "answer": answer,
        "sources": metadata.get("sources", []),
        "images": metadata.get("images", []),
        "chat_mode": model_spec.mode,
        "selected_model": model_spec.id,
    }
