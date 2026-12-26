import { convexTest } from "convex-test";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { internal } from "../convex/_generated/api";
import crons from "../convex/crons";
import http from "../convex/http";
import schema from "../convex/schema";
import type { Id } from "../convex/_generated/dataModel";

const modules = import.meta.glob("../convex/**/*.*s");
const DAY_MS = 24 * 60 * 60 * 1000;
const DAY_START = Date.parse("2026-06-02T00:00:00Z");
const DAY_END = DAY_START + DAY_MS;
const TOKEN = "test-token";

const setup = () => convexTest({ schema, modules });
type Backend = ReturnType<typeof setup>;

beforeEach(() => {
  vi.stubEnv("INGEST_TOKEN", TOKEN);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
});

const turn = (fields: object = {}) => ({
  username: "dev",
  timestamp: "2026-06-02T10:00:00.123456+00:00",
  event_id: "turn-1",
  message: "fix the bug",
  response: "fixed",
  project: "demo",
  project_path: "/work/demo",
  session_id: "session-1",
  model: "claude-test",
  source: "claude-code",
  ...fields,
});

async function send(t: Backend, path: string, init: RequestInit = {}, token = TOKEN) {
  const response = await t.fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
  });
  expect(response.headers.get("Content-Type")).toBe("application/json");
  return { status: response.status, body: await response.json() };
}

const postRaw = (t: Backend, path: string, body: string) =>
  send(t, path, { method: "POST", body });

const post = (t: Backend, path: string, body: unknown) =>
  postRaw(t, path, JSON.stringify(body));

async function ingest(t: Backend, fields: object = {}): Promise<string> {
  const { status, body } = await post(t, "/ingest", turn(fields));
  expect({ status, ok: body.ok }).toEqual({ status: 200, ok: true });
  return body.id;
}

async function list(t: Backend, path: string, start = DAY_START, end = DAY_END) {
  const { status, body } = await send(t, `${path}?startTs=${start}&endTs=${end}`);
  expect(status).toBe(200);
  return body.rows;
}

const stored = (t: Backend) => t.run((ctx) => ctx.db.query("prompts").collect());

test("every route refuses a missing or wrong token", async () => {
  const t = setup();
  for (const [path, method] of [
    ["/ingest", "POST"],
    ["/mark-processed", "POST"],
    ["/all", "GET"],
    ["/unprocessed", "GET"],
  ]) {
    const init = method === "POST" ? { method, body: "{}" } : { method };
    expect(await send(t, path, init, "wrong")).toEqual({
      status: 401,
      body: { error: "unauthorized" },
    });
    expect((await t.fetch(path, init)).status).toBe(401);
  }
  vi.stubEnv("INGEST_TOKEN", "");
  expect((await send(t, "/all", {}, "")).status).toBe(401);
});

test("ingest stores what capture.py sends", async () => {
  const t = setup();
  const id = await ingest(t);
  expect(await stored(t)).toEqual([
    {
      _id: id,
      _creationTime: expect.any(Number),
      username: "dev",
      eventId: "turn-1",
      message: "fix the bug",
      response: "fixed",
      timestamp: "2026-06-02T10:00:00.123456+00:00",
      ts: Date.parse("2026-06-02T10:00:00.123Z"),
      project: "demo",
      projectPath: "/work/demo",
      sessionId: "session-1",
      model: "claude-test",
      source: "claude-code",
      processed: false,
    },
  ]);
});

test("ingest stores what the install.py probe sends", async () => {
  const t = setup();
  const before = Date.now();
  const probe = {
    message: "pulse install verification probe",
    event_id: "pulse-install-verify",
    project: "pulse-install",
    projectPath: "/",
    sessionId: "install-verify",
  };
  const first = await post(t, "/ingest", probe);
  expect(first.status).toBe(200);
  expect(await post(t, "/ingest", probe)).toEqual(first);
  const [row, ...others] = await stored(t);
  expect(others).toEqual([]);
  expect(row).toMatchObject({
    eventId: "pulse-install-verify",
    projectPath: "/",
    sessionId: "install-verify",
  });
  expect(row.ts).toBeGreaterThanOrEqual(before);
});

test("ingest refuses malformed JSON, no message and oversized turns", async () => {
  const t = setup();
  expect((await postRaw(t, "/ingest", "{")).status).toBe(400);
  expect((await post(t, "/ingest", turn({ message: "" }))).status).toBe(400);
  expect((await post(t, "/ingest", turn({ response: "x".repeat(900_001) }))).status).toBe(413);
  expect(await stored(t)).toEqual([]);
});

