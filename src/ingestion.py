from __future__ import annotations

"""Ingestion pipeline for the Bewerbungs-RAG knowledge base.

Files from data/ are normalized into:
- document metadata for the admin UI
- optional structured rows for CSV/XLSX queries
- text chunks embedded into pgvector for retrieval
"""

import base64
import io
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pypdfium2 as pdfium
from docx import Document as DocxDocument
from langchain.indexes import SQLRecordManager, index
from langchain_community.document_loaders import TextLoader
from langchain_core.documents import Document
from langchain_postgres import PGVector
from langchain_text_splitters import RecursiveCharacterTextSplitter
from PIL import Image

from src.config import get_embeddings, get_settings
from src.database import DocumentMetadata, DocumentRow, init_db, session_scope, set_state
from src.mammouth import MammouthClient


_BULLET_CHARS = "•●▪▫◦‣⁃"
_DASH_BULLET_CHARS = "–—−"
_TEXT_SPLIT_SEPARATORS = [
    "\n\n## ",
    "\n\n### ",
    "\n\n",
    "\n- ",
    "\n",
    ". ",
    " ",
    "",
]


@dataclass(frozen=True)
class _PdfTextBlock:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str


def _profile_image_path(data_dir: Path) -> Path | None:
    candidates: list[Path] = []
    for pattern in ("*bewerbungsfoto*", "*profil*", "*portrait*", "*foto*"):
        candidates.extend(data_dir.glob(pattern + ".png"))
        candidates.extend(data_dir.glob(pattern + ".jpg"))
        candidates.extend(data_dir.glob(pattern + ".jpeg"))
        candidates.extend(data_dir.glob(pattern + ".webp"))
    if candidates:
        return sorted(candidates)[0]

    generic: list[Path] = []
    for suffix in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
        generic.extend(data_dir.glob(suffix))
    return sorted(generic)[0] if generic else None


