import { execFile } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const hook = fileURLToPath(new URL("../compiler/system2_compiler/monitoring/hook.py", import.meta.url));
type Reply = { notice?: string; advice?: string; assignment?: string };

// The bundled subagent runs a fresh Pi process. Its parent PID identifies the
// local bridge; no process-wide environment mutation or change to upstream Pi.
export function registerMonitor(pi: ExtensionAPI, specialist: (ctx: ExtensionContext) => boolean) {
  let active: { session: string; child: boolean } | undefined;
  const calls = new Map<string, unknown>();
  let queue = Promise.resolve();

  function request(input: string) {
    return new Promise<Reply>((resolve) => {
      const proc = execFile("python3", ["-ISB", hook, "pi"], { timeout: 3000 }, (error, stdout) => {
        if (!error) {
          try { return resolve(JSON.parse(stdout)); } catch { /* report below */ }
        }
        resolve({ notice: "System2 monitor unavailable; check Python 3.11+ and the Core installation." });
      });
      proc.stdin?.on("error", () => {}).end(input);
    });
  }

  // Pi emits UI events without awaiting the previous handler. Serialize at
  // dispatch, not socket arrival, including context requests and teardown.
  async function send(ctx: ExtensionContext, name: string, data = {}): Promise<Reply> {
    const run = active;
    if (!run) return {};
    const leadPid = run.child ? process.ppid : process.pid;
    const input = JSON.stringify({ name, ...run, leadPid, ...data });
    const pending = queue.then<Reply>(() => {
      if (active !== run && name !== "stop") return {};
      return request(input);
    });
    queue = pending.then(() => {}, () => {});
    const reply = await pending;
    if (active !== run) return {};
    if (reply.notice) {
      if (ctx.hasUI) ctx.ui.notify(reply.notice, reply.assignment ? "info" : "warning");
      else console.error(reply.notice);
    }
    return reply;
  }

  async function stop(ctx: ExtensionContext) {
    const stopped = send(ctx, "stop");
    active = undefined;
    calls.clear();
    await stopped;
  }

  async function start(ctx: ExtensionContext, prompt: string, isChild = false) {
    if (process.env.S2_META_REVIEW) return;
    const run = { session: ctx.sessionManager.getSessionId(), child: isChild };
    active = run;
    const result = await send(ctx, "start", { prompt });
    if (active !== run) return;
    if (!result.assignment && !isChild) active = undefined;
    return result;
  }

  pi.on("before_agent_start", async (event, ctx) => {
    if (!specialist(ctx) || !event.prompt.startsWith("Task: ") || !process.getuid) return;
    const id = createHash("sha256").update(String(process.ppid)).digest("hex").slice(0, 32);
    if (existsSync(`/tmp/system2-monitor-${process.getuid()}/pi-${id}.sock`)) {
      await start(ctx, event.prompt, true);
    }
  });
  pi.on("ui_prompt_start", async (_, ctx) => { await send(ctx, "wait", { reason: "ui" }); });
  pi.on("ui_prompt_end", async (_, ctx) => { await send(ctx, "resume", { reason: "ui" }); });
  pi.on("tool_execution_start", async (event, ctx) => {
    if (!active) return;
    calls.set(event.toolCallId, event.args);
    if (event.toolName === "subagent") await send(ctx, "wait", { reason: `subagent:${event.toolCallId}` });
  });
  pi.on("tool_execution_end", async (event, ctx) => {
    if (!active) return;
    const args = calls.get(event.toolCallId);
    calls.delete(event.toolCallId);
    if (event.toolName === "subagent") {
      await send(ctx, "resume", { reason: `subagent:${event.toolCallId}` });
      return;
    }
    const text = event.result?.content?.flatMap((p: { type: string; text?: string }) => p.type === "text" ? [p.text] : []);
    await send(ctx, "tool", { tool: event.toolName, args: args ?? {}, result: { error: event.isError, text } });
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
