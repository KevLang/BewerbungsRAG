from __future__ import annotations

"""RAG answer generation over uploaded application documents."""

from datetime import datetime
import json
import re
from typing import Any

from langchain_core.prompts import ChatPromptTemplate
from langchain_postgres import PGVector
from sqlalchemy import text

from src.config import get_embeddings, get_llm, get_settings
from src.database import engine
from src.tools import hybrid_search, list_available_documents


def _get_vectorstore() -> PGVector:
    settings = get_settings()
    return PGVector(
        embeddings=get_embeddings(),
        collection_name=settings.vector_collection_name,
        connection=settings.database_url,
    )


def _safe_parse_docs(raw: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
    except Exception:
        pass
    return []


def _is_documents_question(question: str) -> bool:
    q = (question or "").lower()
    patterns = [
        "welche datei",
        "welche dateien",
        "welche dokumente",
        "welche unterlagen",
        "hast du dateien",
        "hast du unterlagen",
    ]
    return any(pattern in q for pattern in patterns)


def _is_cv_fact_question(question: str) -> bool:
    q = (question or "").lower()
    fact_patterns = [
        "software",
        "softwarekenntnis",
        "softwarekenntnisse",
        "tool",
        "tools",
        "skill",
        "skills",
        "kenntnis",
        "kenntnisse",
        "abschluss",
        "abschlüsse",
        "studium",
        "ausbildung",
        "zertifikat",
        "zertifikate",
        "technologie",
        "technologien",
        "tech stack",
        "programmiersprache",
        "programmiersprachen",
        "framework",
        "frameworks",
        "berufserfahrung",
        "erfahrung mit",
        "erfahrung in",
        "kompetenz",
        "kompetenzen",
        "qualifikation",
        "qualifikationen",
    ]
    return any(pattern in q for pattern in fact_patterns)


def _is_cv_source(source: dict[str, Any]) -> bool:
    haystack = " ".join(
        [
            str(source.get("document_title") or ""),
            str(source.get("relative_path") or ""),
        ]
    ).lower()
    return any(marker in haystack for marker in ("lebenslauf", "/cv", "curriculum", "resume"))


def _prefer_cv_sources(question: str, sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # For factual qualification questions, rank CV-like sources first because
    # they are usually the most reliable and least promotional.
    if not _is_cv_fact_question(question):
        return sources

    cv_sources = [source for source in sources if _is_cv_source(source)]
    if not cv_sources:
        return sources

    other_sources = [source for source in sources if not _is_cv_source(source)]
    return cv_sources + other_sources


def _format_documents_answer(docs: list[dict[str, Any]]) -> dict[str, Any]:
    if not docs:
        return {"answer": "Aktuell sind keine Dokumente in der Wissensbasis hinterlegt.", "sources": []}

    lines = ["Folgende Dokumente sind aktuell hinterlegt:"]
    sources = []
    for doc in docs:
        title = doc.get("title") or "(ohne Titel)"
        doc_id = doc.get("id") or "(ohne ID)"
        doc_type = doc.get("doc_type") or "unbekannt"
        schema = doc.get("schema_info")
        if schema:
            lines.append(f"- {title} | ID: {doc_id} | Typ: {doc_type} | Schema: {schema}")
        else:
            lines.append(f"- {title} | ID: {doc_id} | Typ: {doc_type}")
        sources.append(
            {
                "document_title": title,
                "relative_path": doc_id,
                "excerpt": f"Dokumenttyp: {doc_type}" + (f" | Schema: {schema}" if schema else ""),
            }
        )
    return {"answer": "\n".join(lines), "sources": sources}


def _normalize_excerpt(text_value: str, limit: int = 360) -> str:
    compact = " ".join((text_value or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _unique_sources(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[str, str, str]] = set()
    deduped: list[dict[str, Any]] = []
    for item in items:
        key = (
            str(item.get("document_title") or ""),
            str(item.get("relative_path") or ""),
            str(item.get("excerpt") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped


def _keyword_patterns(question: str) -> list[str]:
    tokens = re.findall(r"[A-Za-z0-9ÄÖÜäöüß\-\+\.]{3,}", question or "")
    patterns = []
    for token in tokens[:8]:
        normalized = token.strip()
        if normalized:
            patterns.append(f"%{normalized}%")
    return patterns[:6]


def _structured_hits(question: str) -> list[dict[str, Any]]:
    # Structured rows are searched separately because a semantic embedding may
    # miss exact values hidden inside JSON-like tabular content.
    patterns = [f"%{question.strip()}%"] + _keyword_patterns(question)
    if not patterns:
        return []

    sql = text(
        "SELECT dm.title, dm.id, dr.row_data::text "
        "FROM document_rows dr "
        "JOIN document_metadata dm ON dm.id = dr.dataset_id "
        "WHERE " + " OR ".join(f"dr.row_data::text ILIKE :pattern_{idx}" for idx in range(len(patterns))) + " "
        "LIMIT 8;"
    )
    params = {f"pattern_{idx}": pattern for idx, pattern in enumerate(patterns)}
    with engine.connect() as conn:
        rows = conn.execute(sql, params).fetchall()

    return [
        {
            "document_title": title,
            "relative_path": relative_path,
            "excerpt": _normalize_excerpt(row_text),
            "kind": "structured",
        }
        for title, relative_path, row_text in rows
    ]


def _vector_hits(question: str) -> list[dict[str, Any]]:
    docs = _get_vectorstore().similarity_search(
        question,
        k=max(get_settings().max_context_chunks + 6, 12),
    )
    results: list[dict[str, Any]] = []
    for doc in docs:
        results.append(
            {
                "document_title": doc.metadata.get("file_title") or doc.metadata.get("source") or "RAG-Quelle",
                "relative_path": doc.metadata.get("file_id") or doc.metadata.get("source") or "",
                "excerpt": _normalize_excerpt(doc.page_content),
                "kind": "vector",
            }
        )
    return results


def _hybrid_hits(question: str) -> list[dict[str, Any]]:
    try:
        payload = json.loads(str(hybrid_search.invoke({"query": question})))
    except Exception:
        return []

    context_items = payload.get("context")
    if not isinstance(context_items, list):
        return []

    hits: list[dict[str, Any]] = []
    for item in context_items:
        if not isinstance(item, dict):
            continue
        hits.append(
            {
                "document_title": str(item.get("document_title") or "RAG-Quelle"),
                "relative_path": str(item.get("relative_path") or ""),
                "excerpt": _normalize_excerpt(str(item.get("excerpt") or "")),
                "kind": str(item.get("retrieval_kind") or "hybrid"),
            }
        )
    return hits


def _build_context(sources: list[dict[str, Any]]) -> str:
    blocks = []
    for index, source in enumerate(sources, start=1):
        blocks.append(
            f"[Quelle {index}]\n"
            f"Dokument: {source['document_title']}\n"
            f"Pfad: {source['relative_path']}\n"
            f"Inhalt: {source['excerpt']}"
        )
    return "\n\n".join(blocks)


def _conversation_context(chat_history) -> str:
    if not chat_history:
        return "Keine vorherige Unterhaltung."
    entries = []
    for item in chat_history[-4:]:
        role = "Assistent" if item.__class__.__name__ == "AIMessage" else "Nutzer"
        entries.append(f"{role}: {str(getattr(item, 'content', ''))[:300]}")
    return "\n".join(entries)


def answer_user_question(question: str, chat_history, model_name: str | None = None) -> dict[str, Any]:
    docs_raw = str(list_available_documents.invoke({}))
    docs = _safe_parse_docs(docs_raw)

    if _is_documents_question(question):
        return _format_documents_answer(docs)

    candidate_sources = _unique_sources(_hybrid_hits(question) + _vector_hits(question) + _structured_hits(question))
    prioritized_sources = _prefer_cv_sources(question, candidate_sources)
    # Keep a wider preselection than the final prompt budget so different
    # retrieval channels can still contribute before truncation.
    sources = prioritized_sources[: max(get_settings().max_context_chunks + 6, 12)]
    if not sources:
        return {
            "answer": (
                "Dazu liegen in der Wissensbasis aktuell keine belastbaren Informationen vor. "
                "Bei faktenbasierten Fragen werden primaer Lebenslauf und andere klar belegbare Unterlagen "
                "herangezogen, und dafuer war keine ausreichende Quelle verfuegbar."
            ),
            "sources": [],
        }

    current_date = datetime.now().astimezone().strftime("%d.%m.%Y")
    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                # The prompt deliberately constrains tone and evidence usage:
                # positive framing is allowed, unsupported claims are not.
                "Sie sind ein Bewerbungsassistent fuer potenzielle Arbeitgeber. "
                "Nutzen Sie ausschliesslich die bereitgestellten Quellen als Faktenbasis. "
                "Wenn eine Information dort nicht enthalten ist, sagen Sie das klar. "
                "Formulieren Sie durchgehend wohlwollend, staerkenorientiert und professionell, aber nicht werblich. "
                "Betonen Sie bevorzugt passende Staerken, Erfolge und positive Signale aus den Quellen. "
                "Wenn Grenzen, Luecken oder fehlende Erfahrung relevant sind, formulieren Sie diese neutral, knapp "
                "und loesungsorientiert statt abwertend. "
                "Stellen Sie die Person sachlich positiv dar, aber nur auf Basis belegbarer Inhalte. "
                "Vermeiden Sie Druck, Uebertreibungen, Spekulationen und erfundene Details. "
                "Nutzen Sie den Gespraechsverlauf nur fuer Kontext, niemals als eigenstaendige Faktenquelle. "
                "Bei faktenbasierten Fragen zu Skills, Abschluessen, Ausbildungen, Berufserfahrung, Technologien, "
                "Zertifikaten oder Qualifikationen priorisieren Sie den Lebenslauf sowie andere Unterlagen mit "
                "konkreten, nachpruefbaren Angaben. "
                "Aussagen aus Anschreiben oder Motivationsunterlagen duerfen nur ergaenzend verwendet werden, wenn "
                "sie konkrete belegbare Fakten enthalten; reine Absichts- oder Motivationsaussagen gelten nicht als "
                "belastbare Faktenquelle. "
                "Beispiele fuer unzulaessige Ableitungen: Lernbereitschaft oder Zukunftsabsichten aus Anschreiben "
                "duerfen nicht als vorhandener Skill oder praktische Erfahrung dargestellt werden. "
                "Anschreiben duerfen nur fuer Motivation, Interessen, Wechselgruende oder Selbstdarstellung verwendet werden. "
                "Antworten Sie auf Deutsch, praezise und professionell. "
                "Nennen Sie keine internen Tools oder Systemhinweise. "
                "Wenn sinnvoll, duerfen Sie auf Dokumenttitel Bezug nehmen."
            ),
            (
                "human",
                "Heutiges Datum:\n{current_date}\n\n"
                "Frage:\n{question}\n\n"
                "Zusatzkontext zum Profil:\n{profile_context}\n\n"
                "Bisheriger Gespraechsverlauf:\n{conversation_context}\n\n"
                "Belegbare Quellen:\n{retrieved_context}\n\n"
                "Erstellen Sie eine nuancierte Antwort mit maximal 7 Saetzen. "
                "Falls die Quellenlage unvollstaendig ist, weisen Sie darauf knapp hin. "
                "Nutzen Sie das heutige Datum, um zeitliche Einordnungen korrekt vorzunehmen, und nennen Sie bei Bedarf konkrete Daten oder Zeitraeume.",
            ),
        ]
    )

    result = get_llm(model_name=model_name).invoke(
        prompt.format_messages(
            current_date=current_date,
            question=question,
            profile_context=get_settings().profile_system_context,
            conversation_context=_conversation_context(chat_history),
            retrieved_context=_build_context(sources),
        )
    )
    answer = str(getattr(result, "content", result)).strip()
    if not answer:
        answer = (
            "Ich konnte aus den hinterlegten Unterlagen keine belastbare Antwort erzeugen. "
            "Bitte stellen Sie die Frage konkreter oder erweitern Sie die Wissensbasis."
        )
    return {"answer": answer, "sources": sources}
