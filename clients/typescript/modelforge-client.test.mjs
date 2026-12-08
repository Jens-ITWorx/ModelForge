import { strict as assert } from "node:assert";
import { createServer } from "node:http";
import { once } from "node:events";
import { test } from "node:test";
import { ModelForgeClient, ModelForgeError } from "./modelforge-client.mjs";

test("capability scope, typed errors, no retries, no redirect credential forwarding", async () => {
  const seen = [];
  const server = createServer(async (req, res) => {
    seen.push({ path: req.url, authorization: req.headers.authorization });
    if (req.method === "GET") { res.end('{"connected":true}'); return; }
    const chunks = []; for await (const chunk of req) chunks.push(chunk);
    const body = JSON.parse(Buffer.concat(chunks));
    if (body.redirect) { res.writeHead(307, { Location: "/must-not-follow" }); res.end(); return; }
    res.writeHead(503, { "Content-Type": "application/json" });
    if (body.flat_error) {
      res.end('{"code":"LEGACY_ERROR","message":"Legacy error","correlation_id":"legacy-case"}');
      return;
    }
    res.end(JSON.stringify({ error: {
      code: "NO_ELIGIBLE_NODE", message: "No node", correlation_id: "sdk-case",
      details: { input: "private benchmark input that must remain redacted" },
    } }));
  });
  server.listen(0, "127.0.0.1"); await once(server, "listening");
  const token = "mf_" + "k".repeat(48);
  try {
    const client = new ModelForgeClient(`http://127.0.0.1:${server.address().port}`, token, "rag.embedding@1", { allowHttp: true, timeoutMs: 2000 });
    assert.deepEqual(await client.health(), { connected: true });
    await assert.rejects(client.invoke({ input: ["test"] }), (error) => {
      assert.ok(error instanceof ModelForgeError);
      assert.equal(error.code, "NO_ELIGIBLE_NODE");
      assert.equal(error.message, "No node");
      assert.equal(error.status, 503);
      assert.equal(error.correlationId, "sdk-case");
      assert.ok(!error.message.includes("private benchmark input"));
      return true;
    });
    await assert.rejects(client.invoke({ flat_error: true }), (error) =>
      error instanceof ModelForgeError
      && error.code === "LEGACY_ERROR"
      && error.message === "Legacy error"
      && error.correlationId === "legacy-case");
    await assert.rejects(client.invoke({ redirect: true }), (error) => error instanceof ModelForgeError && error.code === "TRANSPORT_ERROR");
    assert.equal(seen.length, 4);
    assert.ok(seen.every(({ path, authorization }) => path.startsWith("/api/v1/capabilities/rag.embedding%401/") && authorization === `Bearer ${token}`));
    assert.ok(!JSON.stringify(client).includes(token));
  } finally { server.closeAllConnections(); await new Promise((resolve) => server.close(resolve)); }
});

test("unsafe origins and credential classes fail before network access", () => {
  for (const origin of ["http://lab.invalid", "https://user:password@lab.invalid", "https://lab.invalid/path", "https://lab.invalid/?q=key"]) assert.throws(() => new ModelForgeClient(origin, "mf_" + "k".repeat(48), "rag.embedding@1"));
  assert.throws(() => new ModelForgeClient("https://lab.invalid", "mfop_" + "k".repeat(43), "rag.embedding@1"));
});
