#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

if [[ ${EUID} -ne 0 ]]; then
    exec sudo -E bash "$0" "$@"
fi

APP_NAME="gleit"
DOMAIN="${DOMAIN:-gleit.ai}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${APP_DIR:-$SCRIPT_DIR}"
FRONTEND_DIR="$APP_DIR/frontend"
VENV_DIR="$APP_DIR/.venv"
WEB_ROOT="${WEB_ROOT:-/var/www/gleit_site}"
ENV_FILE="$APP_DIR/.env"
ENV_TEMPLATE="$APP_DIR/.env.example"
SYSTEMD_SERVICE_NAME="${SYSTEMD_SERVICE_NAME:-flask_app}"
SYSTEMD_SERVICE_PATH="/etc/systemd/system/${SYSTEMD_SERVICE_NAME}.service"
SYSTEMD_TEMPLATE="$APP_DIR/deploy/systemd/flask_app.service"
NGINX_SITE_NAME="${NGINX_SITE_NAME:-$DOMAIN}"
NGINX_SITE_PATH="/etc/nginx/sites-available/${NGINX_SITE_NAME}"
NGINX_SITE_LINK="/etc/nginx/sites-enabled/${NGINX_SITE_NAME}"
NGINX_TEMPLATE="$APP_DIR/deploy/nginx/gleit.ai.conf"
BOOTSTRAP_DIR="/var/lib/${APP_NAME}"
BOOTSTRAP_MARKER="${BOOTSTRAP_DIR}/bootstrap_complete"
DB_NAME="${DB_NAME:-gleit_db}"
DB_USER="${DB_USER:-gleit_user}"
DB_PASSWORD="${DB_PASSWORD:-}"
DB_HOST="${DB_HOST:-localhost}"
DB_PORT="${DB_PORT:-5432}"
POSTGRES_SUPERUSER="${POSTGRES_SUPERUSER:-postgres}"
GUNICORN_WORKERS="${GUNICORN_WORKERS:-3}"
GUNICORN_BIND="${GUNICORN_BIND:-127.0.0.1:8000}"
PGVECTOR_VERSION="${PGVECTOR_VERSION:-v0.8.0}"
DEFAULT_OWNER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || printf 'root')"
APP_USER="${APP_USER:-${SUDO_USER:-$DEFAULT_OWNER}}"
APP_GROUP="${APP_GROUP:-$(id -gn "$APP_USER")}"
FIRST_RUN=0
export DEBIAN_FRONTEND=noninteractive

if [[ ! -f "$BOOTSTRAP_MARKER" ]]; then
    FIRST_RUN=1
fi

log() {
    printf '[deploy] %s\n' "$*"
}

fail() {
    printf '[deploy] Fehler in Zeile %s.\n' "$1" >&2
}

trap 'fail "$LINENO"' ERR

require_file() {
    local path="$1"
    [[ -f "$path" ]] || {
        printf '[deploy] Datei fehlt: %s\n' "$path" >&2
        exit 1
    }
}