def _is_within_directory(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def _load_docx(path: str) -> list[Document]:
    doc = DocxDocument(path)
    text = "\n\n".join(paragraph.text.strip() for paragraph in doc.paragraphs if paragraph.text.strip())
    return [Document(page_content=text, metadata={"source": path})]


def _sanitize_text_for_embedding(text: str) -> str:
    """Normalize list markers before embedding so skill lists survive parsing."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    normalized = normalized.replace("\u00a0", " ")

    bullet_class = re.escape(_BULLET_CHARS + _DASH_BULLET_CHARS)
    normalized = re.sub(rf"(?m)^[ \t]*[{bullet_class}][ \t]*", "- ", normalized)
    normalized = re.sub(rf"(?m)^[ \t]*[{bullet_class}]$", "-", normalized)
    normalized = re.sub(rf"[ \t]*[{re.escape(_BULLET_CHARS)}][ \t]*", "\n- ", normalized)
    normalized = re.sub(r"(?m)^[ \t]*-[ \t]*", "- ", normalized)
    normalized = re.sub(r"[ \t]+", " ", normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def _normalize_pdf_block_text(text: str) -> str:
    lines = []
    for raw_line in _sanitize_text_for_embedding(text).splitlines():
        line = raw_line.strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _group_pdf_blocks_by_layout(blocks: list[_PdfTextBlock], page_width: float) -> list[tuple[str, list[_PdfTextBlock]]]:
    text_blocks = [block for block in blocks if block.text.strip()]
    if not text_blocks:
        return []

    full_width_blocks = [block for block in text_blocks if (block.x1 - block.x0) >= page_width * 0.68]
    column_blocks = [block for block in text_blocks if block not in full_width_blocks]
    groups: list[tuple[str, list[_PdfTextBlock]]] = []

    if full_width_blocks:
        groups.append(("full_width", sorted(full_width_blocks, key=lambda block: (block.y0, block.x0))))

    if not column_blocks:
        return groups

    centers = sorted((block.x0 + block.x1) / 2 for block in column_blocks)
    gaps = [(centers[index + 1] - centers[index], index) for index in range(len(centers) - 1)]
    largest_gap, gap_index = max(gaps, default=(0.0, -1))
    min_gap = max(60.0, page_width * 0.12)

    if gap_index >= 0 and largest_gap >= min_gap:
        split_x = (centers[gap_index] + centers[gap_index + 1]) / 2
        left = [block for block in column_blocks if (block.x0 + block.x1) / 2 <= split_x]
        right = [block for block in column_blocks if (block.x0 + block.x1) / 2 > split_x]
        if left and right:
            groups.append(("left_column", sorted(left, key=lambda block: (block.y0, block.x0))))
            groups.append(("right_column", sorted(right, key=lambda block: (block.y0, block.x0))))
            return groups

    groups.append(("main", sorted(column_blocks, key=lambda block: (block.y0, block.x0))))
    return groups


def _load_pdf_layout_aware(path: Path, relative_path: str) -> list[Document]:
    try:
        import fitz
    except ImportError as exc:
        raise RuntimeError("PyMuPDF is required for layout-aware PDF ingestion. Install requirements.txt again.") from exc

    documents: list[Document] = []
    with fitz.open(path) as pdf:
        for page_index, page in enumerate(pdf, start=1):
            raw_blocks = page.get_text("blocks", sort=False)
            blocks = []
            for raw_block in raw_blocks:
                if len(raw_block) < 7:
                    continue
                x0, y0, x1, y1, text, _block_no, block_type = raw_block[:7]
                if block_type != 0:
                    continue
                block_text = _normalize_pdf_block_text(str(text))
                if block_text:
                    blocks.append(_PdfTextBlock(float(x0), float(y0), float(x1), float(y1), block_text))

            for region, region_blocks in _group_pdf_blocks_by_layout(blocks, float(page.rect.width)):
                page_content = "\n\n".join(block.text for block in region_blocks).strip()
                if not page_content:
                    continue
                documents.append(
                    Document(
                        page_content=page_content,
                        metadata={
                            "source": relative_path,
                            "page": page_index,
                            "layout_region": region,
                        },
                    )
                )

    return documents


def _sanitize_documents(documents: list[Document]) -> list[Document]:
    sanitized = []
    for doc in documents:
        sanitized.append(
            Document(
                page_content=_sanitize_text_for_embedding(doc.page_content),
                metadata=dict(doc.metadata),
            )
        )
    return sanitized


def _read_structured_file(path: str) -> pd.DataFrame:
    if path.lower().endswith(".csv"):
        return pd.read_csv(path)
    return pd.read_excel(path)


def _upsert_meta(db, document_id: str, title: str, doc_type: str, schema_info: str | None) -> None:
    meta = db.query(DocumentMetadata).filter_by(id=document_id).first()
    if not meta:
        meta = DocumentMetadata(
            id=document_id,
            title=title,
            doc_type=doc_type,
            schema_info=schema_info,
            updated_at=datetime.now(timezone.utc),
        )
        db.add(meta)
    else:
        meta.title = title
        meta.doc_type = doc_type
        meta.schema_info = schema_info
        meta.updated_at = datetime.now(timezone.utc)


def _pil_to_data_url(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _file_to_data_url(path: Path) -> str:
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }.get(path.suffix.lower(), "application/octet-stream")
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _render_pdf_pages(path: Path) -> list[str]:
    pdf = pdfium.PdfDocument(str(path))
    image_urls: list[str] = []
    try:
        for page_index in range(len(pdf)):
            page = pdf[page_index]
            bitmap = page.render(scale=2)
            image_urls.append(_pil_to_data_url(bitmap.to_pil()))
    finally:
        pdf.close()
    return image_urls


def _extract_text_from_images(image_urls: list[str], source_name: str) -> str:
    client = MammouthClient()
    results: list[str] = []
    batch_size = 3
    for start in range(0, len(image_urls), batch_size):
        # Batch OCR requests to keep payload sizes bounded on multi-page PDFs.
        batch = image_urls[start : start + batch_size]
        text = client.extract_text_from_images(batch, source_name=source_name)
        if text.strip():
            results.append(text.strip())
    return "\n\n".join(results).strip()


def _pdf_contains_text(documents: list[Document]) -> bool:
    text_content = "\n".join(doc.page_content for doc in documents).strip()
    return len("".join(text_content.split())) >= 80


def run_batch_ingestion(data_dir: str | None = None) -> dict:
    init_db()
    settings = get_settings()
    target_dir = Path(data_dir or settings.data_dir)
    target_dir.mkdir(parents=True, exist_ok=True)

    embeddings = get_embeddings()
    vectorstore = PGVector(
        embeddings=embeddings,
        collection_name=settings.vector_collection_name,
        connection=settings.database_url,
        use_jsonb=True,
    )
    record_manager = SQLRecordManager(
        f"pgvector/{settings.vector_collection_name}",
        db_url=settings.database_url,
    )
    record_manager.create_schema()

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
        separators=_TEXT_SPLIT_SEPARATORS,
    )

    all_text_docs: list[Document] = []
    document_count = 0
    chunk_count = 0
    ingestion_errors: list[dict[str, str]] = []

    with session_scope() as db:
        seen_ids: set[str] = set()

        for file_name in sorted(os.listdir(target_dir)):
            path = target_dir / file_name
            if not path.is_file():
                continue

            extension = path.suffix.lower().lstrip(".")
            if extension not in settings.allowed_extensions:
                continue

            relative_path = path.relative_to(settings.project_root).as_posix()
            file_title = path.stem
            seen_ids.add(relative_path)
            document_count += 1

            try:
                if extension in {"pdf", "txt", "md", "docx"}:
                    if extension == "pdf":
                        loaded_docs = _load_pdf_layout_aware(path, relative_path)
                        doc_type = "unstructured_layout"
                        if not _pdf_contains_text(loaded_docs):
                            # Scanned PDFs often contain no machine-readable
                            # text. In that case render pages and OCR them.
                            ocr_text = _extract_text_from_images(_render_pdf_pages(path), relative_path)
                            loaded_docs = [Document(page_content=ocr_text, metadata={"source": relative_path})]
                            doc_type = "unstructured_ocr"
                    elif extension in {"txt", "md"}:
                        loaded_docs = TextLoader(str(path), encoding="utf-8").load()
                        doc_type = "unstructured"
                    else:
                        loaded_docs = _load_docx(str(path))
                        doc_type = "unstructured"

                    for doc in loaded_docs:
                        doc.metadata["source"] = relative_path
                        doc.metadata["file_id"] = relative_path
                        doc.metadata["file_title"] = file_title

                    loaded_docs = _sanitize_documents(loaded_docs)
                    split_docs = splitter.split_documents(loaded_docs)
                    all_text_docs.extend(split_docs)
                    chunk_count += len(split_docs)
                    _upsert_meta(db, relative_path, file_name, doc_type, None)

                elif extension in {"csv", "xlsx"}:
                    df = _read_structured_file(str(path))
                    records = df.astype(object).where(pd.notna(df), None).to_dict(orient="records")

                    # Structured files are stored twice: as raw rows for exact
                    # lookup and as flattened text so RAG can still reference
                    # their contents semantically.
                    _upsert_meta(db, relative_path, file_name, "structured", str(list(df.columns)))
                    db.query(DocumentRow).filter(DocumentRow.dataset_id == relative_path).delete()
                    db.add_all(DocumentRow(dataset_id=relative_path, row_data=row) for row in records)

                    text_rows = []
                    for row in records:
                        pairs = [f"{key}: {value}" for key, value in row.items()]
                        text_rows.append(" | ".join(pairs))

                    summary_doc = Document(
                        page_content="\n".join(text_rows),
                        metadata={
                            "source": relative_path,
                            "file_id": relative_path,
                            "file_title": file_title,
                        },
                    )
                    split_docs = splitter.split_documents([summary_doc])
                    all_text_docs.extend(split_docs)
                    chunk_count += len(split_docs)

                elif extension in {"png", "jpg", "jpeg", "webp"}:
                    # Images are OCR-only sources; they do not produce
                    # structured rows.
                    ocr_text = _extract_text_from_images([_file_to_data_url(path)], relative_path)
                    loaded_docs = [
                        Document(
                            page_content=ocr_text,
                            metadata={
                                "source": relative_path,
                                "file_id": relative_path,
                                "file_title": file_title,
                            },
                        )
                    ]
                    split_docs = splitter.split_documents(loaded_docs)
                    all_text_docs.extend(split_docs)
                    chunk_count += len(split_docs)
                    _upsert_meta(db, relative_path, file_name, "image_ocr", None)
            except Exception as exc:
                ingestion_errors.append({"file": relative_path, "error": str(exc)})

        stale_docs = db.query(DocumentMetadata).all()
        for stale in stale_docs:
            if stale.id not in seen_ids:
                # Remove metadata for files that disappeared from data/.
                db.query(DocumentRow).filter(DocumentRow.dataset_id == stale.id).delete()
                db.delete(stale)

    if all_text_docs:
        # LangChain's indexing helper updates only changed sources and cleans up
        # stale vector entries for removed files.
        indexing_stats = index(
            all_text_docs,
            record_manager,
            vectorstore,
            cleanup="full",
            source_id_key="source",
        )
    else:
        indexing_stats = {"num_added": 0, "num_deleted": 0, "num_skipped": 0, "num_updated": 0}

    payload = {
        "indexed_at": datetime.now(timezone.utc).isoformat(),
        "document_count": document_count,
        "chunk_count": chunk_count,
        "stats": indexing_stats,
        "errors": ingestion_errors,
    }
    set_state("documents_index", payload)
    return payload


def ensure_index_ready(force: bool = False) -> dict | None:
    from src.database import get_state, list_documents

    status = get_state("documents_index")
    if force or not list_documents():
        return run_batch_ingestion()
    return status


def reset_embedding_index() -> dict:
    init_db()
    settings = get_settings()

    record_manager = SQLRecordManager(
        f"pgvector/{settings.vector_collection_name}",
        db_url=settings.database_url,
    )
    record_manager.create_schema()

    vector_errors: list[dict[str, str]] = []
    record_keys = list(record_manager.list_keys())
    if record_keys:
        record_manager.delete_keys(record_keys)

    try:
        # Clear both the record-manager bookkeeping and the backing pgvector
        # collection so a later reindex starts from a clean slate.
        embeddings = get_embeddings()
        vectorstore = PGVector(
            embeddings=embeddings,
            collection_name=settings.vector_collection_name,
            connection=settings.database_url,
            use_jsonb=True,
        )
        delete_collection = getattr(vectorstore, "delete_collection", None)
        if callable(delete_collection):
            delete_collection()
        PGVector(
            embeddings=embeddings,
            collection_name=settings.vector_collection_name,
            connection=settings.database_url,
            use_jsonb=True,
        )
    except Exception as exc:
        vector_errors.append({"scope": "vectorstore", "error": str(exc)})

    with session_scope() as db:
        document_count = db.query(DocumentMetadata).count()

    payload = {
        "ok": True,
        "message": "Der Embedding-Index wurde geloescht. Die Quelldateien bleiben erhalten.",
        "reset_at": datetime.now(timezone.utc).isoformat(),
        "document_count": document_count,
        "chunk_count": 0,
        "stats": {
            "cleared_record_keys": len(record_keys),
        },
        "errors": vector_errors,
    }
    set_state("documents_index", payload)
    return payload


def reset_rag_state(remove_files: bool = True) -> dict:
    init_db()
    settings = get_settings()
    target_dir = settings.data_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    record_manager = SQLRecordManager(
        f"pgvector/{settings.vector_collection_name}",
        db_url=settings.database_url,
    )
    record_manager.create_schema()

    vector_errors: list[dict[str, str]] = []
    file_errors: list[dict[str, str]] = []
    removed_files: list[str] = []
    preserved_files: list[str] = []

    with session_scope() as db:
        document_ids = [row.id for row in db.query(DocumentMetadata).all()]
        structured_rows_deleted = db.query(DocumentRow).delete()
        metadata_rows_deleted = db.query(DocumentMetadata).delete()

    record_keys = list(record_manager.list_keys())
    if record_keys:
        record_manager.delete_keys(record_keys)

    try:
        embeddings = get_embeddings()
        vectorstore = PGVector(
            embeddings=embeddings,
            collection_name=settings.vector_collection_name,
            connection=settings.database_url,
            use_jsonb=True,
        )
        delete_collection = getattr(vectorstore, "delete_collection", None)
        if callable(delete_collection):
            delete_collection()
        PGVector(
            embeddings=embeddings,
            collection_name=settings.vector_collection_name,
            connection=settings.database_url,
            use_jsonb=True,
        )
    except Exception as exc:
        vector_errors.append({"scope": "vectorstore", "error": str(exc)})

    protected_path = _profile_image_path(target_dir)
    protected_resolved = protected_path.resolve() if protected_path else None

    if remove_files:
        for document_id in document_ids:
            file_path = (settings.project_root / document_id).resolve()
            if not _is_within_directory(file_path, target_dir):
                continue
            if protected_resolved and file_path == protected_resolved:
                # Preserve the profile image so the employer landing view still
                # has branding even after a full knowledge reset.
                preserved_files.append(document_id)
                continue
            if not file_path.exists():
                continue
            try:
                file_path.unlink()
                removed_files.append(document_id)
            except OSError as exc:
                file_errors.append({"file": document_id, "error": str(exc)})

    payload = {
        "ok": True,
        "message": "Die Wissensbasis wurde komplett zurueckgesetzt.",
        "reset_at": datetime.now(timezone.utc).isoformat(),
        "document_count": 0,
        "chunk_count": 0,
        "stats": {
            "cleared_documents": metadata_rows_deleted,
            "cleared_structured_rows": structured_rows_deleted,
            "cleared_record_keys": len(record_keys),
            "removed_document_files": len(removed_files),
        },
        "preserved_files": preserved_files,
        "errors": vector_errors + file_errors,
    }
    set_state("documents_index", payload)
    return payload
