const API_BASE = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/$/, "");
const WS_BASE = API_BASE.replace(/^http/i, "ws");
const API_KEY = import.meta.env.VITE_API_KEY || "dev-fiduciary-key";
const ADVISOR_ID = import.meta.env.VITE_ADVISOR_ID || "ria-lead-01";

function authHeaders(extra = {}) {
  return {
    "X-API-Key": API_KEY,
    "X-Advisor-Id": ADVISOR_ID,
    ...extra,
  };
}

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

export async function fetchHealth() {
  const res = await fetch(`${API_BASE}/health`);
  return handleResponse(res);
}

export async function fetchClients() {
  const res = await fetch(`${API_BASE}/api/clients`, {
    headers: authHeaders(),
  });
  return handleResponse(res);
}

export async function startSession(clientId) {
  const res = await fetch(`${API_BASE}/api/sessions/start`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ client_id: clientId }),
  });
  return handleResponse(res);
}

export async function submitDecision(threadId, decision) {
  const res = await fetch(`${API_BASE}/api/sessions/${encodeURIComponent(threadId)}/decision`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify({ decision }),
  });
  return handleResponse(res);
}

export async function runWhatIf(clientId, payload) {
  const res = await fetch(`${API_BASE}/api/clients/${encodeURIComponent(clientId)}/what-if`, {
    method: "POST",
    headers: authHeaders({ "Content-Type": "application/json" }),
    body: JSON.stringify(payload),
  });
  return handleResponse(res);
}

export async function fetchAuditLogs(clientId) {
  const res = await fetch(`${API_BASE}/api/audit/${encodeURIComponent(clientId)}`, {
    headers: authHeaders(),
  });
  return handleResponse(res);
}

export function connectSessionStream(clientId, onEvent, onError, onClose) {
  const params = new URLSearchParams({
    api_key: API_KEY,
    advisor_id: ADVISOR_ID,
  });
  const ws = new WebSocket(
    `${WS_BASE}/ws/sessions/${encodeURIComponent(clientId)}?${params.toString()}`
  );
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
