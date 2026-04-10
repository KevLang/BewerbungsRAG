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
        <p className="eyebrow">GESCHUETZTER ZUGANG</p>
        <h1>Bewerbungs-Chat</h1>
        <p className="intro">
          Owner erhalten ein freies Mammouth-Chat-Frontend. Arbeitgeber erhalten einen eingeschraenkten RAG-Zugang.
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
            {loading ? "Anmeldung laeuft..." : "Anmelden"}
          </button>
        </form>
        {error ? <p className="error-text">{error}</p> : null}
      </section>
    </main>
  );
}

function SessionList({ sessions, activeSessionId, onSelect, onCreate }) {
  return (
    <div className="panel">
      <div className="panel-header">
        <h2>Gespraeche</h2>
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
            <span>{chatSession.chat_mode} | {chatSession.selected_model || "kein Modell"}</span>
            <span>{formatDate(chatSession.updated_at)}</span>
          </button>
        ))}
        {!sessions.length ? <p className="muted">Noch keine gespeicherten Gespraeche.</p> : null}
      </div>
    </div>
  );
}

function OwnerControls({
  modelOptions,
  selectedMode,
  selectedModel,
  customModel,
  setSelectedMode,
  setSelectedModel,
  setCustomModel,
}) {
  const filteredOptions = modelOptions.filter((model) => model.mode === selectedMode);

  return (
    <div className="panel">
      <h2>Owner-Steuerung</h2>
      <div className="control-grid">
        <label>
          Modus
          <select value={selectedMode} onChange={(event) => setSelectedMode(event.target.value)}>
            <option value="chat">Freier Chat</option>
            <option value="rag">RAG</option>
            <option value="image">Bildgenerator</option>
          </select>
        </label>
        <label>
          Modell
          <select value={selectedModel} onChange={(event) => setSelectedModel(event.target.value)}>
            {filteredOptions.map((model) => (
              <option key={`${model.id}-${model.mode}`} value={model.id}>
                {model.label}
              </option>
            ))}
            <option value="__custom__">Eigenes Modell</option>
          </select>
        </label>
        {selectedModel === "__custom__" ? (
          <label className="full-width">
            Eigene Mammouth Modell-ID
            <input
              value={customModel}
              onChange={(event) => setCustomModel(event.target.value)}
              placeholder="z. B. nanobanana oder ein anderes Mammouth-Modell"
            />
          </label>
        ) : null}
      </div>
    </div>
  );
}

