import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ApiError, api, clearOperatorCredential, hasOperatorCredential,
  onOperatorSessionInvalidated, setOperatorCredential,
} from "./api";

afterEach(() => { clearOperatorCredential(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("admin audit timeline API", () => {
  it("sends only the bounded query fields over an admin-authenticated read", async () => {
    respondWith(200, { events: [], next_cursor: null, limit: 50 });
    await api.auditTimeline({
      principal: "alice admin", action: "MODEL_UPDATED", resource: "model-2", outcome: "success",
      occurred_after: "2026-09-23T08:00:00.000Z", occurred_before: "2026-09-23T09:00:00.000Z",
      correlation_id: "trace-2", limit: 50, cursor: "opaque-cursor",
    }, "audit-admin");

    const [input, init] = vi.mocked(fetch).mock.calls[0];
    const url = new URL(String(input));
    expect(url.pathname).toBe("/api/v1/admin/audit/events");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      principal: "alice admin", action: "MODEL_UPDATED", resource: "model-2", outcome: "success",
      occurred_after: "2026-09-23T08:00:00.000Z", occurred_before: "2026-09-23T09:00:00.000Z",
      correlation_id: "trace-2", limit: "50", cursor: "opaque-cursor",
    });
    expect(init?.method).toBeUndefined();
    expect(new Headers(init?.headers).get("X-ModelForge-Admin-Token")).toBe("audit-admin");
    expect(init?.credentials).toBe("omit");
  });
});

describe("LAB benchmark API", () => {
  it("uses an operator-authenticated no-store read for the pinned suite and actor history", async () => {
    respondWith(200, []);
    setOperatorCredential("operator-benchmark-test");

    await api.benchmarkSuites();
    await api.benchmarkRuns();

    expect(fetch).toHaveBeenCalledTimes(2);
    for (const [input, init] of vi.mocked(fetch).mock.calls) {
      const url = new URL(String(input));
      expect(url.pathname).toMatch(/^\/api\/v1\/lab\/benchmark-(suites|runs)$/);
      expect(new Headers(init?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-benchmark-test");
      expect(init?.cache).toBe("no-store");
      expect(init?.credentials).toBe("omit");
    }
    expect(new URL(String(vi.mocked(fetch).mock.calls[1][0])).searchParams.get("limit")).toBe("50");
  });

  it("reads the continuation cursor while keeping the history response body as a run list", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("[]", {
      status: 200,
      headers: { "X-Next-Cursor": "opaque-next-page" },
    }))));
    setOperatorCredential("operator-benchmark-test");

    const page = await api.benchmarkRunHistoryPage("opaque current cursor");

    const [input, init] = vi.mocked(fetch).mock.calls[0];
    const url = new URL(String(input));
    expect(url.pathname).toBe("/api/v1/lab/benchmark-runs");
    expect(Object.fromEntries(url.searchParams)).toEqual({ limit: "50", cursor: "opaque current cursor" });
    expect(page).toEqual({ runs: [], nextCursor: "opaque-next-page" });
    expect(init?.cache).toBe("no-store");
    expect(new Headers(init?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-benchmark-test");
  });

  it("sends the exact LAB run body with a required idempotency key and no-store semantics", async () => {
    respondWith(202, { id: "benchmark-1" });
    setOperatorCredential("operator-benchmark-test");
    const body = {
      capability: "rag.embedding@1" as const, suite_id: "suite-1",
      target: { deployment_candidate_id: "candidate-1", artifact_set_id: "artifact-1", runtime_profile_id: "profile-1", compute_node_id: "node-1", execution_approval_id: "approval-1" },
      deployment_id: "deployment-1", experiment_route_id: "route-1",
    };

    await api.startBenchmarkRun(body, "idempotency-1");

    const [input, init] = vi.mocked(fetch).mock.calls[0];
    expect(new URL(String(input)).pathname).toBe("/api/v1/lab/benchmark-runs");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify(body));
    expect(new Headers(init?.headers).get("Idempotency-Key")).toBe("idempotency-1");
    expect(new Headers(init?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-benchmark-test");
    expect(init?.cache).toBe("no-store");
    expect(init?.credentials).toBe("omit");
  });
});

describe("LAB operator execution API", () => {
  const body = {
    target: { deployment_candidate_id: "candidate-1", artifact_set_id: "artifact-1", runtime_profile_id: "profile-1", compute_node_id: "node-1", execution_approval_id: "approval-1" },
    input: { capability: "rag.embedding" as const, payload: { input: "bounded sample", input_type: "raw" as const } },
    contract_version: 1 as const,
    limits: { timeout_seconds: 60, queue_timeout_seconds: 10, retention_seconds: 300, max_output_bytes: 65536, concurrency: 1 as const },
    deployment_id: "deployment-1",
    experiment_route_id: "route-1",
  };

  it("checks an exact preflight with the operator session and no-store semantics", async () => {
    respondWith(200, {});
    setOperatorCredential("operator-lab-execution-test");
    const request = {
      target: body.target,
      input: body.input,
      contract_version: 1 as const,
      limits: body.limits,
    };

    await api.labPreflight(request);

    const [input, init] = vi.mocked(fetch).mock.calls[0];
    expect(new URL(String(input)).pathname).toBe("/api/v1/lab/preflight");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify(request));
    expect(init?.cache).toBe("no-store");
    expect(new Headers(init?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-lab-execution-test");
    expect(init?.credentials).toBe("omit");
  });

  it("posts the exact bounded request with the actor session and idempotency key", async () => {
    respondWith(202, { id: "run-1" });
    setOperatorCredential("operator-lab-execution-test");

    await api.startLabRun(body, "safe-retry-key-1");

    const [input, init] = vi.mocked(fetch).mock.calls[0];
    expect(new URL(String(input)).pathname).toBe("/api/v1/lab/runs");
    expect(init?.method).toBe("POST");
    expect(init?.body).toBe(JSON.stringify(body));
    expect(new Headers(init?.headers).get("Idempotency-Key")).toBe("safe-retry-key-1");
    expect(new Headers(init?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-lab-execution-test");
    expect(init?.cache).toBe("no-store");
    expect(init?.credentials).toBe("omit");
  });

  it("uses no-store reads and authenticated POST cancellation for the actor-scoped run ID", async () => {
    respondWith(200, { id: "run-1" });
    setOperatorCredential("operator-lab-execution-test");

    await api.labRun("run/one");
    await api.cancelLabRun("run/one");

    const [readInput, readInit] = vi.mocked(fetch).mock.calls[0];
    expect(new URL(String(readInput)).pathname).toBe("/api/v1/lab/runs/run%2Fone");
    expect(readInit?.method).toBeUndefined();
    expect(readInit?.cache).toBe("no-store");
    expect(new Headers(readInit?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-lab-execution-test");

    const [cancelInput, cancelInit] = vi.mocked(fetch).mock.calls[1];
    expect(new URL(String(cancelInput)).pathname).toBe("/api/v1/lab/runs/run%2Fone/cancel");
    expect(cancelInit?.method).toBe("POST");
    expect(cancelInit?.cache).toBe("no-store");
    expect(new Headers(cancelInit?.headers).get("X-ModelForge-Admin-Token")).toBe("operator-lab-execution-test");
    expect(cancelInit?.credentials).toBe("omit");
  });
});

describe("project workspace pagination", () => {
  it("loads bounded keyset pages and returns the complete legacy array shape", async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => ({ key: `project-${String(index).padStart(3, "0")}` }));
    const secondPage = Array.from({ length: 100 }, (_, index) => ({ key: `project-${String(index + 100).padStart(3, "0")}` }));
    const requests: URL[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      requests.push(url);
      const after = url.searchParams.get("after_key");
      const payload = after === null ? firstPage : after === "project-099" ? secondPage : [];
      return Promise.resolve(new Response(JSON.stringify(payload), { status: 200 }));
    }));

    const projects = await api.projectWorkspace();

    expect(projects.map((project) => project.key)).toEqual([...firstPage, ...secondPage].map((project) => project.key));
    expect(requests.map((url) => [url.pathname, url.searchParams.get("limit"), url.searchParams.get("after_key")])).toEqual([
      ["/api/v1/project-workspace", "100", null],
      ["/api/v1/project-workspace", "100", "project-099"],
      ["/api/v1/project-workspace", "100", "project-199"],
    ]);
  });

  it("preserves an empty successful project index", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("[]", { status: 200 }))));

    await expect(api.projectWorkspace()).resolves.toEqual([]);
    expect(fetch).toHaveBeenCalledOnce();
  });
});

