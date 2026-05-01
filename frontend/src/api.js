// Central fetch wrapper so credentials, JSON handling and API error mapping
// stay consistent across the UI.
async function request(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const response = await fetch(path, {
    credentials: "include",
    headers,
    ...options,
  });

  const isJson = response.headers.get("content-type")?.includes("application/json");
  const payload = isJson ? await response.json() : null;
  const textPayload = isJson ? "" : await response.text();

  if (!response.ok) {
    const readableText = textPayload.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim();
    const genericServerError = /^(?:\d+\s+)?Internal Server Error(?:\s+(?:\d+\s+)?Internal Server Error)?/i;
    const fallbackMessage =
      response.status >= 500 && genericServerError.test(readableText)
        ? `Serverfehler (${response.status}). Prüfe die Server-Logs für Details.`
        : readableText || `Request failed with status ${response.status}`;
    const error = new Error(payload?.error || fallbackMessage);
    error.status = response.status;
    error.payload = payload;
    throw error;
  }

  return payload;
}

export const api = {
  me: () => request("/api/auth/me"),
  login: (username, password) =>
    request("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),
  logout: () =>
    request("/api/auth/logout", {
      method: "POST",
    }),
  health: () => request("/api/health"),
  documents: () => request("/api/documents"),
  models: () => request("/api/models"),
  adminUsers: () => request("/api/admin/users"),
  systemStatus: () => request("/api/admin/system-status"),
  reindex: () =>
    request("/api/admin/reindex", {
      method: "POST",
    }),
  resetEmbeddings: () =>
    request("/api/admin/reset-embeddings", {
      method: "POST",
    }),
  resetRag: () =>
    request("/api/admin/reset-rag", {
      method: "POST",
    }),
  uploadDocuments: (files) => {
    const formData = new FormData();
    files.forEach((file) => formData.append("files", file));
    return request("/api/admin/documents/upload", {
      method: "POST",
      body: formData,
    });
  },
  createUser: (username, password, role, displayName) =>
    request("/api/admin/users", {
      method: "POST",
      body: JSON.stringify({ username, password, role, display_name: displayName }),
    }),
  sessions: () => request("/api/sessions"),
  session: (sessionId) => request(`/api/sessions/${sessionId}`),
  deleteSession: (sessionId) =>
    request(`/api/sessions/${sessionId}`, {
      method: "DELETE",
    }),
  createSession: (title, chatMode, selectedModel) =>
    request("/api/sessions", {
      method: "POST",
      body: JSON.stringify({ title, chat_mode: chatMode, selected_model: selectedModel }),
    }),
  messages: (sessionId) => request(`/api/sessions/${sessionId}/messages`),
  chat: (message, sessionId, chatMode, selectedModel) =>
    request("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message,
        session_id: sessionId,
        chat_mode: chatMode,
        selected_model: selectedModel,
      }),
    }),
  heatLoadProjects: () => request("/api/heizlast/projects"),
  createHeatLoadProject: (title) =>
    request("/api/heizlast/projects", {
      method: "POST",
      body: JSON.stringify({ title }),
    }),
  heatLoadProject: (projectId) => request(`/api/heizlast/projects/${projectId}`),
  updateHeatLoadProject: (projectId, project) =>
    request(`/api/heizlast/projects/${projectId}`, {
      method: "PUT",
      body: JSON.stringify({ project }),
    }),
  deleteHeatLoadProject: (projectId) =>
    request(`/api/heizlast/projects/${projectId}`, {
      method: "DELETE",
    }),
  heatLoadClimate: (postalCode) => request(`/api/heizlast/climate/${encodeURIComponent(postalCode)}`),
  analyzeHeatLoadPlan: (projectId, files, selectedModel = "") => {
    const formData = new FormData();
    files.forEach((file) => formData.append("files", file));
    if (selectedModel) {
      formData.append("selected_model", selectedModel);
    }
    return request(`/api/heizlast/projects/${projectId}/analyze-plan`, {
      method: "POST",
      body: formData,
    });
  },
  heatLoadRagContext: (projectId, query) =>
    request(`/api/heizlast/projects/${projectId}/rag-context`, {
      method: "POST",
      body: JSON.stringify({ query }),
    }),
};
