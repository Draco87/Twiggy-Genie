const TOKEN_KEY = "twiggy_token";

export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (t) => (t ? localStorage.setItem(TOKEN_KEY, t) : localStorage.removeItem(TOKEN_KEY));

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function failure(res) {
  const body = await res.json().catch(() => ({}));
  if (body.error) return new ApiError(res.status, body.error.code, body.error.reason);
  if (Array.isArray(body.detail)) {
    const { loc, msg } = body.detail[0];
    return new ApiError(res.status, "INVALID", `${loc[loc.length - 1]}: ${msg}`);
  }
  return new ApiError(res.status, "HTTP", `The server answered ${res.status}. Try again.`);
}

function send(method, path, body) {
  return fetch(`/api${path}`, {
    method,
    headers: {
      ...(body ? { "Content-Type": "application/json" } : {}),
      ...(getToken() ? { Authorization: `Bearer ${getToken()}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  }).catch(() => {
    throw new ApiError(0, "OFFLINE", "Can't reach Twiggy. Check your connection and try again.");
  });
}

export async function api(method, path, body) {
  const res = await send(method, path, body);
  if (!res.ok) throw await failure(res);
  return res.json();
}

/** Send one chat message; onEvent gets each server-sent event as it arrives. */
export async function chat(message, conversationId, onEvent) {
  const res = await send("POST", "/chat", { message, conversation_id: conversationId });
  if (!res.ok) throw await failure(res);
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let finished = false;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += value;
      const parts = buffer.split("\n\n");
      buffer = parts.pop();
      for (const part of parts) {
        if (!part.startsWith("data: ")) continue; // ": ping" keeps the connection open
        const event = JSON.parse(part.slice(6));
        if (event.type === "done" || event.type === "error") finished = true;
        onEvent(event);
      }
    }
  } catch {
    finished = false;
  }
  if (!finished) throw new ApiError(0, "CUT_OFF", "The connection dropped. Reload to see the rest of the reply.");
}
