import { execFile } from "node:child_process";
import { access, readdir, readFile } from "node:fs/promises";
import { dirname, join, resolve } from "node:path";
import { promisify } from "node:util";
import type { PendingUserRequest, SettlementDiagnostic, WorkflowState } from "./workflow.ts";
import { analyzeTaskGraph, INACTIVE_WORKFLOW_NOTE } from "./workflow.ts";

const execFileAsync = promisify(execFile);

export interface LegacyFileFinding {
  path: string;
  kind:
    | "legacy_system_prompt"
    | "custom_system_prompt"
    | "legacy_preview_lock"
    | "legacy_project_extension"
    | "shadowing_prompt"
    | "shadowing_skill";
  note: string;
}

export interface InstalledSystem2Info {
  packageRoot: string;
  version: string;
  provenanceVersion?: string;
  generatedFrom?: string;
  gitRevision?: string;
  gitBranch?: string;
}

export interface SubagentRuntimeInfo {
  registered: boolean;
  active: boolean;
  implementation: "bundled-system2-upstream" | "external-extension" | "none";
  sourcePath?: string;
  specialistStatus: "valid" | "missing" | "conflicting" | "error";
  specialistDetail?: string;
}

export interface InquiryRuntimeInfo {
  piVersionSupported: boolean;
  verifiedPiVersion: string;
  toolRegistered: boolean;
  toolActive: boolean;
  owner: "bundled-system2" | "external-shadow" | "none";
  toolSourcePath?: string;
  duplicateSkillPaths: string[];
  collisionWarning?: string;
}

export interface System2RuntimeDiagnosticsReport {
  piVersion: string;
  system2: InstalledSystem2Info;
  subagent: SubagentRuntimeInfo;
  inquiry?: InquiryRuntimeInfo;
  workflow: {
    contextRole: "lead" | "specialist";
    guardActive: boolean;
    active: boolean;
    status: WorkflowState["status"];
    objective: string;
    authorizationSummary?: string;
    authorizationProvenance?: string;
    exclusions: string[];
    stopAfterTasks: string[];
    pauseReason?: string;
    stallReason?: string;
    inactiveNote?: string;
    pendingRequest?: {
      id: string;
      kind: PendingUserRequest["kind"];
      status: PendingUserRequest["status"];
      delivery: PendingUserRequest["delivery"];
      question: string;
      blockedScope: string;
      affectedTaskIds: string[];
    };
    runnableTaskIds: string[];
    blockedTaskIds: string[];
    budget: {
      totalInterventions: number;
      maxTotalInterventions: number;
      noProgressCount: number;
      maxNoProgress: number;
      lastAttemptedAction?: string;
    };
  };
  legacyAndShadowing: LegacyFileFinding[];
  lastSettlement?: SettlementDiagnostic;
}

async function fileExists(path: string): Promise<boolean> {
  try {
    await access(path);
    return true;
  } catch {
    return false;
  }
}

async function readJsonSafe(path: string): Promise<Record<string, unknown> | undefined> {
  try {
    const raw = await readFile(path, "utf8");
    const parsed = JSON.parse(raw) as unknown;
    if (typeof parsed === "object" && parsed !== null && !Array.isArray(parsed)) {
      return parsed as Record<string, unknown>;
    }
  } catch {
    // Missing or unreadable metadata stays absent rather than failing diagnostics.
  }
  return undefined;
}

async function readGitInfo(dir: string): Promise<{ revision?: string; branch?: string }> {
  try {
    const { stdout: rev } = await execFileAsync("git", ["-C", dir, "rev-parse", "--short", "HEAD"], {
      timeout: 2000,
    });
    let branch: string | undefined;
    try {
      const { stdout: br } = await execFileAsync(
        "git",
        ["-C", dir, "rev-parse", "--abbrev-ref", "HEAD"],
        { timeout: 2000 },
      );
      branch = br.trim() || undefined;
    } catch {
      // Detached HEAD or unavailable branch metadata.
    }
    return { revision: rev.trim() || undefined, branch };
  } catch {
    return {};
  }
}

export async function inspectInstalledSystem2(extensionFilePath: string): Promise<InstalledSystem2Info> {
  const packageRoot = resolve(dirname(extensionFilePath), "..");
  const pkg = await readJsonSafe(join(packageRoot, "package.json"));
  const provenance = await readJsonSafe(join(packageRoot, "PROVENANCE.json"));
  const git = await readGitInfo(packageRoot);

  const version =
    (typeof pkg?.version === "string" && pkg.version) ||
    (typeof provenance?.channel_version === "string" && provenance.channel_version) ||
    "unknown";

  return {
    packageRoot,
    version,
    provenanceVersion: typeof provenance?.channel_version === "string" ? provenance.channel_version : undefined,
    generatedFrom: typeof provenance?.generated_from === "string" ? provenance.generated_from : undefined,
    gitRevision: git.revision,
    gitBranch: git.branch,
  };
}

