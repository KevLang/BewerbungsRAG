from __future__ import annotations

"""Flask entrypoint for the Bewerbungs-RAG application.

The file wires together authentication, chat/session APIs, document
administration and static frontend delivery. Business logic lives in src/.
"""

from collections import deque
from functools import wraps
from pathlib import Path
from threading import Lock
from time import time

from flask import Flask, jsonify, request, send_file, send_from_directory, session
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.utils import secure_filename

from src.auth import AuthUser, authenticate, create_managed_user, get_user, list_managed_users, serialize_user
from src.chat import ask_question, create_session, delete_session, get_messages, get_session, list_sessions
from src.config import get_settings
from src.database import get_state, init_db, list_documents
from src.heizlast import analyze_plan, attach_rag_context, create_project as create_heatload_project
from src.heizlast import delete_project as delete_heatload_project
from src.heizlast import get_climate_data as get_heatload_climate_data
from src.heizlast import get_project as get_heatload_project
from src.heizlast import list_projects as list_heatload_projects
from src.heizlast import update_project as update_heatload_project
from src.ingestion import ensure_index_ready, reset_embedding_index, reset_rag_state, run_batch_ingestion
from src.model_catalog import list_models_for_user, resolve_model_for_user
from src.roles import EMPLOYER_ROLE, HEATLOAD_ROLE, OWNER_ROLE

settings = get_settings()
# Track failed logins in memory to slow down brute-force attempts without
# introducing extra database state for a small deployment.
FAILED_LOGIN_WINDOW_SECONDS = 15 * 60
FAILED_LOGIN_LIMIT = 8
FAILED_LOGIN_LOCKOUT_SECONDS = 15 * 60
FAILED_LOGIN_ATTEMPTS: dict[str, dict[str, float | deque[float]]] = {}
FAILED_LOGIN_LOCK = Lock()

app = Flask(
    __name__,
    static_folder=str(settings.frontend_dist),
    static_url_path="",
)
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1, x_host=1)
app.config["SECRET_KEY"] = settings.secret_key
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = settings.session_cookie_secure
app.config["MAX_CONTENT_LENGTH"] = settings.max_upload_bytes

if settings.cors_origins:
    CORS(app, supports_credentials=True, resources={r"/api/*": {"origins": settings.cors_origins}})

init_db()
if settings.auto_reindex_on_startup:
    # Optional startup convenience for local/dev setups. Production can keep
    # this disabled and trigger indexing explicitly after uploads.
    ensure_index_ready(force=False)


def _profile_image_path() -> Path | None:
    # Prefer profile-like filenames so employer views show the intended image,
    # but fall back to the first generic image if needed.
    candidates = []
    for pattern in ("*bewerbungsfoto*", "*profil*", "*portrait*", "*foto*"):
        candidates.extend(settings.data_dir.glob(pattern + ".png"))
        candidates.extend(settings.data_dir.glob(pattern + ".jpg"))
        candidates.extend(settings.data_dir.glob(pattern + ".jpeg"))
        candidates.extend(settings.data_dir.glob(pattern + ".webp"))
    if candidates:
        return sorted(candidates)[0]

    generic = []
    for suffix in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
        generic.extend(settings.data_dir.glob(suffix))
    return sorted(generic)[0] if generic else None


def _allowed_file(filename: str) -> bool:
    extension = Path(filename).suffix.lower().lstrip(".")
    return bool(extension and extension in settings.allowed_extensions)


def _current_user():
    return get_user(session.get("username"))