describe("model change pagination", () => {
  it("loads every bounded page for consumers that need a complete list", async () => {
    const allItems = Array.from({ length: 205 }, (_, index) => ({ id: `change-${index}` }));
    const requests: URL[] = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      requests.push(url);
      const offset = Number(url.searchParams.get("offset"));
      return Promise.resolve(new Response(JSON.stringify({ items: allItems.slice(offset, offset + 100), total: allItems.length }), { status: 200 }));
    }));

    const result = await api.modelChanges("rag core", "searching");

    expect(result).toEqual({ items: allItems, total: 205 });
    expect(requests.map((url) => [url.pathname, url.searchParams.get("limit"), url.searchParams.get("offset"), url.searchParams.get("project_key"), url.searchParams.get("status")])).toEqual([
      ["/api/v1/project-workspace/changes", "100", "0", "rag core", "searching"],
      ["/api/v1/project-workspace/changes", "100", "100", "rag core", "searching"],
      ["/api/v1/project-workspace/changes", "100", "200", "rag core", "searching"],
    ]);
  });

  it("preserves an empty successful list", async () => {
    respondWith(200, { items: [], total: 0 });

    await expect(api.modelChanges()).resolves.toEqual({ items: [], total: 0 });
    expect(fetch).toHaveBeenCalledOnce();
  });

  it("rejects a stalled page instead of reporting an incomplete list as complete", async () => {
    respondWith(200, { items: [], total: 101 });

    await expect(api.modelChanges()).rejects.toMatchObject({ code: "PAGINATION_STALLED" });
    expect(fetch).toHaveBeenCalledOnce();
  });

  it("rejects a shifted page when an earlier row appears twice", async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => ({ id: `change-${index}` }));
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = new URL(String(input), "http://localhost");
      const offset = Number(url.searchParams.get("offset"));
      const items = offset === 0
        ? firstPage
        : [{ id: "change-99" }, ...Array.from({ length: 99 }, (_, index) => ({ id: `change-${index + 100}` }))];
      return Promise.resolve(new Response(JSON.stringify({ items, total: 205 }), { status: 200 }));
    }));

    await expect(api.modelChanges()).rejects.toMatchObject({ code: "PAGINATION_CHANGED" });
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("requests the open case for the exact project binding", async () => {
    respondWith(200, { items: [], total: 0 });

    await expect(api.openModelChangeForBinding("rag core", "binding-42")).resolves.toEqual({ items: [], total: 0 });

    const [input] = vi.mocked(fetch).mock.calls[0];
    const url = new URL(String(input));
    expect(url.pathname).toBe("/api/v1/project-workspace/changes");
    expect(Object.fromEntries(url.searchParams)).toEqual({
      limit: "1", offset: "0", project_key: "rag core", project_binding_id: "binding-42", open_only: "true",
    });
  });
});

