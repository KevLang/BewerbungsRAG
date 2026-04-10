# Bewerbungs-RAG

Dieses Projekt nutzt wieder die vertraute LangChain-RAG-Struktur des ursprünglichen Projekts und kombiniert sie mit einer Flask-API und einem React-Frontend. Potenzielle Arbeitgeber melden sich an und können anschließend Fragen zu deinen Bewerbungsunterlagen stellen.

## Architektur

- Frontend: React + Vite
- Backend: Flask API
- Agent: LangChain Tool-Calling Agent in `src/agent.py`
- Ingestion: Dokumentverarbeitung und PGVector-Index in `src/ingestion.py`
- Tools: RAG-Suche, Dokumentliste, Dateiinhalte und SQL-Tool in `src/tools.py`
- Datenbank: Postgres + pgvector + relationale Tabellen in `src/database.py`

## Projektstruktur

- `app.py`: Flask API und React-Auslieferung
- `src/agent.py`: Agent-Prompt und Tool-Konfiguration
- `src/ingestion.py`: Batch-Ingestion für PDF, TXT, MD, DOCX, CSV und XLSX
- `src/tools.py`: LangChain-Tools für Retrieval und SQL
- `src/database.py`: DB-Schema für Dokumente, strukturierte Daten und Chat-Historie
- `src/chat.py`: Session- und Chat-Brücke zwischen Flask und LangChain-Agent
- `src/model_catalog.py`: Rollen- und Modellfreigaben für Owner und Arbeitgeber
- `src/mammouth.py`: Direkte Mammouth-API-Aufrufe für freien Chat und Bildmodelle

## Setup

1. `.env` anlegen

```powershell
Copy-Item .env.example .env
```

2. `.env` konfigurieren

- `MAMMOUTH_API_KEY` setzen
- `MAMMOUTH_MODEL` setzen
- `EMBEDDING_MODEL` oder `MAMMOUTH_EMBEDDING_MODEL` setzen
- `AUTH_USERNAME` und `AUTH_PASSWORD` fuer deinen Owner-Zugang setzen
- `EMPLOYER_USERNAME` und `EMPLOYER_PASSWORD` fuer den eingeschraenkten Arbeitgeber-Zugang setzen

3. Entwicklungsabhängigkeiten installieren

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd frontend
npm install
cd ..
```

4. Bewerbungsunterlagen im Ordner `data/` ablegen

5. Lokal starten

Backend:

```powershell
python app.py
```

Frontend:

```powershell
cd frontend
npm run dev
```

## Docker / Strato

```powershell
docker-compose up -d --build
```

Die Anwendung läuft danach auf Port `5000`, Postgres auf `5432`. Für den Strato Linux V-Server solltest du davor einen Reverse Proxy mit TLS betreiben.

## Hinweise

- Die Wissensbasis wird direkt aus `data/` gelesen.
- Der Reindex läuft standardmäßig beim Start und kann zusätzlich über `POST /api/admin/reindex` ausgelöst werden.
- Für Embeddings wird ein OpenAI-kompatibler Embedding-Endpunkt vorausgesetzt. Standardmäßig werden `EMBEDDING_*` auf die Mammouth-Konfiguration zurückgeführt, falls du dort einen passenden Embedding-Endpoint nutzt.
- Owner koennen zwischen freien Mammouth-Textmodellen, dem RAG-Modus und Bildmodellen wechseln.
- Arbeitgeber werden serverseitig auf den RAG-Modus mit `RAG_CHAT_MODEL` beschraenkt.
- Zusaetzliche Modelle kannst du ueber `MODEL_CATALOG_JSON` freigeben. Wenn Mammouth fuer dich eine Modell-ID wie `nanobanana` bereitstellt, kannst du sie dort eintragen oder im Owner-Frontend direkt als eigene Modell-ID verwenden.
