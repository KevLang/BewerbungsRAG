import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import { HeatLoadWorkspace } from "./HeatLoadWorkspace";

// Shared formatting helpers keep the JSX below focused on state transitions
// instead of repeated presentation logic.
function formatDate(value) {
  if (!value) {
    return "unbekannt";
  }

  return new Date(value).toLocaleString("de-DE", {
    dateStyle: "short",
    timeStyle: "short",
  });
}

function familyLabel(family) {
  const labels = {
    flagship: "Flaggschiff",
    balanced: "Ausgewogen",
    efficient: "Sparsam",
    vision: "Vision",
    rag: "RAG",
    image: "Bilder",
  };

  return labels[family] || family;
}

function formatBytes(value) {
  if (!value) {
    return "unbekannt";
  }

  if (value < 1024 * 1024) {
    return `${Math.round(value / 1024)} KB`;
  }

  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function formatAccessLabel(value, role) {
  const trimmed = (value || "").trim();
  const normalized = trimmed.toLowerCase();

  if (normalized === "arbeitgeber" || (!trimmed && role === "employer")) {
    return "Arbeitgeber";
  }

  if (normalized === "owner" || (!trimmed && role === "owner")) {
    return "Owner";
  }

  if (normalized === "heizlast" || normalized === "heizlastberechnung" || (!trimmed && role === "heizlast")) {
    return "Heizlastberechnung";
  }

  return trimmed || (role === "owner" ? "Owner" : "Arbeitgeber");
}

function TrashIcon() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path
        d="M9 3h6l1 2h4v2H4V5h4l1-2Zm1 7h2v7h-2v-7Zm4 0h2v7h-2v-7ZM7 10h2v7H7v-7Zm-1 10h12l1-12H5l1 12Z"
        fill="currentColor"
      />
    </svg>
  );
}

