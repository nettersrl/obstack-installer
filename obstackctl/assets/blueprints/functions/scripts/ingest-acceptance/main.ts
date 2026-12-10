import { defineScript } from "@eagle/sdk";

export default defineScript(async (ctx) => {
  return await ctx.span("accept-staging-trigger", () => {
    ctx.log.info("Installation trigger accepted", { run_id: ctx.run.id });
    ctx.metrics.gauge("obstack_trigger_accepted", 1, { run_id: ctx.run.id });
    return { received: true, kind: ctx.run.trigger.kind };
  });
});
