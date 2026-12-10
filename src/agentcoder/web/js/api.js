// Thin client for the Multi-Agent Coder API.

async function request(method, url, body) {
  const init = { method, headers: {} };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const res = await fetch(url, init);
  const type = res.headers.get("content-type") || "";
  const data = type.includes("application/json") ? await res.json() : await res.text();
  if (!res.ok) {
    const detail = data && data.detail !== undefined ? data.detail : data;
    throw new Error(typeof detail === "string" ? detail : Array.isArray(detail) ? detail.map((d) => d.msg).join("; ") : res.statusText);
  }
  return data;
}

export const api = {
  settings: () => request("GET", "/api/settings"),
  saveSettings: (patch) => request("PUT", "/api/settings", patch),
  agents: () => request("GET", "/api/agents"),
  samples: () => request("GET", "/api/samples"),
  models: (provider, probe = {}) => request("POST", `/api/providers/${encodeURIComponent(provider)}/models`, probe),
  testProvider: (body) => request("POST", "/api/providers/test", body),
  ollamaModels: (baseUrl) => request("GET", `/api/ollama/models${baseUrl ? `?base_url=${encodeURIComponent(baseUrl)}` : ""}`),
  runs: () => request("GET", "/api/runs"),
  run: (id) => request("GET", `/api/runs/${id}`),
  createRun: (form) => request("POST", "/api/runs", form),
  cancelRun: (id) => request("POST", `/api/runs/${id}/cancel`),
  deleteRun: (id) => request("DELETE", `/api/runs/${id}`),
  respond: (id, requestId, response) => request("POST", `/api/runs/${id}/respond/${requestId}`, { response }),
  files: (id) => request("GET", `/api/runs/${id}/files`),
  file: (id, path) => request("GET", `/api/runs/${id}/file?path=${encodeURIComponent(path)}`),
};

// Streams Ollama pull progress (NDJSON) to onProgress. Throws on error.
export async function pullOllamaModel(model, baseUrl, onProgress) {
  const res = await fetch("/api/ollama/pull", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model, base_url: baseUrl || null }),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || res.statusText);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let succeeded = false;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index;
      while ((index = buffer.indexOf("\n")) >= 0) {
        const line = buffer.slice(0, index).trim();
        buffer = buffer.slice(index + 1);
        if (!line) continue;
        const progress = JSON.parse(line);
        if (progress.error) throw new Error(progress.error);
        if (progress.status === "success") succeeded = true;
        onProgress(progress);
      }
    }
  } finally {
    reader.releaseLock();
  }
  if (!succeeded) throw new Error("The download ended before Ollama reported success.");
}

export function wsUrl(path) {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}${path}`;
}