def _client_ip() -> str:
    forwarded_for = request.headers.get("X-Forwarded-For", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    return request.remote_addr or "unknown"


def _prune_failed_attempts(attempts: deque[float], now: float) -> None:
    while attempts and attempts[0] <= now - FAILED_LOGIN_WINDOW_SECONDS:
        attempts.popleft()


def _login_lockout_state(client_ip: str) -> tuple[bool, int]:
    now = time()
    with FAILED_LOGIN_LOCK:
        state = FAILED_LOGIN_ATTEMPTS.get(client_ip)
        if not state:
            return False, 0

        attempts = state["attempts"]
        assert isinstance(attempts, deque)
        _prune_failed_attempts(attempts, now)
        blocked_until = float(state.get("blocked_until", 0.0))
        if blocked_until > now:
            return True, int(blocked_until - now)

        if not attempts:
            # Drop empty buckets once the observation window has passed.
            FAILED_LOGIN_ATTEMPTS.pop(client_ip, None)
        else:
            state["blocked_until"] = 0.0
        return False, 0


def _record_failed_login(client_ip: str) -> None:
    now = time()
    with FAILED_LOGIN_LOCK:
        state = FAILED_LOGIN_ATTEMPTS.setdefault(client_ip, {"attempts": deque(), "blocked_until": 0.0})
        attempts = state["attempts"]
        assert isinstance(attempts, deque)
        _prune_failed_attempts(attempts, now)
        attempts.append(now)
        if len(attempts) >= FAILED_LOGIN_LIMIT:
            state["blocked_until"] = now + FAILED_LOGIN_LOCKOUT_SECONDS


def _clear_failed_logins(client_ip: str) -> None:
    with FAILED_LOGIN_LOCK:
        FAILED_LOGIN_ATTEMPTS.pop(client_ip, None)


def login_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        user = _current_user()
        if not user:
            return jsonify({"error": "Authentication required."}), 401
        return handler(user, *args, **kwargs)

    return wrapped


def owner_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        user = _current_user()
        if not user:
            return jsonify({"error": "Authentication required."}), 401
        if user.role != OWNER_ROLE:
            return jsonify({"error": "Owner access required."}), 403
        return handler(user, *args, **kwargs)

    return wrapped


def heizlast_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        user = _current_user()
        if not user:
            return jsonify({"error": "Authentication required."}), 401
        if user.role not in {OWNER_ROLE, HEATLOAD_ROLE}:
            return jsonify({"error": "Heizlast access required."}), 403
        return handler(user, *args, **kwargs)

    return wrapped


@app.get("/api/health")
def health():
    # Health is intentionally anonymous, but richer workspace metadata is only
    # exposed to authenticated users.
    payload = {"status": "ok"}
    user = _current_user()
    if user:
        payload.update(
            {
                "profile_name": settings.profile_name,
                "profile_tagline": settings.profile_tagline,
                "profile_image_url": "/media/profile-image" if _profile_image_path() else None,
                "default_mode": settings.owner_default_mode,
                "rag_chat_model": settings.rag_chat_model,
                "documents_index": get_state("documents_index"),
                "mammouth_api_key_configured": bool(settings.mammouth_api_key),
            }
        )
    return jsonify(payload)


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


@app.errorhandler(413)
def request_entity_too_large(error):
    return jsonify({"error": f"Upload exceeds the maximum size of {app.config['MAX_CONTENT_LENGTH']} bytes."}), 413


@app.post("/api/auth/login")
def login():
    client_ip = _client_ip()
    is_locked, retry_after = _login_lockout_state(client_ip)
    if is_locked:
        response = jsonify({"error": "Too many failed login attempts. Please try again later."})
        if retry_after > 0:
            response.headers["Retry-After"] = str(retry_after)
        return response, 429

    payload = request.get_json(silent=True) or {}
    username = (payload.get("username") or "").strip()
    password = payload.get("password") or ""

    user = authenticate(username, password)
    if not user:
        _record_failed_login(client_ip)
        return jsonify({"error": "Invalid credentials."}), 401

    # Reset the server-side session so earlier session data cannot leak across
    # logins.
    _clear_failed_logins(client_ip)
    session.clear()
    session["username"] = user.username
    return jsonify({"user": serialize_user(user)})


@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
def auth_me():
    user = _current_user()
    if not user:
        return jsonify({"authenticated": False})
    return jsonify(
        {
            "authenticated": True,
            "user": serialize_user(user),
            "profile_name": settings.profile_name,
            "profile_tagline": settings.profile_tagline,
            "profile_image_url": "/media/profile-image" if _profile_image_path() else None,
            "models": list_models_for_user(user),
            "managed_users": list_managed_users() if user.role == OWNER_ROLE else [],
            "default_mode": (
                "heizlast"
                if user.role == HEATLOAD_ROLE
                else ("rag" if user.role == EMPLOYER_ROLE else settings.owner_default_mode)
            ),
            "default_model": (
                resolve_model_for_user(user, None, None).id
                if user.role == HEATLOAD_ROLE
                else (settings.rag_chat_model if user.role == EMPLOYER_ROLE else settings.owner_default_model)
            ),
        }
    )


@app.get("/media/profile-image")
@login_required
def profile_image(user):
    image_path = _profile_image_path()
    if not image_path or not image_path.exists():
        return jsonify({"error": "Profile image not found."}), 404
    return send_file(image_path)


@app.get("/api/documents")
@login_required
def documents(user):
    if user.role != OWNER_ROLE:
        return jsonify({"error": "Owner access required."}), 403
    return jsonify(
        {
            "documents": list_documents(),
            "documents_index": get_state("documents_index"),
            "profile_name": settings.profile_name,
            "profile_tagline": settings.profile_tagline,
        }
    )


@app.get("/api/sessions")
@login_required
def sessions_list(user):
    return jsonify({"sessions": list_sessions(user.username)})


@app.post("/api/sessions")
@login_required
def sessions_create(user):
    payload = request.get_json(silent=True) or {}
    title = payload.get("title") or "Neue Unterhaltung"
    chat_mode = payload.get("chat_mode")
    selected_model = payload.get("selected_model")
    return jsonify(create_session(user, title, chat_mode=chat_mode, selected_model=selected_model))


@app.get("/api/sessions/<session_id>")
@login_required
def session_details(user, session_id: str):
    try:
        return jsonify(get_session(user.username, session_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.get("/api/sessions/<session_id>/messages")
@login_required
def session_messages(user, session_id: str):
    try:
        return jsonify({"messages": get_messages(user.username, session_id)})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.delete("/api/sessions/<session_id>")
@login_required
def session_delete(user, session_id: str):
    try:
        return jsonify(delete_session(user.username, session_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.post("/api/chat")
@login_required
def chat(user):
    payload = request.get_json(silent=True) or {}
    message = payload.get("message") or ""
    session_id = payload.get("session_id")
    chat_mode = payload.get("chat_mode")
    selected_model = payload.get("selected_model")
    try:
        result = ask_question(user, message, session_id=session_id, chat_mode=chat_mode, selected_model=selected_model)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    return jsonify(result)


@app.get("/api/models")
@login_required
def models(user: AuthUser):
    return jsonify(
        {
            "models": list_models_for_user(user),
            "selected": resolve_model_for_user(user, None, None).id,
            "role": user.role,
        }
    )


@app.post("/api/admin/reindex")
@owner_required
def admin_reindex(user):
    try:
        return jsonify(run_batch_ingestion())
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503


@app.get("/api/admin/system-status")
@owner_required
def admin_system_status(user):
    return jsonify(
        {
            "mammouth_api_key_configured": bool(settings.mammouth_api_key),
            "secrets_env_file": settings.secrets_env_file,
            "data_dir": str(settings.data_dir),
            "allowed_extensions": list(settings.allowed_extensions),
            "max_upload_bytes": app.config["MAX_CONTENT_LENGTH"],
        }
    )


@app.post("/api/admin/reset-embeddings")
@owner_required
def admin_reset_embeddings(user):
    try:
        return jsonify(reset_embedding_index())
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503


@app.post("/api/admin/reset-rag")
@owner_required
def admin_reset_rag(user):
    try:
        return jsonify(reset_rag_state())
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503


@app.post("/api/admin/documents/upload")
@owner_required
def admin_upload_documents(user):
    uploads = request.files.getlist("files")
    if not uploads:
        return jsonify({"error": "No files uploaded."}), 400

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    uploaded: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []

    for upload in uploads:
        original_name = Path(upload.filename or "").name
        if not original_name:
            errors.append({"file": "", "error": "Empty filename."})
            continue

        safe_name = secure_filename(original_name)
        if not safe_name:
            errors.append({"file": original_name, "error": "Filename is invalid."})
            continue

        if not _allowed_file(safe_name):
            errors.append({"file": original_name, "error": "File extension is not allowed."})
            continue

        # Upload only stores files. Indexing is triggered separately so owners
        # can batch multiple uploads before paying the embedding cost.
        target_path = settings.data_dir / safe_name
        upload.save(target_path)
        uploaded.append(
            {
                "file": safe_name,
                "relative_path": target_path.relative_to(settings.project_root).as_posix(),
            }
        )

    if not uploaded and errors:
        return jsonify({"error": "No valid files uploaded.", "errors": errors}), 400

    return (
        jsonify(
            {
                "uploaded": uploaded,
                "errors": errors,
                "documents": list_documents(),
                "documents_index": get_state("documents_index"),
            }
        ),
        201,
    )


@app.get("/api/admin/users")
@owner_required
def admin_users(user):
    return jsonify({"users": list_managed_users()})


@app.post("/api/admin/users")
@owner_required
def admin_create_user(user):
    payload = request.get_json(silent=True) or {}
    username = payload.get("username") or ""
    password = payload.get("password") or ""
    display_name = payload.get("display_name") or ""
    role = payload.get("role") or "employer"
    try:
        created = create_managed_user(username=username, password=password, role=role, display_name=display_name)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"user": created, "users": list_managed_users()}), 201


@app.get("/api/heizlast/projects")
@heizlast_required
def heizlast_projects(user):
    return jsonify({"projects": list_heatload_projects(user.username)})


@app.post("/api/heizlast/projects")
@heizlast_required
def heizlast_create_project(user):
    payload = request.get_json(silent=True) or {}
    title = payload.get("title") or "Neue Heizlastberechnung"
    return jsonify({"project": create_heatload_project(user.username, title)}), 201


@app.get("/api/heizlast/climate/<postal_code>")
@heizlast_required
def heizlast_climate_data(user, postal_code: str):
    try:
        return jsonify({"climate": get_heatload_climate_data(postal_code)})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.get("/api/heizlast/projects/<project_id>")
@heizlast_required
def heizlast_project_details(user, project_id: str):
    try:
        return jsonify({"project": get_heatload_project(user.username, project_id)})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.put("/api/heizlast/projects/<project_id>")
@heizlast_required
def heizlast_update_project_details(user, project_id: str):
    payload = request.get_json(silent=True) or {}
    try:
        return jsonify({"project": update_heatload_project(user.username, project_id, payload)})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.delete("/api/heizlast/projects/<project_id>")
@heizlast_required
def heizlast_delete_project(user, project_id: str):
    try:
        return jsonify(delete_heatload_project(user.username, project_id))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404


@app.post("/api/heizlast/projects/<project_id>/analyze-plan")
@heizlast_required
def heizlast_analyze_plan(user, project_id: str):
    uploads = request.files.getlist("files")
    if not uploads:
        return jsonify({"error": "No files uploaded."}), 400
    selected_model = request.form.get("selected_model") or ""
    try:
        return jsonify({"project": analyze_plan(user.username, project_id, uploads, selected_model=selected_model)})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503
    except Exception as exc:
        app.logger.exception("Unexpected heat-load plan analysis error")
        return jsonify({"error": f"Unerwarteter Fehler bei der Bauplananalyse: {exc}"}), 500


@app.post("/api/heizlast/projects/<project_id>/rag-context")
@heizlast_required
def heizlast_rag_context(user, project_id: str):
    payload = request.get_json(silent=True) or {}
    try:
        return jsonify({"project": attach_rag_context(user.username, project_id, payload.get("query") or "")})
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 404
    except RuntimeError as exc:
        return jsonify({"error": str(exc)}), 503


@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def frontend(path: str):
    if path.startswith("api/"):
        return jsonify({"error": "Not found."}), 404

    dist_dir = settings.frontend_dist
    requested = dist_dir / path
    if path and requested.exists() and requested.is_file():
        return send_from_directory(dist_dir, path)

    # Support React client-side routing by falling back to index.html.
    index_path = dist_dir / "index.html"
    if index_path.exists():
        return send_from_directory(dist_dir, "index.html")

    return (
        jsonify(
            {
                "error": "Frontend build not found.",
                "hint": "Run `npm install` and `npm run build` in `frontend/`.",
            }
        ),
        503,
    )


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
