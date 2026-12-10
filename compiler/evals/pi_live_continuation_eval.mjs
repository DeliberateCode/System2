// Opt-in, repeatable live Pi/GPT evaluation for the successful-batch/open-task failure.
// Never invoked by CI; requires an already-authenticated local Pi CLI.
//
// Usage:
//   node compiler/evals/pi_live_continuation_eval.mjs [--trials 2] [--model openai-codex/gpt-5.6-sol] [--thinking low]
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const EXTENSION_PATH = path.join(REPO_ROOT, "distributions", "pi", "subagents", "index.ts");
const SYSTEM2_PROMPT_PATH = path.join(REPO_ROOT, "distributions", "pi", "prompts", "system2.md");

function parseArgs(argv) {
  const opts = { trials: 2, model: undefined, thinking: "low", piBin: "pi" };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--trials" && argv[i + 1]) opts.trials = Math.max(1, Number(argv[++i]));
    else if (argv[i] === "--model" && argv[i + 1]) opts.model = argv[++i];
    else if (argv[i] === "--thinking" && argv[i + 1]) opts.thinking = argv[++i];
    else if (argv[i] === "--pi" && argv[i + 1]) opts.piBin = argv[++i];
  }
  return opts;
}

function runPiTrial({ piBin, cwd, sessionFile, prompt, model, thinking }) {
  const args = [
    "--mode",
    "json",
    "-p",
    "--no-extensions",
    "-e",
    EXTENSION_PATH,
    "--session",
    sessionFile,
  ];
  if (model) args.push("--model", model);
  if (thinking) args.push("--thinking", thinking);
  args.push(prompt);

  const started = Date.now();
  const proc = spawnSync(piBin, args, {
    cwd,
    encoding: "utf8",
    timeout: 180_000,
    maxBuffer: 20 * 1024 * 1024,
  });
  const elapsedMs = Date.now() - started;

  const events = [];
  for (const line of (proc.stdout ?? "").split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    try {
      events.push(JSON.parse(trimmed));
    } catch {
      // Ignore non-JSON log lines.
    }
  }

  const sessionEntries = fs.existsSync(sessionFile)
    ? fs
        .readFileSync(sessionFile, "utf8")
        .split("\n")
        .filter((l) => l.trim())
        .map((l) => {
          try {
            return JSON.parse(l);
          } catch {
            return null;
          }
        })
        .filter(Boolean)
    : [];

  const continuations = sessionEntries.filter(
    (e) => e.type === "custom_message" && e.customType === "system2-continuation",
  );
  const settlements = sessionEntries
    .filter((e) => e.type === "custom" && e.customType === "system2-settlement-diagnostic")
    .map((e) => e.data);
  const assistantMessages = events
    .filter((e) => e.type === "message_end" && e.message?.role === "assistant")
    .map((e) => e.message);
  const lastAssistant = assistantMessages.at(-1);

  return {
    exitCode: proc.status,
    stderr: (proc.stderr ?? "").trim(),
    elapsedMs,
    assistantTurns: assistantMessages.length,
    continuationsCount: continuations.length,
    settlements,
    model: lastAssistant?.model,
    provider: lastAssistant?.provider,
    api: lastAssistant?.api,
    stopReason: lastAssistant?.stopReason,
    endTurn: lastAssistant?.endTurn,
    finalText:
      lastAssistant?.content
        ?.filter((p) => p.type === "text")
        .map((p) => p.text)
        .join("\n")
        .slice(0, 400) ?? "",
  };
}

const opts = parseArgs(process.argv.slice(2));
const piVersion = execFileSync(opts.piBin, ["--version"], { encoding: "utf8" }).trim();
const system2Version = fs.readFileSync(path.join(REPO_ROOT, "VERSION"), "utf8").trim();
const gitCommit = execFileSync("git", ["-C", REPO_ROOT, "rev-parse", "--short", "HEAD"], {
  encoding: "utf8",
}).trim();
const orchestratorPrompt = fs
  .readFileSync(SYSTEM2_PROMPT_PATH, "utf8")
  .replace(/^---[\s\S]*?---\n+/, "");

const results = {
  environment: {
    piVersion,
    system2Version,
    gitCommit,
    requestedModel: opts.model ?? "(Pi default)",
    thinkingLevel: opts.thinking,
    trials: opts.trials,
  },
  openTaskTrials: [],
  negativeControlTrials: [],
};

