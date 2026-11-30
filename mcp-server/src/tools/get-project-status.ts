import { execSync } from "node:child_process";

interface StatusResult {
  projectName: string;
  branch: string;
  recentActivity: string[];
  openPRs: string[];
  mergedPRs: string[];
  openIssues: string[];
  summary: string;
}

function runGit(command: string, cwd: string): string {
  try {
    return execSync(command, { cwd, encoding: "utf-8", timeout: 10000 }).trim();
  } catch {
    return "";
  }
}

export function getProjectStatus(projectPath: string): StatusResult {
  const branch = runGit("git branch --show-current", projectPath);
  const recentLog = runGit(
    'git log --oneline --since="7 days ago" --format="%s (%an, %ar)"',
    projectPath
  );
  const openPRs = runGit(
    "gh pr list --state open --limit 10 --json title,author --jq '.[] | \"\\(.title) (\\(.author.login))\"'",
    projectPath
  );
  const mergedPRs = runGit(
    "gh pr list --state merged --limit 5 --json title,mergedAt --jq '.[] | \"\\(.title)\"'",
    projectPath
  );
  const openIssues = runGit(
    "gh issue list --limit 10 --json title,number --jq '.[] | \"#\\(.number) \\(.title)\"'",
    projectPath
  );

  // Determine project name from directory
  const projectName = projectPath.split("/").filter(Boolean).pop() || "Unknown";

  const recentLines = recentLog ? recentLog.split("\n").filter(Boolean) : [];
  const prLines = openPRs ? openPRs.split("\n").filter(Boolean) : [];
  const mergedLines = mergedPRs ? mergedPRs.split("\n").filter(Boolean) : [];
  const issueLines = openIssues ? openIssues.split("\n").filter(Boolean) : [];

  // Build plain-English summary
  const parts: string[] = [];
  if (mergedLines.length > 0) {
    parts.push(`${mergedLines.length} items shipped recently`);
  }
  if (prLines.length > 0) {
    parts.push(`${prLines.length} items in review`);
  }
  if (issueLines.length > 0) {
    parts.push(`${issueLines.length} open items`);
  }
  if (recentLines.length === 0) {
    parts.push("no activity in the past week");
  }

  const summary = parts.length > 0
    ? `Project ${projectName}: ${parts.join(", ")}.`
    : `Project ${projectName}: unable to gather status data.`;

  return {
    projectName,
    branch,
    recentActivity: recentLines.slice(0, 10),
    openPRs: prLines,
    mergedPRs: mergedLines,
    openIssues: issueLines,
    summary,
  };
}
