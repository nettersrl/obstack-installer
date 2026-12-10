import { defineScript } from "@eagle/sdk";

export default defineScript(async (ctx) => {
  return await ctx.span("accept-installation-trigger", async () => {
    ctx.log.info("Installation trigger accepted", { run_id: ctx.run.id });
    ctx.metrics.gauge("obstack_trigger_accepted", 1, { run_id: ctx.run.id });
    await ctx.alert({ key: ctx.run.id, severity: "S3", title: "Obstack installation verified" });
    return { received: true, kind: ctx.run.trigger.kind };
  });
});
