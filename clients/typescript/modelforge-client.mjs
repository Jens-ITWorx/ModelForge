import { open } from "node:fs/promises";

export class ModelForgeError extends Error {
  constructor(code, message, status = 0, correlationId = null) {
    super(message); this.name = "ModelForgeError"; this.code = code;
    this.status = status; this.correlationId = correlationId;
  }
}

/** Node.js 20+. Capability-only, bounded requests, no redirects or inference retries. */
export class ModelForgeClient {
  #token;
  constructor(baseUrl, token, capability, { timeoutMs = 60000, allowHttp = false } = {}) {
    const url = new URL(baseUrl);
    if (!((allowHttp && url.protocol === "http:") || url.protocol === "https:") || url.username || url.password || url.search || url.hash || url.pathname !== "/") throw new TypeError("Use a gateway origin; HTTP requires allowHttp: true");
    if (!/^[a-z][a-z0-9_.]*@[1-9][0-9]*$/.test(capability)) throw new TypeError("Use an exact versioned capability key");
    if (!/^mf_[A-Za-z0-9_-]{48}$/.test(token)) throw new TypeError("Use a scoped ModelForge service credential");
    if (!Number.isFinite(timeoutMs) || timeoutMs <= 0 || timeoutMs > 300000) throw new TypeError("timeoutMs must be between 0 and 300000");
    this.baseUrl = url.origin; this.capability = capability; this.timeoutMs = timeoutMs; this.#token = token;
  }
  static async fromEnv(options = {}) {
    const file = await open(process.env.MODELFORGE_TOKEN_FILE, "r");
    let token;
    try { const buffer = Buffer.alloc(513); const { bytesRead } = await file.read(buffer); token = buffer.subarray(0, bytesRead).toString("utf8").trim(); }
    finally { await file.close(); }
    return new ModelForgeClient(process.env.MODELFORGE_URL, token, process.env.MODELFORGE_CAPABILITY, { allowHttp: process.env.MODELFORGE_ALLOW_HTTP === "true", ...options });
  }
  async #request(suffix, payload) {
    let response;
    let raw;
    try {
      response = await fetch(`${this.baseUrl}/api/v1/capabilities/${encodeURIComponent(this.capability)}/${suffix}`, {
        method: payload === undefined ? "GET" : "POST", redirect: "error", credentials: "omit",
        signal: AbortSignal.timeout(this.timeoutMs),
        headers: { Authorization: `Bearer ${this.#token}`, "Content-Type": "application/json" },
        body: payload === undefined ? undefined : JSON.stringify(payload),
      });
      const reader = response.body?.getReader();
      const chunks = []; let size = 0;
      if (reader) { try { while (true) {
        const { done, value } = await reader.read(); if (done) break;
        size += value.length;
        if (size > 8 * 1024 * 1024) { await reader.cancel(); throw new ModelForgeError("RESPONSE_TOO_LARGE", "Gateway response exceeds the client limit"); }
        chunks.push(value);
      } } finally { reader.releaseLock(); } }
      raw = Buffer.concat(chunks).toString("utf8");
    } catch (error) {
      if (error instanceof ModelForgeError) throw error;
      throw new ModelForgeError("TRANSPORT_ERROR", "Gateway connection failed or timed out");
    }
    let data;
    try { data = JSON.parse(raw); } catch { throw new ModelForgeError("INVALID_RESPONSE", "Gateway response is not JSON", response.status, response.headers.get("X-Correlation-ID")); }
    if (!response.ok) {
      const nestedError = data?.error;
      const error = nestedError !== null && typeof nestedError === "object" ? nestedError : data;
      const code = typeof error?.code === "string" ? error.code : "HTTP_ERROR";
      const message = typeof error?.message === "string" ? error.message : "Gateway request refused";
      throw new ModelForgeError(
        code,
        message,
        response.status,
        error?.correlation_id ?? response.headers.get("X-Correlation-ID"),
      );
    }
    return data;
  }
  health() { return this.#request("check"); }
  invoke(payload) { return this.#request("invoke", payload); }
}
