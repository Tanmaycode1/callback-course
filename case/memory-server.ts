/**
 * The caller's memory between calls: a small local HTTP service.
 *
 * It keeps the records in an Omega Memory file store (FileMemoryStore from
 * @future-agi/omega). Nothing leaves this machine: no account, no key, no
 * network call. The file is encrypted at rest by Omega; its key is the file
 * next to it that ends in ".key".
 *
 *   node case/memory-server.ts
 *
 * Needs Node 22.18 or later (it runs this TypeScript file as it is) and the
 * @future-agi/omega package. See case/README.md for where it is looked up.
 *
 * The API, all JSON:
 *
 *   GET  /health                      is it up, which store, which Omega backend
 *   POST /calls                       save one finished call (who said what,
 *                                     reference numbers, open offers)
 *   GET  /cases/<case_id>/calls       everything saved for a case, grouped by call
 *   GET  /search?case_id=&q=&limit=   Omega's own ranked search over a case
 *
 * How a call is stored. One Omega record per fact, all in scope "workspace"
 * with the case id (for example claim-001) as the workspace:
 *
 *   type "call"       one per call: when, with whom
 *   type "reference"  one per reference number, confirmed or not
 *   type "offer"      one per offer the rep made (never accepted by the caller)
 *   type "turn"       one per line of the call: who said what
 *
 * Each record has a sentence (`content`, what Omega's search reads) and the
 * same fact as fields (`metadata`, what GET /cases/.../calls returns).
 *
 * Omega's write gate is left on. In the sentence it masks things that look
 * like a phone number, an email address or a card number, and it refuses text
 * that looks like a secret. It does not change the fields. A refused record is
 * counted in the answer, not hidden.
 */

import { createRequire } from "node:module";
import http from "node:http";
import path from "node:path";
import { pathToFileURL } from "node:url";

const HOST = "127.0.0.1"; // local only, there is no login
const PORT = Number(process.env.MEMORY_PORT || 8787);
const STORE_PATH = path.resolve(
  process.env.MEMORY_STORE || path.join(import.meta.dirname, ".omega", "memory.json"),
);
const MAX_BODY_BYTES = 2_000_000;
const MAX_TURNS = 300;
const MAX_TEXT = 600;

type Json = Record<string, any>;

/** Find Omega's memory module. The first place that loads wins. */
async function loadOmegaMemory(): Promise<{ module: Json; from: string }> {
  const places: string[] = [];
  if (process.env.OMEGA_PACKAGE_DIR) {
    // A folder that holds the installed package, e.g. <somewhere>/node_modules/@future-agi/omega
    places.push(pathToFileURL(path.join(process.env.OMEGA_PACKAGE_DIR, "hub-memory.mjs")).href);
  }
  // Installed next to this file (npm install in case/): the CLI package ships
  // the memory library as hub-memory.mjs. The library also exists as a package
  // of its own, @future-agi/omega-memory.
  const require = createRequire(import.meta.url);
  for (const name of ["@future-agi/omega/hub-memory.mjs", "@future-agi/omega-memory"]) {
    try {
      places.push(pathToFileURL(require.resolve(name)).href);
    } catch {
      // not installed here
    }
  }
  const errors: string[] = [];
  for (const place of places) {
    try {
      const module = await import(place);
      if (typeof module.FileMemoryStore === "function") return { module, from: place };
      errors.push(`${place}: no FileMemoryStore in it`);
    } catch (error) {
      errors.push(`${place}: ${(error as Error).message}`);
    }
  }
  throw new Error(
    "Cannot find Omega Memory. Run `npm install` in case/, or set OMEGA_PACKAGE_DIR to the " +
      "folder of an installed @future-agi/omega package.\n" +
      errors.join("\n"),
  );
}

const omega = await loadOmegaMemory();
const store = new omega.module.FileMemoryStore(STORE_PATH);

function clip(text: unknown, max = MAX_TEXT): string {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  return s.length > max ? `${s.slice(0, max)}…` : s;
}