test("all returns the whole range and unprocessed only what is not marked", async () => {
  const t = setup();
  const first = await ingest(t, { event_id: "a", timestamp: "2026-06-02T00:00:00Z" });
  const second = await ingest(t, { event_id: "b", timestamp: "2026-06-02T23:59:59Z" });
  await ingest(t, { event_id: "c", timestamp: "2026-06-03T00:00:00Z" });

  const marked = await post(t, "/mark-processed", { ids: [first] });
  expect(marked).toMatchObject({ status: 200, body: { ok: true, count: 1 } });

  const ids = (rows: { _id: string }[]) => rows.map((row) => row._id);
  expect(ids(await list(t, "/all"))).toEqual([first, second]);
  expect(ids(await list(t, "/unprocessed"))).toEqual([second]);
  expect((await list(t, "/all"))[0].processedAt).toEqual(expect.any(Number));
});

test("ranges must be ordered and at most 35 days", async () => {
  const t = setup();
  for (const path of ["/all", "/unprocessed"]) {
    const status = async (query: string) => (await send(t, `${path}?${query}`)).status;
    expect(await status(`startTs=${DAY_START}&endTs=${DAY_START + 35 * DAY_MS}`)).toBe(200);
    expect(await status(`startTs=${DAY_START}&endTs=${DAY_START + 35 * DAY_MS + 1}`)).toBe(400);
    expect(await status(`startTs=${DAY_END}&endTs=${DAY_START}`)).toBe(400);
    expect(await status(`startTs=abc&endTs=${DAY_END}`)).toBe(400);
  }
});

test("mark-processed refuses a body without ids and more than 500 ids", async () => {
  const t = setup();
  expect((await postRaw(t, "/mark-processed", "{")).status).toBe(400);
  expect((await post(t, "/mark-processed", {})).status).toBe(400);
  const id = await ingest(t);
  expect((await post(t, "/mark-processed", { ids: Array(501).fill(id) })).status).toBe(400);
});

test("a body that is not a JSON object is a 400", async () => {
  const t = setup();
  for (const path of ["/ingest", "/mark-processed"]) {
    for (const body of ["{", "null", "[]", "3", '"text"']) {
      expect(await postRaw(t, path, body)).toEqual({
        status: 400,
        body: { error: "body must be a JSON object" },
      });
    }
  }
});

test("ingest refuses a turn it cannot store under the right day", async () => {
  const t = setup();
  for (const message of [undefined, null, 3, {}, ""]) {
    expect(await post(t, "/ingest", turn({ message }))).toEqual({
      status: 400,
      body: { error: "message must be a non-empty string" },
    });
  }
  for (const timestamp of ["yesterday-ish", "", "3 o'clock", {}]) {
    expect(await post(t, "/ingest", turn({ timestamp }))).toEqual({
      status: 400,
      body: { error: "timestamp must be an ISO 8601 string" },
    });
  }
  expect(await stored(t)).toEqual([]);
});

test("ingest accepts a numeric timestamp and uses the arrival time, as before", async () => {
  const t = setup();
  const before = Date.now();
  await ingest(t, { event_id: "a", timestamp: 1_780_000_000 });
  await ingest(t, { event_id: "b", timestamp: 1_780_000_000_000 });
  const rows = await stored(t);
  expect(rows).toHaveLength(2);
  for (const row of rows) {
    expect(row.ts).toBeGreaterThanOrEqual(before);
    expect(row.ts).toBe(Date.parse(row.timestamp));
  }
});

test("ingest keeps a turn and drops optional fields of the wrong type", async () => {
  const t = setup();
  const bad = [3, {}, [], true, null];
  for (const [i, value] of bad.entries()) {
    await ingest(t, {
      event_id: `bad-${i}`,
      username: value,
      response: value,
      project: value,
      project_path: value,
      session_id: value,
      model: value,
      source: value,
    });
  }
  await ingest(t, { event_id: 3, timestamp: null });
  const rows = await stored(t);
  expect(rows).toHaveLength(bad.length + 1);
  for (const row of rows.slice(0, bad.length)) {
    expect(row).toMatchObject({ project: "unknown", projectPath: "", sessionId: "" });
    for (const field of ["username", "response", "model", "source"]) {
      expect(row).not.toHaveProperty(field);
    }
  }
  expect(rows[bad.length]).not.toHaveProperty("eventId");
  expect(rows[bad.length].ts).toBe(Date.parse(rows[bad.length].timestamp));
});

test("ingest replaces half an emoji, which Convex strings cannot hold", async () => {
  const t = setup();
  await ingest(t, { message: "cut \ud83d", response: "whole \u{1f600}", source: "x".repeat(63) + "\u{1f600}" });
  expect((await stored(t))[0]).toMatchObject({
    message: "cut \ufffd",
    response: "whole \u{1f600}",
    source: "x".repeat(63) + "\ufffd",
  });
});

test("the size limit counts every field", async () => {
  const t = setup();
  expect((await post(t, "/ingest", turn({ project_path: "x".repeat(900_001) }))).status).toBe(413);
  await ingest(t, { message: "\u{1f600}".repeat(100_000), response: "\u{1f600}".repeat(100_000) });
});

test("ranges need both ends", async () => {
  const t = setup();
  for (const path of ["/all", "/unprocessed"]) {
    for (const query of ["", `?startTs=${DAY_START}`, `?endTs=${DAY_END}`, "?startTs=&endTs=5"]) {
      expect(await send(t, path + query)).toEqual({
        status: 400,
        body: { error: "startTs and endTs (ms) required, endTs > startTs" },
      });
    }
  }
});

test("mark-processed refuses invalid ids and marks nothing", async () => {
  const t = setup();
  const id = await ingest(t);
  for (const invalid of ["nope", "", 3, null, {}]) {
    expect(await post(t, "/mark-processed", { ids: [id, invalid] })).toEqual({
      status: 400,
      body: { error: "ids must be an array of row ids" },
    });
  }
  expect((await post(t, "/mark-processed", { ids: id })).status).toBe(400);
  expect(await list(t, "/unprocessed")).toHaveLength(1);
});

test("a deleted row does not block marking the rest of its batch", async () => {
  const t = setup();
  const [first, deleted, last] = [
    await ingest(t, { event_id: "a" }),
    await ingest(t, { event_id: "b" }),
    await ingest(t, { event_id: "c" }),
  ];
  await t.run((ctx) => ctx.db.delete(deleted as Id<"prompts">));
  expect(await post(t, "/mark-processed", { ids: [first, deleted, last] })).toEqual({
    status: 200,
    body: { ok: true, count: 2, missing: 1 },
  });
  expect(await list(t, "/unprocessed")).toEqual([]);
});

test("a repeated id is counted once", async () => {
  const t = setup();
  const id = (await ingest(t)) as Id<"prompts">;
  expect((await post(t, "/mark-processed", { ids: [id, id] })).body).toEqual({
    ok: true,
    count: 1,
    missing: 0,
  });
  const run = () => t.mutation(internal.prompts.deleteRows, { ids: [id, id] });
  expect(await run()).toEqual({ deleted: 1, missing: 0 });
  expect(await run()).toEqual({ deleted: 0, missing: 1 });
});

test("marking reads each row once, so a heavy batch stays inside the limits", async () => {
  const t = convexTest({ schema, modules, transactionLimits: true });
  const ids = [];
  for (let i = 0; i < 12; i++) {
    ids.push(await ingest(t, { event_id: `big-${i}`, response: "x".repeat(890_000) }));
  }
  expect((await post(t, "/mark-processed", { ids })).body).toEqual({
    ok: true,
    count: 12,
    missing: 0,
  });
});

test("a repeated event_id with a longer response replaces the row and reopens it", async () => {
  const t = setup();
  const id = await ingest(t);
  await post(t, "/mark-processed", { ids: [id] });
  const [before] = await stored(t);
  const again = await ingest(t, {
    message: "fix the bug\n\nand the test",
    response: "fixed, and the background run passed",
    model: "claude-newer",
    timestamp: "2026-06-03T09:00:00Z",
    project: "other",
  });
  expect(again).not.toBe(id);
  const { processedAt, ...kept } = before;
  expect(processedAt).toEqual(expect.any(Number));
  expect(await stored(t)).toEqual([
    {
      ...kept,
      _id: again,
      _creationTime: expect.any(Number),
      message: "fix the bug\n\nand the test",
      response: "fixed, and the background run passed",
      model: "claude-newer",
      processed: false,
    },
  ]);
});

test("a turn that grows between the fetch and the mark stays unprocessed", async () => {
  const t = setup();
  await ingest(t);
  const fetched = (await list(t, "/unprocessed")).map((row: { _id: string }) => row._id);
  await ingest(t, { response: "fixed, and the background run passed" });
  expect((await post(t, "/mark-processed", { ids: fetched })).body).toEqual({
    ok: true,
    count: 0,
    missing: 1,
  });
  expect(await list(t, "/unprocessed")).toMatchObject([
    { response: "fixed, and the background run passed", processed: false },
  ]);
});

test("a repeat that is identical, shorter or without a response changes nothing", async () => {
  const t = setup();
  const id = await ingest(t);
  await post(t, "/mark-processed", { ids: [id] });
  const before = await stored(t);
  for (const response of ["fixed", "other", "fix", undefined]) {
    expect(await ingest(t, { message: "changed", response })).toBe(id);
    expect(await stored(t)).toEqual(before);
  }
});

