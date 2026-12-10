import { defineScript } from "@eagle/sdk";

export default defineScript(async (ctx) => {
  ctx.log.info("Detector transition", { detector: ctx.run.script });
  return ctx.run.trigger;
});
