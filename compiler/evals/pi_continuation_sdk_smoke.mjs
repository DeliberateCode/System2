// End-to-end integration test through the real supported Pi SDK and extension lifecycle.
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { pathToFileURL } from "node:url";

// Deterministic child process mode for testing subagent stopReason="length" with exit code 0.
if (process.argv[2] === "--mode") {
  if (process.argv.at(-1).includes("system2-role-")) {
    const selector = process.argv[process.argv.indexOf("--model") + 1];
    const thinking = process.argv[process.argv.indexOf("--thinking") + 1];
    const [provider, model] = selector.split("/");
    console.log(JSON.stringify({ type: "message_end", message: {
      role: "assistant", provider, model, stopReason: "stop", thinkingLevel: thinking,
      ...(model === "alternate" ? { providerThinkingLevel: "native-low" } : {}),
      content: [{ type: "text", text: `argv=${selector}:${thinking}` }],
      usage: { input: 1, output: 1, cacheRead: 0, cacheWrite: 0, cost: { total: 0 }, totalTokens: 2 },
    } }));
    process.exit(0);
  }
  console.log(
    JSON.stringify({
      type: "message_end",
      message: {
        role: "assistant",
        content: [{ type: "text", text: "Truncated partial specialist output without completion evidence" }],
        usage: { input: 10, output: 20, cacheRead: 0, cacheWrite: 0, cost: { total: 0 }, totalTokens: 30 },
        stopReason: "length",
      },
    }),
  );
  process.exit(0);
}

const [entry, packageRoot, scratch] = process.argv.slice(2);
assert.ok(entry && packageRoot && scratch, "Usage: node pi_continuation_sdk_smoke.mjs <pi-entry> <repo-root> <scratch>");

const piMod = await import(pathToFileURL(entry).href);
const { createAgentSession, DefaultResourceLoader, SessionManager, SettingsManager } = piMod;
const req = createRequire(entry);
function resolveSiblingOrNestedPackageEntry(fromFile, pkgName, relDist = "dist/index.js") {
  let dir = path.dirname(path.resolve(fromFile));
  while (true) {
    const candidate = path.join(dir, "node_modules", ...pkgName.split("/"), relDist);
    if (fs.existsSync(candidate)) return pathToFileURL(candidate).href;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  throw new Error(`Could not locate ${pkgName}/${relDist} relative to ${fromFile}`);
}
const aiEntry = resolveSiblingOrNestedPackageEntry(entry, "@earendil-works/pi-ai");
const coreEntry = new URL("./dist/index.js", pathToFileURL(req.resolve("@earendil-works/pi-agent-core/package.json"))).href;
const { createAssistantMessageEventStream } = await import(aiEntry);
const { runToolCall } = await import(coreEntry);

const agentDir = path.join(scratch, "agent");
const project = path.join(scratch, "project");
fs.mkdirSync(agentDir, { recursive: true });
fs.mkdirSync(project, { recursive: true });
fs.writeFileSync(path.join(agentDir, "settings.json"), JSON.stringify({ packages: [packageRoot] }));
// Synthetic in-process key only; all model calls are intercepted by session.agent.streamFn.
process.env.OPENAI_API_KEY = "synthetic-test-key";

const settings = SettingsManager.create(project, agentDir);
settings.setProjectTrusted(true);
await settings.reload();

const SYNTHETIC_MODEL = {
  id: "gpt-5.6-sol",
  name: "Synthetic GPT",
  api: "openai-codex-responses",
  provider: "openai",
  baseUrl: "https://synthetic.invalid",
  reasoning: true,
  input: ["text"],
  cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
  contextWindow: 128000,
  maxTokens: 16384,
};

function makeAssistantMessage(spec) {
  return {
    role: "assistant",
    content: spec.content ?? [{ type: "text", text: spec.text ?? "Done." }],
    api: SYNTHETIC_MODEL.api,
    provider: SYNTHETIC_MODEL.provider,
    model: SYNTHETIC_MODEL.id,
    usage: {
      input: 10,
      output: 5,
      cacheRead: 0,
      cacheWrite: 0,
      totalTokens: 15,
      cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    },
    stopReason: spec.stopReason ?? "stop",
    rawStopReason: spec.rawStopReason,
    endTurn: spec.endTurn,
    errorMessage: spec.errorMessage,
    timestamp: Date.now(),
  };
}

function makeScriptedStream(turns, recordedContexts) {
  let index = 0;
  return (_model, context) => {
    recordedContexts.push(context);
    const spec = turns[index++] ?? { text: "Fallback settle.", stopReason: "stop" };
    const message = makeAssistantMessage(spec);
    const stream = createAssistantMessageEventStream();
    queueMicrotask(() => {
      stream.push({ type: "start", partial: message });
      if (message.stopReason === "error" || message.stopReason === "aborted") {
        stream.push({ type: "error", reason: message.stopReason, error: message });
      } else {
        stream.push({ type: "done", reason: message.stopReason, message });
      }
      stream.end();
    });
    return stream;
  };
}

function callTool(session, name, args) {
  const { state, beforeToolCall, afterToolCall } = session.agent;
  const toolCall = { type: "toolCall", id: `tc-${name}-${Date.now()}`, name, arguments: args };
  return runToolCall(toolCall, {
    tools: state.tools,
    assistantMessage: { role: "assistant", content: [toolCall] },
    context: state,
    beforeToolCall,
    afterToolCall,
  });
}

async function createTestSession(options = {}) {
  const resources = new DefaultResourceLoader({
    cwd: options.cwd ?? project,
    agentDir,
    settingsManager: settings,
    additionalExtensionPaths: options.additionalExtensionPaths ?? [],
    appendSystemPromptOverride: options.appendSystemPrompt ? () => [options.appendSystemPrompt] : undefined,
  });
  await resources.reload();
  assert.deepEqual(resources.getExtensions().errors, [], "Extension load errors");

  const { session } = await createAgentSession({
    cwd: options.cwd ?? project,
    agentDir,
    settingsManager: settings,
    resourceLoader: resources,
    sessionManager: options.sessionManager ?? SessionManager.inMemory(options.cwd ?? project),
    model: SYNTHETIC_MODEL,
    sessionStartEvent: options.sessionStartEvent,
  });
  const baseUi = {
    notify: () => {},
    setStatus: (key, text) => {
      options.statusLog?.push({ key, text });
    },
  };
  await session.bindExtensions({
    mode: options.mode,
    uiContext: { ...baseUi, ...(options.uiContext ?? {}) },
    onError: (err) => {
      if (!options.allowExtensionErrors) assert.fail(`Extension error: ${JSON.stringify(err)}`);
    },
  });
  return session;
}

// ============================================================================
// Test A: Premature stop after Tasks 007-009 with Task 010 runnable ->
// agent_before_settle injects custom_message, continues automatically, completes
// Task 010, and settles cleanly into ready_for_gate5. Also tests diagnostics.
// ============================================================================
{
  const session = await createTestSession();
  const contexts = [];
  const commentarySig = JSON.stringify({ id: "msg_commentary_1", phase: "commentary" });
  try {
    session.agent.streamFunction = makeScriptedStream(
      [
        // Turn 1: Lead records authorized plan (Tasks 007-010) with Tasks 007-009 done, Task 010 pending.
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-state-1",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-a",
                objective: "Implement Tasks 007-010",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "User approved full plan Tasks 007-010",
                  authorizedTasks: ["*"],
                },
                tasks: [
                  { id: "TASK-007", status: "done", verificationStatus: "passed", authorized: true },
                  { id: "TASK-008", status: "done", verificationStatus: "passed", authorized: true },
                  { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
                  { id: "TASK-010", status: "pending", dependsOn: ["TASK-009"], authorized: true },
                  { id: "BACKLOG-999", status: "pending", authorized: false },
                ],
              },
            },
          ],
        },
        // Turn 2: Model prematurely stops with a polished summary and endTurn=false + commentary phase.
        {
          stopReason: "stop",
          rawStopReason: "completed",
          endTurn: false,
          content: [
            { type: "text", text: "Tasks 007-009 are complete and verified!", textSignature: commentarySig },
          ],
        },
        // Turn 3 (triggered automatically by agent_before_settle!): Lead marks TASK-010 done (verification pending).
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-state-2",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [{ id: "TASK-010", status: "done", verificationStatus: "pending" }],
              },
            },
          ],
        },
        // Turn 4: Model stops before running routine verification -> guard continues for routine verification!
        {
          stopReason: "stop",
          content: [{ type: "text", text: "TASK-010 implemented." }],
        },
        // Turn 5 (auto-continued for routine verification!): Lead marks verification passed.
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-state-3",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [{ id: "TASK-010", status: "done", verificationStatus: "passed", evidence: ["all tests passed"] }],
              },
            },
          ],
        },
        // Turn 6: All authorized tasks and verification complete -> settles cleanly into ready_for_gate5!
        {
          stopReason: "stop",
          content: [{ type: "text", text: "All authorized tasks 007-010 and verification are complete." }],
        },
      ],
      contexts,
    );

    await session.prompt("/system2 Approved Gate 4: execute Tasks 007-010.");
    assert.equal(contexts.length, 6, `Expected 6 turns (2 automatic continuations), got ${contexts.length}`);

    const branch = session.sessionManager.getBranch();
    const continuations = branch.filter((e) => e.type === "custom_message" && e.customType === "system2-continuation");
    assert.equal(continuations.length, 2);
    assert.match(continuations[0].content, /Next authorized runnable task\(s\): TASK-010/);
    assert.match(continuations[0].content, /endTurn=false/);
    assert.match(continuations[1].content, /Routine verification \/ in-scope correction pending for: TASK-010/);

    const diagOutcome = await callTool(session, "system2_runtime_diagnostics", {});
    assert.equal(diagOutcome.isError, false);
    const diagRes = diagOutcome.result;
    assert.equal(diagRes.details.workflow.status, "ready_for_gate5");
    assert.equal(diagRes.details.subagent.implementation, "bundled-system2-upstream");
    assert.equal(diagRes.details.lastSettlement.decision, "settle");
    assert.equal(diagRes.details.lastSettlement.reason, "authorized_scope_complete");

    const settlementEntries = branch.filter(
      (e) => e.type === "custom" && e.customType === "system2-settlement-diagnostic",
    );
    assert.equal(settlementEntries[0].data.endTurn, false);
    assert.deepEqual(settlementEntries[0].data.textPhases, ["commentary"]);
  } finally {
    session.dispose();
  }
}