export async function inspectLegacyAndShadowingFiles(cwd: string): Promise<LegacyFileFinding[]> {
  const findings: LegacyFileFinding[] = [];

  const systemMdPath = join(cwd, ".pi", "SYSTEM.md");
  if (await fileExists(systemMdPath)) {
    try {
      const content = await readFile(systemMdPath, "utf8");
      const hasLegacyMarkers = /system2_delegate|system2_request_gate_approval|system2_child_complete/.test(content);
      if (hasLegacyMarkers) {
        findings.push({
          path: ".pi/SYSTEM.md",
          kind: "legacy_system_prompt",
          note:
            "Contains legacy System2 preview tool instructions (`system2_delegate` / `system2_request_gate_approval`). " +
            "Inspect for custom user edits and archive outside Pi discovery paths while preserving custom content.",
        });
      } else {
        findings.push({
          path: ".pi/SYSTEM.md",
          kind: "custom_system_prompt",
          note:
            "Project system prompt exists without legacy System2 preview markers. Leave unrelated custom instructions intact, " +
            "but note that a project `.pi/SYSTEM.md` overrides Pi's default system prompt.",
        });
      }
    } catch {
      findings.push({
        path: ".pi/SYSTEM.md",
        kind: "custom_system_prompt",
        note: "Present but unreadable; inspect manually before changing.",
      });
    }
  }

  const rootLockPath = join(cwd, "system2.pi.lock.json");
  if (await fileExists(rootLockPath)) {
    findings.push({
      path: "system2.pi.lock.json",
      kind: "legacy_preview_lock",
      note:
        "Root preview lock found (current workspace overlay locks live under `.system2/pi/system2.pi.lock.json`). " +
        "Review its ownership list before archiving legacy artifacts.",
    });
  }

  const legacyExtPath = join(cwd, ".pi", "extensions", "system2.ts");
  if (await fileExists(legacyExtPath)) {
    findings.push({
      path: ".pi/extensions/system2.ts",
      kind: "legacy_project_extension",
      note: "Legacy project-local System2 extension found. Inspect for local customizations and archive outside Pi discovery paths.",
    });
  }

  const promptsDir = join(cwd, ".pi", "prompts");
  if (await fileExists(promptsDir)) {
    try {
      const entries = await readdir(promptsDir);
      for (const name of entries.sort()) {
        if (/^system2(?:-[a-z0-9-]+)?\.md$/.test(name)) {
          findings.push({
            path: `.pi/prompts/${name}`,
            kind: "shadowing_prompt",
            note: "Project-local System2 prompt may shadow the installed System2 package prompt; inspect before archiving.",
          });
        }
      }
    } catch {
      // Ignore unreadable directories.
    }
  }

  const skillsDir = join(cwd, ".pi", "skills");
  if (await fileExists(skillsDir)) {
    try {
      const entries = await readdir(skillsDir);
      const shadowing = entries.filter((name) => name.startsWith("system2-role-")).sort();
      if (shadowing.length > 0) {
        findings.push({
          path: ".pi/skills/system2-role-*",
          kind: "shadowing_skill",
          note: `${shadowing.length} project-local System2 role skill(s) (${shadowing.slice(0, 3).join(", ")}${shadowing.length > 3 ? ", ..." : ""}) may shadow the installed package skills.`,
        });
      }
      if (entries.includes("deliberate-inquiry")) {
        findings.push({
          path: ".pi/skills/deliberate-inquiry",
          kind: "shadowing_skill",
          note: "Project-local `deliberate-inquiry` skill may shadow Core's installed `deliberate-inquiry` skill.",
        });
      }
    } catch {
      // Ignore unreadable directories.
    }
  }

  return findings;
}