function ChevronIcon({ expanded }) {
  return (
    <svg className={expanded ? "chevron-icon expanded" : "chevron-icon"} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M7 10l5 5 5-5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function LoginView({ onLogin, loading, error }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");

  const submit = async (event) => {
    event.preventDefault();
    await onLogin(username, password);
  };

  return (
    <main className="login-shell">
      <section className="login-card">
        <div className="login-brand">
          <img className="login-logo" src="/gleitai.svg" alt="" aria-hidden="true" />
          <p className="eyebrow">GESCHUETZTER ZUGANG</p>
          <h1 className="login-wordmark">Gleit AI</h1>
        </div>
        <form className="login-form" onSubmit={submit}>
          <label>
            Benutzername
            <input value={username} onChange={(event) => setUsername(event.target.value)} autoComplete="username" />
          </label>
          <label>
            Passwort
            <input
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              autoComplete="current-password"
            />
          </label>
          <button type="submit" disabled={loading}>
            {loading ? "Anmeldung laeuft..." : "Anmelden"}
          </button>
        </form>
        {error ? <p className="error-text">{error}</p> : null}
      </section>
    </main>
  );
}

function SessionList({ sessions, activeSessionId, onSelect, onCreate, onDelete, isOwner }) {
  return (
    <div className="panel session-panel">
      <div className="panel-header session-header">
        <h2>Gespräche</h2>
        <button className="ghost-button" onClick={onCreate}>
          Neu
        </button>
      </div>
      <div className="session-list">
        {sessions.map((chatSession) => (
          <article
            key={chatSession.id}
            className={chatSession.id === activeSessionId ? "session-item active" : "session-item"}
          >
            <button type="button" className="session-item-button" onClick={() => onSelect(chatSession.id)}>
              <strong>{chatSession.title}</strong>
              <span>{isOwner ? chatSession.selected_model || "kein Modell" : "Dokumentbasierte Antwort"}</span>
              <span>{formatDate(chatSession.updated_at)}</span>
            </button>
            <button
              type="button"
              className="session-delete-button"
              onClick={() => onDelete(chatSession.id)}
              aria-label={`Gespraech "${chatSession.title}" loeschen`}
              title="Gespraech loeschen"
            >
              <TrashIcon />
            </button>
          </article>
        ))}
        {!sessions.length ? <p className="muted">Noch keine gespeicherten Gespräche.</p> : null}
      </div>
    </div>
  );
}

function OwnerControls({
  modelOptions,
  selectedFamily,
  selectedModel,
  setSelectedFamily,
  setSelectedModel,
  className = "",
}) {
  const familyOrder = ["flagship", "balanced", "efficient", "vision", "rag", "image"];
  const families = familyOrder.filter((family) => modelOptions.some((model) => model.family === family));
  const filteredOptions = modelOptions.filter((model) => model.family === selectedFamily);
  const selectedSpec = filteredOptions.find((model) => model.id === selectedModel) || filteredOptions[0];

  return (
    <div className={`owner-toolbar ${className}`.trim()}>
      <div className="toolbar-row">
        <div className="toolbar-label">Modus</div>
        <div className="segment-group">
          {families.map((family) => (
            <button
              key={family}
              type="button"
              className={family === selectedFamily ? "segment-button active" : "segment-button"}
              onClick={() => setSelectedFamily(family)}
            >
              {familyLabel(family)}
            </button>
          ))}
        </div>
      </div>
      <div className="toolbar-grid">
        <label className="select-field">
          <span>Modell</span>
          <select value={selectedSpec?.id || ""} onChange={(event) => setSelectedModel(event.target.value)}>
            {filteredOptions.map((model) => (
              <option key={`${model.id}-${model.mode}`} value={model.id}>
                {model.label}
              </option>
            ))}
          </select>
        </label>
        <div className="mode-hint">
          <strong>{selectedSpec?.label || "Kein Modell"}</strong>
          <span>{selectedSpec?.description || "Bitte ein Modell aus dem Mammouth-Katalog wählen."}</span>
        </div>
      </div>
    </div>
  );
}

function OwnerUserPanel({ users, onCreate, loading, className = "" }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("employer");
  const [createOpen, setCreateOpen] = useState(true);
  const [usersOpen, setUsersOpen] = useState(false);

  const submit = async (event) => {
    event.preventDefault();
    await onCreate({ username, displayName, password, role });
    setUsername("");
    setDisplayName("");
    setPassword("");
    setRole("employer");
  };

  return (
    <div className={`panel user-admin-panel ${className}`.trim()}>
      <h2>Zugänge</h2>
      <div className="collapsible-card">
        <button
          type="button"
          className="panel-toggle section-toggle"
          onClick={() => setCreateOpen((current) => !current)}
          aria-expanded={createOpen}
        >
          <span>Neuer User</span>
          <ChevronIcon expanded={createOpen} />
        </button>
        {createOpen ? <form className="user-form" onSubmit={submit}>
        <label>
          Benutzername
          <input value={username} onChange={(event) => setUsername(event.target.value)} required />
        </label>
        <label>
          Anzeigename
          <input value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
        </label>
        <label>
          Passwort
          <input type="password" value={password} onChange={(event) => setPassword(event.target.value)} required />
        </label>
        <label>
          Rolle
          <select value={role} onChange={(event) => setRole(event.target.value)}>
            <option value="employer">Arbeitgeber</option>
            <option value="heizlast">Heizlastberechnung</option>
            <option value="owner">Owner</option>
          </select>
        </label>
        <button type="submit" disabled={loading}>
          {loading ? "Wird erstellt..." : "Nutzer anlegen"}
        </button>
      </form> : null}
      </div>
      <div className="collapsible-card">
        <button
          type="button"
          className="panel-toggle section-toggle"
          onClick={() => setUsersOpen((current) => !current)}
          aria-expanded={usersOpen}
        >
          <span>Vorhandene User</span>
          <ChevronIcon expanded={usersOpen} />
        </button>
        {usersOpen ? <div className="user-list">
        {users.map((entry) => (
          <div key={`${entry.username}-${entry.role}`} className="user-row">
            <strong>{entry.display_name || entry.username}</strong>
            <span>{entry.username}</span>
            <span>{entry.role}</span>
          </div>
        ))}
          {!users.length ? <p className="muted">Noch keine User vorhanden.</p> : null}
        </div> : null}
      </div>
    </div>
  );
}

function OwnerKnowledgePanel({
  documents,
  indexStatus,
  uploadLoading,
  reindexLoading,
  embeddingResetLoading,
  resetLoading,
  systemStatus,
  feedback,
  onUpload,
  onReindex,
  onResetEmbeddings,
  onResetRag,
}) {
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [collapsed, setCollapsed] = useState(true);
  const inputRef = useRef(null);

  const accept = (systemStatus?.allowed_extensions || []).map((extension) => `.${extension}`).join(",");

  const submitUpload = async (event) => {
    event.preventDefault();
    if (!selectedFiles.length || uploadLoading) {
      return;
    }

    await onUpload(selectedFiles);
    setSelectedFiles([]);
    if (inputRef.current) {
      inputRef.current.value = "";
    }
  };

  return (
    <div className={collapsed ? "panel knowledge-panel owner-knowledge-panel collapsed" : "panel knowledge-panel owner-knowledge-panel"}>
      <div className="panel-header">
        <button
          type="button"
          className="panel-toggle"
          onClick={() => setCollapsed((current) => !current)}
          aria-expanded={!collapsed}
        >
          <span>Wissensbasis</span>
          <ChevronIcon expanded={!collapsed} />
        </button>
      </div>
      {!collapsed ? (
        <>
          <div className="panel-actions">
            <button className="ghost-button" onClick={onReindex} disabled={reindexLoading || embeddingResetLoading}>
              {reindexLoading ? "Indexiert..." : "Embedding-Run"}
            </button>
            <button
              type="button"
              className="ghost-button danger-ghost-button"
              onClick={onResetEmbeddings}
              disabled={embeddingResetLoading || uploadLoading || reindexLoading || resetLoading}
            >
              {embeddingResetLoading ? "Löscht..." : "Embedding-Modell löschen"}
            </button>
          </div>
      <div className="knowledge-meta">
        <p className="muted">
          Letzter Indexlauf: {indexStatus?.indexed_at ? formatDate(indexStatus.indexed_at) : "noch nicht erfolgt"}
        </p>
        <p className="muted">
          Dokumente: {indexStatus?.document_count ?? documents.length} | Chunks: {indexStatus?.chunk_count ?? 0}
        </p>
        {systemStatus && !systemStatus.mammouth_api_key_configured ? (
          <p className="error-text">
            Server-Secret setzen in <code>{systemStatus?.secrets_env_file || "/etc/gleit/flask_app.secrets"}</code> mit
            <code> MAMMOUTH_API_KEY=...</code>, danach <code>sudo systemctl restart flask_app</code>.
          </p>
        ) : null}
      </div>

      <form className="upload-form" onSubmit={submitUpload}>
        <label className="file-input">
          <span>Neue Unterlagen hochladen</span>
          <input
            ref={inputRef}
            type="file"
            multiple
            accept={accept}
            onChange={(event) => setSelectedFiles(Array.from(event.target.files || []))}
          />
        </label>
        <div className="upload-actions">
          <button type="submit" disabled={!selectedFiles.length || uploadLoading}>
            {uploadLoading ? "Upload läuft..." : "Dateien hochladen"}
          </button>
          <span className="muted">
            {selectedFiles.length
              ? `${selectedFiles.length} Datei(en) ausgewählt, max. ${formatBytes(systemStatus?.max_upload_bytes)}`
              : `Erlaubte Formate: ${(systemStatus?.allowed_extensions || []).join(", ")}`}
          </span>
        </div>
      </form>

      <div className="reset-panel">
        <div className="reset-panel-copy">
          <strong>RAG zurücksetzen</strong>
          <p className="muted">Löscht Wissensbasis, strukturierte Daten und hochgeladene Unterlagen. Der Profilbereich bleibt erhalten.</p>
        </div>
        <button
          type="button"
          className="danger-button"
          onClick={onResetRag}
          disabled={resetLoading || uploadLoading || reindexLoading || embeddingResetLoading}
        >
          {resetLoading ? "Setzt zurück..." : "RAG zurücksetzen"}
        </button>
      </div>

      {feedback ? <p className={feedback.kind === "error" ? "error-text" : "muted"}>{feedback.text}</p> : null}

      <div className="doc-list">
        {documents.map((document) => (
          <div key={document.id} className="doc-item">
            <strong>{document.title}</strong>
            <span>{document.relative_path}</span>
          </div>
        ))}
        {!documents.length ? <p className="muted">Keine Dokumente indiziert.</p> : null}
      </div>
        </>
      ) : null}
    </div>
  );
}

function MessageItem({ message, isOwner }) {
  const images = message.metadata?.images || [];
  const sourceSummary = message.metadata?.source_summary || "";

  return (
    <article className={message.role === "assistant" ? "message assistant" : "message user"}>
      <div className="message-meta">
        <strong>{message.role === "assistant" ? "Assistent" : "Du"}</strong>
        <span>{formatDate(message.created_at)}</span>
      </div>
      <p>{message.content}</p>
      {images.length ? (
        <div className="image-grid">
          {images.map((image, index) => (
            <img key={`${message.id}-${index}`} src={image} alt={`Generiertes Bild ${index + 1}`} className="generated-image" />
          ))}
        </div>
      ) : null}
      {message.role === "assistant" && !isOwner && sourceSummary ? <div className="source-summary">{sourceSummary}</div> : null}
      {message.role === "assistant" && isOwner && message.metadata?.sources?.length ? (
        <div className="source-list">
          {message.metadata.sources.map((source, index) => (
            <div key={`${message.id}-${index}`} className="source-card">
              <strong>{source.document_title || "RAG-Quelle"}</strong>
              <span>{source.relative_path || ""}</span>
              <small>{source.excerpt || ""}</small>
            </div>
          ))}
        </div>
      ) : null}
      {message.metadata?.model ? <p className="message-tag">Modell: {message.metadata.model}</p> : null}
    </article>
  );
}

function App() {
  const [booting, setBooting] = useState(true);
  const [authLoading, setAuthLoading] = useState(false);
  const [workspaceLoading, setWorkspaceLoading] = useState(false);
  const [userCreateLoading, setUserCreateLoading] = useState(false);
  const [error, setError] = useState("");
  const [profile, setProfile] = useState({ profile_name: "", profile_tagline: "", profile_image_url: null });
  const [user, setUser] = useState(null);
  const [managedUsers, setManagedUsers] = useState([]);
  const [documents, setDocuments] = useState([]);
  const [indexStatus, setIndexStatus] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activeSessionId, setActiveSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [chatLoading, setChatLoading] = useState(false);
  const [uploadLoading, setUploadLoading] = useState(false);
  const [reindexLoading, setReindexLoading] = useState(false);
  const [embeddingResetLoading, setEmbeddingResetLoading] = useState(false);
  const [resetRagLoading, setResetRagLoading] = useState(false);
  const [models, setModels] = useState([]);
  const [systemStatus, setSystemStatus] = useState(null);
  const [adminFeedback, setAdminFeedback] = useState(null);
  const [selectedFamily, setSelectedFamily] = useState("flagship");
  const [selectedModel, setSelectedModel] = useState("");
  const composerRef = useRef(null);

  const isOwner = user?.role === "owner";
  const isHeatLoad = user?.role === "heizlast";
  const employerProfileImageUrl = !isOwner ? profile.profile_image_url || "/profile-image.png" : null;

  const ownerModelOptions = useMemo(() => models.filter((model) => model.owner_access !== false), [models]);

  const activeModelSpec = useMemo(
    () => ownerModelOptions.find((model) => model.id === selectedModel) || models.find((model) => model.id === selectedModel) || null,
    [models, ownerModelOptions, selectedModel],
  );

  const activeMode = isOwner ? activeModelSpec?.mode || "chat" : "rag";
  const activeModel = activeModelSpec?.id || selectedModel;

  function applyModelSelection(mode, model, availableModels = ownerModelOptions, roleOverride = user?.role) {
    // Employers are pinned to RAG. Owners can move across the dynamic model
    // catalog, so selection needs a few fallbacks.
    if (roleOverride !== "owner") {
      setSelectedFamily("rag");
      setSelectedModel(model || "");
      return;
    }

    const directMatch = availableModels.find((item) => item.id === model && item.mode === (mode || item.mode));
    if (directMatch) {
      setSelectedFamily(directMatch.family || "balanced");
      setSelectedModel(directMatch.id);
      return;
    }

    const fallback =
      availableModels.find((item) => item.mode === mode) ||
      availableModels.find((item) => item.family === "flagship") ||
      availableModels[0];

    setSelectedFamily(fallback?.family || "balanced");
    setSelectedModel(fallback?.id || "");
  }

  function resetWorkspaceState() {
    // Clear all role-specific workspace state on logout or expired sessions.
    setUser(null);
    setManagedUsers([]);
    setDocuments([]);
    setIndexStatus(null);
    setSessions([]);
    setActiveSessionId(null);
    setMessages([]);
    setModels([]);
    setSystemStatus(null);
    setAdminFeedback(null);
    setSelectedFamily("flagship");
    setSelectedModel("");
    setDraft("");
  }

  function handleRequestError(requestError) {
    if (requestError?.status === 401) {
      resetWorkspaceState();
      setError("Ihre Sitzung ist abgelaufen. Bitte melden Sie sich erneut an.");
      return true;
    }

    setError(requestError.message);
    return false;
  }

  function resizeComposer(element) {
    if (!element) {
      return;
    }

    element.style.overflowY = "hidden";
    element.style.height = "";

    if (!element.value) {
      return;
    }

    element.style.height = "0px";
    const nextHeight = Math.min(element.scrollHeight, 180);
    element.style.height = `${nextHeight}px`;
    element.style.overflowY = element.scrollHeight > 180 ? "auto" : "hidden";
  }

  async function loadWorkspace(preferredSessionId = null, roleOverride = null) {
    const role = roleOverride || user?.role;
    const ownerView = role === "owner";
    setWorkspaceLoading(true);

    try {
      // Load independent panels together to keep perceived startup latency low.
      const baseCalls = [api.health(), api.sessions(), api.models()];
      if (ownerView) {
        baseCalls.push(api.documents(), api.adminUsers(), api.systemStatus());
      }

      const results = await Promise.all(baseCalls);
      const health = results[0];
      const sessionsPayload = results[1];
      const modelsPayload = results[2];
      const docsPayload = ownerView ? results[3] : null;
      const usersPayload = ownerView ? results[4] : null;
      const systemPayload = ownerView ? results[5] : null;

      setProfile({
        profile_name: health.profile_name,
        profile_tagline: health.profile_tagline,
        profile_image_url: health.profile_image_url || null,
      });
      setModels(modelsPayload.models || []);
      setSessions(sessionsPayload.sessions || []);

      if (ownerView) {
        setManagedUsers(usersPayload?.users || []);
        setSystemStatus(systemPayload || null);
      } else {
        setManagedUsers([]);
        setSystemStatus(null);
      }

      const availableModels = modelsPayload.models || [];
      const nextMode = role === "employer" ? "rag" : health.default_mode || "chat";
      const nextModel = role === "employer" ? health.rag_chat_model || modelsPayload.selected : modelsPayload.selected;

      if (!activeSessionId && !preferredSessionId) {
        applyModelSelection(nextMode, nextModel, availableModels, role);
      }

      if (ownerView && docsPayload) {
        setDocuments(docsPayload.documents || []);
        setIndexStatus(docsPayload.documents_index || health.documents_index);
      } else {
        setDocuments([]);
        setIndexStatus(health.documents_index);
      }

      const chosenSessionId = preferredSessionId || sessionsPayload.sessions?.[0]?.id || null;
      setActiveSessionId(chosenSessionId);

      if (chosenSessionId) {
        // Session metadata and message history are fetched separately by the
        // API, so keep them in sync here.
        const [messagesPayload, sessionPayload] = await Promise.all([api.messages(chosenSessionId), api.session(chosenSessionId)]);
        setMessages(messagesPayload.messages || []);
        applyModelSelection(sessionPayload.chat_mode || "chat", sessionPayload.selected_model || "", availableModels, role);
      } else {
        setMessages([]);
      }
      return true;
    } catch (workspaceError) {
      handleRequestError(workspaceError);
      return false;
    } finally {
      setWorkspaceLoading(false);
    }
  }

  useEffect(() => {
    async function bootstrap() {
      try {
        const me = await api.me();

        if (me.authenticated) {
          setUser(me.user);
          setProfile({
            profile_name: me.profile_name,
            profile_tagline: me.profile_tagline,
            profile_image_url: me.profile_image_url || null,
          });
          setModels(me.models || []);
          setManagedUsers(me.managed_users || []);
          applyModelSelection(
            me.default_mode || (me.user.role === "employer" ? "rag" : "chat"),
            me.default_model || "",
            me.models || [],
            me.user.role,
          );
          if (me.user.role !== "heizlast") {
            await loadWorkspace(null, me.user.role);
          }
        }
      } catch (bootstrapError) {
        handleRequestError(bootstrapError);
      } finally {
        setBooting(false);
      }
    }

    bootstrap();
  }, []);

  const handleLogin = async (username, password) => {
    setAuthLoading(true);
    setError("");

    try {
      const payload = await api.login(username, password);
      setUser(payload.user);

      const me = await api.me();
      setModels(me.models || []);
      setManagedUsers(me.managed_users || []);
      setProfile({
        profile_name: me.profile_name,
        profile_tagline: me.profile_tagline,
        profile_image_url: me.profile_image_url || null,
      });
      applyModelSelection(
        me.default_mode || (payload.user.role === "employer" ? "rag" : "chat"),
        me.default_model || "",
        me.models || [],
        payload.user.role,
      );
      if (payload.user.role !== "heizlast") {
        await loadWorkspace(null, payload.user.role);
      }
    } catch (loginError) {
      if (loginError?.status === 401) {
        setError(loginError.message || "Benutzername oder Passwort ist falsch.");
      } else {
        handleRequestError(loginError);
      }
    } finally {
      setAuthLoading(false);
      setBooting(false);
    }
  };

  const handleLogout = async () => {
    try {
      await api.logout();
    } finally {
      resetWorkspaceState();
      setError("");
    }
  };

  const handleCreateUser = async ({ username, displayName, password, role }) => {
    setUserCreateLoading(true);
    setError("");

    try {
      const payload = await api.createUser(username, password, role, displayName);
      setManagedUsers(payload.users || []);
    } catch (createError) {
      handleRequestError(createError);
    } finally {
      setUserCreateLoading(false);
    }
  };

  const handleSessionSelect = async (sessionId) => {
    setError("");

    try {
      setActiveSessionId(sessionId);
      const [messagesPayload, sessionPayload] = await Promise.all([api.messages(sessionId), api.session(sessionId)]);
      setMessages(messagesPayload.messages || []);
      applyModelSelection(sessionPayload.chat_mode || "chat", sessionPayload.selected_model || "");
    } catch (sessionError) {
      handleRequestError(sessionError);
    }
  };

  const handleNewSession = async () => {
    setError("");

    try {
      const payload = await api.createSession("Neue Unterhaltung", activeMode, activeModel);
      setSessions((current) => [payload, ...current]);
      setActiveSessionId(payload.id);
      setMessages([]);
    } catch (sessionError) {
      handleRequestError(sessionError);
    }
  };

  const handleDeleteSession = async (sessionId) => {
    const targetSession = sessions.find((entry) => entry.id === sessionId);
    if (!targetSession) {
      return;
    }

    if (!window.confirm(`Soll das Gespraech "${targetSession.title}" wirklich geloescht werden?`)) {
      return;
    }

    setError("");

    try {
      await api.deleteSession(sessionId);
      const preferredSessionId = activeSessionId === sessionId ? null : activeSessionId;
      await loadWorkspace(preferredSessionId, user?.role);
    } catch (sessionError) {
      handleRequestError(sessionError);
    }
  };

  const handleUploadDocuments = async (files) => {
    setAdminFeedback(null);
    setError("");
    setUploadLoading(true);

    try {
      const payload = await api.uploadDocuments(files);
      const refreshed = await loadWorkspace(activeSessionId, user?.role);
      if (refreshed) {
        setAdminFeedback({
          kind: payload.errors?.length ? "info" : "success",
          text:
            payload.errors?.length
              ? `${payload.uploaded?.length || 0} Datei(en) gespeichert, ${payload.errors.length} Datei(en) übersprungen.`
              : `${payload.uploaded?.length || 0} Datei(en) erfolgreich hochgeladen.`,
        });
      }
    } catch (uploadError) {
      if (!handleRequestError(uploadError)) {
        setAdminFeedback({ kind: "error", text: uploadError.message });
      }
    } finally {
      setUploadLoading(false);
    }
  };

  const handleReindex = async () => {
    setAdminFeedback(null);
    setError("");
    setReindexLoading(true);

    try {
      const payload = await api.reindex();
      const refreshed = await loadWorkspace(activeSessionId, user?.role);
      if (refreshed) {
        setAdminFeedback({
          kind: "success",
          text: `Indexlauf abgeschlossen. ${payload.document_count || 0} Dokumente und ${payload.chunk_count || 0} Chunks verarbeitet.`,
        });
      }
    } catch (reindexError) {
      if (!handleRequestError(reindexError)) {
        setAdminFeedback({ kind: "error", text: reindexError.message });
      }
    } finally {
      setReindexLoading(false);
    }
  };

  const handleResetEmbeddings = async () => {
    if (
      !window.confirm(
        "Soll der Embedding-Index wirklich gelöscht werden? Die hochgeladenen Dateien bleiben erhalten und können danach neu indiziert werden.",
      )
    ) {
      return;
    }

    setAdminFeedback(null);
    setError("");
    setEmbeddingResetLoading(true);

    try {
      const payload = await api.resetEmbeddings();
      const refreshed = await loadWorkspace(activeSessionId, user?.role);
      if (refreshed) {
        setAdminFeedback({
          kind: payload.errors?.length ? "info" : "success",
          text: payload.message || "Der Embedding-Index wurde gelöscht.",
        });
      }
    } catch (resetError) {
      if (!handleRequestError(resetError)) {
        setAdminFeedback({ kind: "error", text: resetError.message });
      }
    } finally {
      setEmbeddingResetLoading(false);
    }
  };

  const handleResetRag = async () => {
    if (
      !window.confirm(
        "Soll die komplette Wissensbasis wirklich zurueckgesetzt werden? Hochgeladene Unterlagen und Indexdaten werden entfernt.",
      )
    ) {
      return;
    }

    setAdminFeedback(null);
    setError("");
    setResetRagLoading(true);

    try {
      const payload = await api.resetRag();
      const refreshed = await loadWorkspace(activeSessionId, user?.role);
      if (refreshed) {
        setAdminFeedback({
          kind: "success",
          text: payload.message || "Die Wissensbasis wurde zurueckgesetzt.",
        });
      }
    } catch (resetError) {
      if (!handleRequestError(resetError)) {
        setAdminFeedback({ kind: "error", text: resetError.message });
      }
    } finally {
      setResetRagLoading(false);
    }
  };

  const handleSend = async (event) => {
    event.preventDefault();
    if (!draft.trim() || chatLoading || workspaceLoading || !(activeModel || selectedModel)) {
      return;
    }

    const optimisticUserMessage = {
      id: `local-${Date.now()}`,
      role: "user",
      content: draft.trim(),
      metadata: { mode: activeMode, model: activeModel },
      created_at: new Date().toISOString(),
    };

    setMessages((current) => [...current, optimisticUserMessage]);
    const question = draft.trim();
    setDraft("");
    setChatLoading(true);
    setError("");

    try {
      // Optimistic rendering keeps the composer responsive while the backend
      // persists the user message and computes the answer.
      const payload = await api.chat(question, activeSessionId, activeMode, activeModel || selectedModel);

      const assistantMessage = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: payload.answer,
        metadata: {
          sources: payload.sources || [],
          source_summary: payload.source_summary || "",
          images: payload.images || [],
          model: payload.selected_model || activeModel || selectedModel,
          mode: payload.chat_mode,
        },
        created_at: new Date().toISOString(),
      };

      setActiveSessionId(payload.session_id);
      setMessages((current) => [...current, assistantMessage]);
      await loadWorkspace(payload.session_id);
    } catch (chatError) {
      setMessages((current) => current.filter((message) => message.id !== optimisticUserMessage.id));
      setDraft(question);
      handleRequestError(chatError);
    } finally {
      setChatLoading(false);
    }
  };

  const handleComposerKeyDown = (event) => {
    if (event.key !== "Enter" || event.shiftKey || event.nativeEvent?.isComposing) {
      return;
    }

    event.preventDefault();
    if (!draft.trim() || chatLoading || workspaceLoading || !(activeModel || selectedModel)) {
      return;
    }

    event.currentTarget.form?.requestSubmit();
  };

  useEffect(() => {
    // When the owner switches model families, keep the selected model inside
    // that family if possible.
    if (!isOwner) {
      setSelectedFamily("rag");
      return;
    }

    const compatible = ownerModelOptions.filter((model) => model.family === selectedFamily);
    if (compatible.length && !compatible.some((model) => model.id === selectedModel)) {
      setSelectedModel(compatible[0].id);
    }
  }, [selectedFamily, selectedModel, ownerModelOptions, isOwner]);

  useEffect(() => {
    resizeComposer(composerRef.current);
  }, [draft]);

  if (booting) {
    return <main className="loading-shell">Lade Anwendung...</main>;
  }

  if (!user) {
    return <LoginView onLogin={handleLogin} loading={authLoading} error={error} />;
  }

  if (isHeatLoad) {
    return <HeatLoadWorkspace user={user} profile={profile} onLogout={handleLogout} />;
  }

  return (
    <main className={isOwner ? "app-shell owner-layout" : "app-shell employer-layout"}>
      <aside className={isOwner ? "sidebar owner-sidebar" : "sidebar employer-sidebar"}>
        <div className={isOwner ? "brand-card owner-card" : "brand-card employer-card"}>
          {isOwner ? (
            <>
              <div className="badge-row">
                <p className="eyebrow">OWNER WORKSPACE</p>
              </div>
              <h1>{profile.profile_name || "Kevin Langenmair"}</h1>
              <p className="access-note">Angemeldet als {formatAccessLabel(user.display_name, user.role)}</p>
            </>
          ) : (
            <>
              <h1>{profile.profile_name || "Kevin Langenmair"}</h1>
              {employerProfileImageUrl ? (
                <img className="profile-image" src={employerProfileImageUrl} alt={profile.profile_name || "Profilbild"} />
              ) : null}
              <p className="eyebrow emphasis employer-access-badge">ARBEITGEBER-ZUGANG</p>
              <p className="access-note">Angemeldet als {formatAccessLabel(user.display_name, user.role)}</p>
            </>
          )}
        </div>

        <SessionList
          sessions={sessions}
          activeSessionId={activeSessionId}
          onSelect={handleSessionSelect}
          onCreate={handleNewSession}
          onDelete={handleDeleteSession}
          isOwner={isOwner}
        />

        {isOwner ? (
          <OwnerKnowledgePanel
            documents={documents}
            indexStatus={indexStatus}
            uploadLoading={uploadLoading}
            reindexLoading={reindexLoading}
            embeddingResetLoading={embeddingResetLoading}
            resetLoading={resetRagLoading}
            systemStatus={systemStatus}
            feedback={adminFeedback}
            onUpload={handleUploadDocuments}
            onReindex={handleReindex}
            onResetEmbeddings={handleResetEmbeddings}
            onResetRag={handleResetRag}
          />
        ) : (
          <div className="panel knowledge-panel employer-knowledge-panel">
            <h2>Wissensbasis</h2>
            <p className="muted">
              Letzter Indexlauf: {indexStatus?.indexed_at ? formatDate(indexStatus.indexed_at) : "noch nicht erfolgt"}
            </p>
            <p className="muted">
              Dokumente: {indexStatus?.document_count ?? documents.length} | Chunks: {indexStatus?.chunk_count ?? 0}
            </p>
          </div>
        )}

        <button className="secondary-button" onClick={handleLogout}>
          Abmelden
        </button>
      </aside>

      <section className={isOwner ? "chat-stage owner-chat-stage" : "chat-stage employer-chat-stage"}>
        <div className={isOwner ? "chat-top-grid owner-chat-top" : "chat-top-grid"}>
          <div className={isOwner ? "owner-chat-main-column" : undefined}>
          <header className={isOwner ? "chat-header owner-chat-header" : "chat-header employer-chat-header"}>
            <div>
              <p className={isOwner ? "eyebrow" : "eyebrow emphasis"}>{isOwner ? "MAMMOUTH MULTI-MODEL CHAT" : "RAG-ABFRAGE"}</p>
              <h2>{isOwner ? "Chat, RAG und Bildmodelle" : "Fragen zu Bewerbungsunterlagen"}</h2>
            </div>
            <p className="muted">
              {isOwner
                ? "Es werden ausschließlich Modelle aus dem aktuellen Mammouth-Katalog angeboten."
                : "Dieser Zugang nutzt ausschließlich das RAG-Modell für dokumentbasierte Antworten."}
            </p>
            {!isOwner ? (
              <p className="disclaimer chat-disclaimer">
                Hinweis: Trotz dokumentbasierter Auswertung kann wegen möglicher Halluzinationen der Modelle keine
                hundertprozentige Garantie für die Richtigkeit aller Angaben gegeben werden.
              </p>
            ) : null}
          </header>

          {isOwner ? (
            <OwnerControls
              modelOptions={ownerModelOptions}
              selectedFamily={selectedFamily}
              selectedModel={selectedModel}
              setSelectedFamily={setSelectedFamily}
              setSelectedModel={setSelectedModel}
              className="owner-top-toolbar"
            />
          ) : null}
          </div>

          {isOwner ? (
            <OwnerUserPanel
              users={managedUsers}
              onCreate={handleCreateUser}
              loading={userCreateLoading}
              className="owner-stage-user-panel"
            />
          ) : null}
        </div>

        {!messages.length && isOwner ? (
          <p className="owner-chat-hint muted">
            Starte eine Unterhaltung und wechsle bei Bedarf zwischen Flaggschiff-, effizienten, RAG- oder Bildmodellen.
          </p>
        ) : null}

        <div className="message-list">
          {!messages.length && !isOwner ? (
            <div className="empty-state">
              <p>
                Stellen Sie eine konkrete Frage zu Erfahrung, Projekten, Skills oder Motivation.
              </p>
            </div>
          ) : null}
          {messages.map((message) => (
            <MessageItem key={message.id} message={message} isOwner={isOwner} />
          ))}
        </div>

        {error ? <p className="chat-error error-text">{error}</p> : null}

        <form className="composer composer-sticky" onSubmit={handleSend}>
          <div className="composer-row">
            <div className="composer-input-shell">
              <textarea
                ref={composerRef}
                rows="1"
                placeholder={
                  isOwner
                    ? "Schreibe eine Nachricht oder einen Bildprompt. Für RAG möglichst konkret nach Unterlagen, Projekten oder Skills fragen."
                    : "Zum Beispiel: Welche Projekte zeigen praktische Erfahrung mit Python, APIs oder Automatisierung?"
                }
                value={draft}
                onChange={(event) => {
                  setDraft(event.target.value);
                  resizeComposer(event.target);
                }}
                onKeyDown={handleComposerKeyDown}
              />
            </div>
            <button type="submit" disabled={chatLoading || workspaceLoading || !(activeModel || selectedModel)}>
              {chatLoading ? "Antwort wird erstellt..." : "Senden"}
            </button>
          </div>
        </form>
      </section>
    </main>
  );
}

export default App;
