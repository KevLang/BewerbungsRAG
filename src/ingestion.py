from __future__ import annotations

import base64
import io
import os
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pypdfium2 as pdfium
from docx import Document as DocxDocument
from langchain.indexes import SQLRecordManager, index
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_core.documents import Document
from langchain_postgres import PGVector
from langchain_text_splitters import RecursiveCharacterTextSplitter
from PIL import Image

from src.config import get_embeddings, get_settings
from src.database import DocumentMetadata, DocumentRow, init_db, session_scope, set_state
from src.mammouth import MammouthClient


def _load_docx(path: str) -> list[Document]:
    doc = DocxDocument(path)
    text = "\n\n".join(paragraph.text.strip() for paragraph in doc.paragraphs if paragraph.text.strip())
    return [Document(page_content=text, metadata={"source": path})]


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
                        loaded_docs = PyPDFLoader(str(path)).load()
                        doc_type = "unstructured"
                        if not _pdf_contains_text(loaded_docs):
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

                    split_docs = splitter.split_documents(loaded_docs)
                    all_text_docs.extend(split_docs)
                    chunk_count += len(split_docs)
                    _upsert_meta(db, relative_path, file_name, doc_type, None)

                elif extension in {"csv", "xlsx"}:
                    df = _read_structured_file(str(path))
                    records = df.astype(object).where(pd.notna(df), None).to_dict(orient="records")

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
                db.query(DocumentRow).filter(DocumentRow.dataset_id == stale.id).delete()
                db.delete(stale)

    if all_text_docs:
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
