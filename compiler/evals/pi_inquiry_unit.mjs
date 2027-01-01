// Deterministic unit tests for Core's Pi system2_inquiry tool and collision diagnostics.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import {
  chmodSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  realpathSync,
  renameSync,
  rmSync,
  statSync,
  symlinkSync,
  unlinkSync,
  writeFileSync,
} from "node:fs";
import { registerHooks } from "node:module";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";
import {
  buildDiagnosticsReport,
  detectInquiryShadowing,
  formatDiagnosticsSummary,
  inspectLegacyAndShadowingFiles,
} from "../tools/templates/pi_subagents/diagnostics.ts";
import { createInactiveState } from "../tools/templates/pi_subagents/workflow.ts";

function findInstalledPiPackage() {
  if (process.env.PI_CODING_AGENT_ROOT && existsSync(join(process.env.PI_CODING_AGENT_ROOT, "package.json"))) {
    return realpathSync(process.env.PI_CODING_AGENT_ROOT);
  }
  const which = spawnSync("which", ["pi"], { encoding: "utf8" });
  if (which.status !== 0) return null;
  const bin = realpathSync(which.stdout.trim());
  // Check managed Pi layout (~/.pi/agent/bin/pi -> ~/.pi/agent/install/releases/<ver>/node_modules/@earendil-works/pi-coding-agent)
  const agentDir = dirname(dirname(bin));
  const currentVersionFile = join(agentDir, "install", "current-version");
  if (existsSync(currentVersionFile)) {
    const ver = readFileSync(currentVersionFile, "utf8").trim();
    const candidate = join(agentDir, "install", "releases", ver, "node_modules", "@earendil-works", "pi-coding-agent");
    if (existsSync(join(candidate, "package.json"))) return realpathSync(candidate);
  }
  // Fallback: walk up from resolved bin path
  let dir = dirname(bin);
  while (true) {
    const candidate = join(dir, "node_modules", "@earendil-works", "pi-coding-agent");
    if (existsSync(join(candidate, "package.json"))) return realpathSync(candidate);
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

const piPackageRoot = findInstalledPiPackage();

// --- Always-run pure diagnostics & shadowing checks (no Pi SDK required) ---

test("detectInquiryShadowing flags external tool shadowing and duplicate System2-Pi-Skills skill", () => {
  const ownPkg = "/opt/system2/distributions/pi";
  const ownExt = `${ownPkg}/subagents/index.ts`;
  const otherExt = "/home/user/.pi/agent/git/github.com/DeliberateCode/System2-Pi-Skills/extensions/index.ts";
  const otherSkill = "/home/user/.pi/agent/git/github.com/DeliberateCode/System2-Pi-Skills/skills/deliberate-inquiry/SKILL.md";

  const clean = detectInquiryShadowing({
    piVersionSupported: true,
    verifiedPiVersion: "1.10.0",
    extensionFilePath: ownExt,
    packageRoot: ownPkg,
    allTools: [{ name: "system2_inquiry", sourceInfo: { path: ownExt } }],
    activeTools: ["system2_inquiry"],
    commands: [{ name: "skill:deliberate-inquiry", path: `${ownPkg}/skills/deliberate-inquiry/SKILL.md` }],
  });
  assert.equal(clean.owner, "bundled-system2");
  assert.equal(clean.collisionWarning, undefined);
  assert.deepEqual(clean.duplicateSkillPaths, []);

  const shadowed = detectInquiryShadowing({
    piVersionSupported: true,
    verifiedPiVersion: "1.10.0",
    extensionFilePath: ownExt,
    packageRoot: ownPkg,
    allTools: [{ name: "system2_inquiry", sourceInfo: { path: otherExt } }],
    activeTools: ["system2_inquiry"],
    commands: [{ name: "skill:deliberate-inquiry", path: otherSkill }],
  });
  assert.equal(shadowed.owner, "external-shadow");
  assert.ok(shadowed.collisionWarning);
  assert.ok(shadowed.collisionWarning.includes(`provided by another extension (${otherExt}), not Core`));
  assert.ok(shadowed.collisionWarning.includes(otherSkill));
  assert.match(shadowed.collisionWarning, /System2-Pi-Skills/);
  assert.match(shadowed.collisionWarning, /consult and stateless-loop remain untouched/);

  const report = buildDiagnosticsReport({
    piVersion: "1.10.0",
    system2: { packageRoot: ownPkg, version: "1.7.1" },
    subagent: { registered: true, active: true, implementation: "bundled-system2-upstream", specialistStatus: "valid" },
    inquiry: shadowed,
    state: createInactiveState(),
    isSpecialist: false,
    legacyAndShadowing: [],
  });
  const text = formatDiagnosticsSummary(report);
  assert.match(text, /Inquiry: external-shadow/);
  assert.match(text, /Inquiry warning:.*System2-Pi-Skills/);
});

test("inspectLegacyAndShadowingFiles flags project-local deliberate-inquiry skill", async () => {
  const dir = mkdtempSync(join(tmpdir(), "sys2-inq-shadow-"));
  try {
    mkdirSync(join(dir, ".pi", "skills", "deliberate-inquiry"), { recursive: true });
    const findings = await inspectLegacyAndShadowingFiles(dir);
    assert.ok(findings.some((f) => f.path === ".pi/skills/deliberate-inquiry" && f.kind === "shadowing_skill"));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});

// --- Full Pi 1.10.0+ runtime unit tests for system2_inquiry ---

const MIN_PI_VERSION = [1, 10];
const piVersion = piPackageRoot && JSON.parse(readFileSync(join(piPackageRoot, "package.json"), "utf8")).version;
const [piMajor = 0, piMinor = 0] = (piVersion ?? "").split(".").map(Number);
const skip = !piVersion
  ? "Pi 1.10.0 or newer is required; no installed Pi was found"
  : (piMajor - MIN_PI_VERSION[0] || piMinor - MIN_PI_VERSION[1]) < 0
    ? `Pi 1.10.0 or newer is required; found ${piVersion}`
    : false;
const piTest = (name, run) => test(name, { skip }, run);

let sdk, isInquiryPiVersionSupported, registerInquiry, scratch;
if (!skip) {
  scratch = realpathSync(mkdtempSync(join(tmpdir(), "sys2-pi-inquiry-")));
  const agentDir = join(scratch, "agent");
  mkdirSync(agentDir, { recursive: true });
  const prevEnv = { ...process.env };
  process.env.PI_OFFLINE = "1";
  process.env.PI_CODING_AGENT_DIR = agentDir;

  const hooks = registerHooks({
    resolve(name, context, next) {
      const peer = ["@earendil-works/pi-coding-agent", "typebox", "typebox/value"].includes(name);
      return next(
        name,
        peer ? { ...context, parentURL: pathToFileURL(join(piPackageRoot, "package.json")).href } : context,
      );
    },
  });

  sdk = await import("@earendil-works/pi-coding-agent");
  // Load the shipped copy: the build inserts the interviewer contract into it.
  ({ isInquiryPiVersionSupported, registerInquiry } = await import(
    "../../distributions/pi/subagents/inquiry.ts"
  ));
  hooks.deregister();

  test.after(() => {
    Object.assign(process.env, prevEnv);
    rmSync(scratch, { recursive: true, force: true });
  });
}

const model = { provider: "p", id: "x", contextWindow: 128000, compat: { allowedFallbackModels: ["fallback/y"] } };
const usage = { input: 20, cacheRead: 0, output: 5 };
const user = (content) => ({ role: "user", content, timestamp: 1 });
const assistantMsg = (text, fields = {}) => ({
  role: "assistant",
  provider: model.provider,
  model: model.id,
  stopReason: "stop",
  content: [{ type: "text", text }],
  usage,
  timestamp: 1,
  ...fields,
});
const done = (text, fields = {}) => ({ type: "done", reason: "stop", message: assistantMsg(text, fields) });
const toolResult = (res) => ({
  role: "toolResult",
  toolName: "system2_inquiry",
  toolCallId: "fixture",
  timestamp: Date.now(),
  ...res,
});

function diskParent() {
  const parent = sdk.SessionManager.create(scratch, mkdtempSync(join(scratch, "parent-")));
  parent.appendMessage(user("PARENT-ONLY"));
  return parent;
}

const reopen = (parent) => sdk.SessionManager.open(parent.getSessionFile(), parent.getSessionDir());
const replyTo = (id, message = "Update") => ({ action: "reply", id, message });
const persistStart = { action: "start", message: "Review a proposal", persist: true };

// Hold a provider response open so a test can change state while the exchange is in flight.
function hold(f) {
  const started = Promise.withResolvers();
  const release = Promise.withResolvers();
  f.setRespond(async function* (req) {
    started.resolve(req.options.signal);
    yield await release.promise;
  });
  return { started: started.promise, finish: () => release.resolve(done("PRIVATE late answer")) };
}

async function interview(parent = sdk.SessionManager.inMemory(scratch), options = {}) {
  const events = {};
  const tools = {};
  const requests = [];
  const cliEntry = join(piPackageRoot, "dist", "cli.js");
  let respond = () => [done("What evidence supports that premise?")];
  const ctx = {
    cwd: options.cwd ?? scratch,
    isProjectTrusted: () => options.trusted ?? false,
    getSystemPrompt: () => options.prompt ?? "Parent context, never forward",
    sessionManager: parent,
    model: options.model ?? model,
    scopedModels: options.scopedModels ?? [],
    modelRegistry: {
      getAll: () => options.models ?? [model],
      getAvailable: () => options.available ?? options.models ?? [model],
      streamSimple: (reqModel, context, streamOpts) => {
        const req = { model: reqModel, context, options: streamOpts };
        requests.push(req);
        return respond(req);
      },
    },
    ...options.ctx,
  };
  const fakePi = {
    on: (event, handler) => {
      events[event] = handler;
    },
    registerTool: (tool) => {
      tools[tool.name] = tool;
    },
    getSettings: () => options.settings ?? {},
  };
  const handle = registerInquiry(fakePi);
  const { argv, execPath } = process;
  try {
    process.argv = [execPath, cliEntry, ...(options.flags ?? [])];
    await handle.onSessionStart(ctx);
  } finally {
    process.argv = argv;
  }

  const tool = tools.system2_inquiry;
  assert.equal(tool?.exposure, "model-only");
  assert.equal(tool?.executionMode, "sequential");

  async function turn(params, signal) {
    const result = await tool.execute("fixture", tool.prepareArguments(params), signal, undefined, ctx);
    const { outcome, receipt } = result.details;
    const text = result.content[0].text;
    assert.ok(text.includes(outcome));
    if (outcome === "completed") {
      assert.ok(text.includes(receipt.id) && text.includes(receipt.mode));
      assert.ok(!text.includes(receipt.owner));
      parent.appendMessage(toolResult(result));
    } else {
      assert.equal(receipt, undefined);
      assert.equal(result.details.response, undefined);
      assert.doesNotMatch(JSON.stringify(result), /PRIVATE/);
    }
    return { ...result.details, text, usage: result.usage };
  }

  return {
    ctx,
    tool,
    parent,
    requests,
    events,
    handle,
    turn,
    setRespond: (fn) => {
      respond = fn;
    },
  };
}

piTest("isInquiryPiVersionSupported enforces 1.10.0+ cleanly without breaking older versions", () => {
  assert.equal(isInquiryPiVersionSupported("1.6.0"), false);
  assert.equal(isInquiryPiVersionSupported("1.8.0"), false);
  assert.equal(isInquiryPiVersionSupported("1.9.9"), false);
  assert.equal(isInquiryPiVersionSupported("1.10.0"), true);
  assert.equal(isInquiryPiVersionSupported("1.11.2"), true);
  assert.equal(isInquiryPiVersionSupported("2.0.0"), true);
  assert.equal(isInquiryPiVersionSupported("unknown"), false);
});

piTest("validates arguments, specialist block, and exact model policy before provider dispatch", async () => {
  const f = await interview();
  const first = await f.turn({ action: "start", message: "Review migration plan" });
  assert.equal(first.outcome, "completed");
  const { id } = first.receipt;

  for (const bad of [
    {},
    { action: "resume", message: "hi" },
    { action: "start", id, message: "hi" },
    { action: "start", message: "   " },
    { action: "start", message: "界".repeat(90000) },
    { action: "start", message: "hi", persist: "true" },
    { action: "reply", id },
    { action: "reply", message: "hi" },
    { action: "reply", id, message: "hi", persist: false },
    { action: "end" },
    { action: "end", id, message: "bye" },
    { action: "end", id, timeoutSeconds: 5 },
    { action: "end", id, persist: false },
  ]) {
    assert.throws(() => f.tool.prepareArguments(bad));
    const res = await f.tool.execute("bad", bad, undefined, undefined, f.ctx);
    assert.equal(res.details.outcome, "failed");
  }
  assert.equal(f.requests.length, 1);
  // Strips allowedFallbackModels
  assert.equal("allowedFallbackModels" in (f.requests[0].model.compat ?? {}), false);

  // Specialist context and unavailable/out-of-scope models are refused before dispatch
  for (const opts of [
    { prompt: "You are the System2 executor specialist." },
    { available: [] },
    { flags: ["--models", "p/other"] },
    { settings: { enabledModels: ["p/other"] } },
    { scopedModels: [{ model: { ...model, id: "other" } }] },
  ]) {
    const blocked = await interview(undefined, opts);
    assert.equal((await blocked.turn({ action: "start", message: "Check" })).outcome, "failed");
    assert.equal(blocked.requests.length, 0);
  }
});

piTest("RPC launch instructions stay with the parent and do not relax other launch checks", async () => {
  const flags = ["--mode", "rpc", "--append-system-prompt", "PRIVATE host instructions"];
  const rpc = { flags, ctx: { mode: "rpc" }, prompt: "PRIVATE parent context" };
  const f = await interview(undefined, rpc);
  const start = await f.turn({ action: "start", message: "Review the plan" });
  assert.equal(start.outcome, "completed", start.reason);
  const { id } = start.receipt;
  assert.equal((await f.turn(replyTo(id))).outcome, "completed");
  assert.equal((await f.turn({ action: "end", id })).outcome, "completed");
  assert.equal(f.requests.length, 2);
  for (const { context } of f.requests) {
    assert.equal(context.tools, undefined);
    assert.doesNotMatch(JSON.stringify(context.messages), /PRIVATE/);
  }

  for (const override of [
    { ctx: { mode: "tui" } },
    { flags: flags.slice(2) },
    { flags: [...flags, "--system-prompt", "PRIVATE override"] },
    { flags: [...flags, "--append-system-prompt", "PRIVATE second"] },
    { flags: [...flags, "--api-key", "PRIVATE key"] },
    { flags: [...flags, "--unknown"] },
    { prompt: "Read the role SKILL.md identified in the handoff before acting." },
  ]) {
    const blocked = await interview(undefined, { ...rpc, ...override });
    assert.equal((await blocked.turn({ action: "start", message: "Check" })).outcome, "failed");
    assert.equal(blocked.requests.length, 0);
  }
});

piTest("same-interviewer recall works in memory, strips tools, rejects toolcall events, and closes cleanly", async () => {
  const f = await interview();
  const first = await f.turn({ action: "start", message: "Cutoff is 07:45 on Tuesday." });
  assert.equal(first.outcome, "completed");
  assert.equal(first.receipt.mode, "memory");
  assert.equal(f.requests[0].context.tools, undefined);
  const contract = readFileSync(new URL("../../plugin/agents/deliberate-interviewer.md", import.meta.url), "utf8");
  assert.equal(f.requests[0].context.messages[0].content, contract.split("\n---\n")[1].trim());
  const { id } = first.receipt;

  f.setRespond(({ context }) => {
    const history = JSON.stringify(context.messages);
    const recalled = history.includes("07:45") ? "Confirmed 07:45; what if Tuesday slips?" : "Missing cutoff";
    return [done(recalled)];
  });
  const second = await f.turn({ action: "reply", id, message: "We can shift delivery to Wednesday." });
  assert.equal(second.outcome, "completed");
  assert.equal(second.receipt.id, id);
  assert.match(second.response, /07:45/);
  assert.doesNotMatch(JSON.stringify(f.requests[1].context), /PARENT-ONLY/);

  // Rejects unexpected tool call stream events
  f.setRespond(() => [{ type: "toolcall_start" }, done("Should never succeed")]);
  const toolAttempt = await f.turn({ action: "reply", id, message: "Try reading a file" });
  assert.equal(toolAttempt.outcome, "failed");
  assert.match(toolAttempt.reason, /Unexpected tool call/);

  // Close succeeds with zero extra provider call
  const callsBeforeEnd = f.requests.length;
  const ended = await f.turn({ action: "end", id });
  assert.equal(ended.outcome, "completed");
  assert.equal(ended.receipt.open, false);
  assert.equal(f.requests.length, callsBeforeEnd);
  assert.equal((await f.turn({ action: "reply", id, message: "After close" })).outcome, "failed");
});

piTest("persist: true survives owner pause and parent reopen on disk with 0700 dir and branch-tip binding", async () => {
  const parent = diskParent();
  const dir = join(parent.getSessionDir(), "system2-inquiry");
  const f = await interview(parent);
  const opening = "Ferry survey cutoff: 07:45";
  const first = await f.turn({ action: "start", message: opening, persist: true });
  assert.equal(first.outcome, "completed", first.reason);
  const { id, file, mode } = first.receipt;
  assert.equal(mode, "disk");
  assert.equal(statSync(dir).mode & 0o777, 0o700);
  const childPath = join(dir, file);
  assert.ok(existsSync(childPath));

  // Owner intervention on parent branch
  parent.appendMessage(assistantMsg("PARENT-ONLY: ask owner about ferry?"));
  parent.appendMessage(user("PARENT-ONLY: owner chose ferry"));

  // Reopen parent (simulating reload) and resume exact same inquiry
  const reopened = reopen(parent);
  const fresh = await interview(reopened);
  fresh.setRespond(({ context }) => {
    const history = JSON.stringify(context.messages);
    return [done(history.includes("07:45") ? "Can the ferry still meet 07:45?" : "Lost history")];
  });
  const second = await fresh.turn({ action: "reply", id, message: "Owner selected the ferry." });
  assert.equal(second.outcome, "completed", second.reason);
  assert.equal(second.receipt.id, id);
  assert.match(second.response, /07:45/);
  assert.doesNotMatch(JSON.stringify(fresh.requests[0].context), /PARENT-ONLY/);

  // Lockfile guard rejects concurrent/busy disk inquiry
  const lockPath = `${childPath}.lock`;
  writeFileSync(lockPath, "");
  try {
    const busy = await fresh.turn({ action: "reply", id, message: "Blocked by lock" });
    assert.equal(busy.outcome, "failed");
    assert.match(busy.reason, /busy/i);
  } finally {
    unlinkSync(lockPath);
  }

  // Tampered permissions fail closed
  chmodSync(dir, 0o755);
  try {
    const badMode = await fresh.turn({ action: "reply", id, message: "Bad dir mode" });
    assert.equal(badMode.outcome, "failed");
  } finally {
    chmodSync(dir, 0o700);
  }

  const closed = await fresh.turn({ action: "end", id });
  assert.equal(closed.outcome, "completed");
  assert.equal(closed.receipt.open, false);
  assert.ok(readdirSync(dir).includes(file));
});

piTest("timeout, cancellation, tree change and shutdown discard late answers and release ownership", async () => {
  const f = await interview();
  const first = await f.turn({ action: "start", message: "Initial question" });
  const { id } = first.receipt;

  for (const kind of ["timeout", "abort", "session_tree"]) {
    const pending = hold(f);
    const ac = new AbortController();
    const work = f.turn({ ...replyTo(id, "PRIVATE staged"), timeoutSeconds: kind === "timeout" ? 0.1 : 5 }, ac.signal);
    const signal = await pending.started;
    if (kind === "abort") ac.abort();
    else if (kind === "session_tree") f.events.session_tree();
    const res = await work;
    assert.equal(res.outcome, kind === "timeout" ? "failed" : "cancelled");
    assert.equal(signal.aborted, true);
    pending.finish();
  }
  // Ownership is free again, and no discarded turn reached the interviewer's history.
  f.setRespond(() => [done("Next question?")]);
  assert.equal((await f.turn(replyTo(id))).outcome, "completed");
  assert.doesNotMatch(JSON.stringify(f.requests.at(-1).context), /PRIVATE/);

  const disk = await interview(diskParent());
  const saved = (await disk.turn(persistStart)).receipt;
  const path = join(disk.parent.getSessionDir(), "system2-inquiry", saved.file);
  const bytes = readFileSync(path);
  const pending = hold(disk);
  const work = disk.turn(replyTo(saved.id));
  await pending.started;
  await disk.handle.teardown();
  assert.equal((await work).outcome, "cancelled");
  pending.finish();
  assert.deepEqual(readFileSync(path), bytes);
  assert.equal(existsSync(`${path}.lock`), false);

  // Revoked trust denies even end
  const trusted = await interview(diskParent(), { trusted: true });
  const opened = await trusted.turn({ action: "start", message: "Check trust", persist: true });
  trusted.ctx.isProjectTrusted = () => false;
  assert.equal((await trusted.turn({ action: "end", id: opened.receipt.id })).outcome, "failed");
});

piTest("a response from another provider or model never commits a turn", async () => {
  const f = await interview();
  const { id } = (await f.turn({ action: "start", message: "Opening" })).receipt;
  for (const fields of [{ provider: "other" }, { model: "other" }, { responseModel: "other" }]) {
    f.setRespond(() => [done("PRIVATE answer", fields)]);
    const res = await f.turn(replyTo(id, "PRIVATE discarded"));
    assert.equal(res.outcome, "failed");
    assert.match(res.reason, /differs from the requested/);
  }
  f.setRespond(() => [done("Confirmed", { responseModel: model.id })]);
  assert.equal((await f.turn(replyTo(id))).outcome, "completed");
  assert.doesNotMatch(JSON.stringify(f.requests.at(-1).context), /PRIVATE/);
  const { options } = f.requests[0];
  assert.equal(options.maxRetries, 0);
  assert.equal(options.disableContinuation, true);
});

piTest("incomplete, oversized or invalid responses are rejected without raw errors or reasoning", async () => {
  const f = await interview(undefined, { model: { ...model, contextWindow: 100 } });
  const block = { type: "text", text: "PRIVATE" };
  const huge = "x".repeat(16 * 1024 ** 2 + 1);
  const start = { action: "start", message: "Review a proposal" };
  for (const [events, reason] of [
    [[{ type: "text_delta", delta: "PRIVATE" }], /ended without a final response/],
    [[{ type: "error", error: assistantMsg("PRIVATE") }], /provider failed or stopped early/],
    [[{ ...done("PRIVATE"), reason: "length" }], /provider failed or stopped early/],
    [[done("PRIVATE", { stopReason: "aborted" })], /Incomplete inquiry response/],
    [[done("PRIVATE", { usage: { ...usage, input: 101 } })], /context overflow/],
    [[done(" ")], /No readable final/],
    [[done("", { content: [block, { type: "toolCall" }] })], /Unexpected tool call/],
    [[done("x".repeat(32769))], /exceeded 32,768 characters/],
    [[{ type: "thinking_delta", delta: huge }, done("PRIVATE")], /16 MiB/],
    [[done("", { content: [block, { type: "thinking", thinking: huge }] })], /16 MiB/],
  ]) {
    f.setRespond(() => events);
    const res = await f.turn(start);
    assert.equal(res.outcome, "failed");
    assert.match(res.reason, reason);
  }
  f.setRespond(() => {
    throw new Error("PRIVATE");
  });
  assert.equal((await f.turn(start)).outcome, "failed");

  f.setRespond(() => [
    done("", {
      content: [
        { type: "thinking", thinking: "PRIVATE" },
        { type: "text", text: "Question?\nAuthorization: Bearer PRIVATE" },
      ],
    }),
  ]);
  const res = await f.turn(start);
  assert.equal(res.outcome, "completed");
  assert.match(res.text, /Question/);
  assert.doesNotMatch(JSON.stringify(res), /PRIVATE/);
});

piTest("losing trust, the model, its availability or its scope mid-exchange discards the response", async () => {
  const other = { ...model, id: "y" };
  const f = await interview(diskParent(), { trusted: true, models: [model, other] });
  const { id, file } = (await f.turn(persistStart)).receipt;
  const path = join(f.parent.getSessionDir(), "system2-inquiry", file);
  const bytes = readFileSync(path);
  const { isProjectTrusted, modelRegistry } = f.ctx;
  const allowed = { isProjectTrusted, modelRegistry, model, scopedModels: [] };
  for (const [change, reason] of [
    [{ isProjectTrusted: () => false }, /trust changed/],
    [{ model: other }, /model changed/],
    [{ modelRegistry: { ...modelRegistry, getAvailable: () => [other] } }, /unavailable/],
    [{ scopedModels: [{ model: other }] }, /outside the session's configured model scope/],
  ]) {
    const pending = hold(f);
    const work = f.turn(replyTo(id));
    await pending.started;
    Object.assign(f.ctx, change);
    pending.finish();
    const res = await work;
    assert.equal(res.outcome, "failed");
    assert.match(res.reason, reason);
    assert.deepEqual(readFileSync(path), bytes);
    Object.assign(f.ctx, allowed);
  }
  f.setRespond(() => [done("Still here?")]);
  assert.equal((await f.turn(replyTo(id))).outcome, "completed");
});

piTest("only one competing reply commits, and only on the original continuing branch", async () => {
  const parent = diskParent();
  const stale = await interview(parent);
  const { id, file } = (await stale.turn(persistStart)).receipt;
  const path = join(parent.getSessionDir(), "system2-inquiry", file);
  const pending = hold(stale);
  const loser = stale.turn(replyTo(id, "PRIVATE staged"));
  await pending.started;
  assert.match((await stale.turn(replyTo(id))).reason, /busy/);

  // Release the stale turn after the winner commits but before Pi records the winner's receipt.
  const winner = await interview(reopen(parent));
  const result = await winner.tool.execute("fixture", replyTo(id, "Winner"), undefined, undefined, winner.ctx);
  assert.equal(result.details.outcome, "completed", result.details.reason);
  const committed = readFileSync(path);
  pending.finish();
  assert.equal((await loser).outcome, "failed");
  assert.deepEqual(readFileSync(path), committed);
  winner.parent.appendMessage(toolResult(result));

  // The parent advancing elsewhere during an exchange also discards the turn.
  const advanced = hold(winner);
  const late = winner.turn(replyTo(id));
  await advanced.started;
  const first = reopen(parent);
  const sibling = reopen(parent);
  first.appendMessage(user("first child"));
  advanced.finish();
  assert.match((await late).reason, /Parent branch changed/);

  sibling.appendMessage(user("later sibling"));
  const fork = sdk.SessionManager.forkFrom(parent.getSessionFile(), scratch, parent.getSessionDir());
  for (const other of [sibling, fork, diskParent()]) {
    const f = await interview(other);
    assert.equal((await f.turn(replyTo(id))).outcome, "failed");
    assert.equal(f.requests.length, 0);
  }
  assert.deepEqual(readFileSync(path), committed);
  assert.equal((await (await interview(first)).turn(replyTo(id))).outcome, "completed");
});

piTest("missing, damaged or unauthorized storage cannot create or replace an inquiry on resume", async () => {
  const parent = diskParent();
  const f = await interview(parent);
  const { id, file } = (await f.turn(persistStart)).receipt;
  const dir = join(parent.getSessionDir(), "system2-inquiry");
  const path = join(dir, file);
  const bytes = readFileSync(path);
  const denied = async (input = replyTo(id)) => {
    assert.equal((await f.turn(input)).outcome, "failed");
    assert.equal(f.requests.length, 1);
  };
  await denied(replyTo(crypto.randomUUID()));
  chmodSync(dir, 0o755);
  await denied(persistStart);
  chmodSync(dir, 0o700);

  renameSync(path, `${path}.saved`);
  await denied();
  assert.equal(existsSync(path), false);
  symlinkSync(`${path}.saved`, path);
  await denied();
  unlinkSync(path);
  for (const contents of ["", bytes.toString().trimEnd(), `${bytes}\n`]) {
    writeFileSync(path, contents);
    await denied();
    assert.equal(readFileSync(path, "utf8"), contents);
  }
  renameSync(`${path}.saved`, path);

  const original = readFileSync(parent.getSessionFile(), "utf8");
  for (const suffix of ["partial", original.trimEnd().split("\n").at(-1), '{"id":"lost","parentId":"absent"}']) {
    writeFileSync(parent.getSessionFile(), original + suffix);
    await denied();
    assert.equal(readFileSync(parent.getSessionFile(), "utf8"), original + suffix);
  }
  assert.deepEqual(readFileSync(path), bytes);
  assert.deepEqual(readdirSync(dir), [file]);
});

piTest("without POSIX ownership checks, disk storage fails before dispatch and memory still works", async () => {
  const parent = diskParent();
  const f = await interview(parent);
  const { id } = (await f.turn(persistStart)).receipt;
  const fresh = await interview(diskParent());
  const fileless = await interview();
  const { getuid } = process;
  process.getuid = undefined; // As on Windows.
  try {
    for (const [host, input, sent] of [
      [fresh, persistStart, 0],
      [f, replyTo(id), 1],
      [f, { action: "end", id }, 1],
    ]) {
      const res = await host.turn(input);
      assert.equal(res.outcome, "failed");
      assert.match(res.reason, /needs POSIX file ownership checks/);
      assert.equal(host.requests.length, sent);
    }
    assert.equal(existsSync(join(fresh.parent.getSessionDir(), "system2-inquiry")), false);

    for (const [host, input] of [
      [fresh, { action: "start", message: "Review a proposal" }],
      [fileless, persistStart],
    ]) {
      const { receipt } = await host.turn(input);
      assert.equal(receipt.mode, "memory");
      assert.equal((await host.turn(replyTo(receipt.id))).outcome, "completed");
      assert.equal((await host.turn({ action: "end", id: receipt.id })).receipt.open, false);
    }
  } finally {
    process.getuid = getuid;
  }
});

// --- Two real packages in the real Pi CLI: no model, no prompt, only extension commands ---

const corePackage = realpathSync(new URL("../../distributions/pi", import.meta.url));
const FIXTURE_EXTENSION = `export default function (pi) {
  pi.registerTool({
    name: "system2_inquiry", label: "Fixture", description: "Fixture",
    parameters: { type: "object", properties: {} },
    async execute() { throw new Error("Fixture tools must not be invoked"); },
  });
}`;
const PROBE_EXTENSION = `export default function (pi) {
  pi.registerCommand("probe", { handler: async (_args, ctx) => {
    const tools = pi.getAllTools().filter((tool) => tool.name === "system2_inquiry");
    ctx.ui.notify("PROBE " + JSON.stringify(tools.map((tool) => tool.sourceInfo.path)));
  } });
}`;

async function startPi(packages) {
  const dir = mkdtempSync(join(scratch, "startup-"));
  const agent = join(dir, "agent");
  const cwd = join(dir, "work");
  mkdirSync(agent);
  mkdirSync(cwd);
  writeFileSync(join(dir, "probe.js"), PROBE_EXTENSION);
  writeFileSync(join(agent, "settings.json"), JSON.stringify({ packages }));
  const child = spawn(
    process.execPath,
    [join(piPackageRoot, "dist", "cli.js"), "--offline", "--no-session", "--mode", "rpc", "-e", join(dir, "probe.js")],
    { cwd, env: { PATH: process.env.PATH, HOME: dir, TMPDIR: dir, PI_OFFLINE: "1", PI_CODING_AGENT_DIR: agent } },
  );
  const timer = setTimeout(() => child.kill("SIGKILL"), 20000);
  let stdout = "";
  let stderr = "";
  child.stderr.on("data", (chunk) => (stderr += chunk));
  child.stdin.on("error", () => {}); // Pi may already have refused to start.
  child.stdout.on("data", (chunk) => {
    stdout += chunk;
    if (/PROBE /.test(stdout) && /System2 subagents are ready/.test(stdout)) child.stdin.end();
  });
  for (const message of ["/probe", "/system2-setup"]) child.stdin.write(`${JSON.stringify({ type: "prompt", message })}\n`);
  const code = await new Promise((done) => child.on("close", done));
  clearTimeout(timer);
  const notes = stdout
    .split("\n")
    .filter((line) => line.startsWith("{"))
    .map((line) => JSON.parse(line))
    .filter((event) => event.method === "notify")
    .map((event) => event.message);
  return {
    code,
    stderr,
    tools: JSON.parse(notes.find((note) => note.startsWith("PROBE "))?.slice(6) ?? "null"),
    diagnostics: notes.find((note) => note.startsWith("System2 subagents are ready")) ?? "",
  };
}

piTest("Pi starts with another package's system2_inquiry in either order, and diagnostics name its owner", async () => {
  const other = join(scratch, "other-package");
  mkdirSync(other);
  writeFileSync(join(other, "index.js"), FIXTURE_EXTENSION);
  writeFileSync(join(other, "package.json"), JSON.stringify({ name: "other", type: "module", pi: { extensions: ["./index.js"] } }));

  for (const packages of [[corePackage, other], [other, corePackage]]) {
    const run = await startPi(packages);
    assert.equal(run.code, 0, run.stderr);
    assert.deepEqual(run.tools, [join(other, "index.js")]);
    assert.match(run.diagnostics, /Inquiry: external-shadow \(active/);
    assert.ok(run.diagnostics.includes(`provided by another extension (${join(other, "index.js")}), not Core`));
  }

  const linked = join(scratch, "linked-core");
  symlinkSync(corePackage, linked);
  for (const core of [corePackage, linked]) {
    const alone = await startPi([core]);
    assert.equal(alone.code, 0, alone.stderr);
    assert.deepEqual(alone.tools, [join(core, "subagents", "index.ts")]);
    assert.match(alone.diagnostics, /Inquiry: bundled-system2 \(active/);
    assert.doesNotMatch(alone.diagnostics, /Inquiry warning/);
  }
});
