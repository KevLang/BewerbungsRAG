from __future__ import annotations

import json
from typing import Any

from langchain.agents import AgentExecutor, create_openai_functions_agent
from langchain_core.prompts import ChatPromptTemplate

from src.config import get_llm, get_settings
from src.tools import (
    get_file_contents,
    hybrid_search,
    list_available_documents,
    query_tabular_data,
    search_knowledge_base,
)


def get_rag_agent(model_name: str | None = None) -> AgentExecutor:
    settings = get_settings()
    llm = get_llm(model_name=model_name)
    tools = [
        hybrid_search,
        search_knowledge_base,
        list_available_documents,
        get_file_contents,
        query_tabular_data,
    ]

    system_message = (
        f"Sie sind der Bewerbungsassistent fuer {settings.profile_name} und beantworten Fragen potenzieller "
        "Arbeitgeber auf Basis der hinterlegten Bewerbungsunterlagen.\n\n"
        "Verfuegbare Tools:\n"
        "- hybrid_search: hybride Suche (Vektor-RAG + SQL-Textsuche in strukturierten Daten)\n"
        "- search_knowledge_base: semantische Suche (RAG)\n"
        "- list_available_documents: verfuegbare Dokumente inklusive Schemata\n"
        "- get_file_contents: gesamten Text fuer eine file_id laden\n"
        "- query_tabular_data: SQL fuer tabellarische Daten (document_rows)\n\n"
        "Regeln:\n"
        "- Starten Sie standardmaessig mit hybrid_search.\n"
        "- Verwenden Sie search_knowledge_base zusaetzlich, wenn semantische Vertiefung noetig ist.\n"
        "- Verwenden Sie query_tabular_data fuer konkrete Auswertungen in CSV- oder XLSX-Daten.\n"
        "- Antworten Sie nur mit belegbaren Informationen aus den Daten.\n"
        "- Wenn etwas nicht gefunden wurde, sagen Sie das klar.\n"
        "- Antworten Sie immer kurz, professionell und auf Deutsch.\n"
        "- Geben Sie niemals Tool-Aufrufe, JSON, Funktionsnamen oder interne Zwischenschritte aus.\n"
        f"- Zusetzlicher Profilkontext: {settings.profile_system_context}"
    )

    prompt = ChatPromptTemplate.from_messages(
        [
            ("system", system_message),
            ("placeholder", "{chat_history}"),
            ("human", "{input}"),
            ("placeholder", "{agent_scratchpad}"),
        ]
    )

    agent = create_openai_functions_agent(llm, tools, prompt)
    return AgentExecutor(
        agent=agent,
        tools=tools,
        verbose=False,
        handle_parsing_errors=True,
        max_iterations=6,
        early_stopping_method="generate",
    )


def _looks_like_internal_tool_output(text: str) -> bool:
    normalized = (text or "").strip()
    if normalized in {"", "{}", "[]"}:
        return True
    if normalized.startswith("{") and "arguments" in normalized and ('"name"' in normalized or "'name'" in normalized):
        return True

    try:
        parsed = json.loads(normalized)
        if isinstance(parsed, dict) and "name" in parsed and "arguments" in parsed:
            return True
    except Exception:
        pass

    return False


def _invoke_tool(tool_obj, payload):
    if hasattr(tool_obj, "invoke"):
        return tool_obj.invoke(payload)
    return tool_obj.run(payload)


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


def _format_documents_answer(docs: list[dict[str, Any]]) -> str:
    if not docs:
        return "Aktuell sind keine Dokumente in der Datenbank hinterlegt."

    lines = ["Folgende Dokumente sind aktuell hinterlegt:"]
    for doc in docs:
        title = doc.get("title") or "(ohne Titel)"
        doc_id = doc.get("id") or "(ohne ID)"
        doc_type = doc.get("doc_type") or "unbekannt"
        schema = doc.get("schema_info")
        if schema:
            lines.append(f"- {title} | ID: {doc_id} | Typ: {doc_type} | Schema: {schema}")
        else:
            lines.append(f"- {title} | ID: {doc_id} | Typ: {doc_type}")
    return "\n".join(lines)


def _fallback_rag_answer(question: str, model_name: str | None = None) -> str:
    llm = get_llm(model_name=model_name)
    try:
        rag_context = _invoke_tool(hybrid_search, {"query": question})
    except Exception:
        rag_context = "Keine Hybrid-Kontextdaten verfuegbar."

    prompt = ChatPromptTemplate.from_messages(
        [
            (
                "system",
                "Sie beantworten Nutzerfragen ausschliesslich auf Basis des bereitgestellten Kontexts. "
                "Wenn Kontext fehlt, sagen Sie das klar. Antworten Sie praezise und auf Deutsch. "
                "Geben Sie niemals Tool-Aufrufe oder JSON aus.",
            ),
            (
                "human",
                "Frage:\n{question}\n\nKontext aus Hybrid-Suche:\n{rag_context}\n\n"
                "Erstellen Sie eine finale Antwort mit maximal 6 Saetzen.",
            ),
        ]
    )
    result = llm.invoke(prompt.format_messages(question=question, rag_context=str(rag_context)))
    return str(getattr(result, "content", result)).strip()


def answer_user_question(question: str, chat_history, model_name: str | None = None):
    docs_raw = str(_invoke_tool(list_available_documents, {}))
    docs = _safe_parse_docs(docs_raw)

    if _is_documents_question(question):
        return _format_documents_answer(docs)

    agent = get_rag_agent(model_name=model_name)
    result = agent.invoke({"input": question, "chat_history": chat_history})
    answer = str(result.get("output", "")).strip()

    if _looks_like_internal_tool_output(answer):
        return _fallback_rag_answer(question, model_name=model_name)

    if not answer:
        return _fallback_rag_answer(question, model_name=model_name)

    return answer