function dayOf(epochSeconds: number): string {
  return new Date(epochSeconds * 1000).toLocaleDateString("en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
}

async function recordsOf(caseId: string): Promise<Json[]> {
  const all: Json[] = await store.list("workspace");
  return all.filter((r) => r.workspaceId === caseId && r.metadata?.app === "callback");
}

/** Save one finished call. Sending the same call twice saves it once. */
async function saveCall(body: Json): Promise<Json> {
  const caseId = clip(body.case_id, 80);
  const call: Json = body.call ?? {};
  const callId = clip(call.call_id, 120);
  if (!caseId || !callId) throw new HttpError(400, "case_id and call.call_id are required");
  const startedAt = Number(call.started_at);
  if (!Number.isFinite(startedAt)) throw new HttpError(400, "call.started_at must be a number");

  const existing = await recordsOf(caseId);
  if (existing.some((r) => r.metadata.type === "call" && r.metadata.call_id === callId)) {
    return { saved: false, already_saved: true, call_id: callId };
  }

  const day = dayOf(startedAt);
  const insurer = clip(call.insurer, 80) || "the insurer";
  const reps: string[] = (call.rep_names ?? []).map((n: unknown) => clip(n, 60)).filter(Boolean);
  const references: Json[] = (call.references ?? []).filter((r: Json) => clip(r.number, 40));
  const offers: Json[] = (call.offers ?? []).filter((o: Json) => clip(o.offer));
  const turns: Json[] = (call.turns ?? []).filter((t: Json) => clip(t.text)).slice(0, MAX_TURNS);

  const base = { scope: "workspace", workspaceId: caseId, kind: "episodic" };
  const meta = { app: "callback", call_id: callId };
  const drafts: Json[] = [];

  drafts.push({
    ...base,
    importance: 0.8,
    tags: ["call"],
    content:
      `Call to ${insurer} on ${day} about ${caseId}. ` +
      (reps.length ? `Spoke to ${reps.join(" and ")}. ` : "The rep's name is not known. ") +
      `${references.filter((r) => r.status === "confirmed").length} reference numbers confirmed, ` +
      `${offers.length} offers made and not accepted.`,
    metadata: {
      ...meta,
      type: "call",
      room: clip(call.room, 120),
      started_at: startedAt,
      ended_at: Number(call.ended_at) || null,
      insurer,
      rep_names: reps,
      mode: clip(call.mode, 20),
    },
  });
  references.forEach((r, index) => {
    const confirmed = r.status === "confirmed";
    drafts.push({
      ...base,
      importance: confirmed ? 0.95 : 0.6,
      tags: ["reference", confirmed ? "confirmed" : "not-confirmed"],
      content:
        `Reference number ${clip(r.number, 40)}, read out by ${clip(r.said_by, 60) || "the rep"} ` +
        `at ${insurer} on ${day}. ` +
        (confirmed
          ? "It was read back and the rep said it is correct."
          : "It was NOT confirmed, so it may be wrong.") +
        (clip(r.heard) ? ` Heard when it was read out: "${clip(r.heard)}"` : ""),
      metadata: {
        ...meta,
        type: "reference",
        index,
        number: clip(r.number, 40),
        said_by: clip(r.said_by, 60),
        status: confirmed ? "confirmed" : "not confirmed",
        heard: clip(r.heard),
      },
    });
  });
  offers.forEach((o, index) => {
    drafts.push({
      ...base,
      importance: 0.9,
      tags: ["offer", "open"],
      content: `Open offer from ${insurer} on ${day}, not accepted, the patient must decide: ${clip(o.offer)}`,
      metadata: { ...meta, type: "offer", index, offer: clip(o.offer), open: true },
    });
  });
  turns.forEach((t, index) => {
    const who = t.who === "agent" ? "agent" : "other";
    drafts.push({
      ...base,
      importance: 0.4,
      tags: ["turn", who],
      // The call and the line number make every line its own record, so the
      // store does not fold two identical lines ("Yes, that is correct.") into one.
      content: `Call on ${day}, line ${index + 1}, ${who === "agent" ? "the caller agent" : "the insurer side"} said: ${clip(t.text)}`,
      metadata: { ...meta, type: "turn", index, who, text: clip(t.text), line_state: clip(t.line_state, 20) },
    });
  });

  let written = 0;
  let masked = 0;
  const refused: string[] = [];
  for (const draft of drafts) {
    try {
      const record: Json = await store.put(draft);
      written += 1;
      if (record.metadata?.memoryGuard?.redacted) masked += 1;
    } catch (error) {
      refused.push(`${draft.metadata.type}: ${(error as Error).message}`.slice(0, 200));
    }
  }
  return { saved: true, call_id: callId, records_written: written, records_masked: masked, records_refused: refused };
}

/** Everything saved for a case, grouped by call, oldest call first. */
async function readCalls(caseId: string): Promise<Json> {
  const records = await recordsOf(caseId);
  const calls = new Map<string, Json>();
  const of = (id: string): Json => {
    if (!calls.has(id)) calls.set(id, { call_id: id, references: [], offers: [], turns: [] });
    return calls.get(id)!;
  };
  for (const r of records) {
    const m = r.metadata;
    const call = of(m.call_id);
    if (m.type === "call") {
      Object.assign(call, {
        room: m.room,
        started_at: m.started_at,
        ended_at: m.ended_at,
        insurer: m.insurer,
        rep_names: m.rep_names ?? [],
        mode: m.mode,
        summary: r.content,
      });
    } else if (m.type === "reference") {
      call.references.push({ index: m.index, number: m.number, said_by: m.said_by, status: m.status, heard: m.heard });
    } else if (m.type === "offer") {
      call.offers.push({ index: m.index, offer: m.offer, open: m.open });
    } else if (m.type === "turn") {
      call.turns.push({ index: m.index, who: m.who, text: m.text, line_state: m.line_state });
    }
  }
  const list = [...calls.values()]
    .filter((c) => typeof c.started_at === "number") // a call without its "call" record was not fully saved
    .sort((a, b) => a.started_at - b.started_at);
  for (const c of list) {
    for (const key of ["references", "offers", "turns"]) {
      c[key].sort((a: Json, b: Json) => a.index - b.index);
    }
  }
  return { case_id: caseId, calls: list, records: records.length };
}

async function search(caseId: string, query: string, limit: number): Promise<Json> {
  const hits: Json[] = await store.search({ text: query, scopes: ["workspace"], workspaceId: caseId, limit });
  return {
    case_id: caseId,
    query,
    results: hits.map((h) => ({
      content: h.record.content,
      type: h.record.metadata?.type,
      call_id: h.record.metadata?.call_id,
      score: h.score,
    })),
  };
}

class HttpError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

function readBody(req: http.IncomingMessage): Promise<Json> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    let size = 0;
    req.on("data", (chunk: Buffer) => {
      size += chunk.length;
      if (size > MAX_BODY_BYTES) {
        reject(new HttpError(413, "body too large"));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("end", () => {
      try {
        resolve(JSON.parse(Buffer.concat(chunks).toString("utf8") || "{}"));
      } catch {
        reject(new HttpError(400, "the body is not JSON"));
      }
    });
    req.on("error", reject);
  });
}

async function route(req: http.IncomingMessage): Promise<Json> {
  const url = new URL(req.url ?? "/", `http://${HOST}:${PORT}`);
  const parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
  if (req.method === "GET" && url.pathname === "/health") {
    const about = store.describe();
    return { ok: true, store: STORE_PATH, backend: about.id, backend_version: about.version, omega_memory_from: omega.from };
  }
  if (req.method === "POST" && url.pathname === "/calls") {
    return saveCall(await readBody(req));
  }
  if (req.method === "GET" && parts.length === 3 && parts[0] === "cases" && parts[2] === "calls") {
    return readCalls(parts[1]);
  }
  if (req.method === "GET" && url.pathname === "/search") {
    const caseId = url.searchParams.get("case_id") ?? "";
    const query = url.searchParams.get("q") ?? "";
    if (!caseId || !query) throw new HttpError(400, "case_id and q are required");
    const limit = Math.min(20, Math.max(1, Number(url.searchParams.get("limit")) || 5));
    return search(caseId, query, limit);
  }
  throw new HttpError(404, `no such route: ${req.method} ${url.pathname}`);
}

// One request at a time: the file store is one file, and a call is saved as
// many records that belong together.
let queue: Promise<unknown> = Promise.resolve();

const server = http.createServer((req, res) => {
  const started = performance.now();
  const work = queue.then(() => route(req));
  queue = work.catch(() => undefined);
  work
    .then((body) => ({ status: 200, body }))
    .catch((error: Error) => ({
      status: error instanceof HttpError ? error.status : 500,
      body: { error: error.message } as Json,
    }))
    .then(({ status, body }) => {
      // How long the store took, without the HTTP trip. The caller measures the whole trip.
      body.server_ms = Math.round((performance.now() - started) * 100) / 100;
      const text = JSON.stringify(body);
      res.writeHead(status, { "content-type": "application/json", "content-length": Buffer.byteLength(text) });
      res.end(text);
      console.log(`${new Date().toISOString()} ${req.method} ${req.url} ${status} ${body.server_ms} ms`);
    });
});

server.listen(PORT, HOST, () => {
  console.log(`memory service on http://${HOST}:${PORT}`);
  console.log(`store: ${STORE_PATH}`);
  console.log(`Omega Memory from: ${omega.from}`);
});

for (const signal of ["SIGINT", "SIGTERM"] as const) {
  process.on(signal, () => server.close(() => process.exit(0)));
}
