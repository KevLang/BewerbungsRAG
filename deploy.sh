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
SECRETS_ENV_DIR="${SECRETS_ENV_DIR:-/etc/${APP_NAME}}"
SECRETS_ENV_FILE="${SECRETS_ENV_FILE:-${SECRETS_ENV_DIR}/${SYSTEMD_SERVICE_NAME}.secrets}"
NGINX_SITE_NAME="${NGINX_SITE_NAME:-$DOMAIN}"
NGINX_SITE_PATH="/etc/nginx/sites-available/${NGINX_SITE_NAME}"
NGINX_SITE_LINK="/etc/nginx/sites-enabled/${NGINX_SITE_NAME}"
NGINX_TEMPLATE="$APP_DIR/deploy/nginx/gleit.ai.conf"
NGINX_BOOTSTRAP_TEMPLATE="$APP_DIR/deploy/nginx/gleit.ai.bootstrap.conf"
BOOTSTRAP_DIR="/var/lib/${APP_NAME}"
BOOTSTRAP_MARKER="${BOOTSTRAP_DIR}/bootstrap_complete"
SECRETS_OUTPUT_PATH="${SECRETS_OUTPUT_PATH:-/root/${APP_NAME}-bootstrap-secrets.txt}"
DB_NAME="${DB_NAME:-gleit_db}"
DB_USER="${DB_USER:-gleit_user}"
DB_PASSWORD="${DB_PASSWORD:-}"
DB_HOST="${DB_HOST:-localhost}"
DB_PORT="${DB_PORT:-5432}"
POSTGRES_SUPERUSER="${POSTGRES_SUPERUSER:-postgres}"
GUNICORN_WORKERS="${GUNICORN_WORKERS:-3}"
GUNICORN_BIND="${GUNICORN_BIND:-127.0.0.1:8000}"
GUNICORN_TIMEOUT_SECONDS="${GUNICORN_TIMEOUT_SECONDS:-180}"
PGVECTOR_VERSION="${PGVECTOR_VERSION:-v0.8.0}"
LETSENCRYPT_EMAIL="${LETSENCRYPT_EMAIL:-}"
ALLOW_INSECURE_HTTP="${ALLOW_INSECURE_HTTP:-0}"
TLS_CERT_PATH="${TLS_CERT_PATH:-/etc/letsencrypt/live/${DOMAIN}/fullchain.pem}"
TLS_KEY_PATH="${TLS_KEY_PATH:-/etc/letsencrypt/live/${DOMAIN}/privkey.pem}"
AUTH_USERNAME_INPUT="${AUTH_USERNAME:-owner}"
AUTH_PASSWORD_INPUT="${AUTH_PASSWORD:-}"
AUTH_PASSWORD_HASH_INPUT="${AUTH_PASSWORD_HASH:-}"
EMPLOYER_USERNAME_INPUT="${EMPLOYER_USERNAME:-arbeitgeber}"
EMPLOYER_PASSWORD_INPUT="${EMPLOYER_PASSWORD:-}"
EMPLOYER_PASSWORD_HASH_INPUT="${EMPLOYER_PASSWORD_HASH:-}"
MAMMOUTH_API_KEY_INPUT="${MAMMOUTH_API_KEY:-}"
DEFAULT_OWNER="$(stat -c '%U' "$APP_DIR" 2>/dev/null || printf 'root')"
APP_USER="${APP_USER:-${SUDO_USER:-$DEFAULT_OWNER}}"
APP_GROUP="${APP_GROUP:-$(id -gn "$APP_USER")}"
FIRST_RUN=0
SECRETS_GENERATED=0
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

generate_secret() {
    local length="$1"
    python3 -c 'import secrets, string, sys; alphabet = string.ascii_letters + string.digits; print("".join(secrets.choice(alphabet) for _ in range(int(sys.argv[1]))))' "$length"
}

is_placeholder_secret() {
    local value="${1:-}"
    case "$value" in
        "" | "change-this-in-production" | "change-this-password" | "change-this-employer-password" | "change-me-db-password" | "rag_password")
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

