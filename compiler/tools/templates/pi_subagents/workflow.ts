export const WORKFLOW_STATE_ENTRY_TYPE = "system2-workflow-state";
export const CONTINUATION_MESSAGE_TYPE = "system2-continuation";
export const COMPACTION_REMINDER_TYPE = "system2-workflow-context";
export const SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE = "system2-settlement-diagnostic";
export const WORKFLOW_STATUS_KEY = "system2";
export const RECORDED_DECISION_REF_PREFIX = "system2-decision:";
export const INACTIVE_WORKFLOW_NOTE =
  "System2 specialist tools are available, but workflow continuation is inactive on this branch. " +
  "Invoke /system2 <task> explicitly to activate the System2 workflow and continuation guard.";

export const DEFAULT_MAX_NO_PROGRESS = 2;
export const DEFAULT_MAX_TOTAL_INTERVENTIONS = 8;

export type WorkflowStatus =
  | "inactive"
  | "awaiting_approval"
  | "executing"
  | "awaiting_decision"
  | "paused"
  | "ready_for_gate5"
  | "completed"
  | "stalled";

export type TaskStatus = "pending" | "in_progress" | "done" | "blocked" | "skipped" | "deferred";
export type VerificationStatus = "pending" | "passed" | "failed" | "not_required";
export type UserInputKind = "choice" | "text" | "external_action";

export interface UserInputOption {
  id?: string;
  label: string;
  consequence?: string;
  recommended?: boolean;
}

export interface PendingUserRequest {
  id: string;
  kind: UserInputKind;
  blockedScope: string;
  whyBlocked: string;
  context: string;
  question: string;
  options?: UserInputOption[];
  recommendation?: string;
  requiredAction?: string;
  confirmationNeeded?: string;
  placeholder?: string;
  allowOther?: boolean;
  affectedTaskIds: string[];
  gateNumber?: number;
  requestedAt: string;
  delivery: "interactive_ui" | "text_fallback";
  status: "pending" | "cancelled" | "timed_out";
  cancelledAt?: string;
  lastUserMessageId?: string;
}

export interface RecordedDecision {
  id: string;
  requestId: string;
  kind: UserInputKind;
  blockedScope: string;
  question: string;
  options?: UserInputOption[];
  answer: string;
  selectedOptionLabel?: string;
  wasCustomAnswer?: boolean;
  affectedTaskIds: string[];
  gateNumber?: number;
  recordedAt: string;
  delivery: "interactive_ui" | "text_fallback";
  /** False until the lead applies this recorded answer via system2_workflow_state. */
  applied?: boolean;
}

export interface AuthorizationProvenance {
  source: "user_message" | "recorded_decision";
  reference: string;
  summary: string;
  authorizedTasks: string[];
  /** Task IDs snapshotted when authorizedTasks includes "*" so later added tasks do not silently widen scope. */
  authorizedSnapshotTaskIds?: string[];
  exclusions: string[];
  stopAfterTasks: string[];
  recordedAt: string;
}

export interface TaskBlocker {
  reason: string;
  requiresUserDecision: boolean;
  resolution?: string;
  question?: string;
}

export interface WorkflowTask {
  id: string;
  title?: string;
  status: TaskStatus;
  dependsOn: string[];
  authorized: boolean;
  blocker?: TaskBlocker;
  verificationStatus?: VerificationStatus;
  evidence?: string[];
}

export interface ContinuationBudget {
  noProgressCount: number;
  maxNoProgress: number;
  totalInterventions: number;
  maxTotalInterventions: number;
  lastProgressFingerprint: string;
  lastAttemptedAction?: string;
}

export interface WorkflowState {
  version: 1;
  active: boolean;
  objectiveId: string;
  objective: string;
  status: WorkflowStatus;
  specialistRoutes?: Record<string, { model?: string; effort?: "low" | "medium" | "high" | "inherit" }>;
  authorization?: AuthorizationProvenance;
  tasks: WorkflowTask[];
  pendingRequest?: PendingUserRequest;
  recordedDecisions?: RecordedDecision[];
  pauseReason?: string;
  stallReason?: string;
  budget: ContinuationBudget;
  updatedAt: string;
}

export interface TerminalAssistantMetadata {
  provider?: string;
  api?: string;
  model?: string;
  responseModel?: string;
  stopReason?: string;
  rawStopReason?: string;
  endTurn?: boolean;
  toolCallCount: number;
  hasToolCalls: boolean;
  textPhases: string[];
  textPreview?: string;
  fullText?: string;
}

export interface SettlementDiagnostic {
  timestamp: string;
  piVersion: string;
  system2Version: string;
  provider?: string;
  api?: string;
  model?: string;
  responseModel?: string;
  stopReason?: string;
  rawStopReason?: string;
  endTurn?: boolean;
  toolCallCount: number;
  hasToolCalls: boolean;
  textPhases: string[];
  boundaryOutcome: string;
  workflowStatus: WorkflowStatus;
  decision: "continue" | "settle" | "stall";
  reason: string;
  runnableTaskIds: string[];
  blockedTaskIds: string[];
  continuationCount: number;
  noProgressCount: number;
}

export interface BranchEntryLike {
  id?: string;
  type: string;
  customType?: string;
  data?: unknown;
  message?: {
    role?: string;
    content?: unknown;
  };
}

export interface WorkflowTaskPatch {
  id: string;
  title?: string;
  status?: TaskStatus;
  dependsOn?: string[];
  authorized?: boolean;
  blocker?: TaskBlocker | null;
  verificationStatus?: VerificationStatus;
  evidence?: string[];
}

export interface AuthorizationPatch {
  source: "user_message" | "recorded_decision";
  reference: string;
  summary: string;
  authorizedTasks: string[];
  exclusions?: string[];
  stopAfterTasks?: string[];
}

export interface WorkflowStatePatch {
  active?: boolean;
  objectiveId?: string;
  objective?: string;
  status?: WorkflowStatus;
  authorization?: AuthorizationPatch;
  tasks?: WorkflowTaskPatch[];
  replaceTasks?: boolean;
  pendingRequest?: null;
  pauseReason?: string | null;
  stallReason?: string | null;
  lastAttemptedAction?: string;
  maxNoProgress?: number;
  maxTotalInterventions?: number;
}

export interface TaskGraphAnalysis {
  authorizedTasks: WorkflowTask[];
  missingAuthorizedTaskIds: string[];
  runnableTasks: WorkflowTask[];
  verificationPendingTasks: WorkflowTask[];
  blockedTasks: WorkflowTask[];
  unfinishedAuthorizedTasks: WorkflowTask[];
  stopBoundaryReached: string[];
  allRemainingBlockedOnDecision: boolean;
}

export interface MaterialProgressSignals {
  completedSpecialistCalls: number;
  successfulActionToolCalls: number;
}

export interface BoundaryEvaluationInput {
  state: WorkflowState;
  isSpecialist: boolean;
  aborted: boolean;
  boundaryOutcome: string;
  existingContinue: boolean;
  hasPendingMessages: boolean;
  terminalAssistant?: TerminalAssistantMetadata;
  toolSignals: MaterialProgressSignals;
  hadMaterialProgressThisRun: boolean;
  hadDirectActionToolThisRun?: boolean;
  piVersion: string;
  system2Version: string;
  nowIso: string;
}

export interface ContinuationDecision {
  decision: "continue" | "settle" | "stall";
  reason: string;
  nextState: WorkflowState;
  stateChanged: boolean;
  diagnostic: SettlementDiagnostic;
  continuationPrompt?: string;
  stallMessage?: string;
}

export interface UserInputClassification {
  activatesSystem2: boolean;
  isStatusRequest: boolean;
  isExplicitStopOrPause: boolean;
  isExplicitExit: boolean;
  isExplicitResume: boolean;
  stopReason?: string;
}

export function createInactiveState(nowIso = ""): WorkflowState {
  return {
    version: 1,
    active: false,
    objectiveId: "",
    objective: "",
    status: "inactive",
    tasks: [],
    budget: {
      noProgressCount: 0,
      maxNoProgress: DEFAULT_MAX_NO_PROGRESS,
      totalInterventions: 0,
      maxTotalInterventions: DEFAULT_MAX_TOTAL_INTERVENTIONS,
      lastProgressFingerprint: "",
    },
    updatedAt: nowIso,
  };
}

export function createActivatedState(
  objective: string,
  nowIso: string,
  objectiveId?: string,
): WorkflowState {
  const cleanObjective = objective.trim() || "System2 workflow";
  const resolvedId = objectiveId?.trim() || `s2-${Date.now().toString(36)}`;
  return {
    ...createInactiveState(nowIso),
    active: true,
    objectiveId: resolvedId,
    objective: cleanObjective,
    status: "awaiting_approval",
    updatedAt: nowIso,
  };
}

export function isWorkflowOpenForCompactionReminder(state: WorkflowState): boolean {
  if (!state.active) return false;
  if (state.status === "inactive" || state.status === "completed") return false;
  if (state.status === "paused" && state.pauseReason === "user_cancelled") return false;
  return true;
}

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function normalizeStringArray(values: unknown): string[] {
  if (!Array.isArray(values)) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of values) {
    if (typeof item !== "string") continue;
    const trimmed = item.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

function cloneTask(task: WorkflowTask): WorkflowTask {
  return {
    ...task,
    dependsOn: [...task.dependsOn],
    blocker: task.blocker ? { ...task.blocker } : undefined,
    evidence: task.evidence ? [...task.evidence] : undefined,
  };
}

function cloneUserInputOption(opt: UserInputOption): UserInputOption {
  return { ...opt };
}

function clonePendingRequest(req: PendingUserRequest): PendingUserRequest {
  return {
    ...req,
    options: req.options ? req.options.map(cloneUserInputOption) : undefined,
    affectedTaskIds: [...req.affectedTaskIds],
  };
}

function cloneRecordedDecision(dec: RecordedDecision): RecordedDecision {
  return {
    ...dec,
    options: dec.options ? dec.options.map(cloneUserInputOption) : undefined,
    affectedTaskIds: [...dec.affectedTaskIds],
  };
}

export function cloneWorkflowState(state: WorkflowState): WorkflowState {
  return {
    ...state,
    authorization: state.authorization
      ? {
          ...state.authorization,
          authorizedTasks: [...state.authorization.authorizedTasks],
          authorizedSnapshotTaskIds: state.authorization.authorizedSnapshotTaskIds
            ? [...state.authorization.authorizedSnapshotTaskIds]
            : undefined,
          exclusions: [...state.authorization.exclusions],
          stopAfterTasks: [...state.authorization.stopAfterTasks],
        }
      : undefined,
    tasks: state.tasks.map(cloneTask),
    pendingRequest: state.pendingRequest ? clonePendingRequest(state.pendingRequest) : undefined,
    recordedDecisions: state.recordedDecisions
      ? state.recordedDecisions.map(cloneRecordedDecision)
      : undefined,
    budget: { ...state.budget },
  };
}

export function formatWorkflowStatusText(state: WorkflowState): string | undefined {
  if (!state.active || state.status === "inactive" || state.status === "completed") {
    return undefined;
  }
  const rawObjective = (state.objective || state.objectiveId || "workflow").replace(/\s+/g, " ").trim();
  const objective = rawObjective.length > 48 ? `${rawObjective.slice(0, 45)}...` : rawObjective;
  const analysis = analyzeTaskGraph(state);
  const totalAuth = analysis.authorizedTasks.length;
  const doneAuth = analysis.authorizedTasks.filter(
    (t) =>
      (t.status === "done" && t.verificationStatus !== "pending" && t.verificationStatus !== "failed") ||
      t.status === "skipped" ||
      t.status === "deferred",
  ).length;
  const progress = totalAuth > 0 ? ` (${doneAuth}/${totalAuth})` : "";

  let label: string;
  switch (state.status) {
    case "executing":
      label = "executing";
      break;
    case "awaiting_approval":
      label = state.pendingRequest?.status === "cancelled" || state.pendingRequest?.status === "timed_out"
        ? "awaiting approval (paused)"
        : "awaiting approval";
      break;
    case "awaiting_decision":
      label = state.pendingRequest?.status === "cancelled" || state.pendingRequest?.status === "timed_out"
        ? "waiting for input (paused)"
        : "waiting for input";
      break;
    case "paused":
      label = state.pauseReason === "user_cancelled"
        ? "paused (cancelled)"
        : state.pauseReason?.startsWith("explicit_stop_boundary:")
          ? "paused (stop boundary)"
          : "paused";
      break;
    case "ready_for_gate5":
      label = "ready for Gate 5";
      break;
    case "stalled":
      label = "stalled";
      break;
    default:
      label = state.status;
  }
  return `System2 [${label}] ${objective}${progress}`;
}

function isValidWorkflowState(data: unknown): data is WorkflowState {
  if (!isObjectRecord(data)) return false;
  if (data.version !== 1) return false;
  if (typeof data.active !== "boolean") return false;
  if (typeof data.status !== "string") return false;
  if (!Array.isArray(data.tasks)) return false;
  if (!isObjectRecord(data.budget)) return false;
  return true;
}

function isValidSettlementDiagnostic(data: unknown): data is SettlementDiagnostic {
  if (!isObjectRecord(data)) return false;
  return (
    typeof data.timestamp === "string" &&
    typeof data.decision === "string" &&
    typeof data.reason === "string"
  );
}

export function reconstructWorkflowStateFromBranch(branchEntries: readonly BranchEntryLike[]): {
  state: WorkflowState;
  lastSettlement?: SettlementDiagnostic;
  latestCompactionIndex: number;
  latestStateIndex: number;
  latestContextReminderIndex: number;
} {
  let state = createInactiveState();
  let lastSettlement: SettlementDiagnostic | undefined;
  let latestCompactionIndex = -1;
  let latestStateIndex = -1;
  let latestContextReminderIndex = -1;

  for (let i = 0; i < branchEntries.length; i++) {
    const entry = branchEntries[i];
    if (entry.type === "compaction") {
      latestCompactionIndex = i;
    } else if (entry.type === "custom" && entry.customType === WORKFLOW_STATE_ENTRY_TYPE) {
      if (isValidWorkflowState(entry.data)) {
        state = cloneWorkflowState(entry.data);
        latestStateIndex = i;
      }
    } else if (entry.type === "custom" && entry.customType === SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE) {
      if (isValidSettlementDiagnostic(entry.data)) {
        lastSettlement = { ...entry.data };
      }
    } else if (entry.type === "custom_message" && entry.customType === COMPACTION_REMINDER_TYPE) {
      latestContextReminderIndex = i;
    }
  }

  return {
    state,
    lastSettlement,
    latestCompactionIndex,
    latestStateIndex,
    latestContextReminderIndex,
  };
}

function extractUserMessageText(content: unknown): string {
  if (typeof content === "string") return content.trim();
  if (Array.isArray(content)) {
    return content
      .filter((part): part is { type: string; text?: string } => isObjectRecord(part) && part.type === "text")
      .map((part) => (typeof part.text === "string" ? part.text : ""))
      .join("\n")
      .trim();
  }
  return "";
}

export function collectActiveBranchUserMessages(
  branchEntries: readonly BranchEntryLike[],
): Array<{ id: string; text: string }> {
  const out: Array<{ id: string; text: string }> = [];
  for (let i = 0; i < branchEntries.length; i++) {
    const entry = branchEntries[i];
    if (entry.type !== "message" || entry.message?.role !== "user") continue;
    const id = typeof entry.id === "string" && entry.id.trim() ? entry.id.trim() : `user-entry-${i}`;
    out.push({ id, text: extractUserMessageText(entry.message.content) });
  }
  return out;
}

export function validateAuthorizationProvenance(
  auth: AuthorizationPatch,
  branchEntries: readonly BranchEntryLike[],
  nowIso: string,
  recordedDecisions?: readonly RecordedDecision[],
): { ok: true; authorization: AuthorizationProvenance } | { ok: false; error: string } {
  if (auth.source !== "user_message" && auth.source !== "recorded_decision") {
    return {
      ok: false,
      error: "Authorization provenance source must be 'user_message' or 'recorded_decision'.",
    };
  }
  const rawReference = typeof auth.reference === "string" ? auth.reference.trim() : "";
  const summary = typeof auth.summary === "string" ? auth.summary.trim() : "";
  if (!rawReference) {
    return {
      ok: false,
      error: "Authorization provenance requires a non-empty reference (user message entry ID or recorded decision path).",
    };
  }
  if (!summary) {
    return {
      ok: false,
      error: "Authorization provenance requires a non-empty summary grounded in the user's instruction or decision record.",
    };
  }
  const authorizedTasks = normalizeStringArray(auth.authorizedTasks);
  if (authorizedTasks.length === 0) {
    return {
      ok: false,
      error: "Authorization must name at least one authorized task ID or '*'.",
    };
  }

  let resolvedReference = rawReference;
  if (auth.source === "user_message") {
    const userMessages = collectActiveBranchUserMessages(branchEntries);
    if (userMessages.length === 0) {
      return {
        ok: false,
        error: "Cannot record user_message authorization without an actual user message on the active session branch.",
      };
    }
    if (rawReference === "latest") {
      resolvedReference = userMessages[userMessages.length - 1].id;
    } else {
      const matched = userMessages.find((msg) => msg.id === rawReference);
      if (!matched) {
        return {
          ok: false,
          error: `Referenced user message entry '${rawReference}' was not found on the active session branch. Assistant prose cannot create or narrow user authorization.`,
        };
      }
    }
  } else if (rawReference.startsWith(RECORDED_DECISION_REF_PREFIX)) {
    const decisionId = rawReference.slice(RECORDED_DECISION_REF_PREFIX.length).trim();
    const matchedDecision = decisionId
      ? recordedDecisions?.find((item) => item.id === decisionId)
      : undefined;
    if (!matchedDecision) {
      return {
        ok: false,
        error: `Referenced UI decision '${rawReference}' was not found among answered decisions on this session branch. Cancelled or unanswered requests grant no authorization.`,
      };
    }
  }

  return {
    ok: true,
    authorization: {
      source: auth.source,
      reference: resolvedReference,
      summary,
      authorizedTasks,
      exclusions: normalizeStringArray(auth.exclusions),
      stopAfterTasks: normalizeStringArray(auth.stopAfterTasks),
      recordedAt: nowIso,
    },
  };
}

function isTaskWithinAuthorization(task: WorkflowTask, auth?: AuthorizationProvenance): boolean {
  if (!task.authorized || !auth) return false;
  if (auth.authorizedTasks.includes(task.id)) return true;
  if (auth.authorizedTasks.includes("*")) {
    if (auth.authorizedSnapshotTaskIds && auth.authorizedSnapshotTaskIds.length > 0) {
      return auth.authorizedSnapshotTaskIds.includes(task.id);
    }
    return true;
  }
  return false;
}

export function analyzeTaskGraph(state: WorkflowState): TaskGraphAnalysis {
  const byId = new Map<string, WorkflowTask>();
  for (const task of state.tasks) {
    byId.set(task.id, task);
  }

  const authorizedTasks = state.tasks.filter((task) => isTaskWithinAuthorization(task, state.authorization));
  const missingAuthorizedTaskIds: string[] = [];
  if (state.authorization) {
    for (const id of state.authorization.authorizedTasks) {
      if (id !== "*" && !byId.has(id)) {
        missingAuthorizedTaskIds.push(id);
      }
    }
  }
  const stopAfterSet = new Set(state.authorization?.stopAfterTasks ?? []);

  const stopBoundaryReached: string[] = [];
  for (const task of authorizedTasks) {
    if (
      stopAfterSet.has(task.id) &&
      task.status === "done" &&
      task.verificationStatus !== "pending" &&
      task.verificationStatus !== "failed"
    ) {
      stopBoundaryReached.push(task.id);
    }
  }

  const pendingRequestAffectedIds = new Set(
    state.pendingRequest &&
      (state.pendingRequest.status === "pending" ||
        state.pendingRequest.status === "cancelled" ||
        state.pendingRequest.status === "timed_out")
      ? state.pendingRequest.affectedTaskIds
      : [],
  );
  const unappliedDecisionAffectedIds = new Set<string>();
  for (const decision of state.recordedDecisions ?? []) {
    if (decision.applied === false) {
      for (const id of decision.affectedTaskIds) {
        unappliedDecisionAffectedIds.add(id);
      }
    }
  }

  const blockedCache = new Map<string, { blocked: boolean; requiresDecision: boolean }>();
  const visiting = new Set<string>();

  function evaluateBlockStatus(taskId: string): { blocked: boolean; requiresDecision: boolean } {
    const cached = blockedCache.get(taskId);
    if (cached) return cached;
    if (visiting.has(taskId)) {
      return { blocked: true, requiresDecision: false };
    }
    visiting.add(taskId);
    const task = byId.get(taskId);
    if (!task) {
      visiting.delete(taskId);
      return { blocked: false, requiresDecision: false };
    }
    const blockedByPendingRequest = pendingRequestAffectedIds.has(taskId);
    const blockedByUnappliedDecision = unappliedDecisionAffectedIds.has(taskId);
    if (task.status === "blocked" || blockedByPendingRequest || blockedByUnappliedDecision) {
      const result = {
        blocked: true,
        requiresDecision: Boolean(task.blocker?.requiresUserDecision) || blockedByPendingRequest,
      };
      blockedCache.set(taskId, result);
      visiting.delete(taskId);
      return result;
    }
    let blocked = false;
    let requiresDecision = false;
    for (const depId of task.dependsOn) {
      const dep = byId.get(depId);
      if (!dep) {
        // Fail closed: an unknown dependency ID blocks the task rather than counting as satisfied.
        blocked = true;
        continue;
      }
      if (dep.status === "done" || dep.status === "skipped") continue;
      const depBlock = evaluateBlockStatus(depId);
      if (depBlock.blocked) {
        blocked = true;
        if (depBlock.requiresDecision) requiresDecision = true;
      }
    }
    const result = { blocked, requiresDecision };
    blockedCache.set(taskId, result);
    visiting.delete(taskId);
    return result;
  }

  const runnableTasks: WorkflowTask[] = [];
  const verificationPendingTasks: WorkflowTask[] = [];
  const blockedTasks: WorkflowTask[] = [];
  const unfinishedAuthorizedTasks: WorkflowTask[] = [];

  for (const task of authorizedTasks) {
    if (task.status === "skipped" || task.status === "deferred") continue;

    if (task.status === "done") {
      if (task.verificationStatus === "pending" || task.verificationStatus === "failed") {
        unfinishedAuthorizedTasks.push(task);
        if (
          task.blocker ||
          pendingRequestAffectedIds.has(task.id) ||
          unappliedDecisionAffectedIds.has(task.id)
        ) {
          blockedTasks.push(task);
        } else {
          verificationPendingTasks.push(task);
        }
      }
      continue;
    }

    unfinishedAuthorizedTasks.push(task);
    const blockStatus = evaluateBlockStatus(task.id);
    if (blockStatus.blocked) {
      blockedTasks.push(task);
      continue;
    }

    const prereqsSatisfied = task.dependsOn.every((depId) => {
      const dep = byId.get(depId);
      if (!dep) return false;
      if (dep.status === "skipped") return true;
      return (
        dep.status === "done" &&
        dep.verificationStatus !== "pending" &&
        dep.verificationStatus !== "failed"
      );
    });
    if (prereqsSatisfied) {
      runnableTasks.push(task);
    }
  }

  const allRemainingBlockedOnDecision =
    unfinishedAuthorizedTasks.length > 0 &&
    runnableTasks.length === 0 &&
    verificationPendingTasks.length === 0 &&
    unfinishedAuthorizedTasks.every((task) => {
      if (task.blocker?.requiresUserDecision || pendingRequestAffectedIds.has(task.id)) return true;
      return evaluateBlockStatus(task.id).requiresDecision;
    });

  return {
    authorizedTasks,
    missingAuthorizedTaskIds,
    runnableTasks,
    verificationPendingTasks,
    blockedTasks,
    unfinishedAuthorizedTasks,
    stopBoundaryReached,
    allRemainingBlockedOnDecision,
  };
}

export function hasConcreteOutstandingDecision(
  state: WorkflowState,
  _analysis?: TaskGraphAnalysis,
): boolean {
  return Boolean(
    state.pendingRequest &&
      state.pendingRequest.question.trim() &&
      (state.pendingRequest.delivery === "interactive_ui" || state.pendingRequest.delivery === "text_fallback"),
  );
}

export function getUnappliedRecordedDecisions(state: WorkflowState): RecordedDecision[] {
  return (state.recordedDecisions ?? []).filter((d) => d.applied === false);
}

function normalizeForContainment(text: string): string {
  return text.replace(/\s+/g, " ").trim().toLowerCase();
}

export function terminalTextPresentsPendingRequest(
  assistantText: string | undefined,
  req: PendingUserRequest,
): boolean {
  if (!assistantText || !assistantText.trim()) return false;
  const haystack = normalizeForContainment(assistantText);
  const requiredParts: string[] = [req.whyBlocked, req.question];
  if (req.kind === "choice" && req.options && req.options.length > 0) {
    for (const opt of req.options) {
      requiredParts.push(opt.label);
    }
  }
  if (req.kind === "external_action") {
    if (req.requiredAction) requiredParts.push(req.requiredAction);
    if (req.confirmationNeeded) requiredParts.push(req.confirmationNeeded);
  }
  return requiredParts.every((part) => {
    const needle = normalizeForContainment(part);
    return !needle || haystack.includes(needle);
  });
}

function isGroundedPauseReason(reason: string | undefined): boolean {
  if (!reason) return false;
  return (
    reason === "user_cancelled" ||
    reason === "user_requested_pause" ||
    reason === "user_input_cancelled" ||
    reason.startsWith("explicit_stop_boundary:")
  );
}

function hasUserPauseDirectiveOnBranch(branchEntries: readonly BranchEntryLike[]): boolean {
  let latestPauseUserIndex = -1;
  let latestExecutingIndex = -1;
  for (let i = 0; i < branchEntries.length; i++) {
    const entry = branchEntries[i];
    if (entry.type === "message" && entry.message?.role === "user") {
      const text = extractUserMessageText(entry.message.content);
      if (classifyUserInput(text).isExplicitStopOrPause) {
        latestPauseUserIndex = i;
      }
    } else if (
      entry.type === "custom" &&
      entry.customType === WORKFLOW_STATE_ENTRY_TYPE &&
      isValidWorkflowState(entry.data) &&
      entry.data.active &&
      entry.data.status === "executing"
    ) {
      latestExecutingIndex = i;
    }
  }
  return latestPauseUserIndex >= 0 && latestPauseUserIndex >= latestExecutingIndex;
}

export function isWorkflowTrulyInactiveOrEnded(state: WorkflowState): boolean {
  if (!state.active && state.status === "inactive") {
    if (state.pauseReason === "user_exited_workflow") return true;
    if (!state.authorization && state.tasks.length === 0) return true;
    const analysis = analyzeTaskGraph(state);
    return (
      analysis.unfinishedAuthorizedTasks.length === 0 &&
      analysis.missingAuthorizedTaskIds.length === 0 &&
      (!state.authorization || analysis.authorizedTasks.length > 0)
    );
  }
  if (state.status === "completed") {
    if (!state.authorization) {
      return (
        state.tasks.length === 0 ||
        state.tasks.every((t) => t.status === "done" || t.status === "skipped" || t.status === "deferred")
      );
    }
    const analysis = analyzeTaskGraph(state);
    return (
      analysis.authorizedTasks.length > 0 &&
      analysis.missingAuthorizedTaskIds.length === 0 &&
      analysis.unfinishedAuthorizedTasks.length === 0
    );
  }
  if (state.status === "paused" && state.pauseReason === "user_cancelled") {
    return true;
  }
  return false;
}

export function computeMaterialProgressFingerprint(
  state: WorkflowState,
  toolSignals: MaterialProgressSignals,
): string {
  const taskPart = state.tasks
    .filter((task) => isTaskWithinAuthorization(task, state.authorization))
    .map((task) => {
      const blockerTag = task.blocker
        ? `blocked:${task.blocker.requiresUserDecision ? "decision" : "other"}`
        : "clear";
      return `${task.id}=${task.status}/${task.verificationStatus ?? "none"}/${blockerTag}`;
    })
    .sort()
    .join("|");
  const parts = [
    `obj:${state.objectiveId}`,
    `tasks:${taskPart}`,
    `specialists:${toolSignals.completedSpecialistCalls}`,
    `actions:${toolSignals.successfulActionToolCalls}`,
  ];
  if (state.pendingRequest) {
    parts.push(`pending:${state.pendingRequest.id}=${state.pendingRequest.status}/${state.pendingRequest.delivery}`);
  }
  if (state.recordedDecisions && state.recordedDecisions.length > 0) {
    parts.push(
      `decisions:${state.recordedDecisions.map((d) => `${d.id}=${d.applied === false ? "unapplied" : "applied"}`).join(",")}`,
    );
  }
  return parts.join(";");
}

function findLatestBranchIndices(branchEntries: readonly BranchEntryLike[]): {
  latestUserMessageIndex: number;
  latestStallIndex: number;
} {
  let latestUserMessageIndex = -1;
  let latestStallIndex = -1;
  for (let i = 0; i < branchEntries.length; i++) {
    const entry = branchEntries[i];
    if (entry.type === "message" && entry.message?.role === "user") {
      latestUserMessageIndex = i;
    } else if (
      entry.type === "custom" &&
      entry.customType === WORKFLOW_STATE_ENTRY_TYPE &&
      isValidWorkflowState(entry.data) &&
      entry.data.status === "stalled"
    ) {
      latestStallIndex = i;
    }
  }
  return { latestUserMessageIndex, latestStallIndex };
}

export function applyWorkflowPatch(
  prev: WorkflowState,
  patch: WorkflowStatePatch,
  branchEntries: readonly BranchEntryLike[],
  nowIso: string,
): { ok: true; state: WorkflowState } | { ok: false; error: string } {
  if (!prev.active || prev.status === "inactive" || prev.status === "completed") {
    return {
      ok: false,
      error:
        "Cannot activate or update System2 workflow state when no System2 workflow is active on this branch; invoke /system2 <task> explicitly first.",
    };
  }

  const next = cloneWorkflowState(prev);

  if (patch.objectiveId !== undefined) {
    const newId = patch.objectiveId.trim();
    const isInitialAutoAssignedId =
      next.status === "awaiting_approval" &&
      !next.authorization &&
      next.tasks.length === 0 &&
      next.objectiveId.startsWith("s2-");
    if (
      newId &&
      next.active &&
      next.objectiveId &&
      newId !== next.objectiveId &&
      !isInitialAutoAssignedId
    ) {
      return {
        ok: false,
        error: `Cannot switch objectiveId from '${next.objectiveId}' to '${newId}' inside an active workflow; start a new workflow with /system2.`,
      };
    }
    if (newId) {
      next.objectiveId = newId;
    }
  }
  if (patch.objective !== undefined) {
    next.objective = patch.objective.trim();
    if (!next.objectiveId && next.objective) {
      next.objectiveId = `obj-${next.objective.toLowerCase().replace(/[^a-z0-9]+/g, "-").slice(0, 40)}`;
    }
  }

  const hadPriorAuthorization = Boolean(next.authorization);
  const priorAuthorization = next.authorization;
  const hasNewAuthorization = patch.authorization !== undefined;

  if (patch.authorization !== undefined) {
    const validated = validateAuthorizationProvenance(
      patch.authorization,
      branchEntries,
      nowIso,
      next.recordedDecisions,
    );
    if (!validated.ok) return validated;
    next.authorization = validated.authorization;
  }

  if (patch.tasks !== undefined) {
    const existingById = new Map<string, WorkflowTask>();
    for (const task of next.tasks) {
      existingById.set(task.id, task);
    }

    if (patch.replaceTasks && hadPriorAuthorization && !hasNewAuthorization) {
      const incomingIds = new Set(patch.tasks.map((item) => item.id.trim()).filter(Boolean));
      for (const prevTask of next.tasks) {
        if (isTaskWithinAuthorization(prevTask, priorAuthorization) && !incomingIds.has(prevTask.id)) {
          return {
            ok: false,
            error: `Cannot drop previously authorized task '${prevTask.id}' via replaceTasks without new user authorization provenance.`,
          };
        }
      }
    }

    const updatedOrder: string[] = patch.replaceTasks ? [] : next.tasks.map((t) => t.id);
    const mergedById = new Map<string, WorkflowTask>(patch.replaceTasks ? [] : existingById);

    for (const item of patch.tasks) {
      const id = item.id.trim();
      if (!id) {
        return { ok: false, error: "Every workflow task must have a non-empty id." };
      }
      const existing = existingById.get(id);
      if (existing?.authorized === true && item.authorized === false && !hasNewAuthorization) {
        return {
          ok: false,
          error: `Cannot narrow previously authorized task '${id}' without new user authorization provenance.`,
        };
      }
      if (
        existing &&
        isTaskWithinAuthorization(existing, priorAuthorization) &&
        (item.status === "skipped" || item.status === "deferred") &&
        existing.status !== item.status &&
        !hasNewAuthorization
      ) {
        return {
          ok: false,
          error: `Cannot mark authorized task '${id}' as '${item.status}' without new user authorization provenance.`,
        };
      }
      if (existing?.authorized === false && item.authorized === true && !hasNewAuthorization) {
        return {
          ok: false,
          error: `Cannot widen unauthorized task '${id}' to authorized without new user authorization provenance.`,
        };
      }

      const explicitlyNamedInPriorAuth = Boolean(
        priorAuthorization &&
          (priorAuthorization.authorizedTasks.includes(id) ||
            priorAuthorization.authorizedSnapshotTaskIds?.includes(id)),
      );
      if (!existing && hadPriorAuthorization && !hasNewAuthorization && item.authorized === true && !explicitlyNamedInPriorAuth) {
        return {
          ok: false,
          error: `Cannot add newly authorized task '${id}' without new user authorization provenance.`,
        };
      }

      const defaultAuthorized = existing
        ? existing.authorized
        : hasNewAuthorization || !hadPriorAuthorization || explicitlyNamedInPriorAuth;

      const merged: WorkflowTask = {
        id,
        title: item.title !== undefined ? item.title : existing?.title,
        status: item.status ?? existing?.status ?? "pending",
        dependsOn: item.dependsOn !== undefined ? normalizeStringArray(item.dependsOn) : (existing?.dependsOn ?? []),
        authorized: item.authorized !== undefined ? item.authorized : defaultAuthorized,
        blocker:
          item.blocker === null
            ? undefined
            : item.blocker !== undefined
              ? { ...item.blocker }
              : existing?.blocker,
        verificationStatus: item.verificationStatus ?? existing?.verificationStatus,
        evidence:
          item.evidence !== undefined
            ? normalizeStringArray([...(existing?.evidence ?? []), ...item.evidence])
            : existing?.evidence,
      };
      mergedById.set(id, merged);
      if (!updatedOrder.includes(id)) {
        updatedOrder.push(id);
      }
    }
    next.tasks = updatedOrder
      .map((id) => mergedById.get(id))
      .filter((task): task is WorkflowTask => task !== undefined);
  }

  // Snapshot task IDs covered by "*" at authorization time so tasks added later cannot silently enter scope.
  if (hasNewAuthorization && next.authorization && next.authorization.authorizedTasks.includes("*")) {
    const snapshotIds = next.tasks.filter((task) => task.authorized).map((task) => task.id);
    if (snapshotIds.length > 0) {
      next.authorization.authorizedSnapshotTaskIds = snapshotIds;
    }
  }

  if (patch.pendingRequest === null) {
    next.pendingRequest = undefined;
  } else if (next.pendingRequest && patch.status === "executing") {
    const userMsgs = collectActiveBranchUserMessages(branchEntries);
    const latestUserId = userMsgs.length > 0 ? userMsgs[userMsgs.length - 1].id : undefined;
    if (latestUserId && latestUserId !== next.pendingRequest.lastUserMessageId) {
      next.pendingRequest = undefined;
      if (next.pauseReason === "user_input_cancelled") {
        next.pauseReason = undefined;
      }
    }
  }

  // Mark unapplied recorded user decisions as applied when the lead updates their affected scope or cites their provenance.
  if (next.recordedDecisions && next.recordedDecisions.length > 0) {
    const patchedTaskIds = new Set((patch.tasks ?? []).map((item) => item.id.trim()).filter(Boolean));
    const authRef =
      patch.authorization?.source === "recorded_decision" ? patch.authorization.reference.trim() : undefined;
    for (const decision of next.recordedDecisions) {
      if (decision.applied !== false) continue;
      const citedByAuth = authRef === `${RECORDED_DECISION_REF_PREFIX}${decision.id}`;
      const touchedAffectedTask = decision.affectedTaskIds.some((id) => patchedTaskIds.has(id));
      const unscopedPatchApplied =
        decision.affectedTaskIds.length === 0 &&
        (patch.tasks !== undefined || patch.authorization !== undefined || patch.status !== undefined);
      if (citedByAuth || touchedAffectedTask || unscopedPatchApplied) {
        decision.applied = true;
      }
    }
  }

  if (patch.pauseReason !== undefined) {
    next.pauseReason = patch.pauseReason === null ? undefined : patch.pauseReason.trim() || undefined;
  }
  if (patch.stallReason !== undefined) {
    next.stallReason = patch.stallReason === null ? undefined : patch.stallReason.trim() || undefined;
  }
  if (patch.lastAttemptedAction !== undefined) {
    next.budget.lastAttemptedAction = patch.lastAttemptedAction.trim() || undefined;
  }
  if (patch.maxNoProgress !== undefined) {
    next.budget.maxNoProgress = Math.max(1, Math.floor(patch.maxNoProgress));
  }
  if (patch.maxTotalInterventions !== undefined) {
    next.budget.maxTotalInterventions = Math.max(1, Math.floor(patch.maxTotalInterventions));
  }

  const nextAnalysis = analyzeTaskGraph(next);
  const nextRunnableIds = [
    ...nextAnalysis.verificationPendingTasks.map((t) => t.id),
    ...nextAnalysis.runnableTasks.map((t) => t.id),
  ];
  const targetStatus: WorkflowStatus =
    patch.status !== undefined
      ? patch.status
      : patch.active === false
        ? "inactive"
        : next.status;
  const targetActive =
    patch.status === "inactive" || patch.status === "completed"
      ? false
      : patch.active !== undefined
        ? patch.active
        : patch.status !== undefined
          ? true
          : next.active;

  if (patch.status !== undefined) {
    if (
      prev.status === "stalled" &&
      patch.status !== "stalled" &&
      patch.status !== "inactive" &&
      patch.status !== "completed"
    ) {
      const { latestUserMessageIndex, latestStallIndex } = findLatestBranchIndices(branchEntries);
      if (latestStallIndex < 0 || latestUserMessageIndex <= latestStallIndex) {
        return {
          ok: false,
          error: "Cannot leave 'stalled' status without a new user message after the stall.",
        };
      }
    }
    if (patch.status === "executing" && !next.authorization) {
      return {
        ok: false,
        error: "Cannot enter 'executing' status without recorded authorization provenance.",
      };
    }
  }

  // Consistency checks against recorded tasks, authorization, and user directives.
  if (patch.status === "ready_for_gate5") {
    if (!next.authorization) {
      return {
        ok: false,
        error: "Cannot enter 'ready_for_gate5' without recorded authorization provenance and completed authorized tasks.",
      };
    }
    if (nextAnalysis.authorizedTasks.length === 0 || nextAnalysis.missingAuthorizedTaskIds.length > 0) {
      return {
        ok: false,
        error:
          "Cannot enter 'ready_for_gate5' while authorized tasks are unrecorded or missing from workflow state" +
          (nextAnalysis.missingAuthorizedTaskIds.length > 0
            ? ` (missing: ${nextAnalysis.missingAuthorizedTaskIds.join(", ")})`
            : "") +
          ".",
      };
    }
    if (nextAnalysis.unfinishedAuthorizedTasks.length > 0) {
      return {
        ok: false,
        error: `Cannot enter 'ready_for_gate5' while authorized tasks remain unfinished or unverified (${nextAnalysis.unfinishedAuthorizedTasks.map((t) => t.id).join(", ")}).`,
      };
    }
  }

  if (patch.status === "completed") {
    if (next.authorization) {
      if (nextAnalysis.authorizedTasks.length === 0 || nextAnalysis.missingAuthorizedTaskIds.length > 0) {
        return {
          ok: false,
          error:
            "Cannot mark workflow 'completed' while authorized tasks are unrecorded or missing from workflow state" +
            (nextAnalysis.missingAuthorizedTaskIds.length > 0
              ? ` (missing: ${nextAnalysis.missingAuthorizedTaskIds.join(", ")})`
              : "") +
            ".",
        };
      }
      if (nextAnalysis.unfinishedAuthorizedTasks.length > 0) {
        return {
          ok: false,
          error: `Cannot mark workflow 'completed' while authorized tasks remain unfinished or unverified (${nextAnalysis.unfinishedAuthorizedTasks.map((t) => t.id).join(", ")}).`,
        };
      }
    } else {
      const unfinished = next.tasks.filter(
        (t) => t.status !== "done" && t.status !== "skipped" && t.status !== "deferred",
      );
      if (next.tasks.length === 0 || unfinished.length > 0) {
        return {
          ok: false,
          error:
            unfinished.length > 0
              ? `Cannot mark workflow 'completed' while tasks remain unfinished (${unfinished.map((t) => t.id).join(", ")}).`
              : "Cannot mark workflow 'completed' with no recorded authorization or completed tasks; record the completed work or let the user exit the workflow.",
        };
      }
    }
  }

  if ((patch.status === "inactive" || patch.active === false) && patch.status !== "completed") {
    if (
      next.authorization &&
      (nextAnalysis.unfinishedAuthorizedTasks.length > 0 || nextAnalysis.missingAuthorizedTaskIds.length > 0) &&
      next.pauseReason !== "user_exited_workflow"
    ) {
      const remaining = [
        ...nextAnalysis.unfinishedAuthorizedTasks.map((t) => t.id),
        ...nextAnalysis.missingAuthorizedTaskIds,
      ];
      return {
        ok: false,
        error: `Cannot deactivate or mark workflow 'inactive' while authorized unfinished tasks remain (${remaining.join(", ")}). Complete the authorized scope, record a user-authorized scope reduction, or let the user explicitly exit the workflow.`,
      };
    }
  }

  if (patch.status === "awaiting_decision") {
    if (next.authorization && nextRunnableIds.length > 0 && nextAnalysis.stopBoundaryReached.length === 0) {
      return {
        ok: false,
        error: `Cannot set status to 'awaiting_decision' while independent authorized runnable work remains (${nextRunnableIds.join(", ")}). Record scoped blockers on the affected tasks and finish independent authorized work first.`,
      };
    }
    if (!hasConcreteOutstandingDecision(next)) {
      return {
        ok: false,
        error:
          "Cannot set status to 'awaiting_decision' without an actually delivered user-input request; call system2_request_user_input to present the question (via interactive UI or textual fallback) before waiting.",
      };
    }
  }

  if (patch.status === "awaiting_approval") {
    if (next.authorization && nextRunnableIds.length > 0 && nextAnalysis.stopBoundaryReached.length === 0) {
      return {
        ok: false,
        error: `Cannot return to 'awaiting_approval' while valid authorization already covers runnable tasks (${nextRunnableIds.join(", ")}). Reuse the existing approval and continue executing.`,
      };
    }
  }

  if (patch.status === "paused") {
    if (next.authorization && nextRunnableIds.length > 0 && nextAnalysis.stopBoundaryReached.length === 0) {
      const grounded =
        next.pauseReason === "user_cancelled" ||
        (next.pauseReason === "user_input_cancelled" &&
          (next.pendingRequest?.status === "cancelled" || next.pendingRequest?.status === "timed_out")) ||
        hasUserPauseDirectiveOnBranch(branchEntries);
      if (!grounded) {
        return {
          ok: false,
          error: `Cannot pause an active workflow while authorized runnable tasks remain (${nextRunnableIds.join(", ")}) without an explicit user pause directive or reached stopAfterTasks boundary.`,
        };
      }
    }
  }

  next.status = targetStatus;
  next.active = targetActive;
  if (next.status === "executing") {
    if (next.pauseReason === "user_input_cancelled" && !next.pendingRequest) {
      next.pauseReason = undefined;
    }
  }
  if (next.status === "completed" || next.status === "ready_for_gate5") {
    next.pendingRequest = undefined;
  }

  next.updatedAt = nowIso;
  return { ok: true, state: next };
}

function parseTextPhase(textSignature: unknown): string | undefined {
  if (typeof textSignature !== "string" || !textSignature.trim()) return undefined;
  try {
    const parsed = JSON.parse(textSignature) as unknown;
    if (isObjectRecord(parsed) && typeof parsed.phase === "string" && parsed.phase.trim()) {
      return parsed.phase.trim();
    }
  } catch {
    // Non-JSON signatures carry opaque IDs without phase metadata.
  }
  return undefined;
}

export function extractTerminalAssistantMetadata(
  messages: readonly unknown[],
): TerminalAssistantMetadata | undefined {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (!isObjectRecord(msg) || msg.role !== "assistant") continue;
    const content = Array.isArray(msg.content) ? msg.content : [];
    let toolCallCount = 0;
    const textPhases: string[] = [];
    const textParts: string[] = [];
    for (const part of content) {
      if (!isObjectRecord(part)) continue;
      if (part.type === "toolCall") {
        toolCallCount++;
      } else if (part.type === "text") {
        if (typeof part.text === "string" && part.text.trim()) {
          textParts.push(part.text.trim());
        }
        const phase = parseTextPhase(part.textSignature);
        if (phase && !textPhases.includes(phase)) {
          textPhases.push(phase);
        }
      }
    }
    const fullText = textParts.join("\n").trim() || undefined;
    const preview = textParts.join(" ").slice(0, 200) || undefined;
    return {
      provider: typeof msg.provider === "string" ? msg.provider : undefined,
      api: typeof msg.api === "string" ? msg.api : undefined,
      model: typeof msg.model === "string" ? msg.model : undefined,
      responseModel: typeof msg.responseModel === "string" ? msg.responseModel : undefined,
      stopReason: typeof msg.stopReason === "string" ? msg.stopReason : undefined,
      rawStopReason: typeof msg.rawStopReason === "string" ? msg.rawStopReason : undefined,
      endTurn: typeof msg.endTurn === "boolean" ? msg.endTurn : undefined,
      toolCallCount,
      hasToolCalls: toolCallCount > 0,
      textPhases,
      textPreview: preview,
      fullText,
    };
  }
  return undefined;
}

export function classifyUserInput(rawText: string): UserInputClassification {
  const text = rawText.trim();
  const activatesSystem2 = /^\/system2(?:\s|$)/.test(text);
  const lower = text.toLowerCase();
  const isQuestion = /\?\s*$/.test(text);

  const negatedStop = /\b(don't stop|do not stop|never stop|without stopping|premature stop)\b/.test(lower);
  const negatedExit = /\b(?:don't|do not|never)\s+(?:exit|leave|quit|end|cancel|abort|close|deactivate)\b/.test(lower);
  const explicitExitDirective =
    !activatesSystem2 &&
    !isQuestion &&
    !negatedExit &&
    (/^(?:please\s+)?(?:exit|leave|quit|end|terminate|close|deactivate|cancel|abort)\s+(?:the\s+)?(?:system2(?:\s+workflow)?|workflow)(?:\s*(?:$|now\b|here\b|[.!?,]))/.test(
      lower,
    ) ||
      /^(?:please\s+)?(?:exit|leave|quit)\s+system2(?:\s*(?:$|now\b|[.!?,]))/.test(lower));

  const leadingStopDirective =
    /^(?:please\s+)?(?:pause|stop|halt|cancel|abort|hold\s+on|hold\s+off|wait\s+here)(?:\s*(?:$|now\b|here\b|for\s+now\b|this\b|the\s+(?:workflow|run|task|tasks|work|execution)\b|[.!?,]))/.test(
      lower,
    );
  const explicitStopClause =
    /\b(?:pause|stop|halt|cancel|abort)\s+(?:here|now|for\s+now|the\s+workflow|the\s+run|execution|work|after\s+this)\b/.test(
      lower,
    ) ||
    /\b(?:hold\s+on|wait\s+here)\b/.test(lower) ||
    /\b(?:and|then)\s+(?:pause|stop|halt|abort)(?:\s*(?:$|now\b|here\b|for\s+now\b|this\b|the\s+(?:workflow|run|task|tasks|work|execution)\b|[.!?,]))/.test(
      lower,
    );

  const isExplicitExit = explicitExitDirective;
  const isExplicitStopOrPause = !isExplicitExit && !negatedStop && (leadingStopDirective || explicitStopClause);

  const negatedOrDeferredResume =
    /\b(?:don't|do not|can't|cannot|couldn't|won't|wouldn't|shouldn't|mustn't|never|not|yet|later|tomorrow|tonight|eventually|unless|until|only\s+after|after\s+(?:i|we|you|approval|review|checking)|before\s+(?:i|we|you))\b/.test(
      lower,
    ) || /(?:^|\s)["'`]/.test(text);
  const immediateResumeDirective =
    /^(?:(?:please|ok(?:ay)?|yes|go\s+ahead(?:\s+and)?)[,\s]+)*(?:resume|unpause|continue|proceed|keep\s+going)(?:\s+without\s+stopping)?(?:\s+(?:(?:with\s+)?(?:the\s+)?(?:system2\s+)?(?:workflow|run|plan|tasks?|remaining\s+tasks?|authorized\s+(?:tasks?|work)|execution|work)|through\s+(?:the\s+)?(?:remaining\s+)?(?:tasks?|plan|work)))?(?:\s+(?:now|here|from\s+here|please|without\s+stopping))*[.!]*$/.test(
      lower,
    );
  const isExplicitResume =
    !activatesSystem2 &&
    !isExplicitExit &&
    !isExplicitStopOrPause &&
    !isQuestion &&
    !negatedOrDeferredResume &&
    immediateResumeDirective;

  const isStatusRequest =
    !activatesSystem2 &&
    !isExplicitExit &&
    !isExplicitStopOrPause &&
    (/\b(status|progress|where are we|how is it going|how's it going|what's left|what remains|update me)\b/.test(
      lower,
    ) ||
      /^status\??$/.test(lower));

  return {
    activatesSystem2,
    isStatusRequest,
    isExplicitStopOrPause,
    isExplicitExit,
    isExplicitResume,
    stopReason: isExplicitExit
      ? "user_exited_workflow"
      : isExplicitStopOrPause
        ? "user_requested_pause"
        : undefined,
  };
}

export function applyUserInputTransition(
  state: WorkflowState,
  rawText: string,
  nowIso: string,
): WorkflowState | null {
  const classified = classifyUserInput(rawText);

  if (state.active && classified.isExplicitExit) {
    const exited = cloneWorkflowState(state);
    exited.active = false;
    exited.status = "inactive";
    exited.pauseReason = "user_exited_workflow";
    exited.pendingRequest = undefined;
    exited.updatedAt = nowIso;
    return exited;
  }

  if (state.active && state.status === "executing" && classified.isExplicitStopOrPause) {
    const paused = cloneWorkflowState(state);
    paused.status = "paused";
    paused.pauseReason = classified.stopReason ?? "user_requested_pause";
    paused.updatedAt = nowIso;
    return paused;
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
      return resumed;
    }
  }

  return null;
}

function buildContinuationPrompt(
  state: WorkflowState,
  analysis: TaskGraphAnalysis,
  terminalAssistant: TerminalAssistantMetadata | undefined,
  interventionNumber: number,
  repairNote?: string,
  repairReason?: string,
): string {
  const verificationIds = analysis.verificationPendingTasks.map((t) => t.id);
  const runnableIds = analysis.runnableTasks.map((t) => t.id);
  const pendingAffected = new Set(state.pendingRequest?.affectedTaskIds ?? []);
  const blockedSummary = analysis.blockedTasks
    .map((t) => {
      const reason =
        t.blocker?.reason ??
        (pendingAffected.has(t.id) && state.pendingRequest
          ? `awaiting user input: ${state.pendingRequest.question}`
          : "blocked by dependency");
      return `${t.id} (${reason})`;
    })
    .join("; ");
  const lines = [
    `[System2 continuation check ${interventionNumber}/${state.budget.maxTotalInterventions}]`,
  ];
  if (repairNote) {
    lines.push(repairNote);
  } else {
    lines.push(
      `Authorized System2 workflow '${state.objective || state.objectiveId}' is still active and has unfinished authorized runnable work.`,
    );
  }
  if (state.authorization) {
    lines.push(
      `Authorization provenance: ${state.authorization.source} (${state.authorization.reference}) — ${state.authorization.summary}.`,
    );
    if (state.authorization.exclusions.length > 0) {
      lines.push(`Explicit exclusions: ${state.authorization.exclusions.join("; ")}.`);
    }
    if (state.authorization.stopAfterTasks.length > 0) {
      lines.push(`Explicit stop boundaries: stop after ${state.authorization.stopAfterTasks.join(", ")}.`);
    }
  }
  if (analysis.missingAuthorizedTaskIds.length > 0) {
    lines.push(
      `Authorized tasks missing from workflow state: ${analysis.missingAuthorizedTaskIds.join(", ")}.`,
    );
  }
  if (verificationIds.length > 0) {
    lines.push(`Routine verification / in-scope correction pending for: ${verificationIds.join(", ")}.`);
  }
  if (runnableIds.length > 0) {
    lines.push(`Next authorized runnable task(s): ${runnableIds.join(", ")}.`);
  }
  if (blockedSummary) {
    lines.push(`Scoped blockers (keep isolated to affected tasks): ${blockedSummary}.`);
  }
  if (terminalAssistant?.endTurn === false) {
    lines.push("Diagnostic note: the previous model turn reported endTurn=false.");
  }
  if (repairReason === "undisplayed_text_fallback_request" && state.pendingRequest) {
    lines.push(
      "Present the already-pending request below directly in your final response to the user (including why input is needed, the concrete question, and all relevant choices or required action). " +
        "Do NOT call `system2_request_user_input` again, do NOT create a duplicate request, and do NOT ask the user to repeat an answer.",
    );
    lines.push("");
    lines.push(formatUserInputTextFallback(state.pendingRequest, "text"));
  } else if (repairReason === "unapplied_user_decision") {
    lines.push(
      "Do NOT re-ask the same question via `system2_request_user_input`. Apply the user's recorded answer to the affected task(s) via `system2_workflow_state`: " +
        "clear blockers and continue only if the answer actually resolved the dependency; otherwise keep the task blocked, defer/skip it with `recorded_decision` provenance, or update scope according to the user's answer.",
    );
  } else if (repairReason === "undelivered_user_decision_request") {
    lines.push(
      "Call `system2_request_user_input` now with `blockedScope`, `whyBlocked`, `context`, `question`, and meaningful `options`/consequences (or `requiredAction` and `confirmationNeeded`) so the user receives an actionable prompt (interactive UI or truthful textual fallback) before waiting.",
    );
  } else if (repairNote) {
    lines.push(
      "Reconcile `system2_workflow_state` from available evidence (current request, spec artifacts, valid existing approvals, diff, and task dependencies) without turning missing bookkeeping into a redundant approval request. " +
        "If real scope or authority genuinely cannot be established, use `system2_request_user_input` to present that specific uncertainty. Otherwise continue with the next authorized runnable action.",
    );
  } else {
    lines.push(
      "Continue with the next authorized runnable action under the existing mandate without asking for re-approval. " +
        "Keep specialists bounded to one assignment and preserve real host permissions, write leases, and explicit user boundaries. " +
        "Update `system2_workflow_state` after material progress. If every remaining authorized task genuinely requires a missing user decision, record those blockers in `system2_workflow_state` and use `system2_request_user_input` to ask one explicit, answerable question.",
    );
  }
  return lines.join("\n");
}

function buildStallMessage(
  state: WorkflowState,
  analysis: TaskGraphAnalysis,
  stallReason: string,
): string {
  const remaining = [
    ...analysis.verificationPendingTasks.map((t) => `${t.id} (verification)`),
    ...analysis.runnableTasks.map((t) => t.id),
    ...analysis.missingAuthorizedTaskIds.map((id) => `${id} (unrecorded)`),
  ];
  const lastAction = state.budget.lastAttemptedAction || "not recorded";
  return [
    `System2 workflow stalled (${stallReason}).`,
    `Objective: ${state.objective || state.objectiveId || "(unnamed)"}.`,
    `Last attempted action: ${lastAction}.`,
    `Remaining authorized runnable work: ${remaining.length > 0 ? remaining.join(", ") : "none"}.`,
    "This stop is a bounded continuation stall, not task completion and not a missing user approval. " +
      "Inspect the last result or provide explicit instructions to resume or change scope.",
  ].join("\n");
}

export function evaluateContinuationBoundary(input: BoundaryEvaluationInput): ContinuationDecision {
  const {
    state,
    isSpecialist,
    aborted,
    boundaryOutcome,
    existingContinue,
    hasPendingMessages,
    terminalAssistant,
    toolSignals,
    hadMaterialProgressThisRun,
    hadDirectActionToolThisRun,
    piVersion,
    system2Version,
    nowIso,
  } = input;

  const analysis = analyzeTaskGraph(state);
  const runnableTaskIds = [
    ...analysis.verificationPendingTasks.map((t) => t.id),
    ...analysis.runnableTasks.map((t) => t.id),
  ];
  const blockedTaskIds = analysis.blockedTasks.map((t) => t.id);
  const missingTaskBookkeeping =
    Boolean(state.authorization) &&
    (analysis.authorizedTasks.length === 0 || analysis.missingAuthorizedTaskIds.length > 0);

  const makeDiagnostic = (
    decision: "continue" | "settle" | "stall",
    reason: string,
    effectiveState: WorkflowState,
  ): SettlementDiagnostic => ({
    timestamp: nowIso,
    piVersion,
    system2Version,
    provider: terminalAssistant?.provider,
    api: terminalAssistant?.api,
    model: terminalAssistant?.model,
    responseModel: terminalAssistant?.responseModel,
    stopReason: terminalAssistant?.stopReason,
    rawStopReason: terminalAssistant?.rawStopReason,
    endTurn: terminalAssistant?.endTurn,
    toolCallCount: terminalAssistant?.toolCallCount ?? 0,
    hasToolCalls: terminalAssistant?.hasToolCalls ?? false,
    textPhases: terminalAssistant?.textPhases ?? [],
    boundaryOutcome,
    workflowStatus: effectiveState.status,
    decision,
    reason,
    runnableTaskIds,
    blockedTaskIds,
    continuationCount: effectiveState.budget.totalInterventions,
    noProgressCount: effectiveState.budget.noProgressCount,
  });

  const settle = (
    reason: string,
    nextState: WorkflowState = state,
    stateChanged = false,
  ): ContinuationDecision => ({
    decision: "settle",
    reason,
    nextState,
    stateChanged,
    diagnostic: makeDiagnostic("settle", reason, nextState),
  });

  if (isSpecialist) return settle("specialist_context_inactive");
  if (isWorkflowTrulyInactiveOrEnded(state)) {
    if (state.status === "completed") return settle("workflow_completed");
    if (state.status === "paused" && state.pauseReason === "user_cancelled") return settle("workflow_paused");
    return settle("workflow_inactive");
  }
  if (aborted || boundaryOutcome === "aborted") {
    const paused = cloneWorkflowState(state);
    paused.status = "paused";
    paused.pauseReason = "user_cancelled";
    paused.updatedAt = nowIso;
    return settle("user_cancelled", paused, true);
  }
  if (boundaryOutcome !== "completed") {
    return settle(`boundary_outcome_${boundaryOutcome}`);
  }
  if (!terminalAssistant) {
    return settle("no_terminal_assistant_message");
  }
  if (terminalAssistant.stopReason !== "stop") {
    return settle(`terminal_stop_reason_${terminalAssistant.stopReason ?? "unknown"}`);
  }
  if (existingContinue) {
    return settle("already_continuing_from_other_handler");
  }
  if (hasPendingMessages) {
    return settle("pending_messages_queued");
  }
  if (state.status === "stalled") return settle("workflow_already_stalled");

  // Explicit user stop boundaries always win over status repair.
  if (state.authorization && analysis.stopBoundaryReached.length > 0) {
    const paused = cloneWorkflowState(state);
    paused.status = "paused";
    paused.pauseReason = `explicit_stop_boundary:${analysis.stopBoundaryReached.join(",")}`;
    paused.updatedAt = nowIso;
    return settle("explicit_stop_boundary_reached", paused, true);
  }

  const unappliedDecisions = getUnappliedRecordedDecisions(state);
  const needsTextFallbackPresentation =
    state.pendingRequest?.delivery === "text_fallback" &&
    state.pendingRequest?.status === "pending" &&
    !terminalTextPresentsPendingRequest(
      terminalAssistant.fullText ?? terminalAssistant.textPreview,
      state.pendingRequest,
    );
  let repairReason: string | undefined;
  let repairNote: string | undefined;
  let restoreToExecuting = false;

  if (
    unappliedDecisions.length > 0 &&
    !(state.status === "paused" && isGroundedPauseReason(state.pauseReason))
  ) {
    const latestDecision = unappliedDecisions[unappliedDecisions.length - 1];
    restoreToExecuting = Boolean(state.authorization);
    repairReason = "unapplied_user_decision";
    repairNote =
      `Recorded user answer (${RECORDED_DECISION_REF_PREFIX}${latestDecision.id}: "${latestDecision.answer}") ` +
      `for scope '${latestDecision.blockedScope}' has not been applied to \`system2_workflow_state\` yet.`;
  } else if (state.status === "paused") {
    if (isGroundedPauseReason(state.pauseReason) || !state.authorization || (runnableTaskIds.length === 0 && !missingTaskBookkeeping)) {
      return settle("workflow_paused");
    }
    restoreToExecuting = true;
    repairReason = "inconsistent_status_repaired";
    repairNote =
      `Workflow status 'paused' (${state.pauseReason || "no grounded pause reason"}) contradicts remaining authorized runnable work ` +
      `(${runnableTaskIds.join(", ") || "unrecorded authorized tasks"}); restored to 'executing'.`;
  } else if (state.status === "awaiting_decision") {
    if (state.pendingRequest?.status === "cancelled" || state.pendingRequest?.status === "timed_out") {
      return settle("awaiting_user_decision");
    }
    if (state.authorization && runnableTaskIds.length > 0) {
      restoreToExecuting = true;
      repairReason = "inconsistent_status_repaired";
      repairNote =
        `Workflow status 'awaiting_decision' contradicts remaining independent authorized runnable work (${runnableTaskIds.join(", ")}); ` +
        "keep blockers scoped to affected tasks and finish independent authorized work first. Restored to 'executing'.";
    } else if (hasConcreteOutstandingDecision(state)) {
      if (needsTextFallbackPresentation) {
        repairReason = "undisplayed_text_fallback_request";
        repairNote =
          "The pending text-fallback user request was returned only in a tool result, and your final response omitted its actionable details. " +
          "In print/text mode, Pi outputs only your final assistant message.";
      } else {
        return settle("awaiting_user_decision");
      }
    } else if (analysis.unfinishedAuthorizedTasks.length > 0 || missingTaskBookkeeping) {
      restoreToExecuting = Boolean(state.authorization);
      repairReason = "undelivered_user_decision_request";
      repairNote =
        "Workflow status 'awaiting_decision' has no delivered user-input request while authorized work remains unfinished. " +
        "A task blocker note alone does not deliver the question to the user.";
    } else {
      return settle("awaiting_user_decision");
    }
  } else if (state.status === "awaiting_approval") {
    if (state.authorization && (runnableTaskIds.length > 0 || missingTaskBookkeeping)) {
      restoreToExecuting = true;
      repairReason = "inconsistent_status_repaired";
      repairNote =
        `Workflow status 'awaiting_approval' contradicts existing authorization (${state.authorization.reference}) covering unfinished work; ` +
        "reuse the recorded approval and continue executing.";
    } else if (
      !state.authorization &&
      state.tasks.length === 0 &&
      !state.pendingRequest &&
      hadDirectActionToolThisRun
    ) {
      repairReason = "missing_workflow_bookkeeping";
      repairNote =
        `Active System2 workflow '${state.objective || state.objectiveId}' performed implementation edits without recording authorization provenance and tasks in \`system2_workflow_state\`.`;
    } else if (needsTextFallbackPresentation) {
      repairReason = "undisplayed_text_fallback_request";
      repairNote =
        "The pending text-fallback approval/input request was returned only in a tool result, and your final response omitted its actionable details. " +
        "In print/text mode, Pi outputs only your final assistant message.";
    } else {
      return settle("awaiting_gate_approval");
    }
  } else if (state.status === "ready_for_gate5") {
    if (state.authorization && (runnableTaskIds.length > 0 || missingTaskBookkeeping)) {
      restoreToExecuting = true;
      repairReason = "inconsistent_status_repaired";
      repairNote =
        `Workflow status 'ready_for_gate5' contradicts remaining authorized work (${runnableTaskIds.join(", ") || "unrecorded authorized tasks"}); restored to 'executing'.`;
    } else {
      return settle("ready_for_gate5");
    }
  } else if (state.status === "completed" || state.status === "inactive" || !state.active) {
    // Reached only when isWorkflowTrulyInactiveOrEnded(state) returned false (contradictory label).
    restoreToExecuting = true;
    repairReason = "inconsistent_status_repaired";
    repairNote =
      `Workflow status '${state.status}' (active=${String(state.active)}) contradicts remaining authorized work ` +
      `(${runnableTaskIds.join(", ") || analysis.unfinishedAuthorizedTasks.map((t) => t.id).join(", ") || "unrecorded authorized tasks"}); restored to 'executing'.`;
  } else if (state.status === "executing") {
    if (!state.authorization) {
      return settle("missing_authorization");
    }
    if (missingTaskBookkeeping) {
      repairReason = "missing_task_bookkeeping";
      repairNote =
        `Active System2 workflow '${state.objective || state.objectiveId}' is executing with recorded authorization but is missing task bookkeeping in \`system2_workflow_state\`.`;
    } else if (runnableTaskIds.length === 0) {
      if (analysis.allRemainingBlockedOnDecision) {
        if (hasConcreteOutstandingDecision(state)) {
          if (needsTextFallbackPresentation) {
            repairReason = "undisplayed_text_fallback_request";
            repairNote =
              "The pending text-fallback user request was returned only in a tool result, and your final response omitted its actionable details. " +
              "In print/text mode, Pi outputs only your final assistant message.";
          } else {
            const waiting = cloneWorkflowState(state);
            waiting.status = "awaiting_decision";
            waiting.updatedAt = nowIso;
            return settle("all_remaining_tasks_blocked_on_decision", waiting, true);
          }
        } else {
          repairReason = "undelivered_user_decision_request";
          repairNote =
            `All remaining authorized tasks (${analysis.blockedTasks.map((t) => t.id).join(", ")}) are blocked on a user decision, ` +
            "but no actionable user-input request has been delivered yet via `system2_request_user_input`.";
        }
      } else if (analysis.unfinishedAuthorizedTasks.length === 0) {
        const ready = cloneWorkflowState(state);
        ready.status = "ready_for_gate5";
        ready.updatedAt = nowIso;
        return settle("authorized_scope_complete", ready, true);
      } else {
        return settle("all_remaining_tasks_blocked");
      }
    }
  }

  const nextState = cloneWorkflowState(state);
  if (restoreToExecuting) {
    nextState.active = true;
    nextState.status = "executing";
    if (nextState.pauseReason && !isGroundedPauseReason(nextState.pauseReason)) {
      nextState.pauseReason = undefined;
    }
  }

  const currentFingerprint = computeMaterialProgressFingerprint(nextState, toolSignals);
  const fingerprintChanged =
    Boolean(nextState.budget.lastProgressFingerprint) &&
    currentFingerprint !== nextState.budget.lastProgressFingerprint;

  if (nextState.budget.totalInterventions === 0 && !nextState.budget.lastProgressFingerprint) {
    // First premature settle for this scope: count it as 1 no-progress boundary if the run did no material work.
    nextState.budget.noProgressCount = hadMaterialProgressThisRun ? 0 : 1;
  } else if (fingerprintChanged && hadMaterialProgressThisRun) {
    nextState.budget.noProgressCount = 0;
  } else {
    nextState.budget.noProgressCount += 1;
  }
  nextState.budget.lastProgressFingerprint = currentFingerprint;

  const noProgressExceeded = nextState.budget.noProgressCount >= nextState.budget.maxNoProgress;
  const totalBudgetExceeded = nextState.budget.totalInterventions >= nextState.budget.maxTotalInterventions;

  if (noProgressExceeded || totalBudgetExceeded) {
    const stallReason = noProgressExceeded
      ? `no_material_progress_limit_reached (${nextState.budget.noProgressCount}/${nextState.budget.maxNoProgress})`
      : `continuation_budget_exhausted (${nextState.budget.totalInterventions}/${nextState.budget.maxTotalInterventions})`;
    nextState.status = "stalled";
    nextState.stallReason = stallReason;
    nextState.updatedAt = nowIso;
    return {
      decision: "stall",
      reason: noProgressExceeded ? "no_material_progress_stall" : "continuation_budget_exhausted",
      nextState,
      stateChanged: true,
      diagnostic: makeDiagnostic(
        "stall",
        noProgressExceeded ? "no_material_progress_stall" : "continuation_budget_exhausted",
        nextState,
      ),
      stallMessage: buildStallMessage(nextState, analysis, stallReason),
    };
  }

  nextState.budget.totalInterventions += 1;
  nextState.budget.lastAttemptedAction = repairReason
    ? `repair:${repairReason}`
    : `continue:${runnableTaskIds[0]}`;
  nextState.updatedAt = nowIso;

  const reason =
    repairReason ??
    (analysis.verificationPendingTasks.length > 0
      ? "authorized_verification_pending"
      : "authorized_runnable_tasks_remaining");

  return {
    decision: "continue",
    reason,
    nextState,
    stateChanged: true,
    diagnostic: makeDiagnostic("continue", reason, nextState),
    continuationPrompt: buildContinuationPrompt(
      nextState,
      analysis,
      terminalAssistant,
      nextState.budget.totalInterventions,
      repairNote,
      repairReason,
    ),
  };
}

export function buildCompactionContextMessage(state: WorkflowState): string | undefined {
  if (!isWorkflowOpenForCompactionReminder(state)) return undefined;
  const analysis = analyzeTaskGraph(state);
  const doneIds = state.tasks.filter((t) => t.status === "done").map((t) => t.id);
  const runnableIds = [
    ...analysis.verificationPendingTasks.map((t) => `${t.id} (verification)`),
    ...analysis.runnableTasks.map((t) => t.id),
  ];
  const blocked = analysis.blockedTasks.map(
    (t) => `${t.id}: ${t.blocker?.reason ?? "blocked by dependency"}`,
  );
  const lines = [
    "[System2 workflow state preserved across compaction]",
    `Objective: ${state.objective || state.objectiveId || "(unnamed)"}`,
    `Status: ${state.status}${state.pauseReason ? ` (pause: ${state.pauseReason})` : ""}${state.stallReason ? ` (stalled: ${state.stallReason})` : ""}`,
  ];
  if (state.authorization) {
    lines.push(
      `Authorization: ${state.authorization.source} (${state.authorization.reference}) — ${state.authorization.summary}`,
    );
    lines.push(`Authorized tasks: ${state.authorization.authorizedTasks.join(", ")}`);
    if (state.authorization.exclusions.length > 0) {
      lines.push(`Exclusions: ${state.authorization.exclusions.join("; ")}`);
    }
    if (state.authorization.stopAfterTasks.length > 0) {
      lines.push(`Explicit stop boundaries: ${state.authorization.stopAfterTasks.join(", ")}`);
    }
  }
  lines.push(`Completed tasks: ${doneIds.length > 0 ? doneIds.join(", ") : "none"}`);
  lines.push(`Runnable authorized tasks: ${runnableIds.length > 0 ? runnableIds.join(", ") : "none"}`);
  if (blocked.length > 0) {
    lines.push(`Scoped blockers: ${blocked.join("; ")}`);
  }
  if (state.pendingRequest) {
    lines.push(
      `Pending user request (${state.pendingRequest.status}, ${state.pendingRequest.delivery}): ${state.pendingRequest.question}`,
    );
    lines.push(`Blocked scope: ${state.pendingRequest.blockedScope}`);
    if (state.pendingRequest.affectedTaskIds.length > 0) {
      lines.push(`Affected tasks: ${state.pendingRequest.affectedTaskIds.join(", ")}`);
    }
  }
  lines.push(
    `Continuation budget: ${state.budget.totalInterventions}/${state.budget.maxTotalInterventions} interventions, ${state.budget.noProgressCount}/${state.budget.maxNoProgress} without material progress.`,
  );
  lines.push("Restoring this state does not authorize new work or override a recorded pause, pending request, or stall.");
  return lines.join("\n");
}

export interface SubagentResultInspection {
  shouldMarkIncomplete: boolean;
  reason?: string;
  warningText?: string;
  completedCount: number;
}

export function targetsSystem2Specialist(input: unknown, details?: unknown): boolean {
  const inputRecord = isObjectRecord(input) ? input : {};
  if (
    inputRecord.agent === "system2-specialist" ||
    [inputRecord.tasks, inputRecord.chain].some(
      (steps) =>
        Array.isArray(steps) &&
        steps.some((step) => isObjectRecord(step) && step.agent === "system2-specialist"),
    )
  ) {
    return true;
  }
  if (isObjectRecord(details) && Array.isArray(details.results)) {
    return details.results.some((item) => isObjectRecord(item) && item.agent === "system2-specialist");
  }
  return false;
}

export function inspectSubagentToolResult(
  input: unknown,
  content: unknown,
  details: unknown,
  alreadyError: boolean,
): SubagentResultInspection {
  const targetsSpecialist = targetsSystem2Specialist(input, details);
  if (!targetsSpecialist || alreadyError) {
    return { shouldMarkIncomplete: false, completedCount: 0 };
  }

  const issues: string[] = [];
  let completedCount = 0;

  if (isObjectRecord(details) && Array.isArray(details.results)) {
    for (const item of details.results) {
      if (!isObjectRecord(item)) continue;
      const agentName = typeof item.agent === "string" ? item.agent : "subagent";
      if (agentName !== "system2-specialist") continue;
      const stopReason = typeof item.stopReason === "string" ? item.stopReason : undefined;
      const status = typeof item.status === "string" ? item.status : undefined;
      const exitCode = typeof item.exitCode === "number" ? item.exitCode : null;

      if (stopReason === "length") {
        issues.push(
          `Child '${agentName}' stopped with stopReason="length" (exitCode=${exitCode ?? "unknown"}). Output was truncated and is not proof of task completion.`,
        );
        continue;
      }
      if (stopReason === "error" || stopReason === "aborted") {
        issues.push(
          `Child '${agentName}' ended with stopReason="${stopReason}" and did not complete cleanly.`,
        );
        continue;
      }
      if (status === "failed" || status === "aborted") {
        issues.push(`Child '${agentName}' reported status="${status}".`);
        continue;
      }
      const messages = Array.isArray(item.messages) ? item.messages : [];
      let assistantText = "";
      for (let i = messages.length - 1; i >= 0; i--) {
        const msg = messages[i];
        if (!isObjectRecord(msg) || msg.role !== "assistant" || !Array.isArray(msg.content)) continue;
        for (const part of msg.content) {
          if (isObjectRecord(part) && part.type === "text" && typeof part.text === "string") {
            assistantText = part.text.trim();
            if (assistantText) break;
          }
        }
        if (assistantText) break;
      }
      if (!assistantText) {
        issues.push(`Child '${agentName}' returned empty assistant output without completion evidence.`);
        continue;
      }
      completedCount++;
    }
  } else {
    // Compatibility path for separately configured subagent extensions with custom details shape.
    const textBlocks = Array.isArray(content)
      ? content
          .filter((part): part is { type: string; text?: string } => isObjectRecord(part) && part.type === "text")
          .map((part) => (typeof part.text === "string" ? part.text.trim() : ""))
          .filter(Boolean)
      : [];
    const combined = textBlocks.join("\n").trim();
    if (!combined || combined === "(no output)") {
      issues.push("System2 specialist returned empty output without completion evidence.");
    } else {
      completedCount = 1;
    }
  }

  if (issues.length > 0) {
    const warningText = [
      "System2 specialist result incomplete (process exit 0 does not prove task success):",
      ...issues.map((issue) => `- ${issue}`),
      "Inspect repository artifacts/diff or recover missing evidence before marking the task complete.",
    ].join("\n");
    return {
      shouldMarkIncomplete: true,
      reason: issues[0],
      warningText,
      completedCount: 0,
    };
  }

  return { shouldMarkIncomplete: false, completedCount };
}

export const OTHER_OPTION_LABEL = "Other (provide a different answer)...";
export const EXTERNAL_ACTION_DONE_LABEL = "I completed the required action (enter confirmation details)";
export const EXTERNAL_ACTION_PAUSE_LABEL = "Pause for now — I will follow up later";

export interface UserInputRequestParams {
  kind: UserInputKind;
  blockedScope: string;
  whyBlocked: string;
  context: string;
  question: string;
  options?: UserInputOption[];
  recommendation?: string;
  requiredAction?: string;
  confirmationNeeded?: string;
  placeholder?: string;
  allowOther?: boolean;
  affectedTaskIds?: string[];
  gateNumber?: number;
  immediateConsultation?: boolean;
}

export type PrepareUserInputResult =
  | { ok: true; request: PendingUserRequest; waitingState: WorkflowState }
  | {
      ok: false;
      code: "workflow_inactive" | "invalid_request" | "independent_work_remaining" | "already_waiting_for_user";
      error: string;
      independentRunnableIds?: string[];
    };

export function prepareUserInputRequest(
  state: WorkflowState,
  params: UserInputRequestParams,
  branchEntries: readonly BranchEntryLike[],
  nowIso: string,
  delivery: "interactive_ui" | "text_fallback",
): PrepareUserInputResult {
  if (!state.active || state.status === "inactive" || state.status === "completed") {
    return {
      ok: false,
      code: "workflow_inactive",
      error:
        "Cannot request System2 workflow user input when no System2 workflow is active on this branch; invoke /system2 <task> explicitly first.",
    };
  }

  const blockedScope = typeof params.blockedScope === "string" ? params.blockedScope.trim() : "";
  const whyBlocked = typeof params.whyBlocked === "string" ? params.whyBlocked.trim() : "";
  const context = typeof params.context === "string" ? params.context.trim() : "";
  const question = typeof params.question === "string" ? params.question.trim() : "";

  if (!blockedScope || !whyBlocked || !context || !question) {
    return {
      ok: false,
      code: "invalid_request",
      error:
        "A user input request must specify non-empty blockedScope, whyBlocked, context, and question so the user can answer without reconstructing the task.",
    };
  }

  const cleanOptions: UserInputOption[] = [];
  if (Array.isArray(params.options)) {
    for (const raw of params.options) {
      if (!raw || typeof raw.label !== "string" || !raw.label.trim()) continue;
      cleanOptions.push({
        id: typeof raw.id === "string" && raw.id.trim() ? raw.id.trim() : undefined,
        label: raw.label.trim(),
        consequence: typeof raw.consequence === "string" && raw.consequence.trim() ? raw.consequence.trim() : undefined,
        recommended: Boolean(raw.recommended),
      });
    }
  }

  if (params.kind === "choice" && cleanOptions.length === 0) {
    return {
      ok: false,
      code: "invalid_request",
      error: "Choice requests must provide at least one selectable option with label and consequence.",
    };
  }

  const requiredAction = typeof params.requiredAction === "string" ? params.requiredAction.trim() : undefined;
  const confirmationNeeded =
    typeof params.confirmationNeeded === "string" ? params.confirmationNeeded.trim() : undefined;
  if (params.kind === "external_action" && (!requiredAction || !confirmationNeeded)) {
    return {
      ok: false,
      code: "invalid_request",
      error: "External action requests must specify both requiredAction and confirmationNeeded.",
    };
  }

  const userMessages = collectActiveBranchUserMessages(branchEntries);
  const latestUserMessageId = userMessages.length > 0 ? userMessages[userMessages.length - 1].id : undefined;

  if (
    state.pendingRequest &&
    state.pendingRequest.lastUserMessageId === latestUserMessageId &&
    (state.pendingRequest.status === "cancelled" ||
      state.pendingRequest.status === "timed_out" ||
      (state.pendingRequest.status === "pending" && state.pendingRequest.delivery === "text_fallback"))
  ) {
    return {
      ok: false,
      code: "already_waiting_for_user",
      error:
        state.pendingRequest.status === "cancelled" || state.pendingRequest.status === "timed_out"
          ? "The previous input prompt was dismissed or cancelled without an answer. Do not immediately re-open the dialog; state the paused status and unanswered question concisely in text and wait for the user's response."
          : "A textual user-input request is already pending for this turn. Present the pending question clearly to the user and wait for their reply.",
    };
  }

  const affectedTaskIds = normalizeStringArray(params.affectedTaskIds);
  const affectedSet = new Set(affectedTaskIds);

  if (state.authorization && !params.immediateConsultation) {
    const analysis = analyzeTaskGraph(state);
    const allRunnable = [
      ...analysis.verificationPendingTasks.map((t) => t.id),
      ...analysis.runnableTasks.map((t) => t.id),
    ];
    const independentRunnableIds = allRunnable.filter((id) => !affectedSet.has(id));
    if (independentRunnableIds.length > 0) {
      return {
        ok: false,
        code: "independent_work_remaining",
        independentRunnableIds,
        error:
          `Deferred blocking user dialog because independent authorized runnable work remains (${independentRunnableIds.join(", ")}). ` +
          "Record scoped blockers on the affected tasks in `system2_workflow_state` and finish independent authorized work first, " +
          "unless the user explicitly requested immediate consultation (`immediateConsultation: true`).",
      };
    }
  }

  const existingIds = new Set((state.recordedDecisions ?? []).map((d) => d.id));
  let seq = (state.recordedDecisions?.length ?? 0) + 1;
  let id = `req-${seq}`;
  while (existingIds.has(id) || state.pendingRequest?.id === id) {
    seq += 1;
    id = `req-${seq}`;
  }

  const request: PendingUserRequest = {
    id,
    kind: params.kind,
    blockedScope,
    whyBlocked,
    context,
    question,
    options: cleanOptions.length > 0 ? cleanOptions : undefined,
    recommendation:
      typeof params.recommendation === "string" && params.recommendation.trim()
        ? params.recommendation.trim()
        : undefined,
    requiredAction,
    confirmationNeeded,
    placeholder:
      typeof params.placeholder === "string" && params.placeholder.trim() ? params.placeholder.trim() : undefined,
    allowOther: params.allowOther !== false,
    affectedTaskIds,
    gateNumber: typeof params.gateNumber === "number" ? params.gateNumber : undefined,
    requestedAt: nowIso,
    delivery,
    status: "pending",
    lastUserMessageId: latestUserMessageId,
  };

  const waitingState = cloneWorkflowState(state);
  waitingState.pendingRequest = clonePendingRequest(request);
  waitingState.status = waitingState.authorization ? "awaiting_decision" : "awaiting_approval";
  waitingState.updatedAt = nowIso;

  return { ok: true, request, waitingState };
}

export function formatUserInputDialogTitle(req: PendingUserRequest): string {
  const lines = [req.question, ""];
  lines.push(`Blocked: ${req.blockedScope}`);
  lines.push(`Why: ${req.whyBlocked}`);
  lines.push(`Context: ${req.context}`);
  if (req.requiredAction) {
    lines.push(`Action needed: ${req.requiredAction}`);
  }
  if (req.confirmationNeeded) {
    lines.push(`Confirmation needed: ${req.confirmationNeeded}`);
  }
  if (req.recommendation) {
    lines.push(`Recommendation: ${req.recommendation}`);
  }
  return lines.join("\n");
}

export function formatUserInputOptionLabels(req: PendingUserRequest): {
  labels: string[];
  optionByLabel: Map<string, UserInputOption>;
  otherLabel?: string;
  usesDefaultExternalActionOptions: boolean;
} {
  const labels: string[] = [];
  const optionByLabel = new Map<string, UserInputOption>();
  const includeOther = req.allowOther !== false;

  if (req.options && req.options.length > 0) {
    for (const opt of req.options) {
      const rec = opt.recommended ? " (Recommended)" : "";
      const consequence = opt.consequence ? ` — ${opt.consequence}` : "";
      const formatted = `${opt.label}${rec}${consequence}`;
      labels.push(formatted);
      optionByLabel.set(formatted, opt);
    }
    if (includeOther) {
      labels.push(OTHER_OPTION_LABEL);
    }
    return {
      labels,
      optionByLabel,
      otherLabel: includeOther ? OTHER_OPTION_LABEL : undefined,
      usesDefaultExternalActionOptions: false,
    };
  }

  if (req.kind === "external_action") {
    labels.push(EXTERNAL_ACTION_DONE_LABEL, EXTERNAL_ACTION_PAUSE_LABEL);
    if (includeOther) {
      labels.push(OTHER_OPTION_LABEL);
    }
    return {
      labels,
      optionByLabel,
      otherLabel: includeOther ? OTHER_OPTION_LABEL : undefined,
      usesDefaultExternalActionOptions: true,
    };
  }

  return { labels, optionByLabel, usesDefaultExternalActionOptions: false };
}

export function formatUserInputTextFallback(req: PendingUserRequest, mode: string): string {
  const lines = [
    `Interactive UI dialogs are unavailable in '${mode}' mode (no dialog was displayed). Present this request directly to the user and wait for their reply:`,
    "",
    `Blocked work: ${req.blockedScope}`,
    `Why human input is needed: ${req.whyBlocked}`,
    `Context: ${req.context}`,
  ];
  if (req.requiredAction) {
    lines.push(`Required action: ${req.requiredAction}`);
  }
  if (req.confirmationNeeded) {
    lines.push(`Confirmation needed: ${req.confirmationNeeded}`);
  }
  lines.push(`Question: ${req.question}`);
  if (req.options && req.options.length > 0) {
    lines.push("Options:");
    req.options.forEach((opt, index) => {
      const rec = opt.recommended ? " (Recommended)" : "";
      const consequence = opt.consequence ? ` — ${opt.consequence}` : "";
      lines.push(`  ${index + 1}. ${opt.label}${rec}${consequence}`);
    });
    if (req.allowOther !== false) {
      lines.push("  Or reply with a different answer in your own words.");
    }
  }
  if (req.recommendation) {
    lines.push(`Recommendation: ${req.recommendation}`);
  }
  if (req.affectedTaskIds.length > 0) {
    lines.push(`Affected scope: ${req.affectedTaskIds.join(", ")}`);
  }
  return lines.join("\n");
}

export function applyUserInputAnswer(
  prev: WorkflowState,
  req: PendingUserRequest,
  answerInfo: {
    answer: string;
    selectedOptionLabel?: string;
    wasCustomAnswer?: boolean;
  },
  nowIso: string,
): {
  state: WorkflowState;
  decision: RecordedDecision;
  decisionReference: string;
  affectedTaskIds: string[];
} {
  const next = cloneWorkflowState(prev);
  const decision: RecordedDecision = {
    id: req.id,
    requestId: req.id,
    kind: req.kind,
    blockedScope: req.blockedScope,
    question: req.question,
    options: req.options ? req.options.map(cloneUserInputOption) : undefined,
    answer: answerInfo.answer.trim(),
    selectedOptionLabel: answerInfo.selectedOptionLabel,
    wasCustomAnswer: answerInfo.wasCustomAnswer,
    affectedTaskIds: [...req.affectedTaskIds],
    gateNumber: req.gateNumber,
    recordedAt: nowIso,
    delivery: req.delivery,
    applied: false,
  };

  next.recordedDecisions = [...(next.recordedDecisions ?? []), decision];
  next.pendingRequest = undefined;
  if (next.pauseReason === "user_input_cancelled") {
    next.pauseReason = undefined;
  }

  // Do NOT unconditionally clear blockers or mark tasks runnable here:
  // the user's answer may defer, refuse, or leave the dependency unresolved.
  // The lead must apply the appropriate scoped disposition via system2_workflow_state.
  if (next.authorization && (next.status === "awaiting_decision" || next.status === "executing")) {
    next.status = "executing";
  }
  next.updatedAt = nowIso;

  return {
    state: next,
    decision,
    decisionReference: `${RECORDED_DECISION_REF_PREFIX}${decision.id}`,
    affectedTaskIds: [...req.affectedTaskIds],
  };
}

export function applyUserInputCancellation(
  prev: WorkflowState,
  req: PendingUserRequest,
  cancelStatus: "cancelled" | "timed_out",
  nowIso: string,
): WorkflowState {
  const next = cloneWorkflowState(prev);
  next.pendingRequest = {
    ...clonePendingRequest(req),
    status: cancelStatus,
    cancelledAt: nowIso,
  };
  next.pauseReason = "user_input_cancelled";
  next.status = next.authorization ? "awaiting_decision" : "awaiting_approval";
  next.updatedAt = nowIso;
  return next;
}

export function applyUserInputTextFallback(
  prev: WorkflowState,
  req: PendingUserRequest,
  nowIso: string,
): WorkflowState {
  const next = cloneWorkflowState(prev);
  next.pendingRequest = {
    ...clonePendingRequest(req),
    delivery: "text_fallback",
    status: "pending",
  };
  next.status = next.authorization ? "awaiting_decision" : "awaiting_approval";
  next.updatedAt = nowIso;
  return next;
}
