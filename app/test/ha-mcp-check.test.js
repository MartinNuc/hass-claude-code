"use strict";

const test = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const { readUrl, waitForHaMcp } = require("../lib/ha-mcp-check");

const SECRET = "/private_s3cr3tpath";

function serve(status, port = 0) {
  return new Promise((resolve) => {
    let hits = 0;
    const server = http.createServer((req, res) => {
      const code = typeof status === "function" ? status(++hits) : status;
      req.resume();
      res.writeHead(code).end("{}");
    });
    server.listen(port, "127.0.0.1", () =>
      resolve({ server, port: server.address().port })
    );
  });
}

async function check(url, opts = {}) {
  const lines = [];
  const result = await waitForHaMcp(url, {
    timeoutMs: 300,
    intervalMs: 20,
    log: (l) => lines.push(l),
    ...opts,
  });
  const text = lines.join("\n");
  assert.ok(!text.includes("private_"), `secret path leaked: ${text}`);
  return { result, text };
}

test("reports a working server", async () => {
  const { server, port } = await serve(200);
  const { result, text } = await check(`http://127.0.0.1:${port}${SECRET}`);
  server.close();
  assert.strictEqual(result, "ok");
  assert.match(text, /ha-mcp is reachable/);
});

test("a 404 names the wrong secret path and does not wait", async () => {
  const { server, port } = await serve(404);
  const { result, text } = await check(`http://127.0.0.1:${port}${SECRET}`);
  server.close();
  assert.strictEqual(result, "wrong-path");
  assert.match(text, /copy the URL again/i);
});

test("other refusals are reported with their status", async () => {
  const { server, port } = await serve(401);
  const { result, text } = await check(`http://127.0.0.1:${port}${SECRET}`);
  server.close();
  assert.strictEqual(result, "refused");
  assert.match(text, /HTTP 401/);
});

test("a 5xx is retried until the server is ready", async () => {
  const { server, port } = await serve((n) => (n < 3 ? 503 : 200));
  const { result } = await check(`http://127.0.0.1:${port}${SECRET}`);
  server.close();
  assert.strictEqual(result, "ok");
});

test("waits for a server that starts late", async () => {
  const first = await serve(200);
  const { port } = first;
  await new Promise((r) => first.server.close(r));
  let late;
  setTimeout(async () => { late = await serve(200, port); }, 100);
  const { result } = await check(`http://127.0.0.1:${port}${SECRET}`, { timeoutMs: 3000 });
  late.server.close();
  assert.strictEqual(result, "ok");
});

test("gives up on an absent server and names Network access", async () => {
  const { server, port } = await serve(200);
  await new Promise((r) => server.close(r));
  const { result, text } = await check(`http://127.0.0.1:${port}${SECRET}`);
  assert.strictEqual(result, "timeout");
  assert.match(text, /Network access/);
  assert.match(text, /ECONNREFUSED/);
});

test("says why on the first failure, before the wait is over", async () => {
  const { server, port } = await serve(200);
  await new Promise((r) => server.close(r));
  const lines = [];
  let first;
  const done = waitForHaMcp(`http://127.0.0.1:${port}${SECRET}`, {
    timeoutMs: 600,
    intervalMs: 20,
    log: (l) => { first ??= Date.now(); lines.push(l); },
  });
  await done;
  assert.ok(Date.now() - first > 300, "the reason must come before the wait, not after");
  assert.match(lines[0], /connection was refused.*ECONNREFUSED/);
  assert.strictEqual(lines.filter((l) => /not answering/.test(l)).length, 1);
});

test("a .local name is explained only when ha-mcp does not answer", async () => {
  const failing = await check(`http://ha-mcp-test.local:1${SECRET}`);
  assert.match(failing.text, /\.local.*IP address/);
  const { server, port } = await serve(200);
  const working = await check(`http://127.0.0.1:${port}${SECRET}`);
  server.close();
  assert.doesNotMatch(working.text, /\.local/);
});

test("a server that accepts but never answers still times out", async () => {
  const server = http.createServer(() => {});
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const { result } = await check(`http://127.0.0.1:${server.address().port}${SECRET}`);
  server.closeAllConnections();
  server.close();
  assert.strictEqual(result, "timeout");
});

test("an unparseable URL never throws", async () => {
  const { result } = await check("http://bad host/private_x");
  assert.strictEqual(result, "timeout");
});

test("readUrl returns the home-assistant URL, or null", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "ha-mcp-"));
  const file = path.join(dir, "mcp.json");
  assert.strictEqual(readUrl(file), null);
  fs.writeFileSync(file, '{"mcpServers":{}}');
  assert.strictEqual(readUrl(file), null);
  fs.writeFileSync(file, '{"mcpServers":{"home-assistant":{"type":"http","url":"http://h/x"}}}');
  assert.strictEqual(readUrl(file), "http://h/x");
  fs.rmSync(dir, { recursive: true });
});
