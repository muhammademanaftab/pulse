import { internal } from "./_generated/api";
import { internalMutation } from "./_generated/server";

const DAY_MS = 24 * 60 * 60 * 1000;
const MIN_RETENTION_DAYS = 30;
const ROWS_PER_TRANSACTION = 5;

export function retentionDays(): number | null {
  const value = process.env.RETENTION_DAYS ?? "";
  return /^\d+$/.test(value) && Number(value) >= MIN_RETENTION_DAYS ? Number(value) : null;
}

export const deleteExpired = internalMutation({
  args: {},
  handler: async (ctx) => {
    const days = retentionDays();
    if (days === null) {
      const value = process.env.RETENTION_DAYS;
      if (value) {
        console.warn(
          `RETENTION_DAYS is "${value}", not a whole number of ${MIN_RETENTION_DAYS} or more. Nothing is deleted.`,
        );
      }
      return;
    }

    const expired = await ctx.db
      .query("prompts")
      .withIndex("by_processed_ts", (q) =>
        q.eq("processed", true).lt("ts", Date.now() - days * DAY_MS),
      )
      .take(ROWS_PER_TRANSACTION);
    for (const row of expired) await ctx.db.delete("prompts", row._id);
    if (expired.length === ROWS_PER_TRANSACTION) {
      await ctx.scheduler.runAfter(0, internal.retention.deleteExpired, {});
    }
  },
});
