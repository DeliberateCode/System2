import { lstat, mkdir, readFile, writeFile } from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  getAgentDir,
  VERSION as PI_VERSION,
  type ExtensionAPI,
  type ExtensionContext,
  type SessionBoundaryDraft,
} from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { discoverAgents } from "./upstream/agents.ts";
import registerSubagent from "./upstream/index.ts";
import {
  buildDiagnosticsReport,
  formatDiagnosticsSummary,
  inspectInstalledSystem2,
  inspectLegacyAndShadowingFiles,
  type SubagentRuntimeInfo,
} from "./diagnostics.ts";
import {
  analyzeTaskGraph,
  applyWorkflowPatch,
  buildCompactionContextMessage,
  classifyUserInput,
  cloneWorkflowState,
  COMPACTION_REMINDER_TYPE,
  computeMaterialProgressFingerprint,
  CONTINUATION_MESSAGE_TYPE,
  createActivatedState,
  evaluateContinuationBoundary,
  extractTerminalAssistantMetadata,
  inspectSubagentToolResult,
  isWorkflowOpenForCompactionReminder,
  reconstructWorkflowStateFromBranch,
  SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE,
  targetsSystem2Specialist,
  WORKFLOW_STATE_ENTRY_TYPE,
  type BranchEntryLike,
  type MaterialProgressSignals,
  type TerminalAssistantMetadata,
  type WorkflowState,
  type WorkflowStatePatch,
} from "./workflow.ts";

// One stable agent entry point for all roles, including project-composed ones.
const agent = "system2-specialist";
const SPECIALIST_SIGNATURE = "Read the role SKILL.md identified in the handoff before acting.";
const definition = `---
name: ${agent}
description: Run one delegated System2 role using the skill supplied in the handoff.
---
${SPECIALIST_SIGNATURE} If it is missing or unreadable, report that blocker without attempting the task. Follow the role and the handoff limits. Return the completion summary to the orchestrator. Do not delegate further or advance gates.
`;

const ACTION_TOOL_NAMES = new Set(["write", "edit"]);

function isSpecialistContext(ctx: ExtensionContext): boolean {
  try {
    const prompt = ctx.getSystemPrompt();
    if (!prompt) return false;
    if (prompt.includes(SPECIALIST_SIGNATURE)) return true;
    if (/You are the System2 [a-z0-9-]+ specialist\./.test(prompt)) return true;
  } catch {
    // Ignore when system prompt is unavailable during early startup.
  }
  return false;
}

async function validateSpecialist(cwd: string, create = false) {
  const dir = join(getAgentDir(), "agents");
  const file = join(dir, `${agent}.md`);
  if (create) await mkdir(dir, { recursive: true });
  if (!(await lstat(dir)).isDirectory()) throw new Error(`Not a local directory: ${dir}`);

  const existing = discoverAgents(cwd, "user").agents.find((candidate) => candidate.name === agent);
  if (!existing) {
    if (!create) throw new Error(`Missing System2 specialist definition: ${file}`);
    await writeFile(file, definition, { flag: "wx", mode: 0o600 });
  } else if (existing.filePath !== file || !(await lstat(file)).isFile() || (await readFile(file, "utf8")) !== definition) {
    throw new Error(`Conflicting System2 specialist definition: ${existing.filePath}`);
  }
}

function getBranchEntries(ctx: ExtensionContext): BranchEntryLike[] {
  try {
    return ctx.sessionManager.getBranch() as unknown as BranchEntryLike[];
  } catch {
    return [];
  }
}

function countBranchToolSignals(branchEntries: readonly BranchEntryLike[]): MaterialProgressSignals {
  let completedSpecialistCalls = 0;
  let successfulActionToolCalls = 0;
  for (const entry of branchEntries) {
    if (entry.type !== "message") continue;
    const msg = entry.message as Record<string, unknown> | undefined;
    if (!msg || msg.role !== "toolResult" || msg.isError === true) continue;
    const toolName = typeof msg.toolName === "string" ? msg.toolName : "";
    if (toolName === "subagent") {
      if (targetsSystem2Specialist({}, msg.details)) {
        completedSpecialistCalls++;
      }
    } else if (ACTION_TOOL_NAMES.has(toolName)) {
      successfulActionToolCalls++;
    }
  }
  return { completedSpecialistCalls, successfulActionToolCalls };
}

function extractObjectiveFromSystem2Prompt(prompt: string): string {
  const match = prompt.match(/## Request\s*\n+([\s\S]*?)(?=\n## |\n# |$)/);
  const raw = match?.[1]?.trim() ?? "";
  if (!raw || raw === "$ARGUMENTS") return "System2 workflow";
  return raw.split("\n")[0].trim().slice(0, 160) || "System2 workflow";
}

const TaskBlockerSchema = Type.Object({
  reason: Type.String({ description: "Why this task is blocked." }),
  requiresUserDecision: Type.Boolean({ description: "True only when a missing user decision/approval blocks this task." }),
  resolution: Type.Optional(Type.String({ description: "What would resolve the blocker." })),
  question: Type.Optional(Type.String({ description: "Explicit answerable question for the user when user input is required." })),
});

const TaskPatchSchema = Type.Object({
  id: Type.String({ description: "Stable task ID (e.g., TASK-007)." }),
  title: Type.Optional(Type.String({ description: "Short human-readable task title." })),
  status: Type.Optional(
    Type.Union([
      Type.Literal("pending"),
      Type.Literal("in_progress"),
      Type.Literal("done"),
      Type.Literal("blocked"),
      Type.Literal("skipped"),
      Type.Literal("deferred"),
    ]),
  ),
  dependsOn: Type.Optional(Type.Array(Type.String())),
  authorized: Type.Optional(Type.Boolean({ description: "False for unrelated backlog or optional tasks outside authorized scope." })),
  blocker: Type.Optional(Type.Union([TaskBlockerSchema, Type.Null()])),
  verificationStatus: Type.Optional(
    Type.Union([
      Type.Literal("pending"),
      Type.Literal("passed"),
      Type.Literal("failed"),
      Type.Literal("not_required"),
    ]),
  ),
  evidence: Type.Optional(Type.Array(Type.String())),
});

const AuthorizationPatchSchema = Type.Object({
  source: Type.Union([Type.Literal("user_message"), Type.Literal("recorded_decision")]),
  reference: Type.String({
    description:
      "Supporting provenance: session entry ID of the user message (or 'latest' to bind the latest user message on the active branch) or decision record reference (e.g. 'spec/tasks.md#gate-4').",
  }),
  summary: Type.String({ description: "Concise factual statement of what the user authorized." }),
  authorizedTasks: Type.Array(Type.String(), {
    description: "Authorized task IDs, or ['*'] when the whole approved task plan is authorized.",
  }),
  exclusions: Type.Optional(Type.Array(Type.String(), { description: "Explicit user exclusions or constraints." })),
  stopAfterTasks: Type.Optional(
    Type.Array(Type.String(), { description: "Task IDs after which the user explicitly required a stop." }),
  ),
});

const WorkflowStateToolParams = Type.Object({
  action: Type.Union([Type.Literal("get"), Type.Literal("update")], {
    description: "Read ('get') or update ('update') the active System2 workflow state on the current session branch.",
  }),
  active: Type.Optional(Type.Boolean()),
  objectiveId: Type.Optional(Type.String()),
  objective: Type.Optional(Type.String()),
  status: Type.Optional(
    Type.Union([
      Type.Literal("inactive"),
      Type.Literal("awaiting_approval"),
      Type.Literal("executing"),
      Type.Literal("awaiting_decision"),
      Type.Literal("paused"),
      Type.Literal("ready_for_gate5"),
      Type.Literal("completed"),
      Type.Literal("stalled"),
    ]),
  ),
  authorization: Type.Optional(AuthorizationPatchSchema),
  tasks: Type.Optional(Type.Array(TaskPatchSchema)),
  replaceTasks: Type.Optional(Type.Boolean()),
  pauseReason: Type.Optional(Type.Union([Type.String(), Type.Null()])),
  stallReason: Type.Optional(Type.Union([Type.String(), Type.Null()])),
  lastAttemptedAction: Type.Optional(Type.String()),
});

export default function (pi: ExtensionAPI) {
  const extensionFilePath = fileURLToPath(import.meta.url);
  const compilerPath = fileURLToPath(new URL("../compiler/run.py", import.meta.url));
  const system2InfoPromise = inspectInstalledSystem2(extensionFilePath);

  let sessionGeneration = 0;
  let isShutDown = false;
  let bundledSubagentRegistered = false;
  let pendingSystem2Activation: { generation: number; objective: string } | null = null;
  let runStartTaskFingerprint = "";
  let runHadActionToolSuccess = false;
  let runStartCompletedSpecialists = 0;
  let runStartActionTools = 0;
  let runTerminalAssistant: TerminalAssistantMetadata | undefined;

  async function inspectSubagentRuntime(ctx: ExtensionContext): Promise<SubagentRuntimeInfo> {
    const allSubagentTools = pi.getAllTools().filter((tool) => tool.name === "subagent");
    const registered = allSubagentTools.length > 0;
    const active = pi.getActiveTools().includes("subagent");
    const sourcePath = allSubagentTools[0]?.sourceInfo?.path;
    const implementation: SubagentRuntimeInfo["implementation"] = !registered
      ? "none"
      : bundledSubagentRegistered || sourcePath === extensionFilePath
        ? "bundled-system2-upstream"
        : "external-extension";

    let specialistStatus: SubagentRuntimeInfo["specialistStatus"] = "valid";
    let specialistDetail: string | undefined;
    try {
      await validateSpecialist(ctx.cwd, false);
    } catch (error) {
      const msg = String(error);
      if (msg.includes("Missing System2 specialist definition")) {
        specialistStatus = "missing";
      } else if (msg.includes("Conflicting System2 specialist definition")) {
        specialistStatus = "conflicting";
      } else {
        specialistStatus = "error";
      }
      specialistDetail = msg;
    }

    return {
      registered,
      active,
      implementation,
      sourcePath,
      specialistStatus,
      specialistDetail,
    };
  }

  async function collectRuntimeDiagnostics(ctx: ExtensionContext) {
    const [system2, subagent, legacyAndShadowing] = await Promise.all([
      system2InfoPromise,
      inspectSubagentRuntime(ctx),
      inspectLegacyAndShadowingFiles(ctx.cwd),
    ]);
    const branch = getBranchEntries(ctx);
    const { state, lastSettlement } = reconstructWorkflowStateFromBranch(branch);
    return buildDiagnosticsReport({
      piVersion: PI_VERSION ?? "unknown",
      system2,
      subagent,
      state,
      isSpecialist: isSpecialistContext(ctx),
      legacyAndShadowing,
      lastSettlement,
    });
  }

  pi.registerTool({
    name: "system2_compiler_path",
    label: "System2 compiler path",
    description: "Locate the compiler bundled with System2 for overlay and profile commands. This tool does not run it.",
    parameters: Type.Object({}),
    async execute() {
      return { content: [{ type: "text", text: compilerPath }], details: {} };
    },
  });

  pi.registerTool({
    name: "system2_workflow_state",
    label: "System2 workflow state",
    description:
      "Lead-only tool to inspect or update System2 workflow scope, user authorization provenance, explicit boundaries, tasks, and scoped blockers on the active Pi session branch.",
    parameters: WorkflowStateToolParams,
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const specialist = isSpecialistContext(ctx);
      const branch = getBranchEntries(ctx);
      const { state, lastSettlement } = reconstructWorkflowStateFromBranch(branch);

      if (params.action === "get") {
        const analysis = analyzeTaskGraph(state);
        const payload = {
          contextRole: specialist ? "specialist" : "lead",
          state,
          runnableTaskIds: [
            ...analysis.verificationPendingTasks.map((t) => t.id),
            ...analysis.runnableTasks.map((t) => t.id),
          ],
          blockedTaskIds: analysis.blockedTasks.map((t) => t.id),
          stopBoundaryReached: analysis.stopBoundaryReached,
          lastSettlement,
        };
        return {
          content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
          details: payload,
        };
      }

      if (specialist) {
        return {
          content: [
            {
              type: "text",
              text: "Refused: specialists cannot modify parent System2 workflow state or authorization.",
            },
          ],
          details: { refused: true, reason: "specialist_context" },
        };
      }

      const patch: WorkflowStatePatch = {
        active: params.active,
        objectiveId: params.objectiveId,
        objective: params.objective,
        status: params.status,
        authorization: params.authorization,
        tasks: params.tasks,
        replaceTasks: params.replaceTasks,
        pauseReason: params.pauseReason,
        stallReason: params.stallReason,
        lastAttemptedAction: params.lastAttemptedAction,
      };

      const applied = applyWorkflowPatch(state, patch, branch, new Date().toISOString());
      if (!applied.ok) {
        return {
          content: [{ type: "text", text: `System2 workflow state update rejected: ${applied.error}` }],
          details: { rejected: true, error: applied.error },
        };
      }

      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, applied.state);
      const analysis = analyzeTaskGraph(applied.state);
      const payload = {
        updated: true,
        state: applied.state,
        runnableTaskIds: [
          ...analysis.verificationPendingTasks.map((t) => t.id),
          ...analysis.runnableTasks.map((t) => t.id),
        ],
        blockedTaskIds: analysis.blockedTasks.map((t) => t.id),
        stopBoundaryReached: analysis.stopBoundaryReached,
      };
      return {
        content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
        details: payload,
      };
    },
  });

  pi.registerTool({
    name: "system2_runtime_diagnostics",
    label: "System2 runtime diagnostics",
    description:
      "Read-only diagnostics for installed System2 source/revision, active subagent implementation, workflow and continuation guard state, legacy or shadowing project instructions, and the most recent settlement reason.",
    parameters: Type.Object({}),
    async execute(_toolCallId, _params, _signal, _onUpdate, ctx) {
      const report = await collectRuntimeDiagnostics(ctx);
      const summary = formatDiagnosticsSummary(report);
      return {
        content: [{ type: "text", text: `${summary}\n\n${JSON.stringify(report, null, 2)}` }],
        details: report,
      };
    },
  });

  async function setup(ctx: ExtensionContext, reportSuccess: boolean) {
    const gen = sessionGeneration;
    if (!pi.getActiveTools().includes("subagent")) {
      if (reportSuccess) {
        ctx.ui.notify("The subagent tool is inactive. Check your Pi tool and extension settings.", "warning");
      }
      return;
    }
    const schema = pi.getAllTools().find((tool) => tool.name === "subagent")?.parameters?.properties;
    if (!schema?.agent || !schema.task || !schema.agentScope) {
      ctx.ui.notify("The configured subagent tool does not match the official example's single-agent interface.", "warning");
      return;
    }
    try {
      await validateSpecialist(ctx.cwd, true);
      if (isShutDown || gen !== sessionGeneration) return;
      if (reportSuccess) {
        const report = await collectRuntimeDiagnostics(ctx);
        if (isShutDown || gen !== sessionGeneration) return;
        ctx.ui.notify(
          `System2 subagents are ready. Start with /system2 <task>.\n${formatDiagnosticsSummary(report)}`,
          "info",
        );
      }
    } catch (error) {
      if (isShutDown || gen !== sessionGeneration) return;
      ctx.ui.notify(`System2 setup stopped: ${String(error)}`, "error");
    }
  }

  pi.on("session_start", async (_event, ctx) => {
    sessionGeneration++;
    isShutDown = false;
    pendingSystem2Activation = null;
    runStartTaskFingerprint = "";
    runHadActionToolSuccess = false;
    runTerminalAssistant = undefined;
    // Other extensions register their tools before session_start. Do not replace one.
    if (!pi.getAllTools().some((tool) => tool.name === "subagent")) {
      bundledSubagentRegistered = true;
      registerSubagent(pi);
    } else {
      bundledSubagentRegistered = false;
    }
    await setup(ctx, false);
  });

  pi.on("session_tree", async () => {
    sessionGeneration++;
    pendingSystem2Activation = null;
    runStartTaskFingerprint = "";
    runHadActionToolSuccess = false;
    runTerminalAssistant = undefined;
  });

  pi.on("session_shutdown", async () => {
    sessionGeneration++;
    isShutDown = true;
    pendingSystem2Activation = null;
    runStartTaskFingerprint = "";
    runHadActionToolSuccess = false;
    runTerminalAssistant = undefined;
  });

  pi.on("input", async (event, ctx) => {
    pendingSystem2Activation = null;
    if (isShutDown || isSpecialistContext(ctx)) return;
    const classified = classifyUserInput(event.text);

    if (classified.activatesSystem2 && event.source !== "extension") {
      const rawObjective =
        event.text.trim().replace(/^\/system2(?:\s+|$)/, "").trim().split("\n")[0].trim().slice(0, 160) ||
        "System2 workflow";
      pendingSystem2Activation = { generation: sessionGeneration, objective: rawObjective };
      return;
    }

    const branch = getBranchEntries(ctx);
    const { state } = reconstructWorkflowStateFromBranch(branch);
    const nowIso = new Date().toISOString();

    if (state.active && classified.isExplicitExit) {
      const exited = cloneWorkflowState(state);
      exited.active = false;
      exited.status = "inactive";
      exited.pauseReason = "user_exited_workflow";
      exited.updatedAt = nowIso;
      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, exited);
      return;
    }

    if (state.active && state.status === "executing" && classified.isExplicitStopOrPause) {
      const paused = cloneWorkflowState(state);
      paused.status = "paused";
      paused.pauseReason = classified.stopReason ?? "user_requested_pause";
      paused.updatedAt = nowIso;
      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, paused);
      return;
    }

    if (state.active && (state.status === "paused" || state.status === "stalled") && classified.isExplicitResume) {
      if (state.authorization) {
        const resumed = cloneWorkflowState(state);
        resumed.status = "executing";
        resumed.pauseReason = undefined;
        resumed.stallReason = undefined;
        resumed.budget.noProgressCount = 0;
        resumed.budget.totalInterventions = 0;
        resumed.budget.lastProgressFingerprint = "";
        resumed.updatedAt = nowIso;
        pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, resumed);
      }
      return;
    }
    // Status requests preserve the active workflow untouched.
  });

  pi.on("before_agent_start", async (event, ctx) => {
    const activation = pendingSystem2Activation;
    pendingSystem2Activation = null;
    if (isShutDown || isSpecialistContext(ctx)) return;
    const branch = getBranchEntries(ctx);
    const { state, latestCompactionIndex, latestContextReminderIndex } = reconstructWorkflowStateFromBranch(branch);

    if (
      activation !== null &&
      activation.generation === sessionGeneration &&
      event.prompt.includes("# System2 orchestrator (Pi)")
    ) {
      const nowIso = new Date().toISOString();
      const extracted = extractObjectiveFromSystem2Prompt(event.prompt);
      const objective =
        extracted !== "System2 workflow" ? extracted : activation.objective || "System2 workflow";
      const initial: WorkflowState = createActivatedState(objective, nowIso);
      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, initial);
      return;
    }

    if (
      isWorkflowOpenForCompactionReminder(state) &&
      latestCompactionIndex >= 0 &&
      latestCompactionIndex > latestContextReminderIndex
    ) {
      const reminder = buildCompactionContextMessage(state);
      if (reminder) {
        return {
          message: {
            customType: COMPACTION_REMINDER_TYPE,
            content: reminder,
            display: false,
            details: {
              status: state.status,
              objectiveId: state.objectiveId,
            },
          },
        };
      }
    }
  });

  pi.on("agent_start", async (_event, ctx) => {
    if (isShutDown || isSpecialistContext(ctx)) return;
    const branch = getBranchEntries(ctx);
    const { state } = reconstructWorkflowStateFromBranch(branch);
    const signals = countBranchToolSignals(branch);
    runStartCompletedSpecialists = signals.completedSpecialistCalls;
    runStartActionTools = signals.successfulActionToolCalls;
    runHadActionToolSuccess = false;
    runTerminalAssistant = undefined;
    runStartTaskFingerprint = computeMaterialProgressFingerprint(state, {
      completedSpecialistCalls: 0,
      successfulActionToolCalls: 0,
    });
  });

  pi.on("message_end", (event, ctx) => {
    if (isShutDown || isSpecialistContext(ctx)) return;
    const msg = event.message as Record<string, unknown> | undefined;
    if (msg && msg.role === "assistant") {
      runTerminalAssistant = extractTerminalAssistantMetadata([msg]);
    }
  });

  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName !== "subagent") return;
    const { agent: target, agentScope, tasks, chain } = event.input;
    const targetsSpecialist = target === agent || [tasks, chain].some((steps) =>
      Array.isArray(steps) && steps.some((step) => step?.agent === agent));
    if (!targetsSpecialist) return;
    if (agentScope !== undefined && agentScope !== "user") {
      return { block: true, reason: "Use user scope when dispatching the System2 specialist." };
    }
    try {
      await validateSpecialist(ctx.cwd);
    } catch (error) {
      return { block: true, reason: `System2 dispatch stopped: ${String(error)}. Review the definition and run /system2-setup.` };
    }
  });

  pi.on("tool_result", (event, ctx) => {
    if (isShutDown) return;
    if (event.toolName === "subagent") {
      if (!targetsSystem2Specialist(event.input, event.details)) {
        return;
      }
      const inspection = inspectSubagentToolResult(event.input, event.content, event.details, event.isError);
      if (inspection.shouldMarkIncomplete && inspection.warningText) {
        const existingContent = Array.isArray(event.content) ? event.content : [];
        return {
          isError: true,
          content: [...existingContent, { type: "text", text: inspection.warningText }],
        };
      }
      if (!event.isError && inspection.completedCount > 0 && !isSpecialistContext(ctx)) {
        runHadActionToolSuccess = true;
      }
      return;
    }

    if (!event.isError && ACTION_TOOL_NAMES.has(event.toolName) && !isSpecialistContext(ctx)) {
      runHadActionToolSuccess = true;
    }
  });

  pi.on("agent_before_settle", async (event, ctx) => {
    const gen = sessionGeneration;
    if (isShutDown) return;

    const specialist = isSpecialistContext(ctx);
    const branch = getBranchEntries(ctx);
    const { state } = reconstructWorkflowStateFromBranch([
      ...branch,
      ...(event.entries as unknown as BranchEntryLike[]),
    ]);

    // Keep ordinary conversations, specialist-only runs, and ended/cancelled workflows untouched.
    if (
      specialist ||
      !state.active ||
      state.status === "inactive" ||
      state.status === "completed" ||
      (state.status === "paused" && state.pauseReason === "user_cancelled")
    ) {
      return;
    }

    const system2Info = await system2InfoPromise;
    // Cancellation or session replacement during async work always wins.
    if (isShutDown || gen !== sessionGeneration || ctx.signal?.aborted) {
      return;
    }

    // Prefer the true terminal assistant observed via message_end because Pi's
    // overflow/length recovery can omit a length/error response from contextMessages.
    const terminalAssistant =
      runTerminalAssistant ??
      extractTerminalAssistantMetadata(
        event.context.contextMessages.length > 0 ? event.context.contextMessages : event.context.llmMessages,
      );
    const signals = countBranchToolSignals(branch);
    const currentTaskFingerprint = computeMaterialProgressFingerprint(state, {
      completedSpecialistCalls: 0,
      successfulActionToolCalls: 0,
    });
    const hadMaterialProgressThisRun =
      runHadActionToolSuccess ||
      signals.completedSpecialistCalls > runStartCompletedSpecialists ||
      signals.successfulActionToolCalls > runStartActionTools ||
      (Boolean(runStartTaskFingerprint) && currentTaskFingerprint !== runStartTaskFingerprint);

    const hasPendingMessages =
      event.context.pendingMessages.length > 0 || ctx.hasPendingMessages();

    const evaluation = evaluateContinuationBoundary({
      state,
      isSpecialist: specialist,
      aborted: Boolean(ctx.signal?.aborted),
      boundaryOutcome: event.outcome,
      existingContinue: event.continue,
      hasPendingMessages,
      terminalAssistant,
      toolSignals: signals,
      hadMaterialProgressThisRun,
      piVersion: PI_VERSION ?? "unknown",
      system2Version: system2Info.version,
      nowIso: new Date().toISOString(),
    });

    if (isShutDown || gen !== sessionGeneration || ctx.signal?.aborted) {
      return;
    }

    // Never duplicate another boundary handler's continuation or queued user work.
    if (evaluation.reason === "already_continuing_from_other_handler" || evaluation.reason === "pending_messages_queued") {
      return {
        entries: [
          ...event.entries,
          {
            type: "custom",
            customType: SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE,
            data: evaluation.diagnostic,
          },
        ],
      };
    }

    const added: SessionBoundaryDraft[] = [];
    if (evaluation.stateChanged) {
      added.push({
        type: "custom",
        customType: WORKFLOW_STATE_ENTRY_TYPE,
        data: evaluation.nextState,
      });
    }
    added.push({
      type: "custom",
      customType: SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE,
      data: evaluation.diagnostic,
    });

    if (evaluation.decision === "continue" && evaluation.continuationPrompt) {
      added.push({
        type: "custom_message",
        customType: CONTINUATION_MESSAGE_TYPE,
        content: evaluation.continuationPrompt,
        display: false,
        details: {
          reason: evaluation.reason,
          runnableTaskIds: evaluation.diagnostic.runnableTaskIds,
          continuationCount: evaluation.nextState.budget.totalInterventions,
        },
      });
      return {
        entries: [...event.entries, ...added],
        continue: true,
      };
    }

    if (evaluation.decision === "stall" && evaluation.stallMessage) {
      added.push({
        type: "custom_message",
        customType: CONTINUATION_MESSAGE_TYPE,
        content: evaluation.stallMessage,
        display: true,
        details: {
          stalled: true,
          reason: evaluation.reason,
          runnableTaskIds: evaluation.diagnostic.runnableTaskIds,
          lastAttemptedAction: evaluation.nextState.budget.lastAttemptedAction,
        },
      });
      return {
        entries: [...event.entries, ...added],
        continue: false,
      };
    }

    return {
      entries: [...event.entries, ...added],
    };
  });

  pi.on("agent_settled", async (event, ctx) => {
    if (isShutDown || isSpecialistContext(ctx) || !event.aborted) return;
    const branch = getBranchEntries(ctx);
    const { state } = reconstructWorkflowStateFromBranch(branch);
    if (!state.active || state.status !== "executing") return;
    const paused = cloneWorkflowState(state);
    paused.status = "paused";
    paused.pauseReason = "user_cancelled";
    paused.updatedAt = new Date().toISOString();
    pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, paused);
    const system2Info = await system2InfoPromise;
    pi.appendEntry(SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE, {
      timestamp: paused.updatedAt,
      piVersion: PI_VERSION ?? "unknown",
      system2Version: system2Info.version,
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: [],
      boundaryOutcome: "aborted",
      workflowStatus: paused.status,
      decision: "settle",
      reason: "user_cancelled",
      runnableTaskIds: [],
      blockedTaskIds: [],
      continuationCount: paused.budget.totalInterventions,
      noProgressCount: paused.budget.noProgressCount,
    });
  });

  pi.registerCommand("system2-setup", {
    description: "Check or retry automatic System2 subagent setup and show runtime diagnostics.",
    handler: (_args, ctx) => setup(ctx, true),
  });
}