describe("password sign-in", () => {
  it("exchanges the password without sending the existing operator credential", async () => {
    setOperatorCredential("existing-key");
    const session = { access_token: "mfpw_synthetic-session", expires_at: new Date(Date.now() + 60_000).toISOString(), expires_in: 60, token_type: "bearer" };
    respondWith(200, session);
    const result = await api.loginWithPassword("synthetic-password");
    expect(result.access_token).toBe(session.access_token);
    expect(Date.parse(result.expires_at) - Date.now()).toBeGreaterThan(59_000);
    const [, init] = vi.mocked(fetch).mock.calls[0];
    expect(init?.body).toBe(JSON.stringify({ password: "synthetic-password" }));
    expect(init?.headers).toEqual({ "Content-Type": "application/json" });
    expect(init?.cache).toBe("no-store");
  });

  it("does not reflect error bodies that might contain submitted secrets", async () => {
    respondWith(401, { detail: "synthetic-password" });
    await expect(api.loginWithPassword("synthetic-password")).rejects.toThrow("Onjuist wachtwoord.");
  });

  it.each([-1, 1_000_000])("rejects invalid session lifetime %s", async (milliseconds) => {
    respondWith(200, { access_token: "mfpw_test", expires_at: new Date(Date.now() + milliseconds).toISOString(), expires_in: milliseconds, token_type: "bearer" });
    await expect(api.loginWithPassword("synthetic-password")).rejects.toThrow("Ongeldig antwoord voor de operatorsessie");
  });

  it("uses the bounded duration despite a skewed browser clock", async () => {
    respondWith(200, { access_token: "mfpw_test", expires_at: "2030-01-01T00:00:00Z", expires_in: 900, token_type: "bearer" });
    const session = await api.loginWithPassword("synthetic-password");
    expect(Date.parse(session.expires_at) - Date.now()).toBeGreaterThan(899_000);
    expect(Date.parse(session.expires_at) - Date.now()).toBeLessThanOrEqual(900_000);
  });

  it("clears expired sessions and informs the console", () => {
    vi.useFakeTimers();
    const listener = vi.fn();
    const unsubscribe = onOperatorSessionInvalidated(listener);
    try {
      setOperatorCredential("mfpw_test", Date.now() + 1000);
      expect(hasOperatorCredential()).toBe(true);
      vi.advanceTimersByTime(1000);
      expect(hasOperatorCredential()).toBe(false);
      expect(listener).toHaveBeenCalledOnce();
    } finally { unsubscribe(); vi.useRealTimers(); }
  });
});

