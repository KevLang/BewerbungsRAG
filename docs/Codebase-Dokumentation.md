# BewerbungsRAG: Kompakte Code-Dokumentation

## Zweck des Projekts

BewerbungsRAG ist eine lokal bzw. on-premise betreibbare Webanwendung, mit der
Bewerbungsunterlagen hochgeladen, indexiert und anschliessend in einem
chatartigen Interface abgefragt werden koennen. Die Anwendung trennt zwei
Nutzungsarten:

- `owner`: volle Administration, freier Multi-Model-Chat, Bildmodelle,
  Dokumentverwaltung, Reindexing und Benutzerverwaltung
- `employer`: eingeschraenkter Zugriff auf dokumentbasierte Antworten per RAG

Die Architektur ist bewusst kompakt gehalten: React im Frontend, Flask als
API, PostgreSQL als relationale Datenbank und `pgvector` fuer Embeddings.

## Gesamtarchitektur

## Laufzeit-Bausteine

- Frontend: React/Vite unter `frontend/`
- Backend: Flask-App in [app.py](/c:/Users/Kev/VSProjects/BewerbungsRAG/app.py)
- Fachlogik: Module unter `src/`
- Datenablage:
  - Uploads und Profildateien in `data/`
  - relationale Daten in PostgreSQL
  - Embeddings in PostgreSQL via `pgvector`
- Deployment:
  - Gunicorn als Python-App-Server
  - Nginx als Reverse Proxy
  - `deploy.sh` fuer Bootstrap und Updates

## Hauptdatenfluss

1. Ein Owner laedt Dateien in `data/` hoch.
2. Die Ingestion liest diese Dateien ein, extrahiert Text und speichert:
   - Dokument-Metadaten
   - optionale strukturierte Tabellenzeilen
   - Text-Chunks im Embedding-Index
3. Eine Chat-Anfrage erzeugt entweder:
   - eine RAG-Antwort auf Basis der Wissensbasis oder
   - einen direkten Mammouth-Chat ohne Retrieval
4. Sessions und Nachrichten werden in PostgreSQL gespeichert.

## Backend-Module

## `app.py`

Zentrale Flask-Einstiegsdatei. Sie konfiguriert die App, initialisiert die
Datenbank und stellt alle HTTP-Endpunkte bereit.

Wichtige Funktionen und Routen:

- `_profile_image_path()`: sucht ein bevorzugtes Profilbild in `data/`
- `_allowed_file()`: prueft erlaubte Upload-Endungen
- `_current_user()`: liest den eingeloggten User aus der Session
- `_login_lockout_state()`, `_record_failed_login()`, `_clear_failed_logins()`:
  einfacher In-Memory-Schutz gegen Brute-Force-Logins
- `login_required()` und `owner_required()`: Zugriffsschutz fuer Routen
- `/api/health`: Grundstatus und Basiskonfiguration
- `/api/auth/*`: Login, Logout, aktuelle Sitzung
- `/api/sessions*`: Chat-Sitzungen anlegen, laden, loeschen
- `/api/chat`: zentrale Chat-Anfrage
- `/api/admin/*`: Dokumentverwaltung, Reindexing, Reset und User-Verwaltung
- `frontend()`: liefert das gebaute React-Frontend und faengt SPA-Routen ab

Konzeptuell wichtig:

- `app.py` delegiert Fachlogik fast immer an `src/` und bleibt damit vor allem
  ein API- und Orchestrierungs-Layer.
- Upload und Indexierung sind getrennt. Das ist sinnvoll, weil mehrere Dateien
  gesammelt hochgeladen und anschliessend in einem Lauf indexiert werden
  koennen.

## `src/config.py`

Kapselt das Laden aller Umgebungsvariablen und stellt Fabrikfunktionen fuer LLM
und Embeddings bereit.

Wichtige Funktionen:

- `_get_bool()`, `_get_list()`, `_get_str()`: einfache Parser fuer ENV-Werte
- `_get_secret()`: unterstuetzt sowohl direkte ENV-Werte als auch `*_FILE`
- `get_settings()`: liefert eine gecachte `Settings`-Instanz
- `get_llm()`: erzeugt das Chat-Modell
- `get_embeddings()`: erzeugt das Embedding-Modell

Wichtige Konzepte:

- Konfiguration wird nur einmal geladen und gecacht.
- Chat- und Embedding-Endpunkte koennen getrennt konfiguriert werden.
- Secrets koennen aus Dateien gelesen werden, was fuer produktive Deployments
  sauberer ist als Klartext in `.env`.

## `src/database.py`

Definiert SQLAlchemy-Modelle und gemeinsame DB-Helfer.

Wichtige Modelle:

- `DocumentMetadata`: Metadaten zu Dateien in der Wissensbasis
- `DocumentRow`: einzelne Datensaetze aus CSV/XLSX-Dateien
- `ChatSession`: Chat-Sitzung pro Benutzer
- `ChatMessage`: einzelne Nachrichten einer Sitzung
- `AppState`: einfacher Key-Value-Speicher fuer Anwendungszustand

Wichtige Funktionen:

- `init_db()`: erzeugt Tabellen und stellt `pgvector` sicher
- `session_scope()`: transaktionaler Kontext fuer Schreiboperationen
- `get_state()` und `set_state()`: lesen/schreiben JSON-Zustand
- `get_chat_history()`: wandelt Nachrichten in LangChain-Messages um
- `list_documents()`: liefert Dokument-Metadaten fuer API und UI

Wichtige Konzepte:

- Das Projekt nutzt keine separate Migrationslogik; kleine Schemaanpassungen
  werden beim Start erledigt.
- `AppState` ersetzt fuer kleine Deployments mehrere separate Hilfstabellen.

## `src/ingestion.py`

Kernmodul fuer den Aufbau der Wissensbasis.

Wichtige Funktionen:

- `run_batch_ingestion()`: kompletter Indexlauf ueber `data/`
- `ensure_index_ready()`: indexiert bei Bedarf
- `reset_embedding_index()`: loescht nur den Embedding-Index
- `reset_rag_state()`: loescht Wissensbasis, strukturierte Daten und optional
  die hochgeladenen Dateien

Wichtige interne Helfer:

- `_load_docx()`: extrahiert Text aus DOCX
- `_read_structured_file()`: liest CSV/XLSX in DataFrames
- `_render_pdf_pages()` und `_extract_text_from_images()`: OCR-Fallback fuer
  bildbasierte PDFs und Bilder
- `_upsert_meta()`: aktualisiert Dokument-Metadaten

Dateityp-Strategie:

- `pdf`, `txt`, `md`, `docx`: unstrukturierte Dokumente
- `csv`, `xlsx`: doppelte Verarbeitung als strukturierte Zeilen und als
  zusammengefasster Text fuer RAG
- `png`, `jpg`, `jpeg`, `webp`: OCR-basierte Textquellen

Wichtiges Konzept:

- Das Modul speichert strukturierte Daten getrennt von Vektor-Chunks. Dadurch
  sind sowohl semantische Suche als auch exakte Feld-/Zeilen-Treffer moeglich.

## `src/tools.py`

Stellt LangChain-Tools fuer Retrieval und strukturierte Abfragen bereit.

Wichtige Funktionen:

- `query_tabular_data()`: fuehrt streng validierte Read-Only-SQL aus
- `list_available_documents()`: listet vorhandene Dokumente
- `search_knowledge_base()`: einfache Vektorsuche
- `hybrid_search()`: kombiniert Vektorsuche und Full-Text-Search
- `get_file_contents()`: liefert den aggregierten Text einer Datei

Wichtige Konzepte:

- SQL-Schutz: nur `SELECT`/`WITH`, keine Systemtabellen, keine Schreibzugriffe
- Hybridsuche:
  - Vektor-Retrieval fuer semantische Aehnlichkeit
  - PostgreSQL Full-Text Search fuer exakte Worttreffer
  - Reciprocal Rank Fusion fuer gemeinsame Rangliste

Das ist eines der wichtigsten Retrieval-Module des Projekts.

## `src/agent.py`

Erzeugt die eigentliche RAG-Antwort.

Wichtige Funktionen:

- `_is_documents_question()`: erkennt Fragen nach vorhandenen Dokumenten
- `_structured_hits()`: sucht gezielt in strukturierten Zeilen
- `_vector_hits()`: liest semantische Treffer aus `pgvector`
- `_hybrid_hits()`: nutzt das Tool `hybrid_search`
- `_prefer_cv_sources()`: priorisiert fuer Faktenfragen Lebenslauf-nahe Quellen
- `answer_user_question()`: baut Kontext, Prompt und Modellaufruf

Wichtige Konzepte:

- Das Modul trennt Retrieval und Antwortgenerierung klar.
- Die Promptregeln sind streng: nur belegbare Inhalte aus den Dokumenten,
  keine Spekulation, aber positive und professionelle Formulierung.
- Fuer Fragen zu Skills, Ausbildung oder Qualifikationen werden Lebenslauf und
  andere harte Quellen bevorzugt.

## `src/chat.py`

Verwaltet Sitzungen, Nachrichten und die Umschaltung zwischen RAG und direktem
Chat.

Wichtige Funktionen:

- `create_session()`: erstellt eine neue Unterhaltung
- `list_sessions()`, `get_session()`, `delete_session()`: Sitzungsverwaltung
- `get_messages()`: liefert die Nachrichten einer Sitzung
- `ask_question()`: zentrale Verarbeitungsfunktion fuer Chat-Anfragen

Wichtige Konzepte:

- Jede Benutzeranfrage wird zuerst persistiert.
- Danach entscheidet das System anhand des Modellmodus:
  - `rag`: Antwort ueber `src.agent.answer_user_question()`
  - andere Modi: direkter Mammouth-API-Aufruf
- Assistant-Nachrichten speichern zusaetzlich Metadaten wie Quellen, Modell oder
  Bilder.

## `src/auth.py`

Enthaelt das einfache Benutzermodell des Systems.

Wichtige Funktionen:

- `load_users()`: laedt Bootstrap-User und verwaltete User
- `authenticate()`: prueft Benutzername und Passwort
- `get_user()`: liefert den User fuer eine Session
- `list_managed_users()`: listet alle sichtbaren User
- `create_managed_user()`: legt neue User im App-Zustand an

Wichtige Konzepte:

- Es gibt bewusst nur die Rollen `owner` und `employer`.
- Verwaltete User werden derzeit im JSON-Zustand von `AppState` gespeichert,
  nicht in einer separaten User-Tabelle.

## `src/mammouth.py`

Kapselt die HTTP-Kommunikation mit Mammouth.

Wichtige Funktionen:

- `chat()`: normaler Chat-/Bild-Request
- `extract_text_from_images()`: OCR ueber Vision-Modell
- `list_public_models()`: holt den oeffentlichen Modellkatalog
- `_normalize_public_models()`: vereinheitlicht unterschiedliche API-Formate

Wichtige Konzepte:

- Dasselbe API-Muster wird fuer Textchat, Bildantworten und OCR genutzt.
- Der Modellkatalog wird kurzzeitig gecacht, damit die UI nicht bei jedem Laden
  erneut auf denselben Endpunkt zugreift.

## `src/model_catalog.py`

Erzeugt die auswählbaren Modelle fuer die UI.

Wichtige Funktionen:

- `_default_catalog()`: Standardmodelle aus der lokalen Konfiguration
- `_dynamic_catalog()`: Modelle aus Mammouth
- `_custom_catalog()`: optionale Erweiterung aus JSON-Konfiguration
- `get_model_catalog()`: zusammengefuehrter Katalog
- `list_models_for_user()`: rollenspezifische Sicht
- `resolve_model_for_user()`: waehlt ein gueltiges Modell fuer eine Anfrage

Wichtige Konzepte:

- Owners erhalten einen dynamischen Multi-Model-Katalog.
- Arbeitgeber werden bewusst auf das kuratierte RAG-Modell festgelegt.

## Frontend

## `frontend/src/App.jsx`

Groesste UI-Datei und Hauptcontainer der Anwendung.

Wichtige UI-Bausteine:

- `LoginView`: Login-Maske
- `SessionList`: Liste vorhandener Gespraeche
- `OwnerControls`: Modell- und Moduswahl fuer den Owner
- `OwnerUserPanel`: User-Verwaltung
- `OwnerKnowledgePanel`: Upload, Reindexing und Reset
- `MessageItem`: Darstellung einzelner Nachrichten
- `App`: zentrale State- und Event-Orchestrierung

Wichtige Zustandsbereiche:

- Authentifizierung und Profil
- Sessions und Nachrichten
- Dokumente und Indexstatus
- Modellkatalog und aktive Auswahl
- Lade- und Fehlermeldungen

Wichtige Konzepte:

- Die UI trennt Owner- und Arbeitgeber-Ansicht deutlich.
- `loadWorkspace()` laedt mehrere API-Bereiche parallel.
- `handleSend()` verwendet optimistisches Rendering fuer schnelle Reaktion.

## `frontend/src/api.js`

Kleine API-Schicht fuer alle Browser-Requests.

Wichtige Konzepte:

- ein gemeinsamer `request()`-Wrapper
- automatische JSON-Verarbeitung
- Session-Cookies werden immer mitgesendet
- HTTP-Fehler werden in JavaScript-Errors mit Statuscode umgesetzt

## `frontend/src/main.jsx` und `frontend/src/styles.css`

- `main.jsx` mountet React in den DOM.
- `styles.css` enthaelt die gesamte visuelle Gestaltung inklusive responsivem
  Layout, Owner-/Arbeitgeber-Varianten und Komponentenstilen.

## API-Ueberblick

Wichtige Endpunkte:

