// Deterministic behavioral unit tests for the System2 Pi continuation guard and diagnostics.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  analyzeTaskGraph,
  applyUserInputAnswer,
  applyUserInputCancellation,
  applyUserInputTextFallback,
  applyUserInputTransition,
  applyWorkflowPatch,
  buildCompactionContextMessage,
  classifyUserInput,
  COMPACTION_REMINDER_TYPE,
  computeMaterialProgressFingerprint,
  createActivatedState,
  createInactiveState,
  evaluateContinuationBoundary,
  extractTerminalAssistantMetadata,
  formatUserInputDialogTitle,
  formatUserInputOptionLabels,
  formatUserInputTextFallback,
  formatWorkflowStatusText,
  INACTIVE_WORKFLOW_NOTE,
  inspectSubagentToolResult,
  OTHER_OPTION_LABEL,
  prepareUserInputRequest,
  reconstructWorkflowStateFromBranch,
  SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE,
  targetsSystem2Specialist,
  validateAuthorizationProvenance,
  WORKFLOW_STATE_ENTRY_TYPE,
} from "../tools/templates/pi_subagents/workflow.ts";
import {
  buildDiagnosticsReport,
  formatDiagnosticsSummary,
  inspectLegacyAndShadowingFiles,
} from "../tools/templates/pi_subagents/diagnostics.ts";

const NOW = "2026-12-09T20:00:00.000Z";
const BASE_BRANCH = [
  { id: "u1", type: "message", message: { role: "user", content: "/system2 implement tasks 007-010" } },
  { id: "u2", type: "message", message: { role: "user", content: "Approved Gate 4: execute the whole task plan." } },
];

function makeAuthorizedExecutingState(tasks, overrides = {}) {
  const res = applyWorkflowPatch(
    createActivatedState("Complete authorized plan", NOW, "obj-repair"),
    {
      active: true,
      objectiveId: "obj-repair",
      objective: "Complete authorized plan",
      status: "executing",
      authorization: {
        source: "user_message",
        reference: "u2",
        summary: "Approved Gate 4: execute the whole task plan.",
        authorizedTasks: overrides.authorizedTasks ?? ["*"],
        exclusions: overrides.exclusions ?? [],
        stopAfterTasks: overrides.stopAfterTasks ?? [],
      },
      tasks,
      maxNoProgress: overrides.maxNoProgress,
      maxTotalInterventions: overrides.maxTotalInterventions,
    },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(res.ok, true, res.ok ? "" : res.error);
  return res.state;
}

function evalBoundary(state, overrides = {}) {
  return evaluateContinuationBoundary({
    state,
    isSpecialist: false,
    aborted: false,
    boundaryOutcome: "completed",
    existingContinue: false,
    hasPendingMessages: false,
    terminalAssistant: {
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      endTurn: false,
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: ["commentary"],
    },
    toolSignals: { completedSpecialistCalls: 3, successfulActionToolCalls: 2 },
    hadMaterialProgressThisRun: true,
    piVersion: "1.10.0",
    system2Version: "1.2.2",
    nowIso: NOW,
    ...overrides,
  });
}

// 1. Whole plan authorized; Tasks 007-009 done, Task 010 runnable -> continue without user turn.
{
  const state = makeAuthorizedExecutingState([
    { id: "TASK-007", status: "done", verificationStatus: "passed", authorized: true },
    { id: "TASK-008", status: "done", verificationStatus: "passed", authorized: true },
    { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
    { id: "TASK-010", status: "pending", dependsOn: ["TASK-009"], authorized: true },
  ]);
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "continue");
  assert.equal(decision.reason, "authorized_runnable_tasks_remaining");
  assert.deepEqual(decision.diagnostic.runnableTaskIds, ["TASK-010"]);
  assert.equal(decision.diagnostic.endTurn, false);
  assert.deepEqual(decision.diagnostic.textPhases, ["commentary"]);
  assert.match(decision.continuationPrompt, /TASK-010/);
  assert.match(decision.continuationPrompt, /endTurn=false/);
}

// 2. Routine verification or in-scope review correction is next -> proceeds under existing mandate.
{
  const state = makeAuthorizedExecutingState([
    { id: "TASK-009", status: "done", verificationStatus: "pending", authorized: true },
  ]);
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "continue");
  assert.equal(decision.reason, "authorized_verification_pending");
  assert.deepEqual(decision.diagnostic.runnableTaskIds, ["TASK-009"]);
  assert.match(decision.continuationPrompt, /Routine verification \/ in-scope correction pending for: TASK-009/);
}

// 3. One task blocked while an independent task is authorized and runnable -> independent task continues.
{
  const state = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "blocked",
      authorized: true,
      blocker: { reason: "Activation requires approval", requiresUserDecision: true },
    },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
    { id: "TASK-012", status: "pending", dependsOn: [], authorized: true },
  ]);
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "continue");
  assert.deepEqual(decision.diagnostic.runnableTaskIds, ["TASK-012"]);
  assert.deepEqual(decision.diagnostic.blockedTaskIds, ["TASK-010", "TASK-011"]);
  assert.match(decision.continuationPrompt, /TASK-012/);
}

// 4. Every remaining task requires a genuinely missing decision -> requires delivered request before settling to awaiting_decision.
{
  const state = makeAuthorizedExecutingState([
    { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
    {
      id: "TASK-010",
      status: "blocked",
      authorized: true,
      blocker: {
        reason: "Missing retention policy choice",
        requiresUserDecision: true,
        question: "Should failed jobs be retained for 7 or 30 days?",
      },
    },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
  ]);
  // Without an actually delivered request (blocker metadata alone), guard triggers bounded repair to call system2_request_user_input.
  const undelivered = evalBoundary(state);
  assert.equal(undelivered.decision, "continue");
  assert.equal(undelivered.reason, "undelivered_user_decision_request");
  assert.match(undelivered.continuationPrompt, /system2_request_user_input/);

  // Once the lead delivers an actionable request (e.g. text_fallback), workflow settles cleanly to awaiting_decision.
  const prepared = prepareUserInputRequest(
    state,
    {
      kind: "choice",
      blockedScope: "Retention policy for TASK-010 and dependent TASK-011",
      whyBlocked: "Retention duration is a product policy choice not specified in specs.",
      context: "Failed jobs must be pruned automatically.",
      question: "Should failed jobs be retained for 7 or 30 days?",
      options: [
        { label: "7 days", consequence: "Lower storage use." },
        { label: "30 days", consequence: "Longer debugging window." },
      ],
      affectedTaskIds: ["TASK-010"],
    },
    BASE_BRANCH,
    NOW,
    "text_fallback",
  );
  assert.equal(prepared.ok, true);
  const deliveredState = applyUserInputTextFallback(state, prepared.request, NOW);
  // A vague final assistant message omitting the fallback question must trigger bounded presentation repair.
  const vagueFallback = evalBoundary(deliveredState, {
    terminalAssistant: {
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: ["final_answer"],
      fullText: "Waiting for your retention choice.",
    },
  });
  assert.equal(vagueFallback.decision, "continue");
  assert.equal(vagueFallback.reason, "undisplayed_text_fallback_request");
  assert.match(vagueFallback.continuationPrompt, /Do NOT call `system2_request_user_input` again/);
  assert.match(vagueFallback.continuationPrompt, /Should failed jobs be retained for 7 or 30 days\?/);

  // Once the final assistant message actually presents the actionable fallback request, it settles cleanly.
  const decision = evalBoundary(deliveredState, {
    terminalAssistant: {
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: ["final_answer"],
      fullText: formatUserInputTextFallback(prepared.request, "text"),
    },
  });
  assert.equal(decision.decision, "settle");
  assert.equal(decision.reason, "awaiting_user_decision");
  assert.equal(decision.nextState.status, "awaiting_decision");
  assert.deepEqual(decision.diagnostic.runnableTaskIds, []);
  assert.deepEqual(decision.diagnostic.blockedTaskIds, ["TASK-010", "TASK-011"]);
}

// 5. Only task status or evidence changes -> authorization of unchanged scope persists.
{
  const state = makeAuthorizedExecutingState([
    { id: "TASK-009", status: "in_progress", authorized: true },
    { id: "TASK-010", status: "pending", authorized: true },
  ]);
  const updated = applyWorkflowPatch(
    state,
    {
      tasks: [
        {
          id: "TASK-009",
          status: "done",
          verificationStatus: "passed",
          evidence: ["pytest: 12 passed"],
        },
      ],
    },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(updated.ok, true);
  assert.deepEqual(updated.state.authorization, state.authorization);
  assert.equal(updated.state.status, "executing");
  assert.deepEqual(analyzeTaskGraph(updated.state).runnableTasks.map((t) => t.id), ["TASK-010"]);
}

// 6. Material scope expansion blocks affected task while unaffected authorized work continues.
{
  const state = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "blocked",
      authorized: true,
      blocker: {
        reason: "Requires expanding write lease to shared auth module",
        requiresUserDecision: true,
        question: "Approve expanding write lease to src/auth/session.ts for TASK-010?",
      },
    },
    { id: "TASK-011", status: "pending", dependsOn: [], authorized: true },
  ]);
  const first = evalBoundary(state);
  assert.equal(first.decision, "continue");
  assert.deepEqual(first.diagnostic.runnableTaskIds, ["TASK-011"]);

  // Once unaffected work finishes, stopping without delivering the request triggers bounded repair;
  // once delivered via system2_request_user_input, workflow settles to await decision on TASK-010.
  const afterUnaffected = applyWorkflowPatch(
    first.nextState,
    { tasks: [{ id: "TASK-011", status: "done", verificationStatus: "passed" }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(afterUnaffected.ok, true);
  const beforeDelivery = evalBoundary(afterUnaffected.state);
  assert.equal(beforeDelivery.decision, "continue");
  assert.equal(beforeDelivery.reason, "undelivered_user_decision_request");

  const scopeReq = prepareUserInputRequest(
    afterUnaffected.state,
    {
      kind: "choice",
      blockedScope: "Write-lease expansion for TASK-010",
      whyBlocked: "src/auth/session.ts is outside the approved write lease.",
      context: "TASK-010 needs a session helper update.",
      question: "Approve expanding write lease to src/auth/session.ts for TASK-010?",
      options: [
        { label: "Approve expansion", consequence: "Allow editing src/auth/session.ts for TASK-010 only." },
        { label: "Defer TASK-010", consequence: "Skip TASK-010 for now." },
      ],
      affectedTaskIds: ["TASK-010"],
    },
    BASE_BRANCH,
    NOW,
    "text_fallback",
  );
  assert.equal(scopeReq.ok, true);
  const second = evalBoundary(applyUserInputTextFallback(afterUnaffected.state, scopeReq.request, NOW), {
    terminalAssistant: {
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: ["final_answer"],
      fullText: formatUserInputTextFallback(scopeReq.request, "text"),
    },
  });
  assert.equal(second.decision, "settle");
  assert.equal(second.reason, "awaiting_user_decision");
  assert.equal(second.nextState.status, "awaiting_decision");
}

// 7. User explicitly requires a stop after Task 009 -> parent respects boundary.
{
  const state = makeAuthorizedExecutingState(
    [
      { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
      { id: "TASK-010", status: "pending", dependsOn: ["TASK-009"], authorized: true },
    ],
    { stopAfterTasks: ["TASK-009"] },
  );
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "settle");
  assert.equal(decision.reason, "explicit_stop_boundary_reached");
  assert.equal(decision.nextState.status, "paused");
  assert.match(decision.nextState.pauseReason, /explicit_stop_boundary:TASK-009/);
}

// 8. User requests status during active work -> preserves active objective (unless also requesting pause).
{
  const statusOnly = classifyUserInput("What's the current status?");
  assert.equal(statusOnly.isStatusRequest, true);
  assert.equal(statusOnly.isExplicitStopOrPause, false);

  const statusAndPause = classifyUserInput("Give me a status update and pause here.");
  assert.equal(statusAndPause.isExplicitStopOrPause, true);

  const dontStop = classifyUserInput("Keep going without stopping through the remaining tasks.");
  assert.equal(dontStop.isExplicitStopOrPause, false);
  assert.equal(dontStop.isExplicitResume, true);
}

// 9. Repeated narrative-only "progress" -> bounded intervention eventually reports a stall.
{
  let state = makeAuthorizedExecutingState(
    [{ id: "TASK-010", status: "pending", authorized: true }],
    { maxNoProgress: 2, maxTotalInterventions: 5 },
  );
  const fp1 = computeMaterialProgressFingerprint(state, { completedSpecialistCalls: 0, successfulActionToolCalls: 0 });
  // Appending rewritten evidence notes without advancing status/verification does not change material fingerprint.
  const rewritten = applyWorkflowPatch(
    state,
    { tasks: [{ id: "TASK-010", evidence: ["rewritten summary #1"] }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(rewritten.ok, true);
  const fp2 = computeMaterialProgressFingerprint(rewritten.state, { completedSpecialistCalls: 0, successfulActionToolCalls: 0 });
  assert.equal(fp1, fp2);

  // Turn 1: narrative-only -> 1st intervention.
  const d1 = evalBoundary(rewritten.state, {
    hadMaterialProgressThisRun: false,
    toolSignals: { completedSpecialistCalls: 0, successfulActionToolCalls: 0 },
  });
  assert.equal(d1.decision, "continue");
  assert.equal(d1.nextState.budget.noProgressCount, 1);

  // Turn 2: narrative-only again -> stalls cleanly.
  const d2 = evalBoundary(d1.nextState, {
    hadMaterialProgressThisRun: false,
    toolSignals: { completedSpecialistCalls: 0, successfulActionToolCalls: 0 },
  });
  assert.equal(d2.decision, "stall");
  assert.equal(d2.reason, "no_material_progress_stall");
  assert.equal(d2.nextState.status, "stalled");
  assert.match(d2.stallMessage, /System2 workflow stalled/);
  assert.match(d2.stallMessage, /Last attempted action: continue:TASK-010/);
  assert.match(d2.stallMessage, /Remaining authorized runnable work: TASK-010/);
  assert.match(d2.stallMessage, /not task completion and not a missing user approval/);

  // Reloading/reconstructing a stalled state does NOT reset budget or resume.
  const restored = reconstructWorkflowStateFromBranch([
    ...BASE_BRANCH,
    { id: "s1", type: "custom", customType: WORKFLOW_STATE_ENTRY_TYPE, data: d2.nextState },
  ]);
  assert.equal(restored.state.status, "stalled");
  assert.equal(restored.state.budget.noProgressCount, 2);
  const d3 = evalBoundary(restored.state);
  assert.equal(d3.decision, "settle");
  assert.equal(d3.reason, "workflow_already_stalled");
}

// 10. User cancels, including during a boundary check -> no automatic restart.
{
  const state = makeAuthorizedExecutingState([{ id: "TASK-010", status: "pending", authorized: true }]);
  const dAbortedFlag = evalBoundary(state, { aborted: true });
  assert.equal(dAbortedFlag.decision, "settle");
  assert.equal(dAbortedFlag.reason, "user_cancelled");
  assert.equal(dAbortedFlag.nextState.status, "paused");

  const dAbortedOutcome = evalBoundary(state, { boundaryOutcome: "aborted" });
  assert.equal(dAbortedOutcome.decision, "settle");
  assert.equal(dAbortedOutcome.reason, "user_cancelled");
}

// 11. Terminal response is error, aborted, or length-limited -> no ordinary semantic continuation or false success.
{
  const state = makeAuthorizedExecutingState([{ id: "TASK-010", status: "pending", authorized: true }]);
  for (const stopReason of ["length", "error", "aborted"]) {
    const decision = evalBoundary(state, {
      boundaryOutcome: "completed",
      terminalAssistant: {
        provider: "openai-codex",
        api: "openai-codex-responses",
        model: "gpt-5.6-sol",
        stopReason,
        toolCallCount: 0,
        hasToolCalls: false,
        textPhases: [],
      },
    });
    assert.equal(decision.decision, "settle");
    assert.equal(decision.reason, `terminal_stop_reason_${stopReason}`);
  }

  // Subagent wrapper inspection: exit 0 + stopReason="length" must NOT count as task completion.
  const lengthChild = inspectSubagentToolResult(
    { agent: "system2-specialist", task: "Run TASK-009" },
    [{ type: "text", text: "Partial truncated output..." }],
    {
      mode: "single",
      isError: false,
      results: [
        {
          agent: "system2-specialist",
          status: "completed",
          exitCode: 0,
          stopReason: "length",
          messages: [{ role: "assistant", content: [{ type: "text", text: "Partial truncated output..." }] }],
        },
      ],
    },
    false,
  );
  assert.equal(lengthChild.shouldMarkIncomplete, true);
  assert.equal(lengthChild.completedCount, 0);
  assert.match(lengthChild.warningText, /stopReason="length"/);

  // Empty specialist output also marked incomplete.
  const emptyChild = inspectSubagentToolResult(
    { agent: "system2-specialist", task: "Run TASK-009" },
    [{ type: "text", text: "(no output)" }],
    { mode: "single", isError: false, results: [{ agent: "system2-specialist", status: "completed", exitCode: 0, stopReason: "stop", messages: [] }] },
    false,
  );
  assert.equal(emptyChild.shouldMarkIncomplete, true);
  assert.equal(emptyChild.completedCount, 0);
}

// 12. Specialist finishes its bounded assignment -> never activates whole-workflow loop.
{
  const state = makeAuthorizedExecutingState([{ id: "TASK-010", status: "pending", authorized: true }]);
  const decision = evalBoundary(state, { isSpecialist: true });
  assert.equal(decision.decision, "settle");
  assert.equal(decision.reason, "specialist_context_inactive");
}

// 13. Unrelated backlog or abandoned branch contains open tasks -> never triggers continuation.
{
  const state = makeAuthorizedExecutingState(
    [
      { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
      { id: "BACKLOG-999", status: "pending", authorized: false },
      { id: "OPTIONAL-100", status: "pending", authorized: true },
    ],
    { authorizedTasks: ["TASK-009"] },
  );
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "settle");
  assert.equal(decision.reason, "authorized_scope_complete");
  assert.equal(decision.nextState.status, "ready_for_gate5");

  // Reconstructing from active branch ignores abandoned branch state.
  const activeBranchWithoutWorkflow = [{ id: "u-clean", type: "message", message: { role: "user", content: "Hello" } }];
  const restored = reconstructWorkflowStateFromBranch(activeBranchWithoutWorkflow);
  assert.equal(restored.state.active, false);
}

// 14. Compaction, reload, or resume -> preserves scope, pause state, blockers, and budgets.
{
  const paused = makeAuthorizedExecutingState(
    [
      { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
      { id: "TASK-010", status: "blocked", authorized: true, blocker: { reason: "Awaiting API key", requiresUserDecision: true } },
    ],
    { exclusions: ["do not push"] },
  );
  paused.status = "paused";
  paused.pauseReason = "user_requested_pause";
  paused.budget.totalInterventions = 3;
  paused.budget.noProgressCount = 1;

  const branchWithCompaction = [
    ...BASE_BRANCH,
    { id: "s1", type: "custom", customType: WORKFLOW_STATE_ENTRY_TYPE, data: paused },
    { id: "c1", type: "compaction" },
    { id: "d1", type: "custom", customType: SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE, data: { timestamp: NOW, decision: "settle", reason: "workflow_paused" } },
  ];
  const restored = reconstructWorkflowStateFromBranch(branchWithCompaction);
  assert.equal(restored.state.status, "paused");
  assert.equal(restored.state.pauseReason, "user_requested_pause");
  assert.equal(restored.state.budget.totalInterventions, 3);
  assert.equal(restored.state.budget.noProgressCount, 1);
  assert.equal(restored.latestCompactionIndex > restored.latestContextReminderIndex, true);
  assert.equal(restored.lastSettlement?.reason, "workflow_paused");

  const reminder = buildCompactionContextMessage(restored.state);
  assert.match(reminder, /Status: paused \(pause: user_requested_pause\)/);
  assert.match(reminder, /Exclusions: do not push/);
  assert.match(reminder, /does not authorize new work or override a recorded pause/);
  assert.equal(COMPACTION_REMINDER_TYPE, "system2-workflow-context");
}

// 15. Another continuation or user message is already queued -> no duplicate request.
{
  const state = makeAuthorizedExecutingState([{ id: "TASK-010", status: "pending", authorized: true }]);
  const otherHandler = evalBoundary(state, { existingContinue: true });
  assert.equal(otherHandler.decision, "settle");
  assert.equal(otherHandler.reason, "already_continuing_from_other_handler");

  const queuedUser = evalBoundary(state, { hasPendingMessages: true });
  assert.equal(queuedUser.decision, "settle");
  assert.equal(queuedUser.reason, "pending_messages_queued");
}

// 16. Authorization and restriction claims require actual supporting provenance.
{
  // Reject assistant-only branch with no user messages.
  const noUserRes = validateAuthorizationProvenance(
    { source: "user_message", reference: "latest", summary: "Claimed approval", authorizedTasks: ["TASK-007"] },
    [{ id: "a1", type: "message", message: { role: "assistant", content: [{ type: "text", text: "I approve" }] } }],
    NOW,
  );
  assert.equal(noUserRes.ok, false);

  // Reject fabricated entry ID.
  const badRefRes = validateAuthorizationProvenance(
    { source: "user_message", reference: "nonexistent-msg-id", summary: "Claimed approval", authorizedTasks: ["TASK-007"] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(badRefRes.ok, false);

  // Reject silent narrowing of an already-authorized task without new user authorization provenance.
  const state = makeAuthorizedExecutingState([
    { id: "TASK-007", status: "done", verificationStatus: "passed", authorized: true },
    { id: "TASK-010", status: "pending", authorized: true },
    { id: "BACKLOG-999", status: "pending", authorized: false },
  ]);
  const narrowed = applyWorkflowPatch(
    state,
    { tasks: [{ id: "TASK-010", authorized: false }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(narrowed.ok, false);
  assert.match(narrowed.error, /Cannot narrow previously authorized task 'TASK-010'/);

  // Reject dropping a previously authorized task via replaceTasks without new authorization.
  const droppedViaReplace = applyWorkflowPatch(
    state,
    { replaceTasks: true, tasks: [{ id: "TASK-007", status: "done", verificationStatus: "passed", authorized: true }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(droppedViaReplace.ok, false);
  assert.match(droppedViaReplace.error, /Cannot drop previously authorized task 'TASK-010'/);

  // Reject widening an unauthorized backlog task without new authorization.
  const widened = applyWorkflowPatch(
    state,
    { tasks: [{ id: "BACKLOG-999", authorized: true }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(widened.ok, false);
  assert.match(widened.error, /Cannot widen unauthorized task 'BACKLOG-999'/);

  // Under authorizedTasks: ["*"], adding a new task mid-run with explicit authorized: true is rejected,
  // and adding one without an authorized flag defaults to authorized: false (does not creep into scope).
  const addedAuthorized = applyWorkflowPatch(
    state,
    { tasks: [{ id: "TASK-CREEP", status: "pending", authorized: true }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(addedAuthorized.ok, false);
  assert.match(addedAuthorized.error, /Cannot add newly authorized task 'TASK-CREEP'/);

  const addedDefault = applyWorkflowPatch(
    state,
    { tasks: [{ id: "TASK-NOTE", status: "pending" }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(addedDefault.ok, true);
  assert.equal(addedDefault.state.tasks.find((t) => t.id === "TASK-NOTE").authorized, false);
  assert.deepEqual(analyzeTaskGraph(addedDefault.state).runnableTasks.map((t) => t.id), ["TASK-010"]);

  // Reject skipping or deferring an authorized task without new user authorization provenance.
  const skippedUnauthorized = applyWorkflowPatch(
    state,
    { tasks: [{ id: "TASK-010", status: "skipped" }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(skippedUnauthorized.ok, false);
  assert.match(skippedUnauthorized.error, /Cannot mark authorized task 'TASK-010' as 'skipped'/);

  const deferredUnauthorized = applyWorkflowPatch(
    state,
    { tasks: [{ id: "TASK-010", status: "deferred" }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(deferredUnauthorized.ok, false);
  assert.match(deferredUnauthorized.error, /Cannot mark authorized task 'TASK-010' as 'deferred'/);

  // Freshly activated workflow with auto-assigned s2-* placeholder ID may adopt
  // an explicit objectiveId on its first update before authorization/tasks exist.
  const freshAuto = createActivatedState("Initial objective", NOW);
  assert.ok(freshAuto.objectiveId.startsWith("s2-"));
  const adopted = applyWorkflowPatch(
    freshAuto,
    { objectiveId: "obj-explicit", objective: "Initial objective" },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(adopted.ok, true);
  assert.equal(adopted.state.objectiveId, "obj-explicit");

  // Once an explicit objectiveId is established, switching it mid-workflow is rejected.
  const switchedEarly = applyWorkflowPatch(
    adopted.state,
    { objectiveId: "obj-other" },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(switchedEarly.ok, false);
  assert.match(switchedEarly.error, /Cannot switch objectiveId/);

  // Reject switching objectiveId inside an active workflow (only /system2 starts a new objective).
  const switched = applyWorkflowPatch(
    state,
    { objectiveId: "obj-second", objective: "Second task" },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(switched.ok, false);
  assert.match(switched.error, /Cannot switch objectiveId/);

  // Model cannot self-unstall using reference: "latest" without a new user message after the stall entry.
  const stalled = { ...state, status: "stalled", stallReason: "no_material_progress" };
  const branchWithStall = [
    ...BASE_BRANCH,
    { id: "st1", type: "custom", customType: WORKFLOW_STATE_ENTRY_TYPE, data: stalled },
  ];
  const selfUnstall = applyWorkflowPatch(
    stalled,
    {
      status: "executing",
      authorization: { source: "user_message", reference: "latest", summary: "Re-citing old message", authorizedTasks: ["*"] },
    },
    branchWithStall,
    NOW,
  );
  assert.equal(selfUnstall.ok, false);
  assert.match(selfUnstall.error, /Cannot leave 'stalled' status without a new user message after the stall/);
}

// Review regressions: stop-word false positives, unknown dependsOn fail-closed, per-item mixed subagent check.
{
  const technicalStatus = classifyUserInput("status? also check the cancel button and stop icon");
  assert.equal(technicalStatus.isStatusRequest, true);
  assert.equal(technicalStatus.isExplicitStopOrPause, false);

  const holdOffTask = classifyUserInput("status? hold off on the migration task until tomorrow");
  assert.equal(holdOffTask.isExplicitStopOrPause, false);

  const imperativeStop = classifyUserInput("stop");
  assert.equal(imperativeStop.isExplicitStopOrPause, true);

  const pauseNow = classifyUserInput("please pause the workflow here");
  assert.equal(pauseNow.isExplicitStopOrPause, true);

  // Unknown dependsOn ID fails closed (blocks task rather than counting as satisfied).
  const typoState = makeAuthorizedExecutingState([
    { id: "TASK-010", status: "pending", dependsOn: ["TASK-TYPO"], authorized: true },
  ]);
  const typoGraph = analyzeTaskGraph(typoState);
  assert.deepEqual(typoGraph.runnableTasks.map((t) => t.id), []);
  assert.deepEqual(typoGraph.blockedTasks.map((t) => t.id), ["TASK-010"]);

  // Mixed tasks call: non-specialist empty output is not rejected and unrelated agents are untouched.
  const mixedCheck = inspectSubagentToolResult(
    { tasks: [{ agent: "system2-specialist", task: "A" }, { agent: "other-agent", task: "B" }] },
    [],
    {
      mode: "parallel",
      isError: false,
      results: [
        {
          agent: "system2-specialist",
          status: "completed",
          exitCode: 0,
          stopReason: "stop",
          messages: [{ role: "assistant", content: [{ type: "text", text: "status: success" }] }],
        },
        {
          agent: "other-agent",
          status: "completed",
          exitCode: 0,
          stopReason: "length",
          messages: [],
        },
      ],
    },
    false,
  );
  assert.equal(mixedCheck.shouldMarkIncomplete, false);
  assert.equal(mixedCheck.completedCount, 1);

  // Purely unrelated subagent call with stopReason="length" or status="failed" must be left completely untouched.
  assert.equal(targetsSystem2Specialist({ agent: "other-agent", task: "B" }), false);
  const unrelatedLength = inspectSubagentToolResult(
    { agent: "other-agent", task: "B" },
    [{ type: "text", text: "Partial" }],
    {
      mode: "single",
      isError: false,
      results: [
        {
          agent: "other-agent",
          status: "failed",
          exitCode: 0,
          stopReason: "length",
          messages: [],
        },
      ],
    },
    false,
  );
  assert.equal(unrelatedLength.shouldMarkIncomplete, false);
  assert.equal(unrelatedLength.warningText, undefined);
  assert.equal(unrelatedLength.completedCount, 0);
}

// Metadata extraction verifies textSignature phase + endTurn + toolCall counts.
{
  const meta = extractTerminalAssistantMetadata([
    {
      role: "assistant",
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      rawStopReason: "completed",
      endTurn: false,
      content: [
        { type: "text", text: "Completed batch 1", textSignature: JSON.stringify({ id: "msg_1", phase: "commentary" }) },
        { type: "toolCall", id: "tc1", name: "read", arguments: {} },
      ],
    },
  ]);
  assert.equal(meta.endTurn, false);
  assert.equal(meta.rawStopReason, "completed");
  assert.equal(meta.toolCallCount, 1);
  assert.equal(meta.hasToolCalls, true);
  assert.deepEqual(meta.textPhases, ["commentary"]);
}

// Diagnostics: legacy vs custom .pi/SYSTEM.md and shadowing files detection.
{
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "s2-diag-"));
  try {
    fs.mkdirSync(path.join(tmp, ".pi", "prompts"), { recursive: true });
    fs.mkdirSync(path.join(tmp, ".pi", "skills", "system2-role-executor"), { recursive: true });
    fs.mkdirSync(path.join(tmp, ".pi", "extensions"), { recursive: true });
    fs.writeFileSync(path.join(tmp, ".pi", "SYSTEM.md"), "Use system2_delegate for roles.\n");
    fs.writeFileSync(path.join(tmp, "system2.pi.lock.json"), "{}\n");
    fs.writeFileSync(path.join(tmp, ".pi", "extensions", "system2.ts"), "export default function() {}\n");
    fs.writeFileSync(path.join(tmp, ".pi", "prompts", "system2.md"), "# old\n");
    const findings = await inspectLegacyAndShadowingFiles(tmp);
    const kinds = new Set(findings.map((f) => f.kind));
    assert.ok(kinds.has("legacy_system_prompt"));
    assert.ok(kinds.has("legacy_preview_lock"));
    assert.ok(kinds.has("legacy_project_extension"));
    assert.ok(kinds.has("shadowing_prompt"));
    assert.ok(kinds.has("shadowing_skill"));

    // Custom .pi/SYSTEM.md without legacy markers is classified as custom_system_prompt, not legacy.
    fs.writeFileSync(path.join(tmp, ".pi", "SYSTEM.md"), "# My custom project instructions\n");
    const findings2 = await inspectLegacyAndShadowingFiles(tmp);
    assert.ok(findings2.some((f) => f.kind === "custom_system_prompt"));
    assert.ok(!findings2.some((f) => f.kind === "legacy_system_prompt"));
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
}

// 17. Quality-check acceptance lets lead continue to next authorized runnable task without re-approval.
{
  const state = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "done",
      verificationStatus: "passed",
      authorized: true,
      evidence: ["system2 quality check --tier task: overall_status=passed, fresh=true"],
    },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
  ]);
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "continue");
  assert.equal(decision.reason, "authorized_runnable_tasks_remaining");
  assert.deepEqual(decision.diagnostic.runnableTaskIds, ["TASK-011"]);
  assert.match(decision.continuationPrompt, /TASK-011/);
}

// 18. Advisory structural finding judged justified by code-reviewer -> resolved without approval gate; authorized work continues.
{
  const state = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "done",
      verificationStatus: "passed",
      authorized: true,
      evidence: [
        "system2 quality check --tier task: acceptance_status=passed_with_advisories",
        "code-reviewer advisory resolution: S2Q003 forwarding helper justified as public API boundary",
      ],
    },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
  ]);
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "continue");
  assert.equal(decision.reason, "authorized_runnable_tasks_remaining");
  assert.deepEqual(decision.diagnostic.runnableTaskIds, ["TASK-011"]);
  assert.equal(decision.nextState.status, "executing");
}

// 19. Required-check repairable failure enters bounded correction; unavailable required check leaves dependent work unverified while independent authorized task continues; cancellation wins.
{
  // (a) Repairable required-check failure (verificationStatus=failed, no user-decision blocker) -> continue in-scope correction.
  const repairable = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "done",
      verificationStatus: "failed",
      authorized: true,
      evidence: ["system2 quality check --tier task: python:pytest failed (1 introduced failure)"],
    },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
  ]);
  const dRepair = evalBoundary(repairable);
  assert.equal(dRepair.decision, "continue");
  assert.equal(dRepair.reason, "authorized_verification_pending");
  assert.deepEqual(dRepair.diagnostic.runnableTaskIds, ["TASK-010"]);

  // (b) Unavailable required check blocks TASK-010 + dependent TASK-011 (leaving verification unverified, NOT passed), while independent TASK-012 continues.
  const unavailable = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "blocked",
      verificationStatus: "pending",
      authorized: true,
      blocker: {
        reason: "Required check typescript:typecheck is unavailable (tsc executable missing)",
        requiresUserDecision: false,
        resolution: "Install TypeScript toolchain in project devDependencies",
      },
    },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
    { id: "TASK-012", status: "pending", dependsOn: [], authorized: true },
  ]);
  const dUnavail = evalBoundary(unavailable);
  assert.equal(dUnavail.decision, "continue");
  assert.deepEqual(dUnavail.diagnostic.runnableTaskIds, ["TASK-012"]);
  assert.deepEqual(dUnavail.diagnostic.blockedTaskIds, ["TASK-010", "TASK-011"]);

  // (c) User cancellation during quality correction immediately settles without restarting.
  const dCancel = evalBoundary(repairable, { aborted: true, boundaryOutcome: "aborted" });
  assert.equal(dCancel.decision, "settle");
  assert.equal(dCancel.reason, "user_cancelled");
}

// 20. Specialist progress while awaiting Gate 4 approval (e.g., preimplementation spec-audit) leaves approval and tasks unchanged.
{
  const awaitingGate4 = applyWorkflowPatch(
    createActivatedState("Audit plan before Gate 4", NOW, "obj-plan"),
    {
      active: true,
      objectiveId: "obj-plan",
      objective: "Audit plan before Gate 4",
      status: "awaiting_approval",
      tasks: [
        { id: "TASK-001", status: "pending", authorized: false },
        { id: "TASK-002", status: "pending", dependsOn: ["TASK-001"], authorized: false },
      ],
    },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(awaitingGate4.ok, true);
  const decision = evalBoundary(awaitingGate4.state, {
    toolSignals: { completedSpecialistCalls: 1, successfulActionToolCalls: 0 },
    hadMaterialProgressThisRun: true,
  });
  assert.equal(decision.decision, "settle");
  assert.equal(decision.reason, "awaiting_gate_approval");
  assert.equal(decision.stateChanged, false);
  assert.equal(decision.nextState.status, "awaiting_approval");
  assert.equal(decision.nextState.authorization, undefined);
  assert.deepEqual(
    decision.nextState.tasks.map((t) => ({ id: t.id, status: t.status, authorized: t.authorized })),
    [
      { id: "TASK-001", status: "pending", authorized: false },
      { id: "TASK-002", status: "pending", authorized: false },
    ],
  );
  const unauthorizedExec = applyWorkflowPatch(awaitingGate4.state, { status: "executing" }, BASE_BRANCH, NOW);
  assert.equal(unauthorizedExec.ok, false);
  assert.match(unauthorizedExec.error, /without recorded authorization provenance/);
}

// 21. Explicit opt-in activation, exit/completion boundaries, compaction scoping, and strict resume directives.
{
  // Generic workflow-state update MUST NOT activate an inactive or completed conversation.
  const fromInactive = applyWorkflowPatch(
    createInactiveState(NOW),
    { active: true, status: "awaiting_approval", objective: "Sneak activation" },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(fromInactive.ok, false);
  assert.match(fromInactive.error, /invoke \/system2/);

  const active = makeAuthorizedExecutingState([{ id: "TASK-001", status: "done", verificationStatus: "passed", authorized: true }]);
  const completed = applyWorkflowPatch(active, { status: "completed" }, BASE_BRANCH, NOW);
  assert.equal(completed.ok, true);
  assert.equal(completed.state.active, false);
  assert.equal(completed.state.status, "completed");
  assert.equal(buildCompactionContextMessage(completed.state), undefined);

  const reactivateCompleted = applyWorkflowPatch(
    completed.state,
    { active: true, status: "executing" },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(reactivateCompleted.ok, false);

  // Cancelled workflow stops compaction reminder while Gate 5 wait preserves it.
  const cancelled = { ...active, status: "paused", pauseReason: "user_cancelled" };
  assert.equal(buildCompactionContextMessage(cancelled), undefined);
  const gate5Wait = { ...active, status: "ready_for_gate5" };
  assert.match(buildCompactionContextMessage(gate5Wait), /Status: ready_for_gate5/);

  // Explicit exit directives vs ordinary questions/text and completion requests.
  assert.equal(classifyUserInput("exit system2").isExplicitExit, true);
  assert.equal(classifyUserInput("Exit System2.").isExplicitExit, true);
  assert.equal(classifyUserInput("Please cancel the workflow.").isExplicitExit, true);
  assert.equal(classifyUserInput("end the system2 workflow").isExplicitExit, true);
  assert.equal(classifyUserInput("how do we cancel the workflow in tests?").isExplicitExit, false);
  assert.equal(classifyUserInput("don't exit the workflow yet").isExplicitExit, false);
  assert.equal(classifyUserInput("Please finish the workflow.").isExplicitExit, false);
  assert.equal(classifyUserInput("Finish the workflow now.").isExplicitExit, false);

  // State transition checks: completion requests keep an executing workflow active;
  // explicit exits deactivate it.
  const executing = makeAuthorizedExecutingState([
    { id: "TASK-001", status: "in_progress", authorized: true },
  ]);
  for (const finishReq of ["Please finish the workflow.", "Finish the workflow now."]) {
    assert.equal(
      applyUserInputTransition(executing, finishReq, NOW),
      null,
      `Completion request must not deactivate executing workflow: ${finishReq}`,
    );
  }
  for (const exitReq of ["Exit System2.", "Please cancel the workflow."]) {
    const exited = applyUserInputTransition(executing, exitReq, NOW);
    assert.ok(exited, `Expected explicit exit transition for: ${exitReq}`);
    assert.equal(exited.active, false);
    assert.equal(exited.status, "inactive");
    assert.equal(exited.pauseReason, "user_exited_workflow");
  }

  // Strict resume directives: explanatory, negated, quoted, conditional, deferred,
  // and unrelated messages must NOT resume paused/stalled work or reset budgets.
  const pausedWithBudget = {
    ...executing,
    status: "paused",
    pauseReason: "user_requested_pause",
    budget: { ...executing.budget, noProgressCount: 2, totalInterventions: 3 },
  };
  const stalledWithBudget = {
    ...executing,
    status: "stalled",
    stallReason: "no_material_progress",
    budget: { ...executing.budget, noProgressCount: 2, totalInterventions: 3 },
  };
  for (const nonResume of [
    "Update my resume PDF for next week.",
    "Why did the loop continue after EOF?",
    "How should we proceed with designing the billing API?",
    "Don't resume the workflow yet.",
    "Can you check if the tests continue to pass?",
    "status? should we continue?",
    "Explain how to resume the workflow.",
    "I can't resume the workflow yet.",
    "The documentation says users can resume the workflow after approval.",
    "Continue with the plan only after I approve the budget.",
    "Continue with the plan tomorrow.",
    'The user said "resume the workflow" earlier.',
  ]) {
    assert.equal(classifyUserInput(nonResume).isExplicitResume, false, `False positive resume on: ${nonResume}`);
    assert.equal(
      applyUserInputTransition(pausedWithBudget, nonResume, NOW),
      null,
      `Paused workflow must not transition on: ${nonResume}`,
    );
    assert.equal(
      applyUserInputTransition(stalledWithBudget, nonResume, NOW),
      null,
      `Stalled workflow must not transition on: ${nonResume}`,
    );
    assert.equal(pausedWithBudget.budget.noProgressCount, 2);
    assert.equal(stalledWithBudget.budget.totalInterventions, 3);
  }
  for (const validResume of [
    "resume",
    "please resume",
    "continue",
    "ok, continue",
    "Resume the workflow.",
    "Please resume the System2 workflow.",
    "Continue with the plan.",
    "continue with the remaining tasks",
    "proceed with the plan",
    "unpause",
  ]) {
    assert.equal(classifyUserInput(validResume).isExplicitResume, true, `Missed valid resume on: ${validResume}`);
    const resumed = applyUserInputTransition(pausedWithBudget, validResume, NOW);
    assert.ok(resumed, `Expected paused workflow to resume on: ${validResume}`);
    assert.equal(resumed.status, "executing");
    assert.equal(resumed.pauseReason, undefined);
    assert.equal(resumed.budget.noProgressCount, 0);
    assert.equal(resumed.budget.totalInterventions, 0);
  }
  // Resume directive cannot activate an inactive workflow or bypass missing authorization.
  assert.equal(applyUserInputTransition(createInactiveState(NOW), "Resume the workflow.", NOW), null);
  const pausedWithoutAuth = { ...createActivatedState("Need approval", NOW), status: "paused" };
  assert.equal(applyUserInputTransition(pausedWithoutAuth, "Resume the workflow.", NOW), null);
}

// 22. Visible workflow status text & inactive query consequence note.
{
  const inactive = createInactiveState(NOW);
  assert.equal(formatWorkflowStatusText(inactive), undefined);

  const activated = createActivatedState("Finish integration wave", NOW, "obj-vis");
  assert.equal(formatWorkflowStatusText(activated), "System2 [awaiting approval] Finish integration wave");

  const execState = makeAuthorizedExecutingState([
    { id: "TASK-001", status: "done", verificationStatus: "passed", authorized: true },
    { id: "TASK-002", status: "pending", authorized: true },
  ]);
  assert.equal(formatWorkflowStatusText(execState), "System2 [executing] Complete authorized plan (1/2)");

  const completed = applyWorkflowPatch(
    makeAuthorizedExecutingState([{ id: "TASK-001", status: "done", verificationStatus: "passed", authorized: true }]),
    { status: "completed" },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(completed.ok, true);
  assert.equal(formatWorkflowStatusText(completed.state), undefined);

  const inactiveReport = buildDiagnosticsReport({
    piVersion: "1.10.0",
    system2: { packageRoot: "/tmp/s2", version: "1.4.0" },
    subagent: { registered: true, active: true, implementation: "bundled-system2-upstream", specialistStatus: "valid" },
    state: inactive,
    isSpecialist: false,
    legacyAndShadowing: [],
  });
  assert.equal(inactiveReport.workflow.inactiveNote, INACTIVE_WORKFLOW_NOTE);
  const summary = formatDiagnosticsSummary(inactiveReport);
  assert.match(summary, /specialist tools are available, but workflow continuation is inactive/i);
  assert.match(summary, /\/system2 <task>/);
}

// 23. Missing bookkeeping in active implementation workflow triggers bounded repair, not false completion.
{
  // (a) Executing with authorization for TASK-010/011 but empty tasks list -> bounded missing_task_bookkeeping repair.
  const emptyTasksExec = makeAuthorizedExecutingState([], { authorizedTasks: ["TASK-010", "TASK-011"] });
  const repair1 = evalBoundary(emptyTasksExec, {
    hadMaterialProgressThisRun: false,
    toolSignals: { completedSpecialistCalls: 0, successfulActionToolCalls: 0 },
  });
  assert.equal(repair1.decision, "continue");
  assert.equal(repair1.reason, "missing_task_bookkeeping");
  assert.notEqual(repair1.nextState.status, "ready_for_gate5");
  assert.match(repair1.continuationPrompt, /TASK-010, TASK-011/);
  assert.match(repair1.continuationPrompt, /without turning missing bookkeeping into a redundant approval request/);

  // Still respects finite stall budget if the model never repairs bookkeeping.
  const repair2 = evalBoundary(repair1.nextState, {
    hadMaterialProgressThisRun: false,
    toolSignals: { completedSpecialistCalls: 0, successfulActionToolCalls: 0 },
  });
  assert.equal(repair2.decision, "stall");
  assert.equal(repair2.reason, "no_material_progress_stall");

  // (b) Executing with authorizedTasks: ["*"] and empty tasks -> also triggers missing_task_bookkeeping, not ready_for_gate5.
  const starEmpty = makeAuthorizedExecutingState([], { authorizedTasks: ["*"] });
  const starRepair = evalBoundary(starEmpty);
  assert.equal(starRepair.decision, "continue");
  assert.equal(starRepair.reason, "missing_task_bookkeeping");

  // (c) Direct file edits in awaiting_approval with zero bookkeeping -> triggers missing_workflow_bookkeeping repair.
  const bareActivated = createActivatedState("Implement feature", NOW, "obj-bare");
  const bareRepair = evalBoundary(bareActivated, {
    hadDirectActionToolThisRun: true,
    hadMaterialProgressThisRun: true,
    toolSignals: { completedSpecialistCalls: 0, successfulActionToolCalls: 1 },
  });
  assert.equal(bareRepair.decision, "continue");
  assert.equal(bareRepair.reason, "missing_workflow_bookkeeping");
  assert.match(bareRepair.continuationPrompt, /without recording authorization provenance and tasks/);

  // Bare /system2 at Gate 0 with no direct edits still settles cleanly as awaiting_gate_approval.
  const bareGate0 = evalBoundary(bareActivated, {
    hadDirectActionToolThisRun: false,
    hadMaterialProgressThisRun: false,
    toolSignals: { completedSpecialistCalls: 0, successfulActionToolCalls: 0 },
  });
  assert.equal(bareGate0.decision, "settle");
  assert.equal(bareGate0.reason, "awaiting_gate_approval");
}

// 24. Consistency checks reject & repair contradictory status labels while genuine stops/gates/deferrals still settle.
{
  const state = makeAuthorizedExecutingState([
    { id: "TASK-009", status: "done", verificationStatus: "passed", authorized: true },
    { id: "TASK-010", status: "pending", authorized: true },
  ]);

  // applyWorkflowPatch rejects contradictory stopping labels while TASK-010 is runnable.
  assert.equal(applyWorkflowPatch(state, { status: "completed" }, BASE_BRANCH, NOW).ok, false);
  assert.equal(applyWorkflowPatch(state, { status: "ready_for_gate5" }, BASE_BRANCH, NOW).ok, false);
  assert.equal(applyWorkflowPatch(state, { status: "inactive" }, BASE_BRANCH, NOW).ok, false);
  assert.equal(applyWorkflowPatch(state, { active: false }, BASE_BRANCH, NOW).ok, false);
  assert.equal(applyWorkflowPatch(state, { status: "awaiting_decision" }, BASE_BRANCH, NOW).ok, false);
  assert.equal(applyWorkflowPatch(state, { status: "awaiting_approval" }, BASE_BRANCH, NOW).ok, false);
  assert.equal(applyWorkflowPatch(state, { status: "paused", pauseReason: "batch_done" }, BASE_BRANCH, NOW).ok, false);

  // Even when a state has a contradictory status label directly, evaluateContinuationBoundary repairs it to executing.
  for (const contradictory of [
    { ...state, status: "awaiting_decision" },
    { ...state, status: "awaiting_approval" },
    { ...state, status: "ready_for_gate5" },
    { ...state, status: "completed", active: false },
    { ...state, status: "inactive", active: false },
    { ...state, status: "paused", pauseReason: "batch_summary_checkpoint" },
  ]) {
    const decision = evalBoundary(contradictory);
    assert.equal(decision.decision, "continue", `Expected repair continuation for status=${contradictory.status}`);
    assert.equal(decision.reason, "inconsistent_status_repaired");
    assert.equal(decision.nextState.status, "executing");
    assert.equal(decision.nextState.active, true);
  }

  // Genuine user pause on branch allows paused status.
  const branchWithUserPause = [
    ...BASE_BRANCH,
    { id: "u3", type: "message", message: { role: "user", content: "Please pause the workflow here." } },
  ];
  const legitPause = applyWorkflowPatch(
    state,
    { status: "paused", pauseReason: "user_requested_pause" },
    branchWithUserPause,
    NOW,
  );
  assert.equal(legitPause.ok, true);
  assert.equal(evalBoundary(legitPause.state).decision, "settle");

  // Genuine user scope reduction (deferring TASK-010 with new user authorization provenance) allows completion.
  const branchWithScopeReduction = [
    ...BASE_BRANCH,
    { id: "u3", type: "message", message: { role: "user", content: "Defer TASK-010 and wrap up." } },
  ];
  const reduced = applyWorkflowPatch(
    state,
    {
      status: "completed",
      authorization: {
        source: "user_message",
        reference: "u3",
        summary: "User deferred TASK-010",
        authorizedTasks: ["TASK-009", "TASK-010"],
      },
      tasks: [{ id: "TASK-010", status: "deferred" }],
    },
    branchWithScopeReduction,
    NOW,
  );
  assert.equal(reduced.ok, true);
  assert.equal(evalBoundary(reduced.state).decision, "settle");
  assert.equal(evalBoundary(reduced.state).reason, "workflow_completed");

  // Setting awaiting_decision when all tasks are blocked WITHOUT requiresUserDecision/pendingRequest is rejected.
  const nonDecisionBlocked = makeAuthorizedExecutingState([
    { id: "TASK-010", status: "blocked", authorized: true, blocker: { reason: "Waiting on CI", requiresUserDecision: false } },
  ]);
  assert.equal(applyWorkflowPatch(nonDecisionBlocked, { status: "awaiting_decision" }, BASE_BRANCH, NOW).ok, false);
}

// 25. Human input request mechanism: deferral while independent work remains, UI answer provenance, cancellation loop guard, and text fallback.
{
  const mixed = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "blocked",
      authorized: true,
      blocker: { reason: "Needs non-production host choice", requiresUserDecision: true },
    },
    { id: "TASK-011", status: "pending", authorized: true },
    { id: "BACKLOG-999", status: "pending", authorized: false },
  ]);

  const requestParams = {
    kind: "choice",
    blockedScope: "Integration test execution (TASK-010)",
    whyBlocked: "No candidate non-production host is configured in this workspace.",
    context: "The test must verify two workers can edit separate application copies without touching your checkout.",
    question: "Which environment situation applies?",
    options: [
      { label: "I have a non-production machine we can evaluate.", consequence: "We will inspect that candidate before launching anything.", recommended: true },
      { label: "I only have my development Mac; explain isolation options.", consequence: "We will outline local isolation options first." },
    ],
    recommendation: "Evaluate a non-production host if available.",
    affectedTaskIds: ["TASK-010"],
  };

  // Deferred while independent TASK-011 is still runnable!
  const deferred = prepareUserInputRequest(mixed, requestParams, BASE_BRANCH, NOW, "interactive_ui");
  assert.equal(deferred.ok, false);
  assert.equal(deferred.code, "independent_work_remaining");
  assert.deepEqual(deferred.independentRunnableIds, ["TASK-011"]);

  // Allowed when immediateConsultation is explicitly true.
  const immediate = prepareUserInputRequest(
    mixed,
    { ...requestParams, immediateConsultation: true },
    BASE_BRANCH,
    NOW,
    "interactive_ui",
  );
  assert.equal(immediate.ok, true);

  // Once TASK-011 finishes, normal request succeeds without immediateConsultation.
  const onlyBlocked = applyWorkflowPatch(
    mixed,
    { tasks: [{ id: "TASK-011", status: "done", verificationStatus: "passed" }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(onlyBlocked.ok, true);
  const prepared = prepareUserInputRequest(onlyBlocked.state, requestParams, BASE_BRANCH, NOW, "interactive_ui");
  assert.equal(prepared.ok, true);

  const title = formatUserInputDialogTitle(prepared.request);
  assert.match(title, /Which environment situation applies\?/);
  assert.match(title, /Blocked: Integration test execution \(TASK-010\)/);
  assert.match(title, /Context: The test must verify/);

  const optInfo = formatUserInputOptionLabels(prepared.request);
  assert.ok(optInfo.labels.includes(OTHER_OPTION_LABEL));
  assert.match(optInfo.labels[0], /\(Recommended\)/);

  // Cancellation preserves unanswered request, grants no approval, survives compaction, and blocks immediate re-prompt loop.
  const cancelledState = applyUserInputCancellation(onlyBlocked.state, prepared.request, "cancelled", NOW);
  assert.equal(cancelledState.status, "awaiting_decision");
  assert.equal(cancelledState.pendingRequest?.status, "cancelled");
  assert.equal(cancelledState.tasks.find((t) => t.id === "TASK-010").status, "blocked");
  assert.match(buildCompactionContextMessage(cancelledState), /Pending user request \(cancelled, interactive_ui\)/);
  assert.equal(evalBoundary(cancelledState).decision, "settle");

  const rePrompt = prepareUserInputRequest(cancelledState, requestParams, BASE_BRANCH, NOW, "interactive_ui");
  assert.equal(rePrompt.ok, false);
  assert.equal(rePrompt.code, "already_waiting_for_user");

  // Fabricated or cancelled system2-decision reference is rejected by provenance validation.
  const badDecisionRef = validateAuthorizationProvenance(
    {
      source: "recorded_decision",
      reference: `system2-decision:${prepared.request.id}`,
      summary: "Fake approval from cancelled prompt",
      authorizedTasks: ["TASK-010"],
    },
    BASE_BRANCH,
    NOW,
    cancelledState.recordedDecisions,
  );
  assert.equal(badDecisionRef.ok, false);

  // Refusal / deferral / unresolved free-text answer does NOT automatically unblock TASK-010 or make it runnable!
  const refusedAnswer = applyUserInputAnswer(
    onlyBlocked.state,
    prepared.request,
    { answer: "I cannot access that host; defer TASK-010.", wasCustomAnswer: true },
    NOW,
  );
  assert.equal(refusedAnswer.state.pendingRequest, undefined);
  assert.deepEqual(refusedAnswer.affectedTaskIds, ["TASK-010"]);
  assert.equal(refusedAnswer.decision.applied, false);
  assert.equal(refusedAnswer.state.tasks.find((t) => t.id === "TASK-010").status, "blocked");
  assert.deepEqual(analyzeTaskGraph(refusedAnswer.state).runnableTasks, []);
  // If lead stops before applying the recorded answer, bounded repair directs applying it (NOT re-asking!).
  const unappliedRepair = evalBoundary(refusedAnswer.state);
  assert.equal(unappliedRepair.decision, "continue");
  assert.equal(unappliedRepair.reason, "unapplied_user_decision");
  assert.match(unappliedRepair.continuationPrompt, /Do NOT re-ask the same question/);
  // Applying deferral with recorded_decision provenance marks decision applied and settles cleanly without executing TASK-010.
  const deferredApplied = applyWorkflowPatch(
    refusedAnswer.state,
    {
      authorization: {
        source: "recorded_decision",
        reference: refusedAnswer.decisionReference,
        summary: "User deferred TASK-010 because host is inaccessible",
        authorizedTasks: ["TASK-010", "TASK-011"],
      },
      tasks: [{ id: "TASK-010", status: "deferred", blocker: null }],
    },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(deferredApplied.ok, true);
  assert.equal(deferredApplied.state.recordedDecisions[0].applied, true);
  assert.equal(evalBoundary(deferredApplied.state).decision, "settle");
  assert.equal(evalBoundary(deferredApplied.state).reason, "authorized_scope_complete");

  // Real resolving answer records decision provenance without auto-unblocking; once lead clears the scoped blocker,
  // TASK-010 becomes runnable and continues automatically without another question or approval (and unrelated blockers remain intact).
  const withUnrelatedBlocker = makeAuthorizedExecutingState([
    {
      id: "TASK-010",
      status: "blocked",
      authorized: true,
      blocker: { reason: "Needs non-production host choice", requiresUserDecision: true },
    },
    {
      id: "TASK-012",
      status: "blocked",
      authorized: true,
      blocker: { reason: "Unrelated external CI outage", requiresUserDecision: false },
    },
    { id: "BACKLOG-999", status: "pending", authorized: false },
  ]);
  const answered = applyUserInputAnswer(
    withUnrelatedBlocker,
    prepared.request,
    { answer: "Use staging-host-2 for read-only evaluation", wasCustomAnswer: true },
    NOW,
  );
  assert.equal(answered.state.status, "executing");
  assert.equal(answered.state.pendingRequest, undefined);
  assert.equal(answered.state.tasks.find((t) => t.id === "TASK-010").status, "blocked");
  assert.equal(answered.state.tasks.find((t) => t.id === "TASK-012").blocker?.reason, "Unrelated external CI outage");
  assert.equal(answered.state.tasks.find((t) => t.id === "BACKLOG-999").authorized, false);
  assert.equal(answered.decisionReference, `system2-decision:${prepared.request.id}`);

  const resolvedByLead = applyWorkflowPatch(
    answered.state,
    { tasks: [{ id: "TASK-010", status: "pending", blocker: null }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(resolvedByLead.ok, true);
  assert.equal(resolvedByLead.state.recordedDecisions[0].applied, true);
  assert.equal(resolvedByLead.state.tasks.find((t) => t.id === "TASK-012").blocker?.reason, "Unrelated external CI outage");
  const autoContinue = evalBoundary(resolvedByLead.state);
  assert.equal(autoContinue.decision, "continue");
  assert.equal(autoContinue.reason, "authorized_runnable_tasks_remaining");
  assert.deepEqual(autoContinue.diagnostic.runnableTaskIds, ["TASK-010"]);

  const validDecisionRef = validateAuthorizationProvenance(
    {
      source: "recorded_decision",
      reference: answered.decisionReference,
      summary: "User nominated staging-host-2 for read-only evaluation",
      authorizedTasks: ["TASK-010"],
    },
    BASE_BRANCH,
    NOW,
    answered.state.recordedDecisions,
  );
  assert.equal(validDecisionRef.ok, true);

  // Text fallback for an authorized PENDING (not pre-blocked) task keeps that task AND its dependents blocked while
  // independent authorized work remains runnable, and settles cleanly when no independent work remains.
  const pendingWithDependent = makeAuthorizedExecutingState([
    { id: "TASK-010", status: "pending", authorized: true },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
    { id: "TASK-012", status: "pending", authorized: true },
  ]);
  const immediateTextReq = prepareUserInputRequest(
    pendingWithDependent,
    { ...requestParams, immediateConsultation: true },
    BASE_BRANCH,
    NOW,
    "text_fallback",
  );
  assert.equal(immediateTextReq.ok, true);
  const textFallbackMixed = applyUserInputTextFallback(pendingWithDependent, immediateTextReq.request, NOW);
  const mixedGraph = analyzeTaskGraph(textFallbackMixed);
  assert.deepEqual(mixedGraph.runnableTasks.map((t) => t.id), ["TASK-012"]);
  assert.deepEqual(mixedGraph.blockedTasks.map((t) => t.id), ["TASK-010", "TASK-011"]);

  // Without independent work, text fallback for a pending task + dependent settles cleanly as awaiting_user_decision.
  const pendingOnly = makeAuthorizedExecutingState([
    { id: "TASK-010", status: "pending", authorized: true },
    { id: "TASK-011", status: "pending", dependsOn: ["TASK-010"], authorized: true },
  ]);
  const fallbackPrepared = prepareUserInputRequest(pendingOnly, requestParams, BASE_BRANCH, NOW, "text_fallback");
  assert.equal(fallbackPrepared.ok, true);
  const fallbackState = applyUserInputTextFallback(pendingOnly, fallbackPrepared.request, NOW);
  assert.equal(fallbackState.pendingRequest?.delivery, "text_fallback");
  const fallbackGraph = analyzeTaskGraph(fallbackState);
  assert.deepEqual(fallbackGraph.runnableTasks, []);
  assert.deepEqual(fallbackGraph.blockedTasks.map((t) => t.id), ["TASK-010", "TASK-011"]);
  const fallbackText = formatUserInputTextFallback(fallbackPrepared.request, "print");
  assert.match(fallbackText, /no dialog was displayed/);
  assert.match(fallbackText, /Which environment situation applies\?/);
  assert.match(fallbackText, /1\. I have a non-production machine/);

  // Vague assistant text omitting the fallback question/choices must NOT settle; presenting the request settles cleanly.
  const fallbackVague = evalBoundary(fallbackState, {
    terminalAssistant: {
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: ["final_answer"],
      fullText: "Waiting for your environment choice.",
    },
  });
  assert.equal(fallbackVague.decision, "continue");
  assert.equal(fallbackVague.reason, "undisplayed_text_fallback_request");

  const fallbackSettle = evalBoundary(fallbackState, {
    terminalAssistant: {
      provider: "openai-codex",
      api: "openai-codex-responses",
      model: "gpt-5.6-sol",
      stopReason: "stop",
      toolCallCount: 0,
      hasToolCalls: false,
      textPhases: ["final_answer"],
      fullText: fallbackText,
    },
  });
  assert.equal(fallbackSettle.decision, "settle");
  assert.equal(fallbackSettle.reason, "awaiting_user_decision");
}

// 26. Direct implementation assignment without spec/tasks.md: Gate 0 authorization -> execution ->
// continuation -> verification -> Gate 5 -> completed using runtime bookkeeping directly.
{
  const directBranch = [
    { id: "u1", type: "message", message: { role: "user", content: "/system2 build a small formatter plugin" } },
    { id: "u2", type: "message", message: { role: "user", content: "Gate 0 approved: go ahead and implement it directly." } },
  ];
  const activated = createActivatedState("Build small formatter plugin", NOW, "obj-direct");
  assert.equal(activated.status, "awaiting_approval");

  // Record Gate 0 direct implementation authorization with a single outcome entry (no spec/tasks.md).
  const executingRes = applyWorkflowPatch(
    activated,
    {
      status: "executing",
      authorization: {
        source: "user_message",
        reference: "u2",
        summary: "Gate 0 approved direct implementation of small formatter plugin.",
        authorizedTasks: ["impl-formatter-plugin"],
      },
      tasks: [
        { id: "impl-formatter-plugin", title: "Implement and verify formatter plugin", status: "in_progress", authorized: true },
      ],
    },
    directBranch,
    NOW,
  );
  assert.equal(executingRes.ok, true, executingRes.ok ? "" : executingRes.error);

  // Premature settle while direct outcome is still in_progress continues cleanly.
  const midRun = evalBoundary(executingRes.state);
  assert.equal(midRun.decision, "continue");
  assert.equal(midRun.reason, "authorized_runnable_tasks_remaining");
  assert.deepEqual(midRun.diagnostic.runnableTaskIds, ["impl-formatter-plugin"]);

  // Implementation done but verification still pending -> continues for verification & final review.
  const unverifiedRes = applyWorkflowPatch(
    executingRes.state,
    {
      tasks: [
        { id: "impl-formatter-plugin", status: "done", verificationStatus: "pending" },
      ],
    },
    directBranch,
    NOW,
  );
  assert.equal(unverifiedRes.ok, true);
  const needsVerify = evalBoundary(unverifiedRes.state);
  assert.equal(needsVerify.decision, "continue");
  assert.equal(needsVerify.reason, "authorized_verification_pending");

  // Verification & final review pass -> transitions cleanly to ready_for_gate5.
  const verifiedRes = applyWorkflowPatch(
    unverifiedRes.state,
    {
      tasks: [
        { id: "impl-formatter-plugin", status: "done", verificationStatus: "passed", evidence: ["pytest passed", "final code-reviewer passed"] },
      ],
    },
    directBranch,
    NOW,
  );
  assert.equal(verifiedRes.ok, true);
  const readyGate5 = evalBoundary(verifiedRes.state);
  assert.equal(readyGate5.decision, "settle");
  assert.equal(readyGate5.reason, "authorized_scope_complete");
  assert.equal(readyGate5.nextState.status, "ready_for_gate5");

  // After Gate 5 approval, workflow completes cleanly.
  const completedRes = applyWorkflowPatch(
    readyGate5.nextState,
    { status: "completed" },
    directBranch,
    NOW,
  );
  assert.equal(completedRes.ok, true);
  assert.equal(completedRes.state.status, "completed");
  assert.equal(completedRes.state.active, false);
}

// Pi emits UI lifecycle events independently; the second must not overtake
// the first transport. Hold callbacks explicitly rather than racing timers.
{
  const { default: cp } = await import("node:child_process");
  const { syncBuiltinESMExports } = await import("node:module");
  const original = cp.execFile;
  const sent = [];
  let release;
  const tick = () => new Promise(resolve => setImmediate(resolve));
  try {
    cp.execFile = (_exe, _args, _opts, done) => {
      if (_args.includes("-c")) return done(null, JSON.stringify(process.execPath));
      return {
        stdin: {
          on() { return this; },
          end(input) {
            const { name, session } = JSON.parse(input);
            sent.push([session, name]);
            if (name === "wait") release = () => done(null, "{}");
            else done(null, JSON.stringify(name === "start" ? { assignment: "test" } : {}));
          },
        },
      };
    };
    syncBuiltinESMExports();
    const { registerMonitor } = await import("../../distributions/pi/subagents/monitor.ts");
    const handlers = {};
    const monitor = registerMonitor({ on: (name, fn) => { handlers[name] = fn; } }, () => false);
    const ctx = { sessionManager: { getSessionId: () => "old" } };
    await monitor.start(ctx, "test");
    const wait = handlers.ui_prompt_start({}, ctx);
    const resume = handlers.ui_prompt_end({}, ctx);
    const context = handlers.context({ messages: [] }, ctx);
    await tick();
    assert.deepEqual(sent, [["old", "start"], ["old", "wait"]]);
    release();
    await Promise.all([wait, resume, context]);
    assert.deepEqual(sent.slice(-2), [["old", "resume"], ["old", "context"]]);

    const cancelled = handlers.ui_prompt_start({}, ctx);
    await tick();
    const end = handlers.ui_prompt_end({}, ctx);
    const stop = handlers.session_shutdown({}, ctx);
    const next = { sessionManager: { getSessionId: () => "new" } };
    const start = monitor.start(next, "new task");
    release();
    await Promise.all([cancelled, end, stop, start]);
    await handlers.context({ messages: [] }, next);
    assert.deepEqual(sent.slice(4), [["old", "wait"], ["old", "stop"], ["new", "start"], ["new", "context"]]);
  } finally {
    cp.execFile = original;
    syncBuiltinESMExports();
  }
}

console.log("pi_workflow_unit.mjs: all 26 behavioral scenarios + metadata + diagnostics + monitor ordering checks passed.");