validate_identifier() {
    local value="$1"
    local label="$2"
    [[ "$value" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || {
        printf '[deploy] Ungueltiger SQL-Identifier fuer %s: %s\n' "$label" "$value" >&2
        exit 1
    }
}

ensure_db_password() {
    if [[ -z "$DB_PASSWORD" ]]; then
        DB_PASSWORD="$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 32)"
    fi
}

run_as_app_user() {
    local command="$1"
    sudo -u "$APP_USER" -H bash -lc "$command"
}

escape_sed() {
    printf '%s' "$1" | sed -e 's/[\/&]/\\&/g'
}

escape_sql_literal() {
    printf '%s' "${1//\'/\'\'}"
}

upsert_env() {
    local key="$1"
    local value="$2"
    local escaped
    escaped="$(escape_sed "$value")"

    if grep -qE "^${key}=" "$ENV_FILE"; then
        sed -i "s|^${key}=.*|${key}=${escaped}|" "$ENV_FILE"
    else
        printf '%s=%s\n' "$key" "$value" >>"$ENV_FILE"
    fi
}

read_env_value() {
    local key="$1"

    if [[ ! -f "$ENV_FILE" ]]; then
        return 0
    fi

    grep -E "^${key}=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- || true
}

load_existing_db_settings() {
    local current

    if [[ ! -f "$ENV_FILE" ]]; then
        return
    fi

    if [[ "$DB_NAME" == "gleit_db" ]]; then
        current="$(read_env_value "DB_NAME")"
        [[ -n "$current" ]] && DB_NAME="$current"
    fi

    if [[ "$DB_USER" == "gleit_user" ]]; then
        current="$(read_env_value "DB_USER")"
        [[ -n "$current" ]] && DB_USER="$current"
    fi

    if [[ -z "$DB_PASSWORD" ]]; then
        current="$(read_env_value "DB_PASSWORD")"
        [[ -n "$current" ]] && DB_PASSWORD="$current"
    fi
}

ensure_system_packages() {
    log "Aktualisiere Ubuntu und installiere Systempakete."
    apt-get update -y
    apt-get upgrade -y
    apt-get install -y \
        nginx \
        python3-pip \
        python3-venv \
        postgresql \
        postgresql-contrib \
        postgresql-server-dev-all \
        git \
        build-essential \
        curl \
        ca-certificates \
        libpq-dev \
        rsync
}

install_node_lts() {
    if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
        log "Node.js ist bereits installiert."
        return
    fi

    log "Installiere Node.js LTS."
    curl -fsSL https://deb.nodesource.com/setup_lts.x | bash -
    apt-get install -y nodejs
}

ensure_postgres_running() {
    systemctl enable --now postgresql
}

install_pgvector() {
    local pg_major
    local control_file
    local src_dir

    pg_major="$(psql -V | awk '{print $3}' | cut -d. -f1)"
    control_file="/usr/share/postgresql/${pg_major}/extension/vector.control"
    src_dir="/usr/local/src/pgvector"

    if [[ -f "$control_file" ]]; then
        log "pgvector ist bereits installiert."
        return
    fi

    log "Kompiliere pgvector."
    rm -rf "$src_dir"
    if ! git clone --branch "$PGVECTOR_VERSION" --depth 1 https://github.com/pgvector/pgvector.git "$src_dir"; then
        git clone --depth 1 https://github.com/pgvector/pgvector.git "$src_dir"
    fi
    make -C "$src_dir"
    make -C "$src_dir" install
}

configure_postgres() {
    local db_password_sql

    validate_identifier "$DB_NAME" "DB_NAME"
    validate_identifier "$DB_USER" "DB_USER"
    ensure_db_password
    db_password_sql="$(escape_sql_literal "$DB_PASSWORD")"

    log "Lege PostgreSQL-Rolle, Datenbank und Extension an."
    sudo -u "$POSTGRES_SUPERUSER" psql -v ON_ERROR_STOP=1 <<SQL
DO \$\$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '${DB_USER}') THEN
        CREATE ROLE ${DB_USER} LOGIN PASSWORD '${db_password_sql}';
    ELSE
        ALTER ROLE ${DB_USER} WITH LOGIN PASSWORD '${db_password_sql}';
    END IF;
END
\$\$;
SELECT 'CREATE DATABASE ${DB_NAME} OWNER ${DB_USER}'
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '${DB_NAME}') \gexec
ALTER DATABASE ${DB_NAME} OWNER TO ${DB_USER};
GRANT ALL PRIVILEGES ON DATABASE ${DB_NAME} TO ${DB_USER};
SQL

    sudo -u "$POSTGRES_SUPERUSER" psql -d "$DB_NAME" -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS vector;'
}

sync_repository() {
    if [[ "$FIRST_RUN" -eq 1 ]]; then
        log "Erstlauf erkannt, ueberspringe git pull."
        return
    fi

    if [[ ! -d "$APP_DIR/.git" ]]; then
        log "Kein Git-Repository gefunden, ueberspringe git pull."
        return
    fi

    if ! git -C "$APP_DIR" rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
        log "Kein Git-Upstream konfiguriert, ueberspringe git pull."
        return
    fi

    log "Hole aktuellen Code via git pull."
    run_as_app_user "cd '$APP_DIR' && git pull --ff-only"
}

prepare_directories() {
    install -d -m 755 "$BOOTSTRAP_DIR"
    install -d -m 755 "$WEB_ROOT"
    install -d -m 755 "$APP_DIR/data"
    chown -R "$APP_USER:$APP_GROUP" "$APP_DIR/data"
}

prepare_env_file() {
    local generated_secret

    if [[ ! -f "$ENV_FILE" ]]; then
        if [[ -f "$ENV_TEMPLATE" ]]; then
            cp "$ENV_TEMPLATE" "$ENV_FILE"
        else
            touch "$ENV_FILE"
        fi
    fi

    chown "$APP_USER:$APP_GROUP" "$ENV_FILE"
    chmod 640 "$ENV_FILE"

    if ! grep -qE '^SECRET_KEY=' "$ENV_FILE" || grep -q '^SECRET_KEY=change-this-in-production$' "$ENV_FILE"; then
        generated_secret="$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 64)"
        upsert_env "SECRET_KEY" "$generated_secret"
    fi

    upsert_env "DB_USER" "$DB_USER"
    upsert_env "DB_PASSWORD" "$DB_PASSWORD"
    upsert_env "DB_NAME" "$DB_NAME"
    upsert_env "DATABASE_URL" "postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@${DB_HOST}:${DB_PORT}/${DB_NAME}"
    upsert_env "DATA_DIR" "$APP_DIR/data"
    upsert_env "FRONTEND_DIST" "$WEB_ROOT"
    upsert_env "SESSION_COOKIE_SECURE" "true"
    upsert_env "CORS_ORIGINS" "https://${DOMAIN},https://www.${DOMAIN}"
}

