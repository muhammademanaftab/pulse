import { httpRouter } from "convex/server";
import { httpAction } from "./_generated/server";
import { internal } from "./_generated/api";

const http = httpRouter();

const MAX_RANGE_MS = 35 * 24 * 60 * 60 * 1000;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const unauthorized = () => json({ error: "unauthorized" }, 401);

function timingSafeEqual(a: string, b: string): boolean {
  const enc = new TextEncoder();
  const ab = enc.encode(a);
  const bb = enc.encode(b);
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

    let body: any;
    try {
      body = await request.json();
    } catch {
      return json({ error: "invalid json" }, 400);
    }

    const message = typeof body.message === "string" ? body.message : "";
    if (!message) {
      return json({ error: "message required" }, 400);
    }

    const responseText = typeof body.response === "string" ? body.response : "";
    if (new TextEncoder().encode(message + responseText).length > 900_000) {
      return json({ error: "payload too large" }, 413);
    }

    const timestamp =
      typeof body.timestamp === "string" ? body.timestamp : new Date().toISOString();
    const ts = Date.parse(timestamp);

    const id = await ctx.runMutation(internal.prompts.insert, {
      username: body.username ?? undefined,
      eventId:
        typeof body.event_id === "string"
          ? body.event_id
          : typeof body.eventId === "string"
            ? body.eventId
            : undefined,
      message,
      response: body.response ?? undefined,
      timestamp,
      ts: Number.isFinite(ts) ? ts : Date.now(),
      project: typeof body.project === "string" ? body.project : "unknown",
      projectPath:
        typeof body.project_path === "string"
          ? body.project_path
          : typeof body.projectPath === "string"
            ? body.projectPath
            : "",
      sessionId:
        typeof body.session_id === "string"
          ? body.session_id
          : typeof body.sessionId === "string"
            ? body.sessionId
            : "",
      model: body.model ?? undefined,
      source: typeof body.source === "string" ? body.source.slice(0, 64) : undefined,
    });

    return json({ ok: true, id });
  }),
});

const listRows = (onlyUnprocessed: boolean) =>
  httpAction(async (ctx, request) => {
    if (!authorize(request)) return unauthorized();

    const url = new URL(request.url);
    const startTs = Number(url.searchParams.get("startTs"));
    const endTs = Number(url.searchParams.get("endTs"));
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
    return json({ rows });
  });

http.route({ path: "/unprocessed", method: "GET", handler: listRows(true) });
http.route({ path: "/all", method: "GET", handler: listRows(false) });

http.route({
  path: "/mark-processed",
  method: "POST",
  handler: httpAction(async (ctx, request) => {
    if (!authorize(request)) return unauthorized();

    let body: any;
    try {
      body = await request.json();
    } catch {
      return json({ error: "invalid json" }, 400);
    }

    const ids = Array.isArray(body.ids) ? body.ids : null;
    if (!ids) {
      return json({ error: "ids array required" }, 400);
    }
    if (ids.length > 500) {
      return json({ error: "too many ids (max 500 per call)" }, 400);
    }

    const result = await ctx.runMutation(internal.prompts.markProcessed, { ids });
    return json({ ok: true, ...result });
  }),
});

export default http;
