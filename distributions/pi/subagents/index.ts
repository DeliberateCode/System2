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
import * as ai from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { discoverAgents } from "./upstream/agents.ts";
import registerSubagent from "./upstream/index.ts";
import { registerMonitor } from "./monitor.ts";
import {
  buildDiagnosticsReport,
  detectInquiryShadowing,
  formatDiagnosticsSummary,
  inspectInstalledSystem2,
  inspectLegacyAndShadowingFiles,
  type InquiryRuntimeInfo,
  type SubagentRuntimeInfo,
} from "./diagnostics.ts";
import { isInquiryPiVersionSupported, registerInquiry, VERIFIED_INQUIRY_PI_VERSION } from "./inquiry.ts";
import {
  analyzeTaskGraph,
  applyUserInputAnswer,
  applyUserInputCancellation,
  applyUserInputTextFallback,
  applyUserInputTransition,
  applyWorkflowPatch,
  buildCompactionContextMessage,
  classifyUserInput,
  cloneWorkflowState,
  COMPACTION_REMINDER_TYPE,
  computeMaterialProgressFingerprint,
  CONTINUATION_MESSAGE_TYPE,
  createActivatedState,
  evaluateContinuationBoundary,
  EXTERNAL_ACTION_DONE_LABEL,
  EXTERNAL_ACTION_PAUSE_LABEL,
  extractTerminalAssistantMetadata,
  formatUserInputDialogTitle,
  formatUserInputOptionLabels,
  formatUserInputTextFallback,
  formatWorkflowStatusText,
  INACTIVE_WORKFLOW_NOTE,
  inspectSubagentToolResult,
  isWorkflowOpenForCompactionReminder,
  isWorkflowTrulyInactiveOrEnded,
  prepareUserInputRequest,
  reconstructWorkflowStateFromBranch,
  SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE,
  targetsSystem2Specialist,
  WORKFLOW_STATE_ENTRY_TYPE,
  WORKFLOW_STATUS_KEY,
  type BranchEntryLike,
  type MaterialProgressSignals,
  type TerminalAssistantMetadata,
  type UserInputRequestParams,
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

// build_pi_package.py fills this from the canonical workflow's ordinary efforts.
const ordinary: Record<string, "low" | "medium" | "high"> = {"code-reviewer": "medium", "design-architect": "medium", "docs-release": "low", "eval-engineer": "medium", "executor": "medium", "mcp-toolsmith": "medium", "postmortem-scribe": "medium", "repo-governor": "low", "requirements-engineer": "medium", "security-sentinel": "high", "spec-coordinator": "medium", "task-planner": "medium", "test-engineer": "medium"};

// Locate the task in the original command even if monitoring never starts.
// The monitor owns validation; skip only its leading option/value pairs.
function activationTask(input: string): string {
  let task = input.trim().replace(/^\/system2\s+(?:--no-default\s+)?/, "");
  const monitor = /^--monitor\s+(?:claude|pi|codex|agy)\s+/.exec(task);
  if (monitor) {
    task = task.slice(monitor[0].length);
    const option = /^--(?:monitor-model|interval|monitor-timeout)\s+(?![-@])\S+\s+/;
    while (option.test(task)) task = task.replace(option, "");
  }
  return task.replace(/^--\s+/, "");
}

function activationRoutes(task: string): WorkflowState["specialistRoutes"] {
  const routes: NonNullable<WorkflowState["specialistRoutes"]> = {};
  while (task.startsWith("@route(")) {
    const match = /^@route\(([a-z0-9-]+)(?:\s+model=([\w.+:/-]+))?(?:\s+effort=(low|medium|high|inherit))?\)\s+/.exec(task);
    if (!match || !Object.hasOwn(ordinary, match[1]) || Object.hasOwn(routes, match[1]) || !(match[2] || match[3])) {
      return undefined;
    }
    const [, role, model, effort] = match;
    routes[role] = { model, effort: effort as typeof routes[string]["effort"] };
    task = task.slice(match[0].length);
  }
  return task && Object.keys(routes).length ? routes : undefined;
}

function specialistRoute(ctx: ExtensionContext, state: WorkflowState, role: string, escalate: boolean) {
  const lead = ctx.model;
  if (!lead || lead.api === "pi-virtual") throw new Error("Unsupported: cannot pin the lead model for this handoff.");
  const override = state.specialistRoutes?.[role];
  const requested = override?.model ?? "inherit";
  const unsupported: string[] = [];
  let model = lead;
  if (requested !== "inherit") {
    const exact = (m: ai.Model<ai.Api>) => m.provider === lead.provider && `${m.provider}/${m.id}` === requested;
    const candidate = ctx.modelRegistry?.getAvailable?.().find(exact);
    if (candidate && candidate.api !== "pi-virtual" && ctx.scopedModels &&
        (!ctx.scopedModels.length || ctx.scopedModels.some(entry => exact(entry.model)))) {
      model = candidate;
    } else {
      unsupported.push("model");
    }
  }
  const effort = override?.effort ?? (escalate ? "high" : ordinary[role]);
  let thinkingLevel = effort === "inherit" ? ctx.thinkingLevel : effort;
  const levels = ai.getSupportedThinkingLevels?.(model);
  if (!levels?.includes(thinkingLevel)) {
    unsupported.push("effort");
    thinkingLevel = ctx.thinkingLevel;
    if (levels?.length === 1 && levels[0] === "off") thinkingLevel = "off";
    else if (model !== lead && !levels?.includes(thinkingLevel)) {
      unsupported.push("model with inherited effort");
      model = lead;
    }
  }
  return { model, thinkingLevel, requested, effort, unsupported };
}

// Leave the pinned example, its schema, and every other tool call intact. The
// example passes this call's context to the child as --model and --thinking.
function registerBundledSubagent(pi: ExtensionAPI) {
  registerSubagent({
    ...pi,
    registerTool(tool) {
      pi.registerTool({
        ...tool,
        async execute(id, params, signal, update, ctx) {
          const input = params as { agent?: string; task?: string };
          if (input.agent !== agent || isSpecialistContext(ctx)) {
            return tool.execute(id, params, signal, update, ctx);
          }
          const { state } = reconstructWorkflowStateFromBranch(getBranchEntries(ctx));
          if (!isWorkflowOpenForCompactionReminder(state)) return tool.execute(id, params, signal, update, ctx);

          const [first, second] = (input.task ?? "").split(/\r?\n/, 2);
          const escalate = /^Escalate:[ \t]+\S/.test(first);
          // Stop at the first skill path; a second path is not part of a valid header.
          const header = /^Read ((?:\/|[A-Za-z]:[\\/]|\\\\).*?[\\/]SKILL\.md)(.*)$/.exec(escalate ? second : first);
          if (!header || header[2].trimEnd() !== " first.") {
            throw new Error("Start the handoff with 'Read <absolute path>/SKILL.md first.' on its own line, " +
              "optionally preceded by 'Escalate: <reason>'.");
          }
          const role = header[1].match(/[\\/]system2-role-([a-z0-9-]+)[\\/]SKILL\.md$/)?.[1];
          if (!role || !Object.hasOwn(ordinary, role)) return tool.execute(id, params, signal, update, ctx);
          const { model, thinkingLevel, requested, effort, unsupported } = specialistRoute(ctx, state, role, escalate);
          const result = await tool.execute(id, params, signal, update, { ...ctx, model, thinkingLevel });
          const details = result.details as { results?: { messages?: ai.Message[] }[]; isError?: boolean };
          const selected = `${model.provider}/${model.id}`;
          const observed = new Set<string>();
          let mismatch = false;
          for (const message of details?.results?.[0]?.messages ?? []) {
            if (message.role !== "assistant") continue;
            const actual = message.provider && message.model ? `${message.provider}/${message.model}` : undefined;
            if (actual && actual !== selected) mismatch = true;
            observed.add(`model=${actual ?? "unknown"} effort=${message.providerThinkingLevel ?? "unknown"}` +
              (message.responseModel ? ` responseModel=${message.responseModel}` : "") +
              (message.thinkingLevel ? ` Pi request=${message.thinkingLevel}` : ""));
          }
          if (mismatch) details.isError = true;
          result.content.push({ type: "text", text:
            `System2 ${role}: requested model=${requested} effort=${effort}; child --model ${selected} --thinking ${thinkingLevel}; ` +
            `observed ${[...observed].join(", ") || "unknown"}; unsupported: ${unsupported.join(", ") || "none"}` +
            (mismatch ? "; model mismatch, do not rely on this result." : "") });
          return result;
        },
      });
    },
  });
}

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
  pendingRequest: Type.Optional(
    Type.Null({ description: "Set to null to clear a pending textual user request after the user answered in chat." }),
  ),
  pauseReason: Type.Optional(Type.Union([Type.String(), Type.Null()])),
  stallReason: Type.Optional(Type.Union([Type.String(), Type.Null()])),
  lastAttemptedAction: Type.Optional(Type.String()),
});

const UserInputOptionSchema = Type.Object({
  id: Type.Optional(Type.String({ description: "Optional stable option identifier." })),
  label: Type.String({ description: "Clear selectable option label." }),
  consequence: Type.Optional(Type.String({ description: "Concrete consequence or scope of selecting this option." })),
  recommended: Type.Optional(Type.Boolean({ description: "Mark true when this option is recommended." })),
});

const UserInputToolParams = Type.Object({
  kind: Type.Union(
    [Type.Literal("choice"), Type.Literal("text"), Type.Literal("external_action")],
    {
      description:
        "Use 'choice' for selectable options, 'text' for missing factual information, or 'external_action' when a human must act outside the agent's reach.",
    },
  ),
  blockedScope: Type.String({ description: "What remains blocked until the user responds." }),
  whyBlocked: Type.String({
    description: "Why the agent cannot resolve this within the existing authorized scope and available capabilities.",
  }),
  context: Type.String({ description: "Enough concrete context to answer without reconstructing the task." }),
  question: Type.String({ description: "The concrete question, missing information, or external action prompt." }),
  options: Type.Optional(
    Type.Array(UserInputOptionSchema, {
      description: "Meaningful choices and their consequences (required for kind='choice').",
    }),
  ),
  recommendation: Type.Optional(Type.String({ description: "Concise recommendation when useful." })),
  requiredAction: Type.Optional(
    Type.String({ description: "For kind='external_action', the exact action the human needs to perform." }),
  ),
  confirmationNeeded: Type.Optional(
    Type.String({
      description: "For kind='external_action', what confirmation or detail unblocks the blocked work.",
    }),
  ),
  placeholder: Type.Optional(Type.String({ description: "Optional input hint for free-text prompts." })),
  allowOther: Type.Optional(
    Type.Boolean({
      description: "Default true: include a way to provide a different answer instead of forcing artificial alternatives.",
    }),
  ),
  affectedTaskIds: Type.Optional(
    Type.Array(Type.String(), {
      description:
        "Task IDs covered by this request. Unanswered requests keep these tasks and their dependents blocked; after an answer is recorded, the lead applies the appropriate scoped update via system2_workflow_state.",
    }),
  ),
  gateNumber: Type.Optional(
    Type.Number({ description: "Optional System2 gate number (0-5) if this request is for a gate decision." }),
  ),
  immediateConsultation: Type.Optional(
    Type.Boolean({
      description:
        "Default false. Set true only when the user explicitly asked for immediate consultation even though independent authorized work remains.",
    }),
  ),
});

export default function (pi: ExtensionAPI) {
  const extensionFilePath = fileURLToPath(import.meta.url);
  const compilerPath = fileURLToPath(new URL("../compiler/run.py", import.meta.url));
  const system2InfoPromise = inspectInstalledSystem2(extensionFilePath);

  let sessionGeneration = 0;
  let isShutDown = false;
  let bundledSubagentRegistered = false;
  let inquiry: ReturnType<typeof registerInquiry> | undefined;
  const monitor = registerMonitor(pi, isSpecialistContext);
  let pendingSystem2Activation: { generation: number; objective: string; request?: string; task: string } | null = null;
  let runStartTaskFingerprint = "";
  let runHadActionToolSuccess = false;
  let runHadDirectActionToolSuccess = false;
  let runStartCompletedSpecialists = 0;
  let runStartActionTools = 0;
  let runTerminalAssistant: TerminalAssistantMetadata | undefined;

  function syncWorkflowStatusUI(ctx: ExtensionContext, state: WorkflowState) {
    if (isSpecialistContext(ctx)) return;
    try {
      ctx.ui?.setStatus?.(WORKFLOW_STATUS_KEY, formatWorkflowStatusText(state));
    } catch {
      // Ignore UI hosts without status bar support.
    }
  }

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

  function inspectInquiryRuntime(packageRoot: string): InquiryRuntimeInfo {
    const commands =
      typeof (pi as { getCommands?: () => unknown }).getCommands === "function"
        ? ((
            pi as {
              getCommands: () => Array<{ name?: string; source?: string; path?: string; sourceInfo?: { path?: string } }>;
            }
          ).getCommands() ?? [])
        : [];
    return detectInquiryShadowing({
      piVersionSupported: isInquiryPiVersionSupported(PI_VERSION),
      verifiedPiVersion: VERIFIED_INQUIRY_PI_VERSION,
      extensionFilePath,
      packageRoot,
      allTools: pi.getAllTools(),
      activeTools: pi.getActiveTools(),
      commands,
    });
  }

  async function collectRuntimeDiagnostics(ctx: ExtensionContext) {
    const [system2, subagent, legacyAndShadowing] = await Promise.all([
      system2InfoPromise,
      inspectSubagentRuntime(ctx),
      inspectLegacyAndShadowingFiles(ctx.cwd),
    ]);
    const inquiryInfo = inspectInquiryRuntime(system2.packageRoot);
    const branch = getBranchEntries(ctx);
    const { state, lastSettlement } = reconstructWorkflowStateFromBranch(branch);
    return buildDiagnosticsReport({
      piVersion: PI_VERSION ?? "unknown",
      system2,
      subagent,
      inquiry: inquiryInfo,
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
        const payload: Record<string, unknown> = {
          contextRole: specialist ? "specialist" : "lead",
          state,
          runnableTaskIds: [
            ...analysis.verificationPendingTasks.map((t) => t.id),
            ...analysis.runnableTasks.map((t) => t.id),
          ],
          blockedTaskIds: analysis.blockedTasks.map((t) => t.id),
          missingAuthorizedTaskIds: analysis.missingAuthorizedTaskIds,
          stopBoundaryReached: analysis.stopBoundaryReached,
          lastSettlement,
        };
        if (!state.active) {
          payload.note = INACTIVE_WORKFLOW_NOTE;
        }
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
        pendingRequest: params.pendingRequest,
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
      syncWorkflowStatusUI(ctx, applied.state);
      if (!applied.state.active || applied.state.status === "completed") await monitor.stop(ctx);
      const analysis = analyzeTaskGraph(applied.state);
      const payload = {
        updated: true,
        state: applied.state,
        runnableTaskIds: [
          ...analysis.verificationPendingTasks.map((t) => t.id),
          ...analysis.runnableTasks.map((t) => t.id),
        ],
        blockedTaskIds: analysis.blockedTasks.map((t) => t.id),
        missingAuthorizedTaskIds: analysis.missingAuthorizedTaskIds,
        stopBoundaryReached: analysis.stopBoundaryReached,
      };
      return {
        content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
        details: payload,
      };
    },
  });

  pi.registerTool({
    name: "system2_request_user_input",
    label: "System2 request user input",
    description:
      "Lead-only tool to request genuine human participation during an active System2 workflow (selectable choices, missing factual input, or external human actions). Defers blocking dialogs while independent authorized work remains unless immediateConsultation=true, records answered responses as recorded_decision provenance without fabricating user chat messages, handles cancellation cleanly without re-prompt loops, and provides an answerable textual fallback when interactive UI is unavailable.",
    parameters: UserInputToolParams,
    executionMode: "sequential",
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      if (isSpecialistContext(ctx)) {
        return {
          content: [
            {
              type: "text",
              text: "Refused: specialists cannot prompt the user directly; return the blocker to the parent lead.",
            },
          ],
          details: { refused: true, reason: "specialist_context" },
        };
      }

      const branch = getBranchEntries(ctx);
      const { state } = reconstructWorkflowStateFromBranch(branch);
      const nowIso = new Date().toISOString();
      const mode = ctx.mode ?? "print";
      const canUseDialogUI = Boolean(
        ctx.hasUI &&
          (mode === "tui" || mode === "rpc") &&
          typeof ctx.ui?.select === "function" &&
          typeof ctx.ui?.input === "function",
      );

      const requestParams: UserInputRequestParams = {
        kind: params.kind,
        blockedScope: params.blockedScope,
        whyBlocked: params.whyBlocked,
        context: params.context,
        question: params.question,
        options: params.options,
        recommendation: params.recommendation,
        requiredAction: params.requiredAction,
        confirmationNeeded: params.confirmationNeeded,
        placeholder: params.placeholder,
        allowOther: params.allowOther,
        affectedTaskIds: params.affectedTaskIds,
        gateNumber: params.gateNumber,
        immediateConsultation: params.immediateConsultation,
      };

      const prepared = prepareUserInputRequest(
        state,
        requestParams,
        branch,
        nowIso,
        canUseDialogUI ? "interactive_ui" : "text_fallback",
      );
      if (!prepared.ok) {
        return {
          content: [{ type: "text", text: prepared.error }],
          details: {
            refused: true,
            code: prepared.code,
            independentRunnableIds: prepared.independentRunnableIds,
            error: prepared.error,
          },
        };
      }

      if (!canUseDialogUI) {
        const fallbackState = applyUserInputTextFallback(state, prepared.request, nowIso);
        pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, fallbackState);
        syncWorkflowStatusUI(ctx, fallbackState);
        const text = formatUserInputTextFallback(prepared.request, mode);
        return {
          content: [{ type: "text", text }],
          details: {
            status: "text_fallback",
            delivery: "text_fallback",
            mode,
            request: prepared.request,
            workflowStatus: fallbackState.status,
          },
        };
      }

      syncWorkflowStatusUI(ctx, prepared.waitingState);
      const dialogTitle = formatUserInputDialogTitle(prepared.request);
      const dialogOpts = signal ? { signal } : undefined;

      let answerInfo: {
        answer: string;
        selectedOptionLabel?: string;
        wasCustomAnswer?: boolean;
      } | null = null;
      let cancelStatus: "cancelled" | "timed_out" = "cancelled";

      try {
        if (prepared.request.kind === "text") {
          const entered = await ctx.ui.input(
            dialogTitle,
            prepared.request.placeholder ?? "Enter your answer...",
            dialogOpts,
          );
          if (entered !== undefined && entered.trim()) {
            answerInfo = { answer: entered.trim(), wasCustomAnswer: true };
          }
        } else if (prepared.request.kind === "choice") {
          const { labels, optionByLabel, otherLabel } = formatUserInputOptionLabels(prepared.request);
          const selected = await ctx.ui.select(dialogTitle, labels, dialogOpts);
          if (selected !== undefined) {
            if (otherLabel && selected === otherLabel) {
              const custom = await ctx.ui.input(
                prepared.request.question,
                prepared.request.placeholder ?? "Enter your answer...",
                dialogOpts,
              );
              if (custom !== undefined && custom.trim()) {
                answerInfo = { answer: custom.trim(), wasCustomAnswer: true };
              }
            } else {
              const opt = optionByLabel.get(selected);
              const cleanLabel = opt ? opt.label : selected;
              answerInfo = {
                answer: cleanLabel,
                selectedOptionLabel: cleanLabel,
                wasCustomAnswer: false,
              };
            }
          }
        } else {
          // external_action
          const { labels, optionByLabel, otherLabel, usesDefaultExternalActionOptions } =
            formatUserInputOptionLabels(prepared.request);
          const selected = await ctx.ui.select(dialogTitle, labels, dialogOpts);
          if (selected !== undefined) {
            if (usesDefaultExternalActionOptions && selected === EXTERNAL_ACTION_PAUSE_LABEL) {
              answerInfo = null;
            } else if (
              (usesDefaultExternalActionOptions && selected === EXTERNAL_ACTION_DONE_LABEL) ||
              (otherLabel && selected === otherLabel)
            ) {
              const promptHeading =
                selected === EXTERNAL_ACTION_DONE_LABEL
                  ? prepared.request.confirmationNeeded ?? prepared.request.question
                  : prepared.request.question;
              const entered = await ctx.ui.input(
                promptHeading,
                prepared.request.placeholder ?? "Enter confirmation details...",
                dialogOpts,
              );
              if (entered !== undefined && entered.trim()) {
                answerInfo = {
                  answer: entered.trim(),
                  selectedOptionLabel:
                    selected === EXTERNAL_ACTION_DONE_LABEL ? EXTERNAL_ACTION_DONE_LABEL : undefined,
                  wasCustomAnswer: true,
                };
              }
            } else {
              const opt = optionByLabel.get(selected);
              const cleanLabel = opt ? opt.label : selected;
              answerInfo = {
                answer: cleanLabel,
                selectedOptionLabel: cleanLabel,
                wasCustomAnswer: false,
              };
            }
          }
        }
      } catch {
        answerInfo = null;
      }

      if (!answerInfo || signal?.aborted) {
        const cancelledState = applyUserInputCancellation(
          state,
          prepared.request,
          cancelStatus,
          new Date().toISOString(),
        );
        pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, cancelledState);
        syncWorkflowStatusUI(ctx, cancelledState);
        const payload = {
          status: cancelStatus,
          delivery: "interactive_ui",
          mode,
          grantedApproval: false,
          request: cancelledState.pendingRequest,
          workflowStatus: cancelledState.status,
          note:
            "User cancelled or dismissed the prompt without providing an answer. No approval was granted. " +
            "The unanswered request is preserved and the workflow is paused; do not immediately re-open the same prompt.",
        };
        return {
          content: [{ type: "text", text: JSON.stringify(payload, null, 2) }],
          details: payload,
        };
      }

      const answered = applyUserInputAnswer(state, prepared.request, answerInfo, new Date().toISOString());
      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, answered.state);
      syncWorkflowStatusUI(ctx, answered.state);
      runHadActionToolSuccess = true;
      const payload = {
        status: "answered",
        delivery: "interactive_ui",
        mode,
        decisionReference: answered.decisionReference,
        decision: answered.decision,
        affectedTaskIds: answered.affectedTaskIds,
        requiresLeadApplication: true,
        workflowStatus: answered.state.status,
        note:
          "Answer recorded via UI interaction (cite source='recorded_decision' and reference='" +
          answered.decisionReference +
          "' if recording new/updated authorization or deferral). Receiving an answer does not automatically clear blockers or grant broader approval; apply the appropriate scoped disposition (clear blocker and continue only if the answer resolved the dependency, or keep blocked / defer / update scope) via `system2_workflow_state`.",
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
    runHadDirectActionToolSuccess = false;
    runTerminalAssistant = undefined;
    // Other extensions register their tools before session_start. Do not replace one.
    if (!pi.getAllTools().some((tool) => tool.name === "subagent")) {
      bundledSubagentRegistered = true;
      registerBundledSubagent(pi);
    } else {
      bundledSubagentRegistered = false;
    }
    // Pi refuses to start when two extensions register the same tool while loading, and
    // System2-Pi-Skills 0.1.0 also ships system2_inquiry. Use an existing copy instead.
    if (!pi.getAllTools().some((tool) => tool.name === "system2_inquiry")) {
      inquiry = registerInquiry(pi, { isSpecialist: isSpecialistContext });
    }
    await inquiry?.onSessionStart(ctx);
    await setup(ctx, false);
    if (!isShutDown && !isSpecialistContext(ctx)) {
      const { state } = reconstructWorkflowStateFromBranch(getBranchEntries(ctx));
      syncWorkflowStatusUI(ctx, state);
    }
  });

  pi.on("session_tree", async (_event, ctx) => {
    sessionGeneration++;
    pendingSystem2Activation = null;
    runStartTaskFingerprint = "";
    runHadActionToolSuccess = false;
    runHadDirectActionToolSuccess = false;
    runTerminalAssistant = undefined;
    if (!isShutDown && !isSpecialistContext(ctx)) {
      const { state } = reconstructWorkflowStateFromBranch(getBranchEntries(ctx));
      syncWorkflowStatusUI(ctx, state);
    }
  });

  pi.on("session_shutdown", async (_event, ctx) => {
    sessionGeneration++;
    isShutDown = true;
    pendingSystem2Activation = null;
    await inquiry?.teardown();
    runStartTaskFingerprint = "";
    runHadActionToolSuccess = false;
    runHadDirectActionToolSuccess = false;
    runTerminalAssistant = undefined;
    try {
      ctx.ui?.setStatus?.(WORKFLOW_STATUS_KEY, undefined);
    } catch {
      // Ignore UI cleanup errors during shutdown.
    }
  });

  pi.on("input", async (event, ctx) => {
    pendingSystem2Activation = null;
    if (isShutDown || isSpecialistContext(ctx)) return;
    const classified = classifyUserInput(event.text);

    if (classified.activatesSystem2 && event.source !== "extension") {
      await monitor.stop(ctx);
      const rawObjective =
        event.text.trim().replace(/^\/system2(?:\s+|$)/, "").trim().split("\n")[0].trim().slice(0, 160) ||
        "System2 workflow";
      const request = /^\s*\/system2\s+(?:--no-default\s+)?--monitor(?:\s|$)/.test(event.text) ? event.text : undefined;
      const task = activationTask(event.text);
      pendingSystem2Activation = { generation: sessionGeneration, objective: rawObjective, request, task };
      return;
    }

    const branch = getBranchEntries(ctx);
    const { state } = reconstructWorkflowStateFromBranch(branch);
    const nextState = applyUserInputTransition(state, event.text, new Date().toISOString());
    if (nextState) {
      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, nextState);
      syncWorkflowStatusUI(ctx, nextState);
      if (!nextState.active || nextState.status === "paused") await monitor.stop(ctx);
    }
    // Status requests and ambiguous messages preserve the active workflow untouched.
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
      const monitoring = activation.request ? await monitor.start(ctx, activation.request) : undefined;
      const initial: WorkflowState = createActivatedState(monitoring?.assignment?.slice(0, 160) || objective, nowIso);
      // Only the original activation input, never the expanded prompt or a tool patch.
      initial.specialistRoutes = activationRoutes(activation.task);
      if (activation.task.startsWith("@route(") && !initial.specialistRoutes) {
        const warning = "Invalid System2 routing directives; no overrides applied. Use @route(role model=ID effort=high) followed by a task.";
        if (ctx.hasUI) ctx.ui.notify(warning, "warning");
        else console.error(warning);
      }
      pi.appendEntry(WORKFLOW_STATE_ENTRY_TYPE, initial);
      syncWorkflowStatusUI(ctx, initial);
      if (monitoring?.notice) {
        return { message: { customType: "system2-monitor", content: monitoring.notice, display: false } };
      }
      return;
    }

    syncWorkflowStatusUI(ctx, state);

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
    runHadDirectActionToolSuccess = false;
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
        if (bundledSubagentRegistered && (event.details as { isError?: boolean })?.isError) return { isError: true };
        runHadActionToolSuccess = true;
        if ((!bundledSubagentRegistered || event.input.agent !== agent) &&
            isWorkflowOpenForCompactionReminder(reconstructWorkflowStateFromBranch(getBranchEntries(ctx)).state)) {
          const text = "System2 routing unsupported by the bundled adapter for this dispatch. Verify external controls separately.";
          return { content: [...event.content, { type: "text", text }], structuredContent: event.structuredContent };
        }
      }
      return;
    }

    if (!event.isError && ACTION_TOOL_NAMES.has(event.toolName) && !isSpecialistContext(ctx)) {
      runHadActionToolSuccess = true;
      runHadDirectActionToolSuccess = true;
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

    // Keep ordinary conversations, specialist-only runs, and genuinely ended/cancelled workflows untouched.
    if (specialist || isWorkflowTrulyInactiveOrEnded(state)) {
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
    const hadDirectActionToolThisRun =
      runHadDirectActionToolSuccess || signals.successfulActionToolCalls > runStartActionTools;
    const hadMaterialProgressThisRun =
      runHadActionToolSuccess ||
      signals.completedSpecialistCalls > runStartCompletedSpecialists ||
      hadDirectActionToolThisRun ||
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
      hadDirectActionToolThisRun,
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
      syncWorkflowStatusUI(ctx, evaluation.nextState);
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
    syncWorkflowStatusUI(ctx, paused);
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
