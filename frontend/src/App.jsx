import { useEffect, useMemo, useState } from "react";
import { api } from "./api";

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
        <p className="eyebrow">GESCHÜTZTER ZUGANG</p>
        <h1>Bewerbungs-Chat</h1>
        <p className="intro">
          Owner erhalten ein flexibles Mammouth-Frontend. Arbeitgeber erhalten einen dokumentbasierten RAG-Zugang.
        </p>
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
            {loading ? "Anmeldung läuft..." : "Anmelden"}
          </button>
        </form>
        {error ? <p className="error-text">{error}</p> : null}
      </section>
    </main>
  );
}

function SessionList({ sessions, activeSessionId, onSelect, onCreate, isOwner }) {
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
          <button
            key={chatSession.id}
            className={chatSession.id === activeSessionId ? "session-item active" : "session-item"}
            onClick={() => onSelect(chatSession.id)}
          >
            <strong>{chatSession.title}</strong>
            <span>{isOwner ? chatSession.selected_model || "kein Modell" : "Dokumentbasierte Antwort"}</span>
            <span>{formatDate(chatSession.updated_at)}</span>
          </button>
        ))}
        {!sessions.length ? <p className="muted">Noch keine gespeicherten Gespräche.</p> : null}
      </div>
    </div>
  );
}

