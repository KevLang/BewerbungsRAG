## Tendermanagement AI Agent - soffico Usecase

Dieses Projekt setzt den bereitgestellten n8n-Workflow im LangChain-Framework um.
Fokus ist die Automatisierung des Tendermanagements durch einen Agenten, der:

- RAG auf Dokumentinhalten nutzt.
- SQL-Abfragen auf tabellarischen Daten ausfuhrt.
- Metadaten und Chat-Historie in Postgres speichert.
- Sales- und Presales-Teams im Ausschreibungsprozess unterstuetzt.

## Architektur

- UI: Streamlit ([app.py](app.py))
- Agent: LangChain Tool-Calling Agent ([src/agent.py](src/agent.py))
- Ingestion: PDF/TXT/CSV/XLSX-Verarbeitung + Vektorindex ([src/ingestion.py](src/ingestion.py))
- Tools: RAG-Suche, Dokumentliste, Volltext pro Datei, SQL-Tool ([src/tools.py](src/tools.py))
- Datenbank: pgvector + relationale Tabellen + Chat-Memory ([src/database.py](src/database.py))

## n8n zu LangChain Mapping

- Postgres PGVector Store -> `PGVector` Collection (`tenderdb_hybridsearch`)
- List Documents -> `list_available_documents`
- Get File Contents -> `get_file_contents`
- Query Document Rows -> `query_tabular_data`
- Postgres Chat Memory -> `chat_messages` Tabelle
- Extract/Summarize/Set Metadata -> `run_batch_ingestion`

## Datenmodell

- `document_metadata`: Dateimetadaten inkl. Typ und Schema
- `document_rows`: strukturierte Zeilen (JSON) fur SQL-Analysen
- `chat_messages`: persistente Chat-Historie je Session
- pgvector-Tabellen (`langchain_pg_collection`, `langchain_pg_embedding`) fur RAG

## Einrichtung

1. Umgebung vorbereiten

```powershell
Copy-Item .env.example .env
New-Item -ItemType Directory -Force .secrets
Set-Content -Path .secrets/stackit_api_key -Value "DEIN_STACKIT_API_KEY"
```

2. `.env` konfigurieren

- `DATABASE_URL=postgresql+psycopg2://tender_user:tender_password@db:5432/tenderdb_hybridsearch`
- `STACKIT_API_KEY=` (leer lassen)
- `STACKIT_API_KEY_FILE=/run/secrets/stackit_api_key`
- `STACKIT_API_BASE`, `STACKIT_MODEL_NAME`, `STACKIT_EMBEDDING_MODEL` setzen

3. Docker starten

```powershell
docker-compose up -d --build
docker-compose ps
```

4. App aufrufen

- http://localhost:8501

## Nutzung

1. Dateien im Streamlit-Admin-Bereich hochladen.
2. `Batch Job starten` ausfuhren, damit Index und SQL-Tabellen aktualisiert werden.
3. Im Chat Fragen stellen (RAG + SQL durch Agent-Tools).

## Projektstruktur

- [app.py](app.py): Streamlit UI und Chat-Loop
- [src/agent.py](src/agent.py): Agent-Prompt und Tool-Konfiguration
- [src/ingestion.py](src/ingestion.py): Ingestion-Pipeline
- [src/tools.py](src/tools.py): Agent-Tools
- [src/database.py](src/database.py): DB-Schema und Chat-Memory
- [docker-compose.yaml](docker-compose.yaml): App + Postgres/pgvector