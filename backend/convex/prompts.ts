import { v } from "convex/values";
import type { Id } from "./_generated/dataModel";
import { internalMutation, internalQuery, type MutationCtx } from "./_generated/server";

async function changeExisting(
  ctx: MutationCtx,
  ids: Id<"prompts">[],
  change: (id: Id<"prompts">) => Promise<void>,
): Promise<{ changed: number; missing: number }> {
  const uniqueIds = new Set(ids);
  let missing = 0;
  for (const id of uniqueIds) {
    try {
      await change(id);
    } catch (error) {
      if (await ctx.db.get("prompts", id)) throw error;
      missing++;
    }
  }
  return { changed: uniqueIds.size - missing, missing };
}

export const upsert = internalMutation({
  args: {
    username: v.optional(v.string()),
    eventId: v.optional(v.string()),
    message: v.string(),
    response: v.optional(v.string()),
    timestamp: v.string(),
    ts: v.number(),
    project: v.string(),
    projectPath: v.string(),
    sessionId: v.string(),
    model: v.optional(v.string()),
    source: v.optional(v.string()),
  },
  handler: async (ctx, args) => {
    const eventId = args.eventId;
    if (eventId) {
      const existing = await ctx.db
        .query("prompts")
        .withIndex("by_event_id", (q) => q.eq("eventId", eventId))
        .first();
      if (existing) {
        if ((args.response ?? "").length <= (existing.response ?? "").length) {
          return existing._id;
        }
        const { _id, _creationTime, processedAt, ...kept } = existing;
        await ctx.db.delete("prompts", _id);
        return await ctx.db.insert("prompts", {
          ...kept,
          message: args.message,
          response: args.response,
          model: args.model,
          processed: false,
        });
      }
    }
    const id = await ctx.db.insert("prompts", {
      ...args,
      processed: false,
    });
    return id;
  },
});

export const listInRange = internalQuery({
  args: {
    startTs: v.number(),
    endTs: v.number(),
    onlyUnprocessed: v.optional(v.boolean()),
  },
  handler: async (ctx, { startTs, endTs, onlyUnprocessed }) => {
    if (onlyUnprocessed) {
      return await ctx.db
        .query("prompts")
        .withIndex("by_processed_ts", (q) =>
          q.eq("processed", false).gte("ts", startTs).lt("ts", endTs),
        )
        .collect();
    }
    return await ctx.db
      .query("prompts")
      .withIndex("by_ts", (q) => q.gte("ts", startTs).lt("ts", endTs))
      .collect();
  },
});

export const markProcessed = internalMutation({
  args: { ids: v.array(v.string()) },
  handler: async (ctx, args) => {
    const ids = args.ids.map((id) => ctx.db.normalizeId("prompts", id));
    if (!ids.every((id) => id !== null)) return null;
    const processedAt = Date.now();
    const { changed, missing } = await changeExisting(ctx, ids, (id) =>
      ctx.db.patch("prompts", id, { processed: true, processedAt }),
    );
    return { count: changed, missing };
  },
});

export const deleteRows = internalMutation({
  args: { ids: v.array(v.id("prompts")) },
  handler: async (ctx, { ids }) => {
    const { changed, missing } = await changeExisting(ctx, ids, (id) =>
      ctx.db.delete("prompts", id),
    );
    return { deleted: changed, missing };
  },
});