function MessageItem({ message }) {
  const images = message.metadata?.images || [];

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
      {message.role === "assistant" && message.metadata?.sources?.length ? (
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
  const [error, setError] = useState("");
  const [profile, setProfile] = useState({ profile_name: "", profile_tagline: "" });
  const [user, setUser] = useState(null);
  const [documents, setDocuments] = useState([]);
  const [indexStatus, setIndexStatus] = useState(null);
  const [sessions, setSessions] = useState([]);
  const [activeSessionId, setActiveSessionId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [chatLoading, setChatLoading] = useState(false);
  const [models, setModels] = useState([]);
  const [selectedMode, setSelectedMode] = useState("chat");
  const [selectedModel, setSelectedModel] = useState("");
  const [customModel, setCustomModel] = useState("");

  const isOwner = user?.role === "owner";
  const activeModel = selectedModel === "__custom__" ? customModel.trim() : selectedModel;

  const ownerModelOptions = useMemo(
    () => models.filter((model) => model.owner_access !== false),
    [models],
  );

  function applyModelSelection(mode, model, availableModels = ownerModelOptions, roleOverride = user?.role) {
    if (roleOverride !== "owner") {
      setSelectedMode("rag");
      setSelectedModel(model || "");
      setCustomModel("");
      return;
    }

    setSelectedMode(mode || "chat");
    const exists = availableModels.some((item) => item.mode === (mode || "chat") && item.id === model);
    if (exists) {
      setSelectedModel(model || "");
      setCustomModel("");
    } else {
      setSelectedModel("__custom__");
      setCustomModel(model || "");
    }
  }

  async function loadWorkspace(preferredSessionId = null, roleOverride = null) {
    const role = roleOverride || user?.role;
    const ownerView = role === "owner";
    setWorkspaceLoading(true);
    try {
      const baseCalls = [api.health(), api.sessions(), api.models()];
      if (ownerView) {
        baseCalls.push(api.documents());
      }

      const results = await Promise.all(baseCalls);
      const health = results[0];
      const sessionsPayload = results[1];
      const modelsPayload = results[2];
      const docsPayload = ownerView ? results[3] : null;

      setProfile({
        profile_name: health.profile_name,
        profile_tagline: health.profile_tagline,
      });
      setModels(modelsPayload.models || []);
      setSessions(sessionsPayload.sessions || []);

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
          });
          setModels(me.models || []);
          applyModelSelection(me.default_mode || (me.user.role === "employer" ? "rag" : "chat"), me.default_model || "", me.models || [], me.user.role);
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
      applyModelSelection(me.default_mode || (payload.user.role === "employer" ? "rag" : "chat"), me.default_model || "", me.models || [], payload.user.role);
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
    setSessions([]);
    setMessages([]);
    setDocuments([]);
    setModels([]);
    setActiveSessionId(null);
    setDraft("");
  };

  const handleSessionSelect = async (sessionId) => {
    setActiveSessionId(sessionId);
    const [messagesPayload, sessionPayload] = await Promise.all([api.messages(sessionId), api.session(sessionId)]);
    setMessages(messagesPayload.messages || []);
    applyModelSelection(sessionPayload.chat_mode || "chat", sessionPayload.selected_model || "");
  };

  const handleNewSession = async () => {
    const payload = await api.createSession("Neue Unterhaltung", isOwner ? selectedMode : "rag", activeModel);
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
      metadata: { mode: isOwner ? selectedMode : "rag", model: activeModel },
      created_at: new Date().toISOString(),
    };

    setMessages((current) => [...current, optimisticUserMessage]);
    const question = draft.trim();
    setDraft("");
    setChatLoading(true);
    setError("");

    try {
      const payload = await api.chat(
        question,
        activeSessionId,
        isOwner ? selectedMode : "rag",
        isOwner ? activeModel : selectedModel,
      );

      const assistantMessage = {
        id: `assistant-${Date.now()}`,
        role: "assistant",
        content: payload.answer,
        metadata: {
          sources: payload.sources || [],
          images: payload.images || [],
          model: payload.selected_model || activeModel,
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
      setSelectedMode("rag");
      return;
    }

    const compatible = ownerModelOptions.filter((model) => model.mode === selectedMode);
    if (selectedModel !== "__custom__" && compatible.length && !compatible.some((model) => model.id === selectedModel)) {
      setSelectedModel(compatible[0].id);
    }
  }, [selectedMode, selectedModel, ownerModelOptions, isOwner]);

  if (booting) {
    return <main className="loading-shell">Lade Anwendung...</main>;
  }

  if (!user) {
    return <LoginView onLogin={handleLogin} loading={authLoading} error={error} />;
  }

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div>
          <p className="eyebrow">{isOwner ? "OWNER WORKSPACE" : "ARBEITGEBER-ZUGANG"}</p>
          <h1>{profile.profile_name || "Profil"}</h1>
          <p className="muted">{profile.profile_tagline}</p>
          <p className="muted">Angemeldet als {user.display_name} ({user.role})</p>
        </div>

        <SessionList
          sessions={sessions}
          activeSessionId={activeSessionId}
          onSelect={handleSessionSelect}
          onCreate={handleNewSession}
        />

        <button className="secondary-button" onClick={handleLogout}>
          Abmelden
        </button>
      </aside>

      <section className="chat-stage">
        <header className="chat-header">
          <div>
            <p className="eyebrow">{isOwner ? "MAMMOUTH MULTI-MODEL CHAT" : "RAG-ABFRAGE"}</p>
            <h2>{isOwner ? "Freier Chat, RAG und Bildgeneratoren" : "Fragen zu Bewerbungsunterlagen"}</h2>
          </div>
          <p className="muted">
            {isOwner
              ? "Owner koennen Textmodelle, RAG oder Bildmodelle waehlen. Arbeitgeber bleiben serverseitig auf RAG beschraenkt."
              : "Dieser Zugang nutzt ausschliesslich das RAG-Modell fuer dokumentbasierte Antworten."}
          </p>
        </header>

        {isOwner ? (
          <OwnerControls
            modelOptions={ownerModelOptions}
            selectedMode={selectedMode}
            selectedModel={selectedModel}
            customModel={customModel}
            setSelectedMode={setSelectedMode}
            setSelectedModel={setSelectedModel}
            setCustomModel={setCustomModel}
          />
        ) : null}

        <div className="message-list">
          {!messages.length ? (
            <div className="empty-state">
              <p>
                {isOwner
                  ? "Starte eine Unterhaltung, waehle bei Bedarf ein anderes Mammouth-Modell oder wechsle in den RAG-Modus."
                  : "Stelle eine konkrete Frage zu Erfahrung, Projekten, Skills oder Motivation."}
              </p>
            </div>
          ) : null}
          {messages.map((message) => (
            <MessageItem key={message.id} message={message} />
          ))}
        </div>

        <form className="composer" onSubmit={handleSend}>
          <textarea
            rows="4"
            placeholder={
              isOwner
                ? "Schreibe eine Nachricht oder einen Bildprompt. Bei RAG bitte konkrete Fragen zu deinen Unterlagen stellen."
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
                  : `Aktueller Modus: ${isOwner ? selectedMode : "rag"} | Modell: ${activeModel || selectedModel || "unbekannt"}`}
              </span>
            )}
            <button type="submit" disabled={chatLoading || (isOwner && selectedModel === "__custom__" && !customModel.trim())}>
              {chatLoading ? "Antwort wird erstellt..." : "Senden"}
            </button>
          </div>
        </form>
      </section>

      <aside className="info-rail">
        <div className="panel">
          <h2>Wissensbasis</h2>
          <p className="muted">
            Letzter Indexlauf: {indexStatus?.indexed_at ? formatDate(indexStatus.indexed_at) : "noch nicht erfolgt"}
          </p>
          <p className="muted">
            Dokumente: {indexStatus?.document_count ?? documents.length} | Chunks: {indexStatus?.chunk_count ?? 0}
          </p>
        </div>

        <div className="panel">
          <h2>Verfuegbare Modelle</h2>
          {(isOwner ? ownerModelOptions : models).map((model) => (
            <div key={`${model.id}-${model.mode}`} className="doc-item">
              <strong>{model.label}</strong>
              <span>{model.mode}</span>
              <span>{model.description}</span>
            </div>
          ))}
        </div>

        {isOwner ? (
          <div className="panel docs-panel">
            <h2>Hinterlegte Dokumente</h2>
            {documents.map((document) => (
              <div key={document.id} className="doc-item">
                <strong>{document.title}</strong>
                <span>{document.relative_path}</span>
              </div>
            ))}
            {!documents.length ? <p className="muted">Keine Dokumente indiziert.</p> : null}
          </div>
        ) : null}
      </aside>
    </main>
  );
}

export default App;
