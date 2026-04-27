# Bewerbungs-RAG

Native On-Premise-Variante fuer Ubuntu 24.04 mit React-Frontend, Flask/Gunicorn, PostgreSQL plus `pgvector` und Nginx als Reverse Proxy.

## Architektur

- Frontend: React + Vite
- Backend: Flask API hinter Gunicorn
- Datenbank: PostgreSQL + `pgvector`
- Reverse Proxy: Nginx mit HTTPS-Terminierung
- Deployment: Git-basiertes Update mit Frontend-Build, `rsync`, `systemctl` und Nginx-Reload

## Deployment

### Projektdaten

- Projekt: `BewerbungsRAG`
- Lokales Repo: `C:\Users\Kev\VSProjects\BewerbungsRAG`
- Produktiver Branch: `deployment`
- Server-User: `deploy`
- Projektpfad auf dem Server: `/opt/gleit`
- Frontend-Build-Ordner auf dem Server: `/opt/gleit/frontend/dist`
- Produktiver Webroot: `/var/www/gleit_site`
- Backend-Service: `flask_app`
- Nginx liefert das Frontend aus `/var/www/gleit_site` aus und proxyt das Backend

### Angepasster Standardablauf

#### 1. Lokal committen und pushen

Im Repo-Root:

```bash
git add .
git commit -m "DEINE COMMIT MESSAGE"
git push
```

Optional pruefen:

```bash
git status
git log --oneline -1
```

#### 2. Auf den Server einloggen

Wenn nur `root` moeglich ist, zuerst als `root` anmelden und danach auf `deploy` wechseln:

```bash
ssh root@DEIN_SERVER
su - deploy
```

Wenn `deploy` direkt erlaubt ist:

```bash
ssh deploy@DEIN_SERVER
```

#### 3. Ins Projekt wechseln und auf dem produktiven Branch arbeiten

```bash
cd /opt/gleit
git checkout deployment
git pull --ff-only
```

#### 4. Backend-Abhaengigkeiten aktualisieren, wenn sich Python-Code oder `requirements.txt` geaendert haben

```bash
cd /opt/gleit
. .venv/bin/activate
pip install -r requirements.txt
deactivate
```

#### 5. Frontend-Abhaengigkeiten aktualisieren und Frontend neu bauen

```bash
cd /opt/gleit/frontend
npm install
npm run build
```

#### 6. Gebauten Frontend-Stand in den produktiven Webroot kopieren

```bash
sudo rsync -av --delete /opt/gleit/frontend/dist/ /var/www/gleit_site/
```

#### 7. Backend neu starten

```bash
sudo systemctl restart flask_app
```

#### 8. Nginx neu laden

```bash
sudo systemctl reload nginx
```

#### 9. Deployment pruefen

```bash
sudo systemctl status flask_app --no-pager
curl -s https://gleit.ai | grep -o 'index-[^"]*'
ls -lah /var/www/gleit_site/assets
```

#### 10. Im Browser testen

- Seite mit `Ctrl+F5` hart neu laden
- alternativ Inkognito-Fenster nutzen

### Wichtige Hinweise

- `git pull` allein reicht nicht. Nach Frontend-Aenderungen muss immer neu gebaut und nach `/var/www/gleit_site` kopiert werden.
- Nach Aenderungen an `requirements.txt` immer `pip install -r requirements.txt` in der Server-Virtualenv ausfuehren.
- Nach Aenderungen an `package.json` oder `package-lock.json` immer `npm install` vor `npm run build` ausfuehren.
- Fuer die neue Heizlast-Rolle muessen auf dem Server in `.env` bzw. der produktiven Secret-Datei auch `HEATLOAD_USERNAME` und `HEATLOAD_PASSWORD` oder `HEATLOAD_PASSWORD_HASH` gesetzt sein.
- Fuer Plananalyse und OCR muessen `MAMMOUTH_API_KEY` und `MAMMOUTH_VISION_MODEL` produktiv korrekt konfiguriert sein.
- Der produktive Frontend-Build liegt nicht direkt im Repo, sondern wird nach `/var/www/gleit_site` kopiert.
- Auf dem Server immer den Branch `deployment` verwenden.

### Schnellversion Server

```bash
cd /opt/gleit
git checkout deployment
git pull --ff-only
. .venv/bin/activate
pip install -r requirements.txt
deactivate
cd /opt/gleit/frontend
npm install
npm run build
sudo rsync -av --delete /opt/gleit/frontend/dist/ /var/www/gleit_site/
sudo systemctl restart flask_app
sudo systemctl reload nginx
```

## Lokaler Start

### Docker Compose

```powershell
docker compose up --build
```

Danach ist die App unter `http://localhost:5000` erreichbar.

Wenn bereits ein altes Postgres-Volume mit abweichenden Zugangsdaten existiert, muss das lokale DB-Volume einmal neu erzeugt werden:

```powershell
docker compose down -v
docker compose up --build
```

Das ist lokal sinnvoll, wenn Fehler wie `role does not exist` oder `password authentication failed` auftauchen.

Lokale Demo-Zugaenge:

- Owner: `owner` / `owner-demo-pass`
- Arbeitgeber: `arbeitgeber` / `arbeitgeber-demo-pass`
- Heizlastberechnung: `heizlast` / `heizlast-demo-pass`

Die Heizlast-Plananalyse benoetigt `MAMMOUTH_API_KEY`, weil PDF- und Bildplaene ueber das Vision-Modell ausgelesen werden. Ohne API-Key lassen sich die Oberflaeche, Rollen, manuelle Variablenpflege und der Rechenkern trotzdem lokal testen.

Wichtig fuer `.env`: Docker Compose interpretiert `$` in Werten. Wenn `SECRET_KEY` oder Passwoerter `$` enthalten, muessen diese in `.env` als `$$` geschrieben werden, sonst werden Teile davon als Variablenreferenz behandelt.

### Manuell

```powershell
Copy-Item .env.example .env
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd frontend
npm.cmd install
npm.cmd run dev
```

Backend parallel in einem zweiten Terminal starten:

```powershell
.venv\Scripts\Activate.ps1
python app.py
```

Danach:

- Frontend: `http://localhost:5173`
- Backend: `http://localhost:5000`

Falls du den produktionsnahen Frontend-Build lokal pruefen willst:

```powershell
cd frontend
npm.cmd run build
cd ..
python app.py
```

Dann liefert Flask das gebaute Frontend direkt aus `frontend/dist` aus.

Wenn PowerShell `npm` blockiert, nutze lokal:

```powershell
npm.cmd install
npm.cmd run dev
```

oder:

```powershell
cmd /c npm run build
```

## Sicherheitshinweise

- `.env` und echte Dokumente aus `data/` gehoeren nicht ins Git-Repository.
- Fuer Internet-Deployment sollte HTTPS verpflichtend sein.
- Der Owner-Account sollte mit starkem individuellem Passwort oder Passwort-Hash betrieben werden.
- Reindexing ist fuer Produktion standardmaessig nicht mehr an jeden Service-Start gekoppelt.