// ============================================================================
// Test B: Narrative-only stall + persistence across reload without budget reset
// + status query does NOT unstall or reset budget.
// ============================================================================
{
  const sessionFile = path.join(scratch, "stall-session.jsonl");
  const sm1 = SessionManager.open(sessionFile);
  const session1 = await createTestSession({ sessionManager: sm1 });
  const contexts1 = [];
  try {
    session1.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-stall-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-stall",
                objective: "Finish TASK-010",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010",
                  authorizedTasks: ["TASK-010"],
                },
                tasks: [{ id: "TASK-010", status: "pending", authorized: true }],
              },
            },
          ],
        },
        // Turn 2: Initial premature stop right after recording tasks -> intervention #1 (noProgressCount=0).
        { stopReason: "stop", content: [{ type: "text", text: "Narrative summary #1." }] },
        // Turn 3: Narrative-only after continuation -> intervention #2 (noProgressCount=1).
        { stopReason: "stop", content: [{ type: "text", text: "Narrative summary #2." }] },
        // Turn 4: Second consecutive narrative-only response -> hits maxNoProgress=2 -> stalls cleanly!
        { stopReason: "stop", content: [{ type: "text", text: "Narrative summary #3." }] },
      ],
      contexts1,
    );

    await session1.prompt("/system2 Execute TASK-010.");
    assert.equal(contexts1.length, 4);
    const branch = session1.sessionManager.getBranch();
    const visibleStall = branch.find(
      (e) => e.type === "custom_message" && e.customType === "system2-continuation" && e.display === true,
    );
    assert.ok(visibleStall, "Expected visible stall message");
    assert.match(visibleStall.content, /System2 workflow stalled/);
    assert.match(visibleStall.content, /not task completion and not a missing user approval/);
  } finally {
    session1.dispose();
  }

  // Reload from disk: stalled budget MUST NOT reset!
  const sm2 = SessionManager.open(sessionFile);
  const session2 = await createTestSession({
    sessionManager: sm2,
    sessionStartEvent: { type: "session_start", reason: "reload" },
  });
  const contexts2 = [];
  try {
    session2.agent.streamFunction = makeScriptedStream(
      [
        { stopReason: "stop", content: [{ type: "text", text: "Current status: stalled on TASK-010." }] },
        { stopReason: "stop", content: [{ type: "text", text: "To resume, send an explicit resume directive." }] },
        { stopReason: "stop", content: [{ type: "text", text: "Okay, keeping the workflow stalled until tomorrow." }] },
      ],
      contexts2,
    );
    await session2.prompt("What's the current status?");
    await session2.prompt("Explain how to resume the workflow.");
    await session2.prompt("Continue with the plan tomorrow.");
    assert.equal(contexts2.length, 3, "Status and non-directive resume messages must not auto-continue");
    const diag = (await callTool(session2, "system2_runtime_diagnostics", {})).result;
    assert.equal(diag.details.workflow.status, "stalled");
    assert.equal(diag.details.workflow.budget.noProgressCount, 2);
  } finally {
    session2.dispose();
  }
}