function respondWith(status: number, body: unknown, statusText = "Service Unavailable"): void {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(
    new Response(body === undefined ? "" : JSON.stringify(body), { status, statusText }),
  )));
}

describe("error reporting", () => {
  // Read requests previously threw away the response body and reported only the HTTP status line,
  // which meant the one identifier TROUBLESHOOTING.md tells an operator to search the logs for was
  // missing from exactly the case they would be troubleshooting.
  it("surfaces the platform's message and correlation id on a failed read", async () => {
    respondWith(503, {
      error: {
        code: "OBSERVABILITY_DEGRADED",
        message: "monitoring persistence is unavailable",
        correlation_id: "e2f4c1a0",
      },
    });

    const error = await api.hardware().catch((cause: unknown) => cause);

    expect(error).toBeInstanceOf(ApiError);
    const apiError = error as ApiError;
    expect(apiError.message).toContain("monitoring persistence is unavailable");
    expect(apiError.message).toContain("e2f4c1a0");
    expect(apiError.code).toBe("OBSERVABILITY_DEGRADED");
    expect(apiError.correlationId).toBe("e2f4c1a0");
    expect(apiError.status).toBe(503);
  });

  it("falls back to the status line when the body carries no envelope", async () => {
    respondWith(502, undefined, "Bad Gateway");

    const error = await api.hardware().catch((cause: unknown) => cause) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.message).toBe("502 Bad Gateway");
    expect(error.correlationId).toBeUndefined();
  });

  it("keeps structured details so a caller can explain why a delete was refused", async () => {
    respondWith(409, {
      error: {
        message: "resource has dependencies",
        details: { dependencies: [{ resource_type: "model_revision", relation: "revision" }] },
      },
    }, "Conflict");

    const error = await api.deleteModel("a-model").catch((cause: unknown) => cause) as ApiError;

    expect(error.status).toBe(409);
    expect(error.details).toHaveProperty("dependencies");
  });
});