export function detectInquiryShadowing(params: {
  piVersionSupported: boolean;
  verifiedPiVersion: string;
  extensionFilePath: string;
  packageRoot: string;
  allTools: ReadonlyArray<{ name: string; sourceInfo?: { path?: string } }>;
  activeTools: ReadonlyArray<string>;
  commands?: ReadonlyArray<{ name?: string; source?: string; path?: string; sourceInfo?: { path?: string } }>;
  externalDuplicateSkillPaths?: ReadonlyArray<string>;
}): InquiryRuntimeInfo {
  const inquiryTools = params.allTools.filter((tool) => tool.name === "system2_inquiry");
  const toolRegistered = inquiryTools.length > 0;
  const toolActive = params.activeTools.includes("system2_inquiry");
  const toolSourcePath = inquiryTools[0]?.sourceInfo?.path;
  const ownExt = resolve(params.extensionFilePath);
  const ownRoot = resolve(params.packageRoot);

  const owner: InquiryRuntimeInfo["owner"] = !toolRegistered
    ? "none"
    : !toolSourcePath || resolve(toolSourcePath) === ownExt
      ? "bundled-system2"
      : "external-shadow";

  const duplicateSkillSet = new Set<string>();
  for (const cmd of params.commands ?? []) {
    if (cmd.name !== "skill:deliberate-inquiry") continue;
    const cmdPath = cmd.path ?? cmd.sourceInfo?.path;
    if (!cmdPath) continue;
    const resolvedCmd = resolve(cmdPath);
    if (resolvedCmd !== ownRoot && !resolvedCmd.startsWith(`${ownRoot}/`) && !resolvedCmd.startsWith(`${ownRoot}\\`)) {
      duplicateSkillSet.add(resolvedCmd);
    }
  }
  for (const p of params.externalDuplicateSkillPaths ?? []) {
    const resolvedExt = resolve(p);
    if (resolvedExt !== ownRoot && !resolvedExt.startsWith(`${ownRoot}/`) && !resolvedExt.startsWith(`${ownRoot}\\`)) {
      duplicateSkillSet.add(resolvedExt);
    }
  }
  const duplicateSkillPaths = [...duplicateSkillSet].sort();

  let collisionWarning: string | undefined;
  if (owner === "external-shadow" || duplicateSkillPaths.length > 0) {
    const sources: string[] = [];
    if (owner === "external-shadow" && toolSourcePath) sources.push(`tool ${toolSourcePath}`);
    for (const p of duplicateSkillPaths) sources.push(`skill ${p}`);
    collisionWarning =
      `Duplicate deliberate-inquiry / system2_inquiry registration detected (${sources.join("; ")}). ` +
      "Pi uses first-wins loading for skills and extension tools, so an earlier-loaded package (such as System2-Pi-Skills <= 0.1.0) shadows Core. " +
      "Update System2-Pi-Skills to retire its duplicate deliberate-inquiry and system2_inquiry (consult and stateless-loop remain untouched) or remove the duplicate, then run /reload.";
  }

  return {
    piVersionSupported: params.piVersionSupported,
    verifiedPiVersion: params.verifiedPiVersion,
    toolRegistered,
    toolActive,
    owner,
    toolSourcePath,
    duplicateSkillPaths,
    collisionWarning,
  };
}

export function buildDiagnosticsReport(params: {
  piVersion: string;
  system2: InstalledSystem2Info;
  subagent: SubagentRuntimeInfo;
  inquiry?: InquiryRuntimeInfo;
  state: WorkflowState;
  isSpecialist: boolean;
  legacyAndShadowing: LegacyFileFinding[];
  lastSettlement?: SettlementDiagnostic;
}): System2RuntimeDiagnosticsReport {
  const analysis = analyzeTaskGraph(params.state);
  const runnableTaskIds = [
    ...analysis.verificationPendingTasks.map((t) => t.id),
    ...analysis.runnableTasks.map((t) => t.id),
  ];
  const blockedTaskIds = analysis.blockedTasks.map((t) => t.id);

  return {
    piVersion: params.piVersion,
    system2: params.system2,
    subagent: params.subagent,
    inquiry: params.inquiry,
    workflow: {
      contextRole: params.isSpecialist ? "specialist" : "lead",
      guardActive: !params.isSpecialist && params.state.active && params.state.status === "executing",
      active: params.state.active,
      status: params.state.status,
      objective: params.state.objective,
      authorizationSummary: params.state.authorization?.summary,
      authorizationProvenance: params.state.authorization
        ? `${params.state.authorization.source}:${params.state.authorization.reference}`
        : undefined,
      exclusions: params.state.authorization?.exclusions ?? [],
      stopAfterTasks: params.state.authorization?.stopAfterTasks ?? [],
      pauseReason: params.state.pauseReason,
      stallReason: params.state.stallReason,
      inactiveNote: !params.state.active ? INACTIVE_WORKFLOW_NOTE : undefined,
      pendingRequest: params.state.pendingRequest
        ? {
            id: params.state.pendingRequest.id,
            kind: params.state.pendingRequest.kind,
            status: params.state.pendingRequest.status,
            delivery: params.state.pendingRequest.delivery,
            question: params.state.pendingRequest.question,
            blockedScope: params.state.pendingRequest.blockedScope,
            affectedTaskIds: [...params.state.pendingRequest.affectedTaskIds],
          }
        : undefined,
      runnableTaskIds,
      blockedTaskIds,
      budget: {
        totalInterventions: params.state.budget.totalInterventions,
        maxTotalInterventions: params.state.budget.maxTotalInterventions,
        noProgressCount: params.state.budget.noProgressCount,
        maxNoProgress: params.state.budget.maxNoProgress,
        lastAttemptedAction: params.state.budget.lastAttemptedAction,
      },
    },
    legacyAndShadowing: params.legacyAndShadowing,
    lastSettlement: params.lastSettlement,
  };
}

