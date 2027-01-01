import { request } from "../compiler/system2_compiler/monitoring/launcher.cjs";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

type Reply = { notice?: string; advice?: string; assignment?: string; attached?: boolean; disconnected?: boolean };

// The bundled subagent runs a fresh Pi process. Its parent PID identifies the
// local bridge; no process-wide environment mutation or change to upstream Pi.
export function registerMonitor(pi: ExtensionAPI, specialist: (ctx: ExtensionContext) => boolean) {
  let active: { session: string; child: boolean; stopping?: Promise<Reply> } | undefined;
  const calls = new Map<string, unknown>();
  let queue = Promise.resolve();

  // Pi emits UI events without awaiting the previous handler. Serialize at
  // dispatch, not socket arrival, including context requests and teardown.
  async function send(ctx: ExtensionContext, name: string, data = {}): Promise<Reply> {
    const run = active;
    if (!run || run.stopping) return {};
    const leadPid = run.child ? process.ppid : process.pid;
    const input = JSON.stringify({ name, ...run, leadPid, ...data });
    const pending = queue.then<Reply>(() => {
      if (active !== run && name !== "stop") return {};
      return request("pi", input);
    });
    queue = pending.then(() => {}, () => {});
    const reply = await pending;
    if (active !== run) return {};
    if (reply.disconnected) {
      active = undefined;
      calls.clear();
    }
    if (reply.notice && !(run.child && name === "start" && !reply.attached)) {
      const info = reply.assignment || reply.notice.startsWith("System2 monitor reviews:");
      if (ctx.hasUI) ctx.ui.notify(reply.notice, info ? "info" : "warning");
      else console.error(reply.notice);
    }
    return run.stopping ? {} : reply;
  }

  async function stop(ctx: ExtensionContext) {
    const run = active;
    if (!run) return;
    // Drain already-dispatched events and final notices, but accept no more work or advice.
    run.stopping ??= send(ctx, "stop");
    calls.clear();
    try {
      await run.stopping;
    } finally {
      if (active === run) active = undefined;
    }
  }

  async function start(ctx: ExtensionContext, prompt: string, isChild = false) {
    if (process.env.S2_META_REVIEW) return;
    const run = { session: ctx.sessionManager.getSessionId(), child: isChild };
    calls.clear();
    active = run;
    const result = await send(ctx, "start", { prompt });
    if (active !== run || active.stopping) return;
    if (isChild ? !result.attached : !result.assignment) active = undefined;
    return result;
  }

  pi.on("before_agent_start", async (event, ctx) => {
    if (!specialist(ctx) || !event.prompt.startsWith("Task: ")) return;
    if (process.platform === "win32") {
      // The hook verifies pipe ownership before sending the task. Only a lead
      // waiting on its native subagent can acknowledge registration.
      await start(ctx, event.prompt, true);
      return;
    }
    if (!process.getuid) return;
    const id = createHash("sha256").update(String(process.ppid)).digest("hex").slice(0, 32);
    if (existsSync(`/tmp/system2-monitor-${process.getuid()}/pi-${id}.sock`)) {
      await start(ctx, event.prompt, true);
    }
  });
  pi.on("ui_prompt_start", async (_, ctx) => { await send(ctx, "wait", { reason: "ui" }); });
  pi.on("ui_prompt_end", async (_, ctx) => { await send(ctx, "resume", { reason: "ui" }); });
  pi.on("tool_execution_start", async (event, ctx) => {
    if (!active || active.stopping) return;
    calls.set(event.toolCallId, event.args);
    if (event.toolName === "subagent") await send(ctx, "wait", { reason: `subagent:${event.toolCallId}` });
  });
  pi.on("tool_execution_end", async (event, ctx) => {
    if (!active || active.stopping || !calls.has(event.toolCallId)) return;
    const args = calls.get(event.toolCallId);
    calls.delete(event.toolCallId);
    // Only the model-facing result, never details.results[].messages.
    const text = event.result?.content?.flatMap((p: { type: string; text?: string }) => p.type === "text" ? [p.text] : []);
    const result = { error: event.isError, text };
    if (event.toolName === "subagent") {
      await send(ctx, "resume", { reason: `subagent:${event.toolCallId}`, args, result });
      return;
    }
    await send(ctx, "tool", { tool: event.toolName, args: args ?? {}, result });
  });
  pi.on("context", async (event, ctx) => {
    const { advice } = await send(ctx, "context");
    if (advice && !ctx.signal?.aborted) {
      return { messages: [...event.messages, { role: "custom" as const, customType: "system2-monitor",
        content: advice, display: false, timestamp: Date.now() }] };
    }
  });
  pi.on("agent_settled", (_, ctx) => stop(ctx));
  pi.on("session_tree", (_, ctx) => stop(ctx));
  pi.on("session_shutdown", (_, ctx) => stop(ctx));
  return { start, stop };
}