describe("empty responses", () => {
  // A 204 has no body and a 200 may have an empty one. `response.json()` rejects on both, which
  // turned a successful delete into a thrown SyntaxError.
  it("resolves a 204 without attempting to parse a body", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(null, { status: 204 }))));
    await expect(api.deleteModel("a-model")).resolves.toBeUndefined();
  });

  it("resolves a 200 that carries an empty body", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("", { status: 200 }))));
    await expect(api.deleteRevision("a-revision")).resolves.toBeUndefined();
  });

  it("rejects an empty successful read at the API boundary", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response("", { status: 200 }))));

    const error = await api.hardware().catch((cause: unknown) => cause) as ApiError;

    expect(error).toBeInstanceOf(ApiError);
    expect(error.code).toBe("EMPTY_RESPONSE");
    expect(error.message).toBe("200-antwoord heeft een lege inhoud");
  });
});

describe("memory-only operator session", () => {
  it("adds the operator header only to control-plane requests", async () => {
    const requests: Array<{ url: string; headers: Headers }> = [];
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      requests.push({ url: String(input), headers: new Headers(init?.headers) });
      return Promise.resolve(new Response(JSON.stringify({}), { status: 200 }));
    }));
    setOperatorCredential("only-in-memory");

    await api.hardware();
    await api.version();
    await api.liveness();
    await api.invokeEmbedding("hello", "capability-secret");

    expect(requests[0].headers.get("X-ModelForge-Admin-Token")).toBe("only-in-memory");
    expect(requests[1].headers.has("X-ModelForge-Admin-Token")).toBe(false);
    expect(requests[2].headers.has("X-ModelForge-Admin-Token")).toBe(false);
    expect(requests[3].headers.has("X-ModelForge-Admin-Token")).toBe(false);
    expect(requests[3].headers.get("Authorization")).toBe("Bearer capability-secret");
  });

  it.each([401])("clears and reports a revoked session on %s", async (status) => {
    const invalidated = vi.fn();
    const unsubscribe = onOperatorSessionInvalidated(invalidated);
    setOperatorCredential("revoked-in-memory");
    respondWith(status, { error: { message: "session invalid" } });

    await api.hardware().catch(() => undefined);

    expect(hasOperatorCredential()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
    unsubscribe();
  });

  it("keeps the session on a role-level 403 refusal", async () => {
    const invalidated = vi.fn();
    const unsubscribe = onOperatorSessionInvalidated(invalidated);
    setOperatorCredential("valid-but-insufficient-role");
    respondWith(403, { error: { message: "role denied" } }, "Forbidden");

    await api.deleteModel("admin-only").catch(() => undefined);

    expect(hasOperatorCredential()).toBe(true);
    expect(invalidated).not.toHaveBeenCalled();
    unsubscribe();
  });

  it("keeps the session during a dependency outage", async () => {
    setOperatorCredential("valid-key");
    respondWith(503, { error: { message: "database unavailable" } });
    await expect(api.hardware()).rejects.toThrow("database unavailable");
    expect(hasOperatorCredential()).toBe(true);
  });

  it.each([200, 401])("discards late %s responses without invalidating a newer session", async (status) => {
    let finish!: (response: Response) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve) => { finish = resolve; })));
    setOperatorCredential("old-key");
    const request = api.hardware();
    clearOperatorCredential();
    setOperatorCredential("new-key");
    finish(new Response(JSON.stringify({ private: "old-session-data" }), { status }));
    await expect(request).rejects.toMatchObject({ code: "SESSION_CHANGED" });
    expect(hasOperatorCredential()).toBe(true);
  });

  it("automatically clears a session at the earlier key deadline", () => {
    vi.useFakeTimers();
    const invalidated = vi.fn();
    const unsubscribe = onOperatorSessionInvalidated(invalidated);
    setOperatorCredential("expiring-key", Date.now() + 10_000);
    vi.advanceTimersByTime(10_000);
    expect(hasOperatorCredential()).toBe(false);
    expect(invalidated).toHaveBeenCalledOnce();
    unsubscribe();
  });
});