export function formatDiagnosticsSummary(report: System2RuntimeDiagnosticsReport): string {
  const lines: string[] = [
    `System2 ${report.system2.version} (${report.system2.packageRoot}${report.system2.gitRevision ? `, git ${report.system2.gitRevision}${report.system2.gitBranch ? ` @ ${report.system2.gitBranch}` : ""}` : ""}) on Pi ${report.piVersion}`,
    `Subagent: ${report.subagent.implementation} (${report.subagent.active ? "active" : report.subagent.registered ? "registered-inactive" : "missing"}${report.subagent.sourcePath ? `, ${report.subagent.sourcePath}` : ""}); specialist=${report.subagent.specialistStatus}${report.subagent.specialistDetail ? ` (${report.subagent.specialistDetail})` : ""}`,
    ...(report.inquiry
      ? [
          `Inquiry: ${report.inquiry.owner} (${report.inquiry.toolActive ? "active" : report.inquiry.toolRegistered ? "registered-inactive" : "missing"}; pi>=${report.inquiry.verifiedPiVersion}=${report.inquiry.piVersionSupported ? "yes" : "no"}${report.inquiry.toolSourcePath ? `, ${report.inquiry.toolSourcePath}` : ""})`,
          ...(report.inquiry.collisionWarning ? [`Inquiry warning: ${report.inquiry.collisionWarning}`] : []),
        ]
      : []),
    `Workflow (${report.workflow.contextRole}): ${report.workflow.active ? report.workflow.status : "inactive"}; continuation guard=${report.workflow.guardActive ? "active" : "inactive"}${report.workflow.objective ? `; objective="${report.workflow.objective}"` : ""}`,
  ];
  if (report.workflow.active) {
    lines.push(
      `Tasks: runnable=[${report.workflow.runnableTaskIds.join(", ")}], blocked=[${report.workflow.blockedTaskIds.join(", ")}], budget=${report.workflow.budget.totalInterventions}/${report.workflow.budget.maxTotalInterventions} (no-progress ${report.workflow.budget.noProgressCount}/${report.workflow.budget.maxNoProgress})`,
    );
    if (report.workflow.pendingRequest) {
      const pr = report.workflow.pendingRequest;
      lines.push(
        `Pending user input (${pr.status}, ${pr.delivery}): "${pr.question}" [scope: ${pr.blockedScope}]`,
      );
    }
    if (report.workflow.pauseReason) lines.push(`Pause reason: ${report.workflow.pauseReason}`);
    if (report.workflow.stallReason) lines.push(`Stall reason: ${report.workflow.stallReason}`);
  } else if (report.workflow.inactiveNote) {
    lines.push(`Workflow note: ${report.workflow.inactiveNote}`);
  }
  if (report.legacyAndShadowing.length > 0) {
    lines.push("Legacy / shadowing files:");
    for (const finding of report.legacyAndShadowing) {
      lines.push(`- ${finding.path} (${finding.kind}): ${finding.note}`);
    }
  } else {
    lines.push("Legacy / shadowing files: none detected.");
  }
  if (report.lastSettlement) {
    const s = report.lastSettlement;
    lines.push(
      `Last settlement: decision=${s.decision}, reason=${s.reason}, stopReason=${s.stopReason ?? "none"}${s.rawStopReason ? ` (raw=${s.rawStopReason})` : ""}, endTurn=${s.endTurn === undefined ? "unset" : String(s.endTurn)}, toolCalls=${s.toolCallCount}, phases=[${s.textPhases.join(", ")}]`,
    );
  } else {
    lines.push("Last settlement: none recorded on active branch.");
  }
  return lines.join("\n");
}