function OwnerControls({ modelOptions, selectedFamily, selectedModel, setSelectedFamily, setSelectedModel }) {
  const familyOrder = ["flagship", "balanced", "efficient", "vision", "rag", "image"];
  const families = familyOrder.filter((family) => modelOptions.some((model) => model.family === family));
  const filteredOptions = modelOptions.filter((model) => model.family === selectedFamily);
  const selectedSpec = filteredOptions.find((model) => model.id === selectedModel) || filteredOptions[0];

  return (
    <div className="owner-toolbar">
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

function OwnerUserPanel({ users, onCreate, loading }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState("employer");

  const submit = async (event) => {
    event.preventDefault();
    await onCreate({ username, displayName, password, role });
    setUsername("");
    setDisplayName("");
    setPassword("");
    setRole("employer");
  };

  return (
    <div className="panel user-admin-panel">
      <h2>Zugänge</h2>
      <form className="user-form" onSubmit={submit}>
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
            <option value="owner">Owner</option>
          </select>
        </label>
        <button type="submit" disabled={loading}>
          {loading ? "Wird erstellt..." : "Nutzer anlegen"}
        </button>
      </form>
      <div className="user-list">
        {users.map((entry) => (
          <div key={`${entry.username}-${entry.role}`} className="user-row">
            <strong>{entry.display_name || entry.username}</strong>
            <span>{entry.username}</span>
            <span>{entry.role}</span>
          </div>
        ))}
      </div>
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
  const [models, setModels] = useState([]);
  const [selectedFamily, setSelectedFamily] = useState("flagship");
  const [selectedModel, setSelectedModel] = useState("");

  const isOwner = user?.role === "owner";

  const ownerModelOptions = useMemo(() => models.filter((model) => model.owner_access !== false), [models]);

  const activeModelSpec = useMemo(
    () => ownerModelOptions.find((model) => model.id === selectedModel) || models.find((model) => model.id === selectedModel) || null,
    [models, ownerModelOptions, selectedModel],
  );

  const activeMode = isOwner ? activeModelSpec?.mode || "chat" : "rag";
  const activeModel = activeModelSpec?.id || selectedModel;

  function applyModelSelection(mode, model, availableModels = ownerModelOptions, roleOverride = user?.role) {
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

  async function loadWorkspace(preferredSessionId = null, roleOverride = null) {
    const role = roleOverride || user?.role;
    const ownerView = role === "owner";
    setWorkspaceLoading(true);
    try {
      const baseCalls = [api.health(), api.sessions(), api.models()];
      if (ownerView) {
        baseCalls.push(api.documents(), api.adminUsers());
      }

      const results = await Promise.all(baseCalls);
      const health = results[0];
      const sessionsPayload = results[1];
      const modelsPayload = results[2];
      const docsPayload = ownerView ? results[3] : null;
      const usersPayload = ownerView ? results[4] : null;

      setProfile({
        profile_name: health.profile_name,
        profile_tagline: health.profile_tagline,
        profile_image_url: health.profile_image_url || null,
      });
      setModels(modelsPayload.models || []);
      setSessions(sessionsPayload.sessions || []);
      if (ownerView) {
        setManagedUsers(usersPayload?.users || []);
      } else {
        setManagedUsers([]);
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
        const [messagesPayload, sessionPayload] = await Promise.all([api.messages(chosenSessionId), api.session(chosenSessionId)]);
        setMessages(messagesPayload.messages || []);
        applyModelSelection(sessionPayload.chat_mode || "chat", sessionPayload.selected_model || "", availableModels, role);
      } else {
        setMessages([]);
      }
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
          await loadWorkspace(null, me.user.role);
        }
      } catch (bootstrapError) {
        setError(bootstrapError.message);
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
      await loadWorkspace(null, payload.user.role);
    } catch (loginError) {
      setError(loginError.message);
    } finally {
      setAuthLoading(false);
      setBooting(false);
    }
  };

  const handleLogout = async () => {
    await api.logout();
    setUser(null);
    setManagedUsers([]);
    setSessions([]);
    setMessages([]);
    setDocuments([]);
    setModels([]);
    setActiveSessionId(null);
    setDraft("");
  };

  const handleCreateUser = async ({ username, displayName, password, role }) => {
    setUserCreateLoading(true);
    setError("");
    try {
      const payload = await api.createUser(username, password, role, displayName);
      setManagedUsers(payload.users || []);
    } catch (createError) {
      setError(createError.message);
    } finally {
      setUserCreateLoading(false);
    }
  };

  const handleSessionSelect = async (sessionId) => {
    setActiveSessionId(sessionId);
    const [messagesPayload, sessionPayload] = await Promise.all([api.messages(sessionId), api.session(sessionId)]);
    setMessages(messagesPayload.messages || []);
    applyModelSelection(sessionPayload.chat_mode || "chat", sessionPayload.selected_model || "");
  };

  const handleNewSession = async () => {
    const payload = await api.createSession("Neue Unterhaltung", activeMode, activeModel);
    setSessions((current) => [payload, ...current]);
    setActiveSessionId(payload.id);
    setMessages([]);
  };

  const handleSend = async (event) => {
    event.preventDefault();
    if (!draft.trim() || chatLoading) {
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
      setError(chatError.message);
      setMessages((current) => current.filter((message) => message.id !== optimisticUserMessage.id));
      setDraft(question);
    } finally {
      setChatLoading(false);
    }
  };

  useEffect(() => {
    if (!isOwner) {
      setSelectedFamily("rag");
      return;
    }

    const compatible = ownerModelOptions.filter((model) => model.family === selectedFamily);
    if (compatible.length && !compatible.some((model) => model.id === selectedModel)) {
      setSelectedModel(compatible[0].id);
    }
  }, [selectedFamily, selectedModel, ownerModelOptions, isOwner]);

  if (booting) {
    return <main className="loading-shell">Lade Anwendung...</main>;
  }

  if (!user) {
    return <LoginView onLogin={handleLogin} loading={authLoading} error={error} />;
  }

  return (
    <main className={isOwner ? "app-shell owner-layout" : "app-shell employer-layout"}>
      <aside className="sidebar">
        <div className={isOwner ? "brand-card" : "brand-card employer-card"}>
          <div className="badge-row">
            <p className={isOwner ? "eyebrow" : "eyebrow emphasis"}>{isOwner ? "OWNER WORKSPACE" : "ARBEITGEBER-ZUGANG"}</p>
          </div>
          {profile.profile_image_url && !isOwner ? (
            <img className="profile-image" src={profile.profile_image_url} alt={profile.profile_name || "Profilbild"} />
          ) : null}
          <h1>{profile.profile_name || "Profil"}</h1>
          <p className="muted">{profile.profile_tagline}</p>
          {isOwner ? (
            <p className="muted">Angemeldet als {user.display_name}</p>
          ) : (
            <div className="employer-summary">
              <p>Dokumentbasierte Auskunft zu Berufserfahrung, Projekten, Skills und Arbeitsweise.</p>
              <p>Antworten werden ausschließlich aus den hinterlegten Bewerbungsunterlagen erzeugt.</p>
              <p className="disclaimer">
                Hinweis: Trotz dokumentbasierter Auswertung kann wegen möglicher Halluzinationen der Modelle keine hundertprozentige Garantie für die Richtigkeit aller Angaben gegeben werden.
              </p>
              <p>Angemeldet als {user.display_name}</p>
            </div>
          )}
        </div>

        <SessionList
          sessions={sessions}
          activeSessionId={activeSessionId}
          onSelect={handleSessionSelect}
          onCreate={handleNewSession}
          isOwner={isOwner}
        />

        <div className="panel knowledge-panel">
          <h2>Wissensbasis</h2>
          <p className="muted">
            Letzter Indexlauf: {indexStatus?.indexed_at ? formatDate(indexStatus.indexed_at) : "noch nicht erfolgt"}
          </p>
          <p className="muted">
            Dokumente: {indexStatus?.document_count ?? documents.length} | Chunks: {indexStatus?.chunk_count ?? 0}
          </p>
          {isOwner ? (
            <div className="doc-list">
              {documents.map((document) => (
                <div key={document.id} className="doc-item">
                  <strong>{document.title}</strong>
                  <span>{document.relative_path}</span>
                </div>
              ))}
              {!documents.length ? <p className="muted">Keine Dokumente indiziert.</p> : null}
            </div>
          ) : (
            <p className="muted">Der Arbeitgeberzugang zeigt nur dokumentgestützte Antworten und keine internen Quelldetails.</p>
          )}
        </div>

        {isOwner ? <OwnerUserPanel users={managedUsers} onCreate={handleCreateUser} loading={userCreateLoading} /> : null}

        <button className="secondary-button" onClick={handleLogout}>
          Abmelden
        </button>
      </aside>

      <section className="chat-stage">
        <header className="chat-header">
          <div>
            <p className={isOwner ? "eyebrow" : "eyebrow emphasis"}>{isOwner ? "MAMMOUTH MULTI-MODEL CHAT" : "RAG-ABFRAGE"}</p>
            <h2>{isOwner ? "Chat, RAG und Bildmodelle" : "Fragen zu Bewerbungsunterlagen"}</h2>
          </div>
          <p className="muted">
            {isOwner
              ? "Es werden ausschließlich Modelle aus dem aktuellen Mammouth-Katalog angeboten."
              : "Dieser Zugang nutzt ausschließlich das RAG-Modell für dokumentbasierte Antworten."}
          </p>
        </header>

        {isOwner ? (
          <OwnerControls
            modelOptions={ownerModelOptions}
            selectedFamily={selectedFamily}
            selectedModel={selectedModel}
            setSelectedFamily={setSelectedFamily}
            setSelectedModel={setSelectedModel}
          />
        ) : null}

        <div className="message-list">
          {!messages.length ? (
            <div className="empty-state">
              <p>
                {isOwner
                  ? "Starte eine Unterhaltung und wechsle bei Bedarf zwischen Flaggschiff-, effizienten, RAG- oder Bildmodellen."
                  : "Stelle eine konkrete Frage zu Erfahrung, Projekten, Skills oder Motivation."}
              </p>
            </div>
          ) : null}
          {messages.map((message) => (
            <MessageItem key={message.id} message={message} isOwner={isOwner} />
          ))}
        </div>

        <form className="composer composer-sticky" onSubmit={handleSend}>
          <textarea
            rows="4"
            placeholder={
              isOwner
                ? "Schreibe eine Nachricht oder einen Bildprompt. Für RAG möglichst konkret nach Unterlagen, Projekten oder Skills fragen."
                : "Zum Beispiel: Welche Projekte zeigen praktische Erfahrung mit Python, APIs oder Automatisierung?"
            }
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <div className="composer-footer">
            {error ? (
              <p className="error-text">{error}</p>
            ) : (
              <span className="muted">
                {workspaceLoading
                  ? "Workspace wird synchronisiert..."
                  : `Aktueller Modus: ${activeMode} | Modell: ${activeModel || selectedModel || "unbekannt"}`}
              </span>
            )}
            <button type="submit" disabled={chatLoading || !selectedModel}>
              {chatLoading ? "Antwort wird erstellt..." : "Senden"}
            </button>
          </div>
        </form>
      </section>
    </main>
  );
}

export default App;