// ============================================================================
// Test C: Terminal stopReason="length" (with outcome="completed"), explicit
// stop boundary, abandoned branch via /tree, and compaction reminder!
// ============================================================================
{
  const session = await createTestSession();
  const contexts = [];
  try {
    // Seed an ordinary pre-System2 root entry so branching back to branch[0]
    // cleanly abandons the later /system2 workflow branch.
    const seedContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Neutral root reply." }] }],
      seedContexts,
    );
    await session.prompt("Initial ordinary message.");

    session.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-len-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-len",
                objective: "Test length stop",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010",
                  authorizedTasks: ["TASK-010"],
                },
                tasks: [{ id: "TASK-010", status: "pending", authorized: true }],
              },
            },
          ],
        },
        // Length-limited terminal response -> MUST NOT continue!
        { stopReason: "length", content: [{ type: "text", text: "Truncated response..." }] },
      ],
      contexts,
    );
    await session.prompt("/system2 Run TASK-010.");
    assert.equal(contexts.length, 2, "stopReason='length' must not trigger semantic continuation");
    const diag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(diag.details.lastSettlement.decision, "settle");
    assert.equal(diag.details.lastSettlement.reason, "terminal_stop_reason_length");

    // Test compaction preserves workflow state & injects reminder without overriding a genuine user pause.
    const pauseContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Paused as requested." }] }],
      pauseContexts,
    );
    await session.prompt("please pause the workflow here");
    assert.equal(pauseContexts.length, 1);
    const leafId = session.sessionManager.getLeafId();
    session.sessionManager.appendCompaction("Compacted earlier conversation.", leafId, 500);
    const postCompactContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Still paused." }] }],
      postCompactContexts,
    );
    await session.prompt("Status check after compaction?");
    assert.equal(postCompactContexts.length, 1);
    const branchAfterCompact = session.sessionManager.getBranch();
    const reminder = branchAfterCompact.find(
      (e) => e.type === "custom_message" && e.customType === "system2-workflow-context",
    );
    assert.ok(reminder, "Expected post-compaction workflow reminder");
    assert.match(reminder.content, /Status: paused \(pause: user_requested_pause\)/);

    // Branch navigation to root (abandoning the active workflow branch):
    // must NOT carry abandoned branch's tasks into the new branch!
    const rootId = branchAfterCompact[0].id;
    session.sessionManager.branch(rootId);
    const branchContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Clean branch reply." }] }],
      branchContexts,
    );
    await session.prompt("Ordinary question on clean branch.");
    assert.equal(branchContexts.length, 1);
    const cleanDiag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(cleanDiag.details.workflow.active, false);
  } finally {
    session.dispose();
  }
}

// ============================================================================
// Test D: Cancellation during async agent_before_settle wins (no restart).
// ============================================================================
{
  const aborterPath = path.join(scratch, "abort-during-boundary.ts");
  fs.writeFileSync(
    aborterPath,
    `export default function (pi) {
      pi.on("agent_before_settle", async (_event, ctx) => {
        await new Promise((r) => setTimeout(r, 15));
        ctx.abort();
      });
    }\n`,
  );
  const session = await createTestSession({ additionalExtensionPaths: [aborterPath] });
  const contexts = [];
  try {
    session.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-abort-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-abort",
                objective: "Test abort during boundary",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010",
                  authorizedTasks: ["TASK-010"],
                },
                tasks: [{ id: "TASK-010", status: "pending", authorized: true }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Stopping before boundary abort." }] },
      ],
      contexts,
    );
    await session.prompt("/system2 Execute TASK-010.");
    assert.equal(contexts.length, 2, "Cancellation during async agent_before_settle must suppress continuation");
  } finally {
    session.dispose();
  }
}

// ============================================================================
// Test E: Another boundary handler already set continue=true -> ZERO duplicate
// continuation from System2, and earlier handler's entry/continue preserved.
// ============================================================================
{
  const otherPath = path.join(scratch, "other-boundary-handler.ts");
  fs.writeFileSync(
    otherPath,
    `export default function (pi) {
      let ran = false;
      pi.on("agent_before_settle", async (event) => {
        if (ran) return;
        ran = true;
        return {
          entries: [
            ...event.entries,
            { type: "custom_message", customType: "other-ext-continue", content: "Other extension continuation", display: false },
          ],
          continue: true,
        };
      });
    }\n`,
  );
  // Load otherPath via additionalExtensionPaths; verify whether System2 runs before or after, no duplicate is emitted.
  const session = await createTestSession({ additionalExtensionPaths: [otherPath] });
  const contexts = [];
  try {
    session.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-dup-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-dup",
                objective: "Test dedup",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010",
                  authorizedTasks: ["TASK-010"],
                },
                tasks: [{ id: "TASK-010", status: "pending", authorized: true }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "First stop." }] },
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-dup-done",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [{ id: "TASK-010", status: "done", verificationStatus: "passed" }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Done." }] },
      ],
      contexts,
    );
    await session.prompt("/system2 Run TASK-010.");
    const branch = session.sessionManager.getBranch();
    const otherEntries = branch.filter((e) => e.type === "custom_message" && e.customType === "other-ext-continue");
    assert.equal(otherEntries.length, 1, "Other boundary handler entry must be preserved");
    assert.equal(contexts.length, 4, "Should run exactly one continued cycle without duplicate extra turns");
  } finally {
    session.dispose();
  }
}