setup_python() {
    log "Richte Python-Virtualenv und Backend-Abhaengigkeiten ein."
    run_as_app_user "cd '$APP_DIR' && python3 -m venv '$VENV_DIR'"
    run_as_app_user "cd '$APP_DIR' && '$VENV_DIR/bin/pip' install --upgrade pip setuptools wheel"
    run_as_app_user "cd '$APP_DIR' && '$VENV_DIR/bin/pip' install flask gunicorn psycopg2-binary"
    run_as_app_user "cd '$APP_DIR' && '$VENV_DIR/bin/pip' install -r '$APP_DIR/requirements.txt'"
}

build_frontend() {
    log "Installiere Frontend-Abhaengigkeiten und baue React."
    run_as_app_user "cd '$FRONTEND_DIR' && npm install"
    run_as_app_user "cd '$FRONTEND_DIR' && npm run build"

    log "Deploye Frontend nach $WEB_ROOT."
    rsync -a --delete "$FRONTEND_DIR/dist/" "$WEB_ROOT/"
    chown -R root:root "$WEB_ROOT"
    find "$WEB_ROOT" -type d -exec chmod 755 {} \;
    find "$WEB_ROOT" -type f -exec chmod 644 {} \;
}

render_template() {
    local template_path="$1"
    local target_path="$2"
    local tmp_file

    require_file "$template_path"
    tmp_file="$(mktemp)"

    sed \
        -e "s|__APP_USER__|$(escape_sed "$APP_USER")|g" \
        -e "s|__APP_GROUP__|$(escape_sed "$APP_GROUP")|g" \
        -e "s|__APP_DIR__|$(escape_sed "$APP_DIR")|g" \
        -e "s|__VENV_DIR__|$(escape_sed "$VENV_DIR")|g" \
        -e "s|__ENV_FILE__|$(escape_sed "$ENV_FILE")|g" \
        -e "s|__GUNICORN_WORKERS__|$(escape_sed "$GUNICORN_WORKERS")|g" \
        -e "s|__GUNICORN_BIND__|$(escape_sed "$GUNICORN_BIND")|g" \
        -e "s|__WEB_ROOT__|$(escape_sed "$WEB_ROOT")|g" \
        -e "s|__DOMAIN__|$(escape_sed "$DOMAIN")|g" \
        "$template_path" >"$tmp_file"

    install -m 644 "$tmp_file" "$target_path"
    rm -f "$tmp_file"
}

install_systemd_service() {
    log "Installiere systemd-Service ${SYSTEMD_SERVICE_NAME}."
    render_template "$SYSTEMD_TEMPLATE" "$SYSTEMD_SERVICE_PATH"
    systemctl daemon-reload
    systemctl enable --now "$SYSTEMD_SERVICE_NAME"
}

install_nginx_site() {
    log "Installiere Nginx-Site fuer $DOMAIN."
    render_template "$NGINX_TEMPLATE" "$NGINX_SITE_PATH"
    ln -sfn "$NGINX_SITE_PATH" "$NGINX_SITE_LINK"
    rm -f /etc/nginx/sites-enabled/default
    nginx -t
    systemctl enable --now nginx
}

restart_services() {
    log "Starte Gunicorn-Service und Nginx neu."
    systemctl restart "$SYSTEMD_SERVICE_NAME"
    systemctl restart nginx
}

post_deploy_notice() {
    if grep -q '^MAMMOUTH_API_KEY=$' "$ENV_FILE"; then
        log "Hinweis: MAMMOUTH_API_KEY ist leer. Bitte vor Produktivbetrieb in $ENV_FILE setzen."
    fi
}

main() {
    require_file "$APP_DIR/requirements.txt"
    require_file "$FRONTEND_DIR/package.json"
    load_existing_db_settings

    if [[ "$FIRST_RUN" -eq 1 ]]; then
        ensure_system_packages
        install_node_lts
        ensure_postgres_running
        install_pgvector
        configure_postgres
    else
        log "Update-Lauf erkannt: System-Bootstrap wird uebersprungen."
    fi

    sync_repository
    prepare_directories
    prepare_env_file
    setup_python
    build_frontend
    install_systemd_service
    install_nginx_site
    restart_services
    touch "$BOOTSTRAP_MARKER"
    post_deploy_notice
    log "Deployment abgeschlossen."
}

main "$@"
