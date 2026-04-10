const defaultHeaders = {
  "Content-Type": "application/json",
};

async function request(path, options = {}) {
  const response = await fetch(path, {
    credentials: "include",
    headers: defaultHeaders,
    ...options,
  });

  const isJson = response.headers.get("content-type")?.includes("application/json");
  const payload = isJson ? await response.json() : null;

  if (!response.ok) {
    throw new Error(payload?.error || `Request failed with status ${response.status}`);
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
  createUser: (username, password, role, displayName) =>
    request("/api/admin/users", {
      method: "POST",
      body: JSON.stringify({ username, password, role, display_name: displayName }),
    }),
  sessions: () => request("/api/sessions"),
  session: (sessionId) => request(`/api/sessions/${sessionId}`),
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
};
