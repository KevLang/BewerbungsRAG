import os
import pandas as pd
from langchain_community.document_loaders import PyPDFLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_core.documents import Document
from langchain_postgres import PGVector
from langchain.indexes import SQLRecordManager, index
from src.config import DATABASE_URL, VECTOR_COLLECTION_NAME, get_embeddings
from src.database import init_db, SessionLocal, DocumentMetadata, DocumentRow

def run_batch_ingestion(data_dir="data"):
    init_db()
    embeddings = get_embeddings()
    
    # 1. Vector Store Setup
    vectorstore = PGVector(
        embeddings=embeddings,
        collection_name=VECTOR_COLLECTION_NAME,
        connection=DATABASE_URL,
        use_jsonb=True
    )
    
    # Record Manager für Indexing API (Verhindert Duplikate)
    record_manager = SQLRecordManager(f"pgvector/{VECTOR_COLLECTION_NAME}", db_url=DATABASE_URL)
    record_manager.create_schema()
    
    # --- HIER RAG-EINSTELLUNGEN ANPASSEN (Chunking) ---
    # chunk_size: Maximale Zeichen pro Text-Abschnitt.
    # chunk_overlap: Anzahl überlappender Zeichen zwischen Abschnitten.
    splitter = RecursiveCharacterTextSplitter(chunk_size=1500, chunk_overlap=200)
    all_text_docs = []
    session = SessionLocal()

    for file in os.listdir(data_dir):
        path = os.path.join(data_dir, file)
        if not os.path.isfile(path):
            continue

        ext = file.split('.')[-1].lower()
        file_title = os.path.splitext(file)[0]

        # --- HIER RAG-EINSTELLUNGEN ANPASSEN (Dateitypen) ---
        # Hier wird definiert, wie verschiedene Dateiendungen verarbeitet werden.
        # Sie können weitere elif-Blöcke für andere Formate (z.B. .docx) hinzufügen.

        # A: UNSTRUKTURIERT (Vektoren für RAG)
        if ext in ['pdf', 'txt']:
            loader = PyPDFLoader(path) if ext == 'pdf' else TextLoader(path)
            loaded_docs = loader.load()
            for d in loaded_docs:
                d.metadata["source"] = path
                d.metadata["file_id"] = path
                d.metadata["file_title"] = file_title
            all_text_docs.extend(splitter.split_documents(loaded_docs))
            
            # Metadaten-Eintrag
            _upsert_meta(session, path, file, "unstructured", None)

        # B: STRUKTURIERT (SQL-Tabelle und Text für RAG)
        elif ext in ['csv', 'xlsx']:
            df = pd.read_csv(path) if ext == 'csv' else pd.read_excel(path)

            # WICHTIG: Float-Spalten bleiben sonst NaN; daher erst zu object casten,
            # dann NaN sicher in None (-> JSON null) umwandeln.
            records = (
                df.astype(object)
                .where(pd.notna(df), None)
                .to_dict(orient='records')
            )

            _upsert_meta(session, path, file, "structured", str(list(df.columns)))
            
            # Batch-Update der SQL Zeilen
            session.query(DocumentRow).filter(DocumentRow.dataset_id == path).delete()
            rows = [DocumentRow(dataset_id=path, row_data=r) for r in records]
            session.add_all(rows)
            session.commit()

            # Strukturierte Daten als Text für RAG bereitstellen.
            text_rows = []
            for row in records:
                pairs = [f"{k}: {v}" for k, v in row.items()]
                text_rows.append(" | ".join(pairs))

            summary_doc = Document(
                page_content="\n".join(text_rows),
                metadata={
                    "source": path,
                    "file_id": path,
                    "file_title": file_title,
                },
            )
            all_text_docs.extend(splitter.split_documents([summary_doc]))

    # Indexing API Call
    indexing_stats = index(all_text_docs, record_manager, vectorstore, cleanup="full", source_id_key="source")
    session.close()
    return indexing_stats

def _upsert_meta(session, id, title, dtype, schema):
    meta = session.query(DocumentMetadata).filter_by(id=id).first()
    if not meta:
        meta = DocumentMetadata(id=id, title=title, doc_type=dtype, schema_info=schema)
        session.add(meta)
    else:
        meta.schema_info = schema
    session.commit()
