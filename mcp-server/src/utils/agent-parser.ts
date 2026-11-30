import { readFileSync } from "node:fs";
import { join, basename } from "node:path";
import matter from "gray-matter";

export interface AgentInfo {
  name: string;
  description: string;
  model: string;
  tools: string[];
  content: string;
  filePath: string;
}

export function parseAgent(toolkitRoot: string, agentPath: string): AgentInfo {
  const fullPath = join(toolkitRoot, agentPath);
  const raw = readFileSync(fullPath, "utf-8");
  const { data, content } = matter(raw);

  return {
    name: data.name || basename(agentPath, ".md"),
    description: data.description || "",
    model: data.model || "sonnet",
    tools: Array.isArray(data.tools)
      ? data.tools
      : typeof data.tools === "string"
        ? data.tools.split(",").map((t: string) => t.trim())
        : [],
    content,
    filePath: agentPath,
  };
}

export function parseAllAgents(
  toolkitRoot: string,
  agentPaths: string[]
): AgentInfo[] {
  const agents: AgentInfo[] = [];
  for (const path of agentPaths) {
    try {
      agents.push(parseAgent(toolkitRoot, path));
    } catch {
      // Skip agents that can't be parsed
    }
  }
  return agents;
}
