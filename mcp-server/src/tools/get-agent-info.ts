import { parseManifest } from "../utils/manifest-parser.js";
import { parseAgent, type AgentInfo } from "../utils/agent-parser.js";

interface AgentDetails {
  name: string;
  description: string;
  model: string;
  tools: string[];
  frameworks: string[];
  whenToUse: string[];
}

function extractFrameworks(content: string): string[] {
  const frameworks: string[] = [];
  const lines = content.split("\n");

  for (const line of lines) {
    // Match framework headings like "### 1. Porter's Five Forces"
    const match = line.match(/^###\s+\d+\.\s+(.+)/);
    if (match) {
      frameworks.push(match[1].trim());
    }
  }

  return frameworks;
}

function extractWhenToUse(content: string): string[] {
  const uses: string[] = [];
  const lines = content.split("\n");
  let inWhenToUse = false;

  for (const line of lines) {
    if (line.includes("When to Use")) {
      inWhenToUse = true;
      continue;
    }
    if (inWhenToUse) {
      if (line.startsWith("###") || line.startsWith("## ")) {
        inWhenToUse = false;
        continue;
      }
      const match = line.match(/^-\s+\*\*(.+?)\*\*/);
      if (match) {
        uses.push(match[1].trim());
      }
    }
  }

  return uses;
}

export function getAgentInfo(
  toolkitRoot: string,
  agentName: string
): AgentDetails | { error: string } {
  const manifest = parseManifest(toolkitRoot);
  const agentPath = manifest.agents.find((p) => {
    const name = p.split("/").pop()?.replace(".md", "");
    return name === agentName;
  });

  if (!agentPath) {
    const available = manifest.agents.map((p) =>
      p.split("/").pop()?.replace(".md", "")
    );
    return {
      error: `Agent "${agentName}" not found. Available agents: ${available.join(", ")}`,
    };
  }

  let agent: AgentInfo;
  try {
    agent = parseAgent(toolkitRoot, agentPath);
  } catch {
    return { error: `Failed to parse agent: ${agentPath}` };
  }

  return {
    name: agent.name,
    description: agent.description,
    model: agent.model,
    tools: agent.tools,
    frameworks: extractFrameworks(agent.content),
    whenToUse: extractWhenToUse(agent.content),
  };
}
