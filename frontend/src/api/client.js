const API_BASE = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");
const WS_BASE = API_BASE.replace(/^http/i, "ws");

async function handleResponse(res) {
  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body && body.detail) {
        message = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // Ignore JSON parse failure
    }
    throw new Error(message);
  }
  return res.json();
}

export async function fetchClients() {
  const res = await fetch(`${API_BASE}/api/clients`);
  return handleResponse(res);
}

export async function startSession(clientId) {
  const res = await fetch(`${API_BASE}/api/sessions/start`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ client_id: clientId }),
  });
  return handleResponse(res);
}

export async function submitDecision(threadId, decision) {
  const res = await fetch(`${API_BASE}/api/sessions/${encodeURIComponent(threadId)}/decision`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision }),
  });
  return handleResponse(res);
}

export async function runWhatIf(clientId, payload) {
  const res = await fetch(`${API_BASE}/api/clients/${encodeURIComponent(clientId)}/what-if`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleResponse(res);
}

export async function fetchAuditLogs(clientId) {
  const res = await fetch(`${API_BASE}/api/audit/${encodeURIComponent(clientId)}`);
  return handleResponse(res);
}

export function connectSessionStream(clientId, onEvent, onError, onClose) {
  const ws = new WebSocket(`${WS_BASE}/ws/sessions/${encodeURIComponent(clientId)}`);
  ws.onmessage = (event) => {
    try {
      const parsed = JSON.parse(event.data);
      if (onEvent) onEvent(parsed);
    } catch (err) {
      if (onError) onError(err);
    }
  };
  ws.onerror = (err) => {
    if (onError) onError(err);
  };
  ws.onclose = () => {
    if (onClose) onClose();
  };
  return ws;
}