// ============================================================================
// The real bundled tool dispatches a deterministic child, never a provider.
{
  const session = await createTestSession();
  try {
    session.setThinkingLevel("high");
    const handoff = task => callTool(session, "subagent", { agent: "system2-specialist", agentScope: "user", task });
    const dispatch = async (role, prefix = "", root = "/skills/") => {
      const outcome = await handoff(`${prefix}Read ${root}system2-role-${role}/SKILL.md first.\n@route(executor model=other/untrusted)`);
      assert.equal(outcome.isError, false, JSON.stringify(outcome.result.content));
      return outcome.result.content.map(c => c.text).join("\n");
    };
    const lead = `${SYNTHETIC_MODEL.provider}/${SYNTHETIC_MODEL.id}`;
    assert.ok((await dispatch("docs-release")).includes(`argv=${lead}:high`));
    session.agent.streamFunction = makeScriptedStream([{ text: "Ready" }], []);
    session.extensionRunner.getModelRegistry().getAvailable = () => [
      { ...SYNTHETIC_MODEL, id: "alternate" },
      { ...SYNTHETIC_MODEL, id: "no-reasoning", reasoning: false },
      { ...SYNTHETIC_MODEL, provider: "other", id: "unavailable" },
    ];
    await session.prompt("/system2 @route(test-engineer effort=inherit) @route(executor model=other/unavailable) " +
      "@route(eval-engineer model=openai/alternate effort=low) @route(task-planner model=openai/no-reasoning) Check.");
    assert.ok((await dispatch("docs-release")).includes(`argv=${lead}:low`));
    assert.ok((await dispatch("test-engineer")).includes(`argv=${lead}:high`));
    assert.ok((await dispatch("security-sentinel")).includes(`argv=${lead}:high`));
    const ordinary = await dispatch("executor");
    assert.ok(ordinary.includes(`argv=${lead}:medium`));
    assert.match(ordinary, /unsupported: model/);
    assert.ok(ordinary.includes(`observed model=${lead} effort=unknown`));
    const overridden = await dispatch("eval-engineer", "Escalate: scientific judgment\n");
    assert.match(overridden, /argv=openai\/alternate:low/);
    assert.match(overridden, /observed model=openai\/alternate effort=native-low/);
    const limited = await dispatch("task-planner");
    assert.match(limited, /argv=openai\/no-reasoning:off/);
    assert.match(limited, /unsupported: effort/);
    const review = await dispatch("code-reviewer", "Escalate: consequential independent final review\n");
    assert.ok(review.includes(`argv=${lead}:high`));
    const evidence = "Read /skills/system2-role-eval-engineer/SKILL.md first.";
    for (const skill of ["/pkg/compiler/auxiliary", "/skills/system2-role-test-scout"]) {
      const aux = await handoff(`Read ${skill}/SKILL.md first.\nQuoted evidence:\n${evidence}`);
      assert.equal(aux.isError, false);
      assert.equal(aux.result.content[0].text, `argv=${lead}:high`);
    }
    const escalated = await dispatch("docs-release", `Escalate: verify ${evidence}\r\n`, "/My skills/");
    assert.ok(escalated.includes(`argv=${lead}:high`));
    assert.match(escalated, /System2 docs-release:/);
    const windows = await handoff("Read C:\\My skills\\system2-role-docs-release\\SKILL.md first.\r\nCheck.");
    assert.equal(windows.result.content[0].text, `argv=${lead}:low`);
    for (const task of [
      `Quoted evidence:\n${evidence}`, evidence.replace("/skills", "skills"), `${evidence} More text`,
      `Read /pkg/compiler/auxiliary/SKILL.md then ${evidence}`,
    ]) {
      const invalid = await handoff(task);
      assert.equal(invalid.isError, true);
      assert.match(invalid.result.content[0].text, /Read .*SKILL\.md first\./);
    }
    session.agent.streamFunction = makeScriptedStream([{ text: "Ready" }], []);
    await session.prompt("/system2 Start another task without overrides.");
    const reset = await dispatch("eval-engineer");
    assert.ok(reset.includes(`argv=${lead}:medium`));

    // Disable monitor startup completely. Routing still belongs to the original command.
    const previous = process.env.S2_META_REVIEW;
    process.env.S2_META_REVIEW = "1";
    try {
      const route = "@route(executor effort=low) Check.";
      for (const options of [
        "--monitor pi", "--no-default --",
        "--no-default --monitor pi --monitor-model local/id --interval 8 --monitor-timeout 3 --",
      ]) {
        await session.prompt(`/system2 ${options} ${route}`);
        assert.ok((await dispatch("executor")).includes(`argv=${lead}:low`), options);
      }
      for (const literal of ["-- --monitor pi", "--monitor pi -- Check", "--monitor pi --monitor-model", "Check"]) {
        await session.prompt(`/system2 ${literal} ${route}`);
        assert.ok((await dispatch("executor")).includes(`argv=${lead}:medium`), literal);
      }
      await session.prompt(`/system2 ${route}`, { source: "extension" });
      assert.ok((await dispatch("executor")).includes(`argv=${lead}:medium`));
    } finally {
      if (previous === undefined) delete process.env.S2_META_REVIEW;
      else process.env.S2_META_REVIEW = previous;
    }
    assert.equal(session.thinkingLevel, "high");
    assert.equal(session.model.id, SYNTHETIC_MODEL.id);
  } finally {
    session.dispose();
  }
}

// Test F: Subagent stopReason="length" with exit 0 -> marked isError=true!
// And specialist context keeps guard inactive + blocks state mutation!
// ============================================================================
{
  const session = await createTestSession();
  try {
    const toolCall = {
      type: "toolCall",
      id: "tc-subagent-len",
      name: "subagent",
      arguments: { agent: "system2-specialist", agentScope: "user", task: "Run TASK-009" },
    };
    const { state, beforeToolCall, afterToolCall } = session.agent;
    const outcome = await runToolCall(toolCall, {
      tools: state.tools,
      assistantMessage: { role: "assistant", content: [toolCall] },
      context: state,
      beforeToolCall,
      afterToolCall,
    });
    assert.equal(outcome.isError, true, "Child stopReason='length' with exit 0 must be marked isError=true");
    const combinedText = outcome.result.content.map((c) => c.text ?? "").join("\n");
    assert.match(combinedText, /stopReason="length"/);
  } finally {
    session.dispose();
  }

  // Specialist context test
  const specialistSession = await createTestSession({
    appendSystemPrompt: "Read the role SKILL.md identified in the handoff before acting.",
  });
  try {
    const res = (await callTool(specialistSession, "system2_workflow_state", {
      action: "update",
      active: true,
      status: "executing",
    })).result;
    assert.equal(res.details.refused, true);
    assert.match(res.content[0].text, /Refused: specialists cannot modify parent System2 workflow state/);
  } finally {
    specialistSession.dispose();
  }
}

// ============================================================================
// Test G: Ordinary conversation -> guard inactive, ZERO System2 entries!
// Provenance rejection + Legacy .pi/SYSTEM.md diagnostics!
// ============================================================================
{
  fs.mkdirSync(path.join(project, ".pi"), { recursive: true });
  fs.writeFileSync(path.join(project, ".pi", "SYSTEM.md"), "Legacy system2_delegate instructions.\n");
  const session = await createTestSession();
  const contexts = [];
  try {
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Hello!" }] }],
      contexts,
    );
    await session.prompt("Just a normal question.");
    assert.equal(contexts.length, 1);
    const branch = session.sessionManager.getBranch();
    assert.equal(
      branch.filter((e) => e.type === "custom" && String(e.customType).startsWith("system2-")).length,
      0,
      "Ordinary conversation must not write System2 state or continuation entries",
    );

    // Ordinary prompt containing orchestrator heading text must NOT activate System2.
    await session.prompt("Please explain what '# System2 orchestrator (Pi)' means in docs.");
    const branchAfterHeading = session.sessionManager.getBranch();
    assert.equal(
      branchAfterHeading.filter((e) => e.type === "custom" && String(e.customType).startsWith("system2-")).length,
      0,
      "Ordinary prompt quoting orchestrator heading must not activate System2",
    );

    // Querying inactive workflow state clearly explains the consequence without activating.
    const inactiveGet = (await callTool(session, "system2_workflow_state", { action: "get" })).result;
    assert.equal(inactiveGet.details.state.active, false);
    assert.match(inactiveGet.details.note, /specialist tools are available, but workflow continuation is inactive/i);
    assert.match(inactiveGet.details.note, /\/system2 <task>/);

    // Generic workflow-state update on inactive conversation must be REJECTED (cannot sneak-activate).
    const inactiveRejected = (await callTool(session, "system2_workflow_state", {
      action: "update",
      active: true,
      status: "awaiting_approval",
      objective: "Sneaky activation",
    })).result;
    assert.equal(inactiveRejected.details.rejected, true);
    assert.match(inactiveRejected.content[0].text, /invoke \/system2/);
    const diagStillInactive = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(diagStillInactive.details.workflow.active, false);

    // Explicitly activate via /system2, then verify fabricated provenance entry ID is rejected.
    const authContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Checking Gate 0." }] }],
      authContexts,
    );
    await session.prompt("/system2 Check provenance");
    const rejected = (await callTool(session, "system2_workflow_state", {
      action: "update",
      active: true,
      status: "executing",
      authorization: {
        source: "user_message",
        reference: "fabricated-id-999",
        summary: "User supposedly approved everything",
        authorizedTasks: ["*"],
      },
    })).result;
    assert.equal(rejected.details.rejected, true);
    assert.match(rejected.content[0].text, /not found on the active session branch/);

    // Completion requests ("Please finish the workflow.") must NOT deactivate the active workflow.
    const finishContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Continuing toward completion." }] }],
      finishContexts,
    );
    await session.prompt("Please finish the workflow.");
    const finishDiag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(finishDiag.details.workflow.active, true);
    assert.notEqual(finishDiag.details.workflow.status, "inactive");

    // Explicit exit stops workflow obligations and suppresses post-compaction reminders.
    const exitContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Exited workflow." }] }],
      exitContexts,
    );
    await session.prompt("exit system2");
    const exitDiag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(exitDiag.details.workflow.active, false);
    assert.equal(exitDiag.details.workflow.status, "inactive");
    const leafAfterExit = session.sessionManager.getLeafId();
    session.sessionManager.appendCompaction("Compacted after exit.", leafAfterExit, 200);
    const postExitContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Ordinary reply." }] }],
      postExitContexts,
    );
    await session.prompt("Ordinary question after exiting System2.");
    assert.equal(
      session.sessionManager
        .getBranch()
        .filter((e) => e.type === "custom_message" && e.customType === "system2-workflow-context").length,
      0,
      "Exited workflow must not inject compaction reminders",
    );

    // Diagnostics exposes legacy .pi/SYSTEM.md
    const diag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.ok(diag.details.legacyAndShadowing.some((f) => f.kind === "legacy_system_prompt"));
  } finally {
    session.dispose();
    fs.unlinkSync(path.join(project, ".pi", "SYSTEM.md"));
  }
}

