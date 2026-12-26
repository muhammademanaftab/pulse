import { httpRouter } from "convex/server";
import { httpAction } from "./_generated/server";
import { internal } from "./_generated/api";
import { retentionDays } from "./retention";

const http = httpRouter();

const MAX_RANGE_MS = 35 * 24 * 60 * 60 * 1000;
const MAX_TEXT_BYTES = 900_000;

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { ignoreBOM: true });

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const invalidIds = () => json({ error: "ids must be an array of row ids" }, 400);
const unauthorized = () => json({ error: "unauthorized" }, 401);

async function readObject(request: Request): Promise<Record<string, unknown> | null> {
  const body = await request.json().catch(() => null);
  return body && typeof body === "object" && !Array.isArray(body) ? body : null;
}

function text(value: unknown, maxLength?: number): string | undefined {
  if (typeof value !== "string") return undefined;
  return decoder.decode(encoder.encode(value.slice(0, maxLength)));
}

function timingSafeEqual(a: string, b: string): boolean {
  const ab = encoder.encode(a);
  const bb = encoder.encode(b);
  let diff = ab.length ^ bb.length;
  const len = Math.max(ab.length, bb.length);
  for (let i = 0; i < len; i++) {
    diff |= (ab[i] ?? 0) ^ (bb[i] ?? 0);
  }
  return diff === 0;
}

function authorize(request: Request): boolean {
  const expected = process.env.INGEST_TOKEN;
  if (!expected) return false;
  const header = request.headers.get("Authorization") ?? "";
  const prefix = "Bearer ";
  if (!header.startsWith(prefix)) return false;
  return timingSafeEqual(header.slice(prefix.length), expected);
}

http.route({
  path: "/ingest",
  method: "POST",
  handler: httpAction(async (ctx, request) => {
    if (!authorize(request)) return unauthorized();

    const body = await readObject(request);
    if (!body) return json({ error: "body must be a JSON object" }, 400);

    const message = text(body.message);
    if (!message) return json({ error: "message must be a non-empty string" }, 400);

    const sentTimestamp = typeof body.timestamp === "number" ? null : body.timestamp;
    const timestamp = sentTimestamp ?? new Date().toISOString();
    if (typeof timestamp !== "string" || Number.isNaN(Date.parse(timestamp))) {
      return json({ error: "timestamp must be an ISO 8601 string" }, 400);
    }

    const row = {
      username: text(body.username),
      eventId: text(body.event_id) ?? text(body.eventId),
      message,
      response: text(body.response),
      timestamp,
      ts: Date.parse(timestamp),
      project: text(body.project) ?? "unknown",
      projectPath: text(body.project_path) ?? text(body.projectPath) ?? "",
      sessionId: text(body.session_id) ?? text(body.sessionId) ?? "",
      model: text(body.model),
      source: text(body.source, 64),
    };
    if (encoder.encode(Object.values(row).join("")).length > MAX_TEXT_BYTES) {
      return json({ error: "payload too large" }, 413);
    }

    const id = await ctx.runMutation(internal.prompts.upsert, row);
    return json({ ok: true, id });
  }),
});

const listRows = (onlyUnprocessed: boolean) =>
  httpAction(async (ctx, request) => {
    if (!authorize(request)) return unauthorized();

    const url = new URL(request.url);
    const startTs = Number(url.searchParams.get("startTs") || NaN);
    const endTs = Number(url.searchParams.get("endTs") || NaN);
    if (!Number.isFinite(startTs) || !Number.isFinite(endTs) || endTs <= startTs) {
      return json({ error: "startTs and endTs (ms) required, endTs > startTs" }, 400);
    }
    if (endTs - startTs > MAX_RANGE_MS) {
      return json({ error: "range too large (max 35 days)" }, 400);
    }

    const rows = await ctx.runQuery(internal.prompts.listInRange, {
      startTs,
      endTs,
      onlyUnprocessed,
    });
    return json({ rows, retentionDays: retentionDays() });
  });

http.route({ path: "/unprocessed", method: "GET", handler: listRows(true) });
http.route({ path: "/all", method: "GET", handler: listRows(false) });

http.route({
  path: "/mark-processed",
  method: "POST",
  handler: httpAction(async (ctx, request) => {
    if (!authorize(request)) return unauthorized();

    const body = await readObject(request);
    if (!body) return json({ error: "body must be a JSON object" }, 400);

    const ids = body.ids;
    if (!Array.isArray(ids) || !ids.every((id) => typeof id === "string")) return invalidIds();
    if (ids.length > 500) {
      return json({ error: "too many ids (max 500 per call)" }, 400);
    }

    const result = await ctx.runMutation(internal.prompts.markProcessed, { ids });
    if (!result) return invalidIds();
    return json({ ok: true, ...result });
  }),
});

export default http;