persist_generated_secret() {
    local label="$1"
    local value="$2"

    install -d -m 700 "$(dirname "$SECRETS_OUTPUT_PATH")"
    touch "$SECRETS_OUTPUT_PATH"
    chmod 600 "$SECRETS_OUTPUT_PATH"
    printf '%s=%s\n' "$label" "$value" >>"$SECRETS_OUTPUT_PATH"
    SECRETS_GENERATED=1
}

run_as_app_user() {
    local command="$1"
    sudo -u "$APP_USER" -H bash -lc "$command"
}

escape_sed() {
    printf '%s' "$1" | sed -e 's/[\/&|]/\\&/g'
}

escape_sql_literal() {
    printf '%s' "${1//\'/\'\'}"
}

upsert_env_file() {
    local file_path="$1"
    local key="$2"
    local value="$3"
    local escaped
    escaped="$(escape_sed "$value")"

    if [[ ! -f "$file_path" ]]; then
        touch "$file_path"
    fi

    if grep -qE "^${key}=" "$file_path"; then
        sed -i "s|^${key}=.*|${key}=${escaped}|" "$file_path"
    else
        printf '%s=%s\n' "$key" "$value" >>"$file_path"
    fi
}

upsert_env() {
    upsert_env_file "$ENV_FILE" "$1" "$2"
}

read_env_value_from_file() {
    local file_path="$1"
    local key="$2"

    if [[ ! -f "$file_path" ]]; then
        return 0
    fi

    grep -E "^${key}=" "$file_path" | tail -n 1 | cut -d= -f2- | tr -d '\r' || true
}

read_env_value() {
    read_env_value_from_file "$ENV_FILE" "$1"
}

load_existing_runtime_settings() {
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

    if [[ "$AUTH_USERNAME_INPUT" == "owner" ]]; then
        current="$(read_env_value "AUTH_USERNAME")"
        [[ -n "$current" ]] && AUTH_USERNAME_INPUT="$current"
    fi

    if [[ -z "$AUTH_PASSWORD_INPUT" ]]; then
        current="$(read_env_value "AUTH_PASSWORD")"
        [[ -n "$current" ]] && AUTH_PASSWORD_INPUT="$current"
    fi

    if [[ -z "$AUTH_PASSWORD_HASH_INPUT" ]]; then
        current="$(read_env_value "AUTH_PASSWORD_HASH")"
        [[ -n "$current" ]] && AUTH_PASSWORD_HASH_INPUT="$current"
    fi

    if [[ "$EMPLOYER_USERNAME_INPUT" == "arbeitgeber" ]]; then
        current="$(read_env_value "EMPLOYER_USERNAME")"
        [[ -n "$current" ]] && EMPLOYER_USERNAME_INPUT="$current"
    fi

    if [[ -z "$EMPLOYER_PASSWORD_INPUT" ]]; then
        current="$(read_env_value "EMPLOYER_PASSWORD")"
        [[ -n "$current" ]] && EMPLOYER_PASSWORD_INPUT="$current"
    fi

    if [[ -z "$EMPLOYER_PASSWORD_HASH_INPUT" ]]; then
        current="$(read_env_value "EMPLOYER_PASSWORD_HASH")"
        [[ -n "$current" ]] && EMPLOYER_PASSWORD_HASH_INPUT="$current"
    fi

    current="$(read_env_value "GUNICORN_TIMEOUT_SECONDS")"
    [[ -n "$current" ]] && GUNICORN_TIMEOUT_SECONDS="$current"
}