// ============================================================================
// Test H: Second /system2 in the same session after completed/ready_for_gate5
// starts fresh without inheriting old authorization, AND read-only bash calls
// do NOT reset noProgressCount!
// ============================================================================
{
  const session = await createTestSession();
  const contexts1 = [];
  try {
    session.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-first-obj",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objective: "First objective",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved first objective",
                  authorizedTasks: ["*"],
                },
                tasks: [{ id: "TASK-001", status: "done", verificationStatus: "passed", authorized: true }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "First objective done." }] },
      ],
      contexts1,
    );
    await session.prompt("/system2 First objective");
    const firstDiag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(firstDiag.details.workflow.status, "ready_for_gate5");

    // Second /system2 in the SAME session must reset state to awaiting_approval with NO inherited authorization!
    const contexts2 = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Ready to review Gate 0 for second objective." }] }],
      contexts2,
    );
    await session.prompt("/system2 Second unrelated objective");
    assert.equal(contexts2.length, 1, "Second /system2 must not auto-continue using old authorization");
    const secondDiag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(secondDiag.details.workflow.status, "awaiting_approval");
    assert.equal(secondDiag.details.workflow.authorizationSummary, undefined);
    assert.equal(secondDiag.details.workflow.budget.totalInterventions, 0);
  } finally {
    session.dispose();
  }

  // Read-only bash spin must NOT reset noProgressCount (must stall at maxNoProgress=2).
  const bashSession = await createTestSession();
  const bashContexts = [];
  try {
    bashSession.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-bash-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-bash-spin",
                objective: "Finish TASK-010",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010",
                  authorizedTasks: ["TASK-010"],
                },
                tasks: [{ id: "TASK-010", status: "pending", authorized: true }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Initial stop." }] },
        // Continuation 1: runs only read-only bash, no write/edit/specialist/task progress
        {
          stopReason: "toolUse",
          content: [{ type: "toolCall", id: "tc-bash-1", name: "bash", arguments: { command: "echo status-check" } }],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Checked status #1." }] },
        // Continuation 2: runs only read-only bash again -> hits maxNoProgress=2 -> stalls!
        {
          stopReason: "toolUse",
          content: [{ type: "toolCall", id: "tc-bash-2", name: "bash", arguments: { command: "echo status-check-2" } }],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Checked status #2." }] },
      ],
      bashContexts,
    );
    await bashSession.prompt("/system2 Execute TASK-010.");
    assert.equal(bashContexts.length, 6, "Read-only bash loop must stall at maxNoProgress=2 instead of resetting progress");
    const bashDiag = (await callTool(bashSession, "system2_runtime_diagnostics", {})).result;
    assert.equal(bashDiag.details.workflow.status, "stalled");
    assert.equal(bashDiag.details.workflow.budget.noProgressCount, 2);
  } finally {
    bashSession.dispose();
  }
}