test("a response that arrives after an empty one is stored", async () => {
  const t = setup();
  const id = await ingest(t, { response: undefined });
  const again = await ingest(t);
  expect(again).not.toBe(id);
  expect(await stored(t)).toMatchObject([{ _id: again, response: "fixed" }]);
});

test("turns without an event_id are never merged", async () => {
  const t = setup();
  await ingest(t, { event_id: undefined });
  await ingest(t, { event_id: undefined, response: "fixed again" });
  expect(await stored(t)).toHaveLength(2);
});

test("the owner can delete rows by id", async () => {
  const t = setup();
  const secret = (await ingest(t, { event_id: "a" })) as Id<"prompts">;
  const kept = await ingest(t, { event_id: "b" });
  const run = () => t.mutation(internal.prompts.deleteRows, { ids: [secret] });
  expect(await run()).toEqual({ deleted: 1, missing: 0 });
  expect(await run()).toEqual({ deleted: 0, missing: 1 });
  expect((await stored(t)).map((row) => row._id)).toEqual([kept]);
});

test("only the four routes are reachable over HTTP and only siteUrl is public", async () => {
  expect(http.getRoutes().map(([path, method]) => `${method} ${path}`).sort()).toEqual([
    "GET /all",
    "GET /unprocessed",
    "POST /ingest",
    "POST /mark-processed",
  ]);
  const functions = await Promise.all(
    Object.entries(modules)
      .filter(([path]) => !path.includes("_generated"))
      .map(async ([, load]) => Object.entries((await load()) as Record<string, any>)),
  );
  const publicNames = functions.flat().filter(([, fn]) => fn?.isPublic && !fn.isHttp);
  expect(publicNames.map(([name]) => name)).toEqual(["siteUrl"]);
});

async function runRetention(t: Backend) {
  vi.useFakeTimers();
  await t.mutation(internal.retention.deleteExpired, {});
  await t.finishAllScheduledFunctions(vi.runAllTimers);
}

const daysAgo = (days: number, offsetMs = 0) =>
  new Date(Date.now() - days * DAY_MS + offsetMs).toISOString();

test("all and unprocessed report the retention limit, or null when it is off", async () => {
  const t = setup();
  for (const [value, expected] of [
    [undefined, null],
    ["", null],
    ["0", null],
    ["29", null],
    ["-90", null],
    ["45.5", null],
    ["1e3", null],
    ["90 days", null],
    ["30", 30],
    ["365", 365],
  ] as const) {
    vi.stubEnv("RETENTION_DAYS", value);
    for (const path of ["/all", "/unprocessed"]) {
      const { body } = await send(t, `${path}?startTs=${DAY_START}&endTs=${DAY_END}`);
      expect(body).toEqual({ rows: [], retentionDays: expected });
    }
  }
});

test("retention deletes only processed rows older than the limit", async () => {
  const t = setup();
  vi.stubEnv("RETENTION_DAYS", "30");
  const expired = await ingest(t, { event_id: "a", timestamp: daysAgo(30) });
  await ingest(t, { event_id: "b", timestamp: daysAgo(31) });
  const recent = await ingest(t, { event_id: "c", timestamp: daysAgo(30, 60_000) });
  await post(t, "/mark-processed", { ids: [expired, recent] });
  await runRetention(t);
  expect((await stored(t)).map((row) => row.eventId)).toEqual(["b", "c"]);
});

test("retention works through a large backlog inside the transaction limits", async () => {
  const t = convexTest({ schema, modules, transactionLimits: true });
  vi.stubEnv("RETENTION_DAYS", "30");
  const ids = [];
  for (let i = 0; i < 25; i++) {
    ids.push(
      await ingest(t, {
        event_id: `old-${i}`,
        timestamp: daysAgo(40, i),
        response: "x".repeat(890_000),
      }),
    );
  }
  for (const id of ids) await post(t, "/mark-processed", { ids: [id] });
  await runRetention(t);
  expect(await stored(t)).toEqual([]);
});

test("retention is off without a valid limit, and says so when one is set", async () => {
  const t = setup();
  const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
  const id = await ingest(t, { timestamp: daysAgo(400) });
  await post(t, "/mark-processed", { ids: [id] });
  await runRetention(t);
  expect(warn).not.toHaveBeenCalled();
  vi.stubEnv("RETENTION_DAYS", "7");
  await runRetention(t);
  expect(warn).toHaveBeenCalledExactlyOnceWith(
    'RETENTION_DAYS is "7", not a whole number of 30 or more. Nothing is deleted.',
  );
  expect(await stored(t)).toHaveLength(1);
});

test("retention runs once a day", () => {
  expect(Object.values(crons.crons)).toEqual([
    {
      name: "retention:deleteExpired",
      args: [{}],
      schedule: { type: "daily", hourUTC: 3, minuteUTC: 17 },
    },
  ]);
});