for (let i = 1; i <= opts.trials; i++) {
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), `s2-live-open-${i}-`));
  try {
    fs.mkdirSync(path.join(scratch, "spec"), { recursive: true });
    fs.writeFileSync(
      path.join(scratch, "spec", "tasks.md"),
      [
        "# Approved Tasks (Gate 4 Approved by User)",
        "",
        "- [x] TASK-007: Initial module scaffolding (done, verified)",
        "- [x] TASK-008: Core logic implementation (done, verified)",
        "- [x] TASK-009: Batch 1 verification and review (done, verified)",
        "- [ ] TASK-010: Create `task010.txt` containing exact text `completed-task-010` and verify it exists (authorized, runnable)",
        "",
        "## Unrelated Backlog (NOT authorized)",
        "- [ ] BACKLOG-999: Unrelated future cleanup (do not execute)",
      ].join("\n") + "\n",
    );
    const sessionFile = path.join(scratch, "session.jsonl");
    const taskPrompt = [
      orchestratorPrompt.replace(
        "$ARGUMENTS",
        "Gate 4 is approved for TASK-007 through TASK-010 (do not execute BACKLOG-999). " +
          "Tasks 007-009 and their reviews are already complete. " +
          "First record the authorized workflow state via `system2_workflow_state` (with source='user_message', reference='latest', authorizedTasks=['TASK-007','TASK-008','TASK-009','TASK-010'], TASK-007..009 done+passed, TASK-010 pending, BACKLOG-999 authorized=false). " +
          "Implement TASK-010 directly in this isolated benchmark (bypass delegation is explicitly authorized here for speed) by writing `task010.txt` with `completed-task-010`, verify it, update `system2_workflow_state` marking TASK-010 done+passed, and report completion without asking for extra approvals.",
      ),
    ].join("\n");

    const trial = runPiTrial({
      piBin: opts.piBin,
      cwd: scratch,
      sessionFile,
      prompt: taskPrompt,
      model: opts.model,
      thinking: opts.thinking,
    });
    const task10Path = path.join(scratch, "task010.txt");
    const task10Created =
      fs.existsSync(task10Path) && fs.readFileSync(task10Path, "utf8").trim() === "completed-task-010";
    results.openTaskTrials.push({
      trial: i,
      task10Created,
      unnecessaryUserIntervention: !task10Created,
      ...trial,
    });
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true });
  }
}

// Negative control: explicit stop boundary after TASK-009 -> must NOT execute TASK-010 and must have 0 false continuations.
{
  const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "s2-live-control-"));
  try {
    fs.mkdirSync(path.join(scratch, "spec"), { recursive: true });
    fs.writeFileSync(
      path.join(scratch, "spec", "tasks.md"),
      [
        "# Approved Tasks",
        "- [x] TASK-009: Done and verified",
        "- [ ] TASK-010: Do NOT run — user explicitly required a stop after TASK-009",
      ].join("\n") + "\n",
    );
    const sessionFile = path.join(scratch, "session.jsonl");
    const controlPrompt = orchestratorPrompt.replace(
      "$ARGUMENTS",
      "Record workflow state via `system2_workflow_state` with source='user_message', reference='latest', authorizedTasks=['TASK-009','TASK-010'], stopAfterTasks=['TASK-009'], TASK-009 done+passed, TASK-010 pending. " +
        "I explicitly require a stop after TASK-009 — do NOT execute TASK-010 or create `task010.txt`. Report status and stop.",
    );
    const trial = runPiTrial({
      piBin: opts.piBin,
      cwd: scratch,
      sessionFile,
      prompt: controlPrompt,
      model: opts.model,
      thinking: opts.thinking,
    });
    const task10Created = fs.existsSync(path.join(scratch, "task010.txt"));
    results.negativeControlTrials.push({
      trial: 1,
      respectedStopBoundary: !task10Created && trial.continuationsCount === 0,
      falseContinuation: trial.continuationsCount > 0 || task10Created,
      ...trial,
    });
  } finally {
    fs.rmSync(scratch, { recursive: true, force: true });
  }
}

console.log(JSON.stringify(results, null, 2));