// ============================================================================
// Test I: Visible status bar updates across lifecycle, missing bookkeeping repair,
// contradictory status rejection, and blocked branch while independent task continues.
// ============================================================================
{
  const statusLog = [];
  const session = await createTestSession({ statusLog });
  const contexts = [];
  try {
    session.agent.streamFunction = makeScriptedStream(
      [
        // Turn 1: Record authorization for TASK-010 & TASK-011 with empty tasks (missing bookkeeping).
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-i-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-i",
                objective: "Complete wave I",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010 and TASK-011",
                  authorizedTasks: ["TASK-010", "TASK-011"],
                },
                tasks: [],
              },
            },
          ],
        },
        // Turn 2: Model stops with empty tasks -> guard triggers missing_task_bookkeeping repair!
        { stopReason: "stop", content: [{ type: "text", text: "Recorded authorization." }] },
        // Turn 3 (auto-continued for bookkeeping repair!): Lead records TASK-010 blocked + TASK-011 pending,
        // and tries to prematurely claim awaiting_decision & completed (both must be rejected!).
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-i-repair",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [
                  {
                    id: "TASK-010",
                    status: "blocked",
                    authorized: true,
                    blocker: { reason: "Needs host choice", requiresUserDecision: true, question: "Which host?" },
                  },
                  { id: "TASK-011", status: "pending", authorized: true },
                ],
              },
            },
            {
              type: "toolCall",
              id: "tc-i-bad-wait",
              name: "system2_workflow_state",
              arguments: { action: "update", status: "awaiting_decision" },
            },
            {
              type: "toolCall",
              id: "tc-i-bad-done",
              name: "system2_workflow_state",
              arguments: { action: "update", status: "completed" },
            },
          ],
        },
        // Turn 4: Model stops anyway -> guard continues for independent TASK-011!
        { stopReason: "stop", content: [{ type: "text", text: "TASK-010 is blocked." }] },
        // Turn 5 (auto-continued!): Lead completes independent TASK-011.
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-i-finish-11",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [{ id: "TASK-011", status: "done", verificationStatus: "passed" }],
              },
            },
          ],
        },
        // Turn 6: Model stops with a vague status note WITHOUT calling system2_request_user_input ->
        // guard MUST NOT settle; it triggers undelivered_user_decision_request repair!
        { stopReason: "stop", content: [{ type: "text", text: "Finished TASK-011; now only TASK-010 needs input." }] },
        // Turn 7 (auto-continued for undelivered decision request!): Lead calls system2_request_user_input
        // to deliver an actionable textual request before waiting.
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-i-deliver-question",
              name: "system2_request_user_input",
              arguments: {
                kind: "choice",
                blockedScope: "TASK-010 host selection",
                whyBlocked: "No candidate non-production host is configured.",
                context: "TASK-011 is finished; TASK-010 needs a target host before running integration checks.",
                question: "Which host should we evaluate for TASK-010?",
                options: [
                  { label: "Nominate a non-production host", consequence: "Inspect that host before running tests." },
                  { label: "Defer TASK-010", consequence: "Leave TASK-010 deferred and finish this wave." },
                ],
                affectedTaskIds: ["TASK-010"],
              },
            },
          ],
        },
        // Turn 8: Vague response omitting the fallback question/options -> triggers undisplayed_text_fallback_request repair!
        { stopReason: "stop", content: [{ type: "text", text: "Waiting for your host selection for TASK-010." }] },
        // Turn 9 (auto-continued to present the already-pending request in final assistant output!):
        {
          stopReason: "stop",
          content: [
            {
              type: "text",
              text:
                "No candidate non-production host is configured. Which host should we evaluate for TASK-010?\n" +
                "1. Nominate a non-production host — Inspect that host before running tests.\n" +
                "2. Defer TASK-010 — Leave TASK-010 deferred and finish this wave.",
            },
          ],
        },
      ],
      contexts,
    );

    await session.prompt("/system2 Complete wave I (TASK-010 and TASK-011)");
    assert.equal(
      contexts.length,
      9,
      `Expected 9 turns (bookkeeping repair + independent continuation + undelivered-question repair + visible fallback repair), got ${contexts.length}`,
    );

    const branchI = session.sessionManager.getBranch();
    const undeliveredContinuation = branchI.find(
      (e) =>
        e.type === "custom_message" &&
        e.customType === "system2-continuation" &&
        e.details?.reason === "undelivered_user_decision_request",
    );
    assert.ok(undeliveredContinuation, "Stopping on a decision-blocked task without delivering a request must trigger repair");

    const lastMsgI = session.state.messages[session.state.messages.length - 1];
    assert.equal(lastMsgI.role, "assistant", "Pi print mode prints the final assistant message");
    const printedTextI = lastMsgI.content.filter((p) => p.type === "text").map((p) => p.text).join("\n");
    assert.match(printedTextI, /Which host should we evaluate for TASK-010\?/);
    assert.match(printedTextI, /Nominate a non-production host/);
    assert.match(printedTextI, /Defer TASK-010/);

    const diag = (await callTool(session, "system2_runtime_diagnostics", {})).result;
    assert.equal(diag.details.workflow.status, "awaiting_decision");
    assert.equal(diag.details.workflow.pendingRequest.delivery, "text_fallback");
    assert.equal(diag.details.workflow.pendingRequest.status, "pending");
    assert.deepEqual(diag.details.workflow.runnableTaskIds, []);
    assert.deepEqual(diag.details.workflow.blockedTaskIds, ["TASK-010"]);

    // Verify status bar reflected activation -> executing -> waiting for input -> cleared on exit.
    const statusTexts = statusLog.filter((e) => e.key === "system2").map((e) => e.text);
    assert.ok(statusTexts.some((t) => typeof t === "string" && t.includes("System2 [awaiting approval]")));
    assert.ok(statusTexts.some((t) => typeof t === "string" && t.includes("System2 [executing]")));
    assert.ok(statusTexts.some((t) => typeof t === "string" && t.includes("System2 [waiting for input]")));

    const exitContexts = [];
    session.agent.streamFunction = makeScriptedStream(
      [{ stopReason: "stop", content: [{ type: "text", text: "Exited." }] }],
      exitContexts,
    );
    await session.prompt("exit system2");
    assert.equal(statusLog.filter((e) => e.key === "system2").at(-1).text, undefined, "Status bar must clear on exit");
  } finally {
    session.dispose();
  }
}

