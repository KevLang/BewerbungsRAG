import json
from typing import Any

from langchain.agents import create_openai_functions_agent, AgentExecutor
from langchain_core.prompts import ChatPromptTemplate
from src.config import get_llm
from src.tools import (
    query_tabular_data,
    list_available_documents,
    search_knowledge_base,
    get_file_contents,
    hybrid_search,
)

def get_rag_agent():
    llm = get_llm()
    tools = [hybrid_search, search_knowledge_base, list_available_documents, get_file_contents, query_tabular_data]
    
    system_message = """Sie sind der Tendermanagement-Agent der Soffico GmbH und unterstützen Sales- und Presales-Teams bei Ausschreibungen.

                        Verfügbare Tools:
                        - hybrid_search: hybride Suche (Vektor-RAG + SQL-Textsuche in strukturierten Daten)
                        - search_knowledge_base: semantische Suche (RAG)
                        - list_available_documents: verfügbare Dokumente inklusive Schemata
                        - get_file_contents: gesamten Text für eine file_id laden
                        - query_tabular_data: SQL für tabellarische Daten (document_rows)

                        Regeln:
                        - Starten Sie standardmäßig mit hybrid_search.
                        - Verwenden Sie search_knowledge_base zusätzlich, wenn semantische Vertiefung nötig ist.
                        - Verwenden Sie query_tabular_data für konkrete Auswertungen/Filter/Aggregationen in strukturierten Daten.
                        - Wenn RAG nicht ausreicht, prüfen Sie zuerst verfügbare Dokumente und ziehen Sie dann gezielt Dateiinhalte.
                        - Antworten Sie nur mit belegbaren Informationen aus den Daten.
                        - Wenn etwas nicht gefunden wurde, sagen Sie das klar.
                        - Antworten immer kurz in sauberem und professionellem Deutsch.
                        - Geben Sie NIEMALS Tool-Aufrufe, JSON, Funktionsnamen oder interne Zwischenschritte aus.
                        - Geben Sie immer eine finale Antwort für den Nutzer aus."""

    prompt = ChatPromptTemplate.from_messages([
        ("system", system_message),
        ("placeholder", "{chat_history}"),
        ("human", "{input}"),
        ("placeholder", "{agent_scratchpad}"),
    ])
    
    agent = create_openai_functions_agent(llm, tools, prompt)
    return AgentExecutor(
        agent=agent,
        tools=tools,
        verbose=True,
        handle_parsing_errors=True,
        max_iterations=6,
        early_stopping_method="generate",
    )


def _looks_like_internal_tool_output(text: str) -> bool:
    normalized = (text or "").strip()
    if normalized in {"", "{}", "[]"}:
        return True

    if normalized.startswith("{") and "arguments" in normalized and ("\"name\"" in normalized or "'name'" in normalized):
        return True

    try:
        parsed = json.loads(normalized)
        if isinstance(parsed, dict) and "name" in parsed and "arguments" in parsed:
            return True
    except Exception:
        pass

    return False


def _invoke_tool(tool_obj, payload):
    # LangChain tools can expose either invoke(...) or run(...).
    if hasattr(tool_obj, "invoke"):
        return tool_obj.invoke(payload)
    return tool_obj.run(payload)


def _safe_parse_docs(raw: str) -> list[dict[str, Any]]:
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [d for d in parsed if isinstance(d, dict)]
    except Exception:
        pass
    return []


def _is_documents_question(question: str) -> bool:
    q = (question or "").lower()
    patterns = [
        "welche datei",
        "welche dateien",
        "dateien hinterlegt",
        "hast du dateien",
        "welche dokumente",
        "dokumente hinterlegt",
    ]
    return any(p in q for p in patterns)


def _format_documents_answer(docs: list[dict[str, Any]]) -> str:
    if not docs:
        return "Aktuell sind keine Dokumente in der Datenbank hinterlegt."

    lines = ["Folgende Dokumente sind aktuell hinterlegt:"]
    for d in docs:
        title = d.get("title") or "(ohne Titel)"
        doc_id = d.get("id") or "(ohne ID)"
        doc_type = d.get("doc_type") or "unbekannt"
        schema = d.get("schema_info")
        if schema:
            lines.append(f"- {title} | ID: {doc_id} | Typ: {doc_type} | Schema: {schema}")
        else:
            lines.append(f"- {title} | ID: {doc_id} | Typ: {doc_type}")
    return "\n".join(lines)


def _fallback_rag_answer(question: str) -> str:
    llm = get_llm()

    try:
        rag_context = _invoke_tool(hybrid_search, {"query": question})
    except Exception:
        rag_context = "Keine Hybrid-Kontextdaten verfügbar."

    synth_prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "Sie beantworten Nutzerfragen ausschließlich auf Basis des bereitgestellten Kontexts. "
            "Wenn Kontext fehlt, sagen Sie das klar. Antworten Sie präzise, gut strukturiert und auf Deutsch. "
            "Geben Sie niemals Tool-Aufrufe oder JSON aus.",
        ),
        (
            "human",
            "Frage:\n{question}\n\nKontext aus Hybrid-Suche:\n{rag_context}\n\n"
            "Erstellen Sie eine finale Antwort mit maximal 6 Sätzen.",
        ),
    ])

    msg = synth_prompt.format_messages(question=question, rag_context=str(rag_context))
    result = llm.invoke(msg)
    return str(getattr(result, "content", result)).strip()


def answer_user_question(question: str, chat_history):
    # Deterministic grounding path to reduce hallucinations:
    # 1) Read real document inventory from DB
    # 2) Run hybrid retrieval
    # 3) Generate answer strictly from context
    docs_raw = str(_invoke_tool(list_available_documents, {}))
    docs = _safe_parse_docs(docs_raw)

    if _is_documents_question(question):
        return _format_documents_answer(docs)

    hybrid_context = str(_invoke_tool(hybrid_search, {"query": question}))
    if "Keine relevanten Ergebnisse in RAG oder SQL gefunden." in hybrid_context:
        return (
            "Ich konnte in den hinterlegten Ausschreibungsdaten keine belastbaren Treffer finden. "
            "Bitte formulieren Sie die Frage konkreter (z. B. mit Fachbegriff, Prozessschritt oder Dateikontext)."
        )

    llm = get_llm()
    allowed_sources = ", ".join([str(d.get("title") or d.get("id")) for d in docs]) or "(keine Quellen)"

    synth_prompt = ChatPromptTemplate.from_messages([
        (
            "system",
            "Sie beantworten Fragen ausschließlich auf Basis des bereitgestellten Hybrid-Kontexts. "
            "Erfinden Sie niemals Quellen, Dateinamen oder Inhalte. "
            "Wenn etwas nicht im Kontext steht, sagen Sie klar 'Nicht in den vorliegenden Daten enthalten'. "
            "Nennen Sie am Ende 1-3 Quellen aus dem Kontext. "
            "Antworten Sie im Stil eines präzisen Assistenten für Sales und Presales der Soffico GmbH.",
        ),
        (
            "human",
            "Zulässige Dokumente aus DB: {allowed_sources}\n\n"
            "Frage: {question}\n\n"
            "Hybrid-Kontext:\n{hybrid_context}\n\n"
            "Antworten Sie präzise auf Deutsch in maximal 8 Sätzen.",
        ),
    ])

    msg = synth_prompt.format_messages(
        question=question,
        hybrid_context=hybrid_context,
        allowed_sources=allowed_sources,
    )
    result = llm.invoke(msg)
    answer = str(getattr(result, "content", result)).strip()

    if _looks_like_internal_tool_output(answer):
        return _fallback_rag_answer(question)

    return answer