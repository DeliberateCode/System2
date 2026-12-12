// Deterministic behavioral unit tests for the System2 Pi continuation guard and diagnostics.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  analyzeTaskGraph,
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
  inspectSubagentToolResult,
  reconstructWorkflowStateFromBranch,
  SETTLEMENT_DIAGNOSTIC_ENTRY_TYPE,
  targetsSystem2Specialist,
  validateAuthorizationProvenance,
  WORKFLOW_STATE_ENTRY_TYPE,
} from "../tools/templates/pi_subagents/workflow.ts";
import { inspectLegacyAndShadowingFiles } from "../tools/templates/pi_subagents/diagnostics.ts";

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
    piVersion: "1.8.0",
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

// 4. Every remaining task requires a genuinely missing decision -> settles to awaiting_decision.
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
  const decision = evalBoundary(state);
  assert.equal(decision.decision, "settle");
  assert.equal(decision.reason, "all_remaining_tasks_blocked_on_decision");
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

  // Once unaffected work finishes, workflow settles to await decision on TASK-010.
  const afterUnaffected = applyWorkflowPatch(
    first.nextState,
    { tasks: [{ id: "TASK-011", status: "done", verificationStatus: "passed" }] },
    BASE_BRANCH,
    NOW,
  );
  assert.equal(afterUnaffected.ok, true);
  const second = evalBoundary(afterUnaffected.state);
  assert.equal(second.decision, "settle");
  assert.equal(second.reason, "all_remaining_tasks_blocked_on_decision");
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

console.log("pi_workflow_unit.mjs: all 21 behavioral scenarios + metadata + diagnostics checks passed.");
