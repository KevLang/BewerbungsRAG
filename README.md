# Bewerbungs-RAG

Native On-Premise-Variante fuer Ubuntu 24.04 mit React-Frontend, Flask/Gunicorn, PostgreSQL plus `pgvector` und Nginx als Reverse Proxy.

## Architektur

- Frontend: React + Vite
- Backend: Flask API hinter Gunicorn
- Datenbank: PostgreSQL + `pgvector`
- Reverse Proxy: Nginx mit HTTPS-Terminierung
- Deployment: zentrales Bash-Skript `deploy.sh`

## Server-Deployment

Voraussetzungen:

- Ubuntu 24.04 LTS
- DNS fuer `gleit.ai` und `www.gleit.ai` zeigt bereits auf den Server
- Git-Checkout des Repos auf dem Zielserver

Empfohlener Aufruf:

```bash
sudo DOMAIN=gleit.ai LETSENCRYPT_EMAIL=admin@gleit.ai AUTH_PASSWORD='set-a-strong-owner-password' EMPLOYER_PASSWORD='set-a-strong-employer-password' DB_PASSWORD='set-a-strong-db-password' ./deploy.sh
```

Das Skript erledigt:

- Systempakete, Node.js LTS, PostgreSQL und `pgvector`
- Python-Virtualenv und Backend-Abhaengigkeiten
- React-Build nach `/var/www/gleit_site`
- systemd-Service fuer Gunicorn
- Nginx-Konfiguration mit HTTP-zu-HTTPS-Redirect
- optionales Let's-Encrypt-Zertifikat per Webroot-Challenge

## Lokale Entwicklung

```powershell
Copy-Item .env.example .env
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd frontend
npm install
npm run dev
```

Backend lokal:

```powershell
python app.py
```

## Sicherheitshinweise

- `.env` und echte Dokumente aus `data/` gehoeren nicht ins Git-Repository.
- Fuer Internet-Deployment sollte HTTPS verpflichtend sein.
- Der Owner-Account sollte mit starkem individuellem Passwort oder Passwort-Hash betrieben werden.
- Reindexing ist fuer Produktion standardmaessig nicht mehr an jeden Service-Start gekoppelt.