- `GET /api/health`
- `POST /api/auth/login`
- `POST /api/auth/logout`
- `GET /api/auth/me`
- `GET /api/sessions`
- `POST /api/sessions`
- `GET /api/sessions/<id>`
- `GET /api/sessions/<id>/messages`
- `DELETE /api/sessions/<id>`
- `POST /api/chat`
- `GET /api/models`
- `GET /api/documents`
- `POST /api/admin/reindex`
- `POST /api/admin/reset-embeddings`
- `POST /api/admin/reset-rag`
- `POST /api/admin/documents/upload`
- `GET /api/admin/users`
- `POST /api/admin/users`

## Wichtige technische Konzepte

## 1. RAG

RAG steht hier fuer "Retrieval-Augmented Generation". Das Modell antwortet
nicht nur frei, sondern bekommt zuvor passende Dokumentausschnitte aus der
Wissensbasis als Kontext.

## 2. Hybrides Retrieval

Das Projekt kombiniert:

- semantische Embedding-Suche
- klassische Full-Text-Suche
- strukturierte Suche ueber tabellarische Daten

Dadurch steigen Trefferqualitaet und Robustheit bei sehr unterschiedlichen
Fragetypen.

## 3. OCR-Fallback

Falls ein PDF keinen echten Text enthaelt oder ein Bild hochgeladen wird, nutzt
die Anwendung OCR ueber das Vision-Modell. So koennen auch gescannte Unterlagen
Teil der Wissensbasis werden.

## 4. Rollenmodell

- `owner`: volle Kontrolle ueber System, Uploads, Modelle und User
- `employer`: lesender, kuratierter Zugriff auf dokumentgestuetzte Antworten

Dieses Rollenmodell ist einfach, aber fuer den Einsatzzweck passend.

## 5. Persistenzmodell

PostgreSQL speichert:

- Chat-Sessions und Nachrichten
- Dokument-Metadaten
- strukturierte Tabellenzeilen
- Anwendungszustand
- Embeddings via `pgvector`

Damit bleibt die gesamte Wissensbasis an einem Ort.

## Deployment und Betrieb

## `deploy.sh`

Das Deployment-Skript automatisiert:

- Systempakete und Node.js
- PostgreSQL und `pgvector`
- Virtualenv und Python-Abhaengigkeiten
- Passwort-Hashing fuer Bootstrap-Zugaenge
- Frontend-Build
- systemd-Service
- Nginx-Setup
- optionales Let's-Encrypt-Zertifikat

Besonders wichtig:

- Die Anwendung ist fuer einen einfachen Serverbetrieb ohne komplexe externe
  Orchestrierung ausgelegt.
- Secrets koennen sauber ueber `.env` und separate Secret-Dateien eingebunden
  werden.

## `deploy/systemd/flask_app.service`

Definiert den Gunicorn-Dienst und aktiviert mehrere sinnvolle Hardening-Optionen
wie `NoNewPrivileges`, `PrivateTmp` und `ProtectKernelTunables`.

## `deploy/nginx/*.conf`

Die Nginx-Konfiguration trennt:

- API- und Medien-Proxying zum Flask/Gunicorn-Backend
- statische Auslieferung des Frontends
- Sicherheitsheader
- HTTPS-Weiterleitung und TLS-Handling

## Dateirollen im Projekt

- `app.py`: API-Einstiegspunkt
- `src/config.py`: Konfiguration und Model-Factories
- `src/database.py`: ORM und Persistenz
- `src/ingestion.py`: Aufbau und Reset der Wissensbasis
- `src/tools.py`: Retrieval- und SQL-Tools
- `src/agent.py`: RAG-Logik und Prompting
- `src/chat.py`: Chat- und Session-Orchestrierung
- `src/auth.py`: Authentifizierung und Rollen
- `src/mammouth.py`: externer API-Client
- `src/model_catalog.py`: Modellkatalog
- `frontend/src/App.jsx`: Haupt-UI
- `frontend/src/api.js`: Browser-API-Layer
- `deploy.sh`: Server-Deployment

## Zusammenfassung

Der Code ist insgesamt klar in Schichten getrennt:

- API und Routing
- Fachlogik
- Persistenz
- Retrieval und Antwortgenerierung
- Frontend
- Deployment

Die wichtigsten technischen Ideen sind:

- dokumentgestuetzter Chat per RAG
- Kombination aus semantischer und klassischer Suche
- OCR fuer gescannte Unterlagen
- klare Trennung zwischen Owner- und Arbeitgeber-Modus

Fuer die weitere Wartung sind besonders `src/ingestion.py`, `src/tools.py`,
`src/agent.py`, `src/chat.py` und `frontend/src/App.jsx` die zentralen Dateien.
