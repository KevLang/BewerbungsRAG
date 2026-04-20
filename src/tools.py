from __future__ import annotations

"""LangChain tools used by the retrieval layer."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
import json
import re

from langchain.tools import tool
from langchain_postgres import PGVector
from sqlalchemy import text

from src.config import get_embeddings, get_settings
from src.database import engine


_ALLOWED_SQL_PREFIXES = ("select", "with")
_BLOCKED_SQL_PATTERNS = (
    r"\b(insert|update|delete|drop|alter|truncate|create|grant|revoke|copy|call|execute|merge)\b",
    r"\b(pg_catalog|information_schema)\b",
    r"--",
    r"/\*",
    r";\s*\S",
)
_RRF_K = 60
_VECTOR_TOP_K = 12
_FTS_TOP_K = 12
_FUSED_TOP_K = 10


@dataclass
class RetrievalHit:
    key: str
    document_title: str
    relative_path: str
    excerpt: str
    retrieval_kind: str
    raw_score: float
    normalized_score: float = 0.0
    rank: int = 0
    rrf_score: float = 0.0


def _validate_read_only_sql(sql_query: str) -> str | None:
    # Guardrails keep the exposed SQL tool read-only and scoped to the
    # application data tables.
    normalized = (sql_query or "").strip()
    if not normalized:
        return "Leere SQL-Abfragen sind nicht erlaubt."

    lowered = normalized.lower()
    if not lowered.startswith(_ALLOWED_SQL_PREFIXES):
        return "Es sind nur lesende SELECT- oder WITH-Abfragen erlaubt."

    for pattern in _BLOCKED_SQL_PATTERNS:
        if re.search(pattern, lowered, flags=re.IGNORECASE):
            return "Die SQL-Abfrage enthaelt nicht erlaubte Anweisungen oder Systemtabellen."

    allowed_tables = ("document_rows", "document_metadata")
    if not any(table in lowered for table in allowed_tables):
        return "Die SQL-Abfrage darf nur auf document_rows oder document_metadata zugreifen."

    return None


def _format_rag_results(docs) -> str:
    if not docs:
        return ""
    lines = []
    for doc in docs:
        source = doc.metadata.get("source", "unbekannt")
        title = doc.metadata.get("file_title", source)
        lines.append(f"Quelle ({title} | {source}): {doc.page_content}")
    return "\n\n".join(lines)


def _normalize_excerpt(text_value: str, limit: int = 360) -> str:
    compact = " ".join((text_value or "").split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _hit_key(relative_path: str, excerpt: str) -> str:
    normalized_excerpt = excerpt.strip().lower()
    return f"{relative_path}::{normalized_excerpt}"


def _normalize_scores(hits: list[RetrievalHit], higher_is_better: bool = True) -> list[RetrievalHit]:
    if not hits:
        return hits

    values = [hit.raw_score for hit in hits]
    minimum = min(values)
    maximum = max(values)

    for index, hit in enumerate(hits, start=1):
        hit.rank = index
        if maximum == minimum:
            hit.normalized_score = 1.0
            continue

        if higher_is_better:
            hit.normalized_score = (hit.raw_score - minimum) / (maximum - minimum)
        else:
            hit.normalized_score = (maximum - hit.raw_score) / (maximum - minimum)

    return hits


def _vector_search(query: str) -> list[RetrievalHit]:
    vectorstore = _get_vectorstore()

    if hasattr(vectorstore, "similarity_search_with_relevance_scores"):
        rows = vectorstore.similarity_search_with_relevance_scores(query, k=_VECTOR_TOP_K)
        hits = [
            RetrievalHit(
                key=_hit_key(
                    doc.metadata.get("file_id") or doc.metadata.get("source") or "",
                    _normalize_excerpt(doc.page_content),
                ),
                document_title=doc.metadata.get("file_title") or doc.metadata.get("source") or "RAG-Quelle",
                relative_path=doc.metadata.get("file_id") or doc.metadata.get("source") or "",
                excerpt=_normalize_excerpt(doc.page_content),
                retrieval_kind="vector",
                raw_score=float(score),
            )
            for doc, score in rows
        ]
        return _normalize_scores(hits, higher_is_better=True)

    rows = vectorstore.similarity_search_with_score(query, k=_VECTOR_TOP_K)
    hits = [
        RetrievalHit(
            key=_hit_key(
                doc.metadata.get("file_id") or doc.metadata.get("source") or "",
                _normalize_excerpt(doc.page_content),
            ),
            document_title=doc.metadata.get("file_title") or doc.metadata.get("source") or "RAG-Quelle",
            relative_path=doc.metadata.get("file_id") or doc.metadata.get("source") or "",
            excerpt=_normalize_excerpt(doc.page_content),
            retrieval_kind="vector",
            raw_score=float(score),
        )
        for doc, score in rows
    ]
    return _normalize_scores(hits, higher_is_better=False)


def _fts_search(query: str) -> list[RetrievalHit]:
    settings = get_settings()
    sql = text(
        """
        WITH search_query AS (
            SELECT websearch_to_tsquery('simple', :query) AS ts_query
        ),
        chunk_hits AS (
            SELECT
                COALESCE(e.cmetadata->>'file_title', e.cmetadata->>'source', 'RAG-Quelle') AS document_title,
                COALESCE(e.cmetadata->>'file_id', e.cmetadata->>'source', '') AS relative_path,
                e.document AS excerpt,
                ts_rank_cd(
                    to_tsvector('simple', COALESCE(e.document, '')),
                    search_query.ts_query
                ) AS rank_score
            FROM langchain_pg_embedding e
            JOIN langchain_pg_collection c ON c.uuid = e.collection_id
            CROSS JOIN search_query
            WHERE c.name = :collection_name
              AND to_tsvector('simple', COALESCE(e.document, '')) @@ search_query.ts_query
        ),
        structured_hits AS (
            SELECT
                dm.title AS document_title,
                dr.dataset_id AS relative_path,
                dr.row_data::text AS excerpt,
                ts_rank_cd(
                    to_tsvector('simple', COALESCE(dr.row_data::text, '')),
                    search_query.ts_query
                ) AS rank_score
            FROM document_rows dr
            JOIN document_metadata dm ON dm.id = dr.dataset_id
            CROSS JOIN search_query
            WHERE to_tsvector('simple', COALESCE(dr.row_data::text, '')) @@ search_query.ts_query
        ),
        combined_hits AS (
            SELECT document_title, relative_path, excerpt, rank_score, 'fts_chunk' AS retrieval_kind
            FROM chunk_hits
            UNION ALL
            SELECT document_title, relative_path, excerpt, rank_score, 'fts_structured' AS retrieval_kind
            FROM structured_hits
        )
        SELECT document_title, relative_path, excerpt, retrieval_kind, rank_score
        FROM combined_hits
        ORDER BY rank_score DESC, document_title ASC
        LIMIT :limit;
        """
    )

    with engine.connect() as conn:
        rows = conn.execute(
            sql,
            {
                "query": query,
                "collection_name": settings.vector_collection_name,
                "limit": _FTS_TOP_K,
            },
        ).fetchall()

    hits = [
        RetrievalHit(
            key=_hit_key(relative_path or "", _normalize_excerpt(excerpt or "")),
            document_title=document_title or "RAG-Quelle",
            relative_path=relative_path or "",
            excerpt=_normalize_excerpt(excerpt or ""),
            retrieval_kind=retrieval_kind,
            raw_score=float(rank_score or 0.0),
        )
        for document_title, relative_path, excerpt, retrieval_kind, rank_score in rows
    ]
    return _normalize_scores(hits, higher_is_better=True)


def _fuse_with_rrf(vector_hits: list[RetrievalHit], fts_hits: list[RetrievalHit]) -> list[RetrievalHit]:
    fused: dict[str, RetrievalHit] = {}

    def merge_hits(hits: list[RetrievalHit], channel: str) -> None:
        for hit in hits:
            # Reciprocal Rank Fusion rewards agreement between retrieval
            # channels without assuming their raw scores are comparable.
            rrf_component = 1.0 / (_RRF_K + hit.rank)
            existing = fused.get(hit.key)
            if existing is None:
                fused[hit.key] = RetrievalHit(
                    key=hit.key,
                    document_title=hit.document_title,
                    relative_path=hit.relative_path,
                    excerpt=hit.excerpt,
                    retrieval_kind=channel,
                    raw_score=hit.raw_score,
                    normalized_score=hit.normalized_score,
                    rank=hit.rank,
                    rrf_score=rrf_component,
                )
                continue

            existing.rrf_score += rrf_component
            existing.normalized_score = max(existing.normalized_score, hit.normalized_score)
            existing.raw_score = max(existing.raw_score, hit.raw_score)
            if channel not in existing.retrieval_kind.split("+"):
                existing.retrieval_kind = f"{existing.retrieval_kind}+{channel}"

    merge_hits(vector_hits, "vector")
    merge_hits(fts_hits, "fts")

    return sorted(
        fused.values(),
        key=lambda hit: (hit.rrf_score, hit.normalized_score, hit.raw_score),
        reverse=True,
    )


def _serialize_hits(hits: list[RetrievalHit]) -> list[dict]:
    return [asdict(hit) for hit in hits]


def _get_vectorstore() -> PGVector:
    settings = get_settings()
    return PGVector(
        embeddings=get_embeddings(),
        collection_name=settings.vector_collection_name,
        connection=settings.database_url,
    )


@tool
def query_tabular_data(sql_query: str) -> str:
    """
    Fuehrt eine SQL-Abfrage auf der Tabelle 'document_rows' aus.
    Die Tabelle hat die Spalten 'id', 'dataset_id' und 'row_data' (JSONB).
    """
    validation_error = _validate_read_only_sql(sql_query)
    if validation_error:
        return validation_error

    try:
        with engine.begin() as conn:
            conn.execute(text("SET TRANSACTION READ ONLY"))
            conn.execute(text("SET LOCAL statement_timeout = 5000"))
            rows = conn.execute(text(sql_query)).fetchall()
            return str(rows)
    except Exception as exc:
        return f"Fehler bei der SQL-Ausfuehrung: {exc}"


@tool
def list_available_documents() -> str:
    """Ruft alle verfuegbaren Dokumente und deren Typen aus 'document_metadata' ab."""
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, title, doc_type, schema_info, updated_at "
                    "FROM document_metadata "
                    "ORDER BY title ASC;"
                )
            ).fetchall()

        documents = [
            {
                "id": row[0],
                "title": row[1],
                "doc_type": row[2],
                "schema_info": row[3],
                "updated_at": row[4].isoformat() if row[4] else None,
            }
            for row in rows
        ]
        return json.dumps(documents, ensure_ascii=False)
    except Exception as exc:
        return f"Fehler: {exc}"


@tool
def search_knowledge_base(query: str) -> str:
    """Nutze semantische Suche (RAG) auf allen indizierten Text-Chunks."""
    try:
        docs = _get_vectorstore().similarity_search(query, k=4)
    except Exception as exc:
        return f"RAG-Fehler: {exc}"

    if not docs:
        return "Keine relevanten Dokumente gefunden."
    return _format_rag_results(docs)


@tool
def hybrid_search(query: str) -> str:
    """
    Fuehrt eine hybride Suche mit parallelem Retrieval aus:
    1) Vektor-Retrieval ueber den Embedding-Index
    2) PostgreSQL Full-Text Search via websearch_to_tsquery
    3) Reciprocal Rank Fusion (RRF, k=60)

    Die Rueckgabe ist JSON mit den Einzelresultaten, der fusionierten Kontextliste
    und vorbereiteten Top-10-Kandidaten fuer optionales Re-Ranking.
    """
    try:
        # Run semantic vector retrieval and PostgreSQL full-text search in
        # parallel to keep latency bounded.
        with ThreadPoolExecutor(max_workers=2) as executor:
            vector_future = executor.submit(_vector_search, query)
            fts_future = executor.submit(_fts_search, query)
            vector_hits = vector_future.result()
            fts_hits = fts_future.result()
    except Exception as exc:
        return json.dumps(
            {
                "query": query,
                "error": f"Hybrid Search Fehler: {exc}",
                "vector_results": [],
                "fts_results": [],
                "reranker_candidates": [],
                "context": [],
            },
            ensure_ascii=False,
        )

    fused_hits = _fuse_with_rrf(vector_hits, fts_hits)
    top_hits = fused_hits[:_FUSED_TOP_K]

    payload = {
        "query": query,
        "fusion": {
            "algorithm": "reciprocal_rank_fusion",
            "k": _RRF_K,
        },
        "vector_results": _serialize_hits(vector_hits),
        "fts_results": _serialize_hits(fts_hits),
        "reranker_candidates": _serialize_hits(top_hits),
        "context": _serialize_hits(top_hits),
    }
    return json.dumps(payload, ensure_ascii=False)


@tool
def get_file_contents(file_id: str) -> str:
    """
    Gibt den gesamten indizierten Text fuer eine Datei zurueck.
    file_id entspricht dem relativen Dateipfad in den Metadaten.
    """
    settings = get_settings()
    sql = text(
        "SELECT string_agg(e.document, ' ') AS document_text "
        "FROM langchain_pg_embedding e "
        "JOIN langchain_pg_collection c ON c.uuid = e.collection_id "
        "WHERE c.name = :collection_name "
        "AND (e.cmetadata->>'file_id' = :file_id OR e.cmetadata->>'source' = :file_id);"
    )

    try:
        with engine.connect() as conn:
            row = conn.execute(
                sql,
                {"collection_name": settings.vector_collection_name, "file_id": file_id},
            ).fetchone()

        if not row or not row[0]:
            return "Kein Dokumentinhalt fuer diese file_id gefunden."
        return row[0]
    except Exception as exc:
        return f"Fehler beim Laden des Dokumentinhalts: {exc}"