ensure_db_password() {
    if is_placeholder_secret "$DB_PASSWORD"; then
        DB_PASSWORD="$(generate_secret 32)"
        persist_generated_secret "DB_PASSWORD" "$DB_PASSWORD"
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
        certbot \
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

prepare_secrets_env_file() {
    install -d -m 755 "$SECRETS_ENV_DIR"
    touch "$SECRETS_ENV_FILE"
    chmod 600 "$SECRETS_ENV_FILE"
    chown root:root "$SECRETS_ENV_FILE"

    if [[ -n "$MAMMOUTH_API_KEY_INPUT" ]]; then
        upsert_env_file "$SECRETS_ENV_FILE" "MAMMOUTH_API_KEY" "$MAMMOUTH_API_KEY_INPUT"
    fi
}

ensure_env_password() {
    local username_key="$1"
    local password_key="$2"
    local hash_key="$3"
    local label="$4"
    local current_username
    local current_password
    local current_hash
    local generated

    current_username="$(read_env_value "$username_key")"
    current_password="$(read_env_value "$password_key")"
    current_hash="$(read_env_value "$hash_key")"

    if [[ -z "$current_username" || -n "$current_hash" ]]; then
        return
    fi

    if ! is_placeholder_secret "$current_password"; then
        return
    fi

    generated="$(generate_secret 24)"
    upsert_env "$password_key" "$generated"
    persist_generated_secret "$label" "$generated"
}

prepare_env_file() {
    local generated_secret
    local public_scheme="https"
    local session_cookie_secure="true"

    if [[ ! -f "$ENV_FILE" ]]; then
        if [[ -f "$ENV_TEMPLATE" ]]; then
            cp "$ENV_TEMPLATE" "$ENV_FILE"
        else
            touch "$ENV_FILE"
        fi
    fi

    chown "$APP_USER:$APP_GROUP" "$ENV_FILE"
    chmod 640 "$ENV_FILE"

    if [[ "$ALLOW_INSECURE_HTTP" == "1" ]]; then
        public_scheme="http"
        session_cookie_secure="false"
    fi

    if is_placeholder_secret "$(read_env_value "SECRET_KEY")"; then
        generated_secret="$(generate_secret 64)"
        upsert_env "SECRET_KEY" "$generated_secret"
    fi

    upsert_env "DB_USER" "$DB_USER"
    upsert_env "DB_PASSWORD" "$DB_PASSWORD"
    upsert_env "DB_NAME" "$DB_NAME"
    upsert_env "DATABASE_URL" "postgresql+psycopg://${DB_USER}:${DB_PASSWORD}@${DB_HOST}:${DB_PORT}/${DB_NAME}"
    upsert_env "DATA_DIR" "$APP_DIR/data"
    upsert_env "FRONTEND_DIST" "$WEB_ROOT"
    upsert_env "SESSION_COOKIE_SECURE" "$session_cookie_secure"
    upsert_env "CORS_ORIGINS" "${public_scheme}://${DOMAIN},${public_scheme}://www.${DOMAIN}"
    upsert_env "AUTO_REINDEX_ON_STARTUP" "false"
    upsert_env "GUNICORN_TIMEOUT_SECONDS" "$GUNICORN_TIMEOUT_SECONDS"
    upsert_env "AUTH_USERNAME" "$AUTH_USERNAME_INPUT"
    upsert_env "EMPLOYER_USERNAME" "$EMPLOYER_USERNAME_INPUT"

    if [[ -n "$AUTH_PASSWORD_HASH_INPUT" ]]; then
        upsert_env "AUTH_PASSWORD_HASH" "$AUTH_PASSWORD_HASH_INPUT"
        upsert_env "AUTH_PASSWORD" ""
    elif [[ -n "$AUTH_PASSWORD_INPUT" ]]; then
        upsert_env "AUTH_PASSWORD" "$AUTH_PASSWORD_INPUT"
        upsert_env "AUTH_PASSWORD_HASH" ""
    fi

    if [[ -n "$EMPLOYER_PASSWORD_HASH_INPUT" ]]; then
        upsert_env "EMPLOYER_PASSWORD_HASH" "$EMPLOYER_PASSWORD_HASH_INPUT"
        upsert_env "EMPLOYER_PASSWORD" ""
    elif [[ -n "$EMPLOYER_PASSWORD_INPUT" ]]; then
        upsert_env "EMPLOYER_PASSWORD" "$EMPLOYER_PASSWORD_INPUT"
        upsert_env "EMPLOYER_PASSWORD_HASH" ""
    fi

    ensure_env_password "AUTH_USERNAME" "AUTH_PASSWORD" "AUTH_PASSWORD_HASH" "AUTH_PASSWORD"
    ensure_env_password "EMPLOYER_USERNAME" "EMPLOYER_PASSWORD" "EMPLOYER_PASSWORD_HASH" "EMPLOYER_PASSWORD"
}

setup_python() {
    log "Richte Python-Virtualenv und Backend-Abhaengigkeiten ein."
    run_as_app_user "cd '$APP_DIR' && python3 -m venv '$VENV_DIR'"
    run_as_app_user "cd '$APP_DIR' && '$VENV_DIR/bin/pip' install --upgrade pip setuptools wheel"
    run_as_app_user "cd '$APP_DIR' && '$VENV_DIR/bin/pip' install flask gunicorn psycopg2-binary"
    run_as_app_user "cd '$APP_DIR' && '$VENV_DIR/bin/pip' install -r '$APP_DIR/requirements.txt'"
}

hash_password() {
    local raw_password="$1"
    RAW_PASSWORD="$raw_password" "$VENV_DIR/bin/python" -c 'import os; from werkzeug.security import generate_password_hash; print(generate_password_hash(os.environ["RAW_PASSWORD"]))'
}

hash_configured_passwords() {
    local current_password
    local current_hash

    current_hash="$(read_env_value "AUTH_PASSWORD_HASH")"
    current_password="$(read_env_value "AUTH_PASSWORD")"
    if [[ -z "$current_hash" && -n "$current_password" ]]; then
        upsert_env "AUTH_PASSWORD_HASH" "$(hash_password "$current_password")"
        upsert_env "AUTH_PASSWORD" ""
    fi

    current_hash="$(read_env_value "EMPLOYER_PASSWORD_HASH")"
    current_password="$(read_env_value "EMPLOYER_PASSWORD")"
    if [[ -z "$current_hash" && -n "$current_password" ]]; then
        upsert_env "EMPLOYER_PASSWORD_HASH" "$(hash_password "$current_password")"
        upsert_env "EMPLOYER_PASSWORD" ""
    fi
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
        -e "s|__SECRETS_ENV_FILE__|$(escape_sed "$SECRETS_ENV_FILE")|g" \
        -e "s|__GUNICORN_WORKERS__|$(escape_sed "$GUNICORN_WORKERS")|g" \
        -e "s|__GUNICORN_BIND__|$(escape_sed "$GUNICORN_BIND")|g" \
        -e "s|__GUNICORN_TIMEOUT_SECONDS__|$(escape_sed "$GUNICORN_TIMEOUT_SECONDS")|g" \
        -e "s|__WEB_ROOT__|$(escape_sed "$WEB_ROOT")|g" \
        -e "s|__DOMAIN__|$(escape_sed "$DOMAIN")|g" \
        -e "s|__TLS_CERT_PATH__|$(escape_sed "$TLS_CERT_PATH")|g" \
        -e "s|__TLS_KEY_PATH__|$(escape_sed "$TLS_KEY_PATH")|g" \
        "$template_path" >"$tmp_file"

    install -m 644 "$tmp_file" "$target_path"
    rm -f "$tmp_file"
}

tls_certificate_available() {
    [[ -f "$TLS_CERT_PATH" && -f "$TLS_KEY_PATH" ]]
}

install_nginx_bootstrap_site() {
    log "Installiere temporare Nginx-Bootstrap-Site fuer die ACME-Challenge."
    render_template "$NGINX_BOOTSTRAP_TEMPLATE" "$NGINX_SITE_PATH"
    ln -sfn "$NGINX_SITE_PATH" "$NGINX_SITE_LINK"
    rm -f /etc/nginx/sites-enabled/default
    nginx -t
    systemctl enable --now nginx
    systemctl reload nginx
}

ensure_tls_certificate() {
    if tls_certificate_available; then
        log "TLS-Zertifikat ist bereits vorhanden."
        return
    fi

    if [[ "$ALLOW_INSECURE_HTTP" == "1" ]]; then
        log "Insecure HTTP wurde explizit erlaubt. TLS wird uebersprungen."
        return
    fi

    if [[ -z "$LETSENCRYPT_EMAIL" ]]; then
        printf '[deploy] TLS-Zertifikat fehlt. Setze LETSENCRYPT_EMAIL oder ALLOW_INSECURE_HTTP=1.\n' >&2
        exit 1
    fi

    install_nginx_bootstrap_site
    log "Fordere Let's-Encrypt-Zertifikat fuer $DOMAIN an."
    certbot certonly \
        --webroot \
        -w "$WEB_ROOT" \
        -d "$DOMAIN" \
        -d "www.${DOMAIN}" \
        --non-interactive \
        --agree-tos \
        --keep-until-expiring \
        -m "$LETSENCRYPT_EMAIL"

    tls_certificate_available || {
        printf '[deploy] Zertifikat wurde nicht unter %s und %s gefunden.\n' "$TLS_CERT_PATH" "$TLS_KEY_PATH" >&2
        exit 1
    }
}

renew_tls_certificate() {
    if command -v certbot >/dev/null 2>&1 && tls_certificate_available; then
        certbot renew --quiet || true
    fi
}

install_systemd_service() {
    log "Installiere systemd-Service ${SYSTEMD_SERVICE_NAME}."
    render_template "$SYSTEMD_TEMPLATE" "$SYSTEMD_SERVICE_PATH"
    systemctl daemon-reload
    systemctl enable --now "$SYSTEMD_SERVICE_NAME"
}

install_nginx_site() {
    if tls_certificate_available; then
        log "Installiere Nginx-Site fuer $DOMAIN mit HTTPS."
        render_template "$NGINX_TEMPLATE" "$NGINX_SITE_PATH"
    else
        log "Installiere Nginx-Site fuer $DOMAIN ohne HTTPS."
        render_template "$NGINX_BOOTSTRAP_TEMPLATE" "$NGINX_SITE_PATH"
    fi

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

verify_runtime() {
    systemctl is-active --quiet "$SYSTEMD_SERVICE_NAME"
    systemctl is-active --quiet nginx

    log "Pruefe Gunicorn-Healthcheck."
    curl --fail --silent --show-error http://127.0.0.1:8000/api/health >/dev/null

    log "Pruefe Reverse Proxy auf localhost."
    curl --fail --silent --show-error -H "Host: ${DOMAIN}" http://127.0.0.1/ >/dev/null

    if tls_certificate_available; then
        log "Pruefe HTTPS-Endpunkt mit SNI."
        curl --fail --silent --show-error --resolve "${DOMAIN}:443:127.0.0.1" "https://${DOMAIN}/" >/dev/null
    fi
}

post_deploy_notice() {
    if [[ -z "$(read_env_value_from_file "$SECRETS_ENV_FILE" "MAMMOUTH_API_KEY")" ]]; then
        log "Hinweis: MAMMOUTH_API_KEY ist nicht gesetzt. Lege ihn in $SECRETS_ENV_FILE ab und starte flask_app neu."
    fi

    if [[ "$SECRETS_GENERATED" -eq 1 ]]; then
        log "Generierte Initial-Credentials wurden in $SECRETS_OUTPUT_PATH gespeichert."
    fi
}

main() {
    require_file "$APP_DIR/requirements.txt"
    require_file "$FRONTEND_DIR/package.json"
    require_file "$NGINX_TEMPLATE"
    require_file "$NGINX_BOOTSTRAP_TEMPLATE"
    require_file "$SYSTEMD_TEMPLATE"
    load_existing_runtime_settings

    if [[ "$FIRST_RUN" -eq 1 ]]; then
        ensure_system_packages
        install_node_lts
        install_pgvector
    else
        log "Update-Lauf erkannt: System-Bootstrap wird uebersprungen."
        renew_tls_certificate
    fi

    ensure_postgres_running
    configure_postgres
    sync_repository
    prepare_directories
    prepare_env_file
    prepare_secrets_env_file
    setup_python
    hash_configured_passwords
    build_frontend
    ensure_tls_certificate
    install_systemd_service
    install_nginx_site
    restart_services
    verify_runtime
    touch "$BOOTSTRAP_MARKER"
    post_deploy_notice
    log "Deployment abgeschlossen."
}

main "$@"