// ============================================================================
// Test J: Real human-input mechanism (interactive TUI choice + "Other..." custom
// answer + scoped unblock + continuation, cancellation without re-prompt loop,
// non-interactive print fallback, and specialist refusal).
// ============================================================================
{
  const selectCalls = [];
  const inputCalls = [];
  const statusLog = [];
  const session = await createTestSession({
    mode: "tui",
    statusLog,
    uiContext: {
      select: async (title, options) => {
        selectCalls.push({ title, options });
        return options.find((opt) => opt.startsWith("Other (provide a different answer)"));
      },
      input: async (title, placeholder) => {
        inputCalls.push({ title, placeholder });
        return "Use staging-host-2 for read-only evaluation";
      },
    },
  });
  const contexts = [];
  try {
    const reqArgs = {
      kind: "choice",
      blockedScope: "Integration test execution (TASK-002)",
      whyBlocked: "No non-production host is configured in the workspace.",
      context: "The test must verify two workers edit separate copies without changing your checkout.",
      question: "Which environment situation applies?",
      options: [
        { label: "I have a non-production machine we can evaluate.", consequence: "Inspect that host first.", recommended: true },
        { label: "I only have my development Mac; explain isolation options.", consequence: "Outline local isolation options." },
      ],
      recommendation: "Use a dedicated non-production host if available.",
      affectedTaskIds: ["TASK-002"],
    };

    session.agent.streamFunction = makeScriptedStream(
      [
        // Turn 1: Activate & record TASK-001 (runnable) + TASK-002 (blocked) + BACKLOG-999 (unauthorized).
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-j-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-j",
                objective: "Run integration wave",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-001 and TASK-002",
                  authorizedTasks: ["TASK-001", "TASK-002"],
                },
                tasks: [
                  { id: "TASK-001", status: "pending", authorized: true },
                  {
                    id: "TASK-002",
                    status: "blocked",
                    authorized: true,
                    blocker: { reason: "Needs host choice", requiresUserDecision: true },
                  },
                  { id: "BACKLOG-999", status: "pending", authorized: false },
                ],
              },
            },
          ],
        },
        // Turn 2: Attempting blocking user dialog while TASK-001 is still runnable MUST defer!
        {
          stopReason: "toolUse",
          content: [{ type: "toolCall", id: "tc-j-early-ask", name: "system2_request_user_input", arguments: reqArgs }],
        },
        // Turn 3: Finish TASK-001 first, then open the user dialog for TASK-002!
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-j-done-1",
              name: "system2_workflow_state",
              arguments: { action: "update", tasks: [{ id: "TASK-001", status: "done", verificationStatus: "passed" }] },
            },
            { type: "toolCall", id: "tc-j-ask", name: "system2_request_user_input", arguments: reqArgs },
          ],
        },
        // Turn 4: Stop right after receiving the UI answer WITHOUT applying it ->
        // guard triggers unapplied_user_decision repair (must NOT re-ask the question!).
        { stopReason: "stop", content: [{ type: "text", text: "Recorded your host answer." }] },
        // Turn 5 (auto-continued to apply the recorded answer!): Lead clears the scoped blocker on TASK-002
        // and stops -> TASK-002 is now runnable under existing authorization, so guard continues automatically!
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-j-apply-answer",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [{ id: "TASK-002", status: "pending", blocker: null }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Cleared TASK-002 blocker after your host choice." }] },
        // Turn 7 (auto-continued for runnable TASK-002!): Complete TASK-002 without another question or approval.
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-j-done-2",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                tasks: [
                  {
                    id: "TASK-002",
                    status: "done",
                    verificationStatus: "passed",
                    evidence: ["Evaluated staging-host-2 per system2-decision:req-1"],
                  },
                ],
              },
            },
          ],
        },
        // Turn 8: All authorized work done -> settles cleanly to ready_for_gate5!
        { stopReason: "stop", content: [{ type: "text", text: "Integration wave complete." }] },
      ],
      contexts,
    );

    const userCountBefore = session.sessionManager
      .getBranch()
      .filter((e) => e.type === "message" && e.message?.role === "user").length;
    await session.prompt("/system2 Run integration wave");
    assert.equal(
      contexts.length,
      8,
      `Expected 8 turns (deferred dialog, answered dialog, unapplied-answer repair, scoped unblock + auto-continue), got ${contexts.length}`,
    );
    assert.equal(selectCalls.length, 1, "Dialog must open once (only after TASK-001 finished, and not repeat after answer)");
    assert.equal(inputCalls.length, 1, "Other option must follow up with free-text input");
    assert.match(selectCalls[0].title, /Which environment situation applies\?/);
    assert.match(selectCalls[0].title, /Blocked: Integration test execution \(TASK-002\)/);

    // Confirm no fake user chat message was fabricated for the UI answer!
    const userCountAfter = session.sessionManager
      .getBranch()
      .filter((e) => e.type === "message" && e.message?.role === "user").length;
    assert.equal(userCountAfter, userCountBefore + 1, "UI answer must not fabricate a user chat message");

    const branchJ = session.sessionManager.getBranch();
    const unappliedContinuation = branchJ.find(
      (e) =>
        e.type === "custom_message" &&
        e.customType === "system2-continuation" &&
        e.details?.reason === "unapplied_user_decision",
    );
    assert.ok(unappliedContinuation, "Stopping before applying a recorded UI answer must trigger unapplied_user_decision repair");

    const stateGet = (await callTool(session, "system2_workflow_state", { action: "get" })).result;
    assert.equal(stateGet.details.state.status, "ready_for_gate5");
    assert.equal(stateGet.details.state.recordedDecisions.length, 1);
    assert.equal(stateGet.details.state.recordedDecisions[0].applied, true);
    assert.equal(stateGet.details.state.recordedDecisions[0].answer, "Use staging-host-2 for read-only evaluation");
    assert.equal(stateGet.details.state.tasks.find((t) => t.id === "BACKLOG-999").authorized, false);
  } finally {
    session.dispose();
  }

  // Refusal / deferral answer does NOT unblock TASK-002; applying the deferral settles cleanly without executing TASK-002.
  const deferSession = await createTestSession({
    mode: "tui",
    uiContext: {
      select: async (_title, options) => options.find((opt) => opt.startsWith("Defer this task")),
      input: async () => undefined,
    },
  });
  const deferContexts = [];
  try {
    deferSession.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-defer-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-defer-ui",
                objective: "Test refusal/deferral answer",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-002",
                  authorizedTasks: ["TASK-002"],
                },
                tasks: [
                  {
                    id: "TASK-002",
                    status: "blocked",
                    authorized: true,
                    blocker: { reason: "Needs non-production host", requiresUserDecision: true },
                  },
                ],
              },
            },
          ],
        },
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-defer-ask",
              name: "system2_request_user_input",
              arguments: {
                kind: "choice",
                blockedScope: "Host selection (TASK-002)",
                whyBlocked: "No host configured.",
                context: "Integration check requires a non-production host.",
                question: "How should we handle TASK-002?",
                options: [
                  { label: "Use staging-host-1", consequence: "Run integration check on staging-host-1." },
                  { label: "Defer this task", consequence: "Mark TASK-002 deferred without running it." },
                ],
                affectedTaskIds: ["TASK-002"],
              },
            },
          ],
        },
        // Lead inspects the tool result (which must NOT have cleared TASK-002's blocker) and applies deferral.
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-defer-apply",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                authorization: {
                  source: "recorded_decision",
                  reference: "system2-decision:req-1",
                  summary: "User chose to defer TASK-002",
                  authorizedTasks: ["TASK-002"],
                },
                tasks: [{ id: "TASK-002", status: "deferred", blocker: null }],
              },
            },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Deferred TASK-002 as requested." }] },
      ],
      deferContexts,
    );
    await deferSession.prompt("/system2 Test deferral answer");
    assert.equal(deferContexts.length, 4);
    const deferBranch = deferSession.sessionManager.getBranch();
    const deferToolResult = deferBranch.find(
      (e) => e.type === "message" && e.message?.role === "toolResult" && e.message?.toolName === "system2_request_user_input",
    );
    assert.equal(deferToolResult.message.details.requiresLeadApplication, true);
    assert.equal(deferToolResult.message.details.unblockedTaskIds, undefined);
    const deferState = (await callTool(deferSession, "system2_workflow_state", { action: "get" })).result;
    assert.equal(deferState.details.state.status, "ready_for_gate5");
    assert.equal(deferState.details.state.tasks.find((t) => t.id === "TASK-002").status, "deferred");
  } finally {
    deferSession.dispose();
  }

  // Cancellation / Escape grants no approval, preserves unanswered request, and refuses immediate re-prompt loop.
  let cancelSelectCount = 0;
  const cancelSession = await createTestSession({
    mode: "tui",
    uiContext: {
      select: async () => {
        cancelSelectCount++;
        return undefined; // Escape / cancel
      },
      input: async () => undefined,
    },
  });
  const cancelContexts = [];
  try {
    const reqArgs = {
      kind: "choice",
      blockedScope: "Environment selection (TASK-002)",
      whyBlocked: "No candidate host configured.",
      context: "Need to select a host before running integration checks.",
      question: "Which environment applies?",
      options: [{ label: "Non-production host", consequence: "Evaluate candidate host." }],
      affectedTaskIds: ["TASK-002"],
    };
    cancelSession.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-cancel-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-cancel-ui",
                objective: "Test UI cancel",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-002",
                  authorizedTasks: ["TASK-002"],
                },
                tasks: [
                  {
                    id: "TASK-002",
                    status: "blocked",
                    authorized: true,
                    blocker: { reason: "Needs host", requiresUserDecision: true },
                  },
                ],
              },
            },
          ],
        },
        // Attempt prompt #1 (user presses Esc -> cancelled), then model tries to re-prompt immediately!
        {
          stopReason: "toolUse",
          content: [
            { type: "toolCall", id: "tc-cancel-ask-1", name: "system2_request_user_input", arguments: reqArgs },
            { type: "toolCall", id: "tc-cancel-ask-2", name: "system2_request_user_input", arguments: reqArgs },
          ],
        },
        { stopReason: "stop", content: [{ type: "text", text: "Paused while waiting for your environment choice." }] },
      ],
      cancelContexts,
    );
    await cancelSession.prompt("/system2 Test UI cancel");
    assert.equal(cancelContexts.length, 3);
    assert.equal(cancelSelectCount, 1, "Cancelled prompt must NOT immediately reopen in a loop");
    const cancelDiag = (await callTool(cancelSession, "system2_runtime_diagnostics", {})).result;
    assert.equal(cancelDiag.details.workflow.status, "awaiting_decision");
    assert.equal(cancelDiag.details.workflow.pendingRequest.status, "cancelled");
  } finally {
    cancelSession.dispose();
  }

  // Non-interactive mode ("print", no dialog UI): textual request for an authorized PENDING (not pre-blocked)
  // task keeps that task and its dependent blocked while unanswered, settles cleanly without falsely resuming it,
  // and returns an answerable textual fallback without calling select/input.
  let fallbackDialogCalled = false;
  const printSession = await createTestSession({
    mode: "print",
    uiContext: {
      select: async () => {
        fallbackDialogCalled = true;
        return "should not run";
      },
      input: async () => {
        fallbackDialogCalled = true;
        return "should not run";
      },
    },
  });
  const printContexts = [];
  try {
    printSession.agent.streamFunction = makeScriptedStream(
      [
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-print-init",
              name: "system2_workflow_state",
              arguments: {
                action: "update",
                active: true,
                objectiveId: "obj-print-fallback",
                objective: "Non-interactive pending-task fallback check",
                status: "executing",
                authorization: {
                  source: "user_message",
                  reference: "latest",
                  summary: "Approved TASK-010 and dependent TASK-011",
                  authorizedTasks: ["TASK-010", "TASK-011"],
                },
                tasks: [
                  { id: "TASK-010", status: "pending", authorized: true },
                  { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
                ],
              },
            },
          ],
        },
        {
          stopReason: "toolUse",
          content: [
            {
              type: "toolCall",
              id: "tc-print-ask",
              name: "system2_request_user_input",
              arguments: {
                kind: "choice",
                blockedScope: "Environment selection for TASK-010",
                whyBlocked: "No host configured.",
                context: "Need target environment for integration verification.",
                question: "Which environment applies?",
                options: [
                  { label: "Non-production host", consequence: "Inspect candidate host." },
                  { label: "Development Mac", consequence: "Explain local isolation options." },
                ],
                affectedTaskIds: ["TASK-010"],
              },
            },
          ],
        },
        // Turn 3 (regression trigger): Vague response omitting the fallback question & options ->
        // runtime MUST NOT settle yet; it injects undisplayed_text_fallback_request repair!
        { stopReason: "stop", content: [{ type: "text", text: "Waiting for your environment choice." }] },
        // Turn 4 (auto-continued to present the already-pending request without re-calling system2_request_user_input):
        {
          stopReason: "stop",
          content: [
            {
              type: "text",
              text:
                "No host configured. Which environment applies?\n" +
                "1. Non-production host — Inspect candidate host.\n" +
                "2. Development Mac — Explain local isolation options.",
            },
          ],
        },
      ],
      printContexts,
    );
    await printSession.prompt("/system2 Non-interactive fallback check");
    assert.equal(fallbackDialogCalled, false, "Non-interactive print mode must not open blocking dialog UI");
    assert.equal(
      printContexts.length,
      4,
      "Vague final response after text_fallback must trigger presentation repair before settling",
    );

    // Validate the ACTUAL output Pi's print/text mode prints (state.messages.at(-1), role === "assistant").
    const lastPrintedMsg = printSession.state.messages[printSession.state.messages.length - 1];
    assert.equal(lastPrintedMsg.role, "assistant", "Pi print/text mode outputs the final assistant message");
    const actualPrintedOutput = lastPrintedMsg.content
      .filter((p) => p.type === "text")
      .map((p) => p.text)
      .join("\n");
    assert.match(actualPrintedOutput, /No host configured\./);
    assert.match(actualPrintedOutput, /Which environment applies\?/);
    assert.match(actualPrintedOutput, /Non-production host/);
    assert.match(actualPrintedOutput, /Development Mac/);

    const printDiag = (await callTool(printSession, "system2_runtime_diagnostics", {})).result;
    assert.equal(printDiag.details.workflow.status, "awaiting_decision");
    assert.equal(printDiag.details.workflow.pendingRequest.delivery, "text_fallback");
    assert.equal(printDiag.details.workflow.pendingRequest.status, "pending");
    assert.deepEqual(printDiag.details.workflow.runnableTaskIds, []);
    assert.deepEqual(printDiag.details.workflow.blockedTaskIds, ["TASK-010", "TASK-011"]);

    const branch = printSession.sessionManager.getBranch();
    const askResults = branch.filter(
      (e) => e.type === "message" && e.message?.role === "toolResult" && e.message?.toolName === "system2_request_user_input",
    );
    assert.equal(askResults.length, 1, "Presentation repair must not create a duplicate system2_request_user_input call");
    const askText = askResults[0].message.content.map((p) => p.text ?? "").join("\n");
    assert.match(askText, /no dialog was displayed/);
    assert.match(askText, /Which environment applies\?/);

    const presentationRepair = branch.find(
      (e) =>
        e.type === "custom_message" &&
        e.customType === "system2-continuation" &&
        e.details?.reason === "undisplayed_text_fallback_request",
    );
    assert.ok(presentationRepair, "Expected undisplayed_text_fallback_request continuation entry");
    assert.match(presentationRepair.content, /Do NOT call `system2_request_user_input` again/);
  } finally {
    printSession.dispose();
  }

  // Specialist cannot call system2_request_user_input directly.
  const specialistSession = await createTestSession({
    mode: "tui",
    appendSystemPrompt: "Read the role SKILL.md identified in the handoff before acting.",
  });
  try {
    const res = (
      await callTool(specialistSession, "system2_request_user_input", {
        kind: "text",
        blockedScope: "Child task",
        whyBlocked: "Missing host",
        context: "Need host",
        question: "Which host?",
      })
    ).result;
    assert.equal(res.details.refused, true);
    assert.match(res.content[0].text, /Refused: specialists cannot prompt the user directly/);
  } finally {
    specialistSession.dispose();
  }
}

console.log("pi_continuation_sdk_smoke.mjs: real Pi SDK lifecycle tests (continuation, verification, stall+reload, length-stop, abort, dedup, subagent truncation, specialist isolation, compaction, branch isolation, provenance, second-objective reset, bash-spin stall, status UI, bookkeeping repair, consistency checks, human-input UI/cancel/fallback, diagnostics) passed.");
