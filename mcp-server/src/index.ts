import { Server } from "@modelcontextprotocol/sdk/server/index.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  CallToolRequestSchema,
  ListToolsRequestSchema,
} from "@modelcontextprotocol/sdk/types.js";
import { homedir } from "node:os";
import { resolve } from "node:path";

import { listCapabilities } from "./tools/list-capabilities.js";
import { getProjectStatus } from "./tools/get-project-status.js";
import { getTemplates } from "./tools/get-templates.js";
import { runTemplate } from "./tools/run-template.js";
import { getAgentInfo } from "./tools/get-agent-info.js";

const TOOLKIT_ROOT =
  process.env.CLAUDE_AGENTS_HOME || resolve(homedir(), ".claude-agents");

const server = new Server(
  { name: "claude-agents", version: "0.1.0" },
  { capabilities: { tools: {} } }
);

server.setRequestHandler(ListToolsRequestSchema, async () => ({
  tools: [
    {
      name: "list_capabilities",
      description:
        "List available agents and skills in the claude-agents toolkit, optionally filtered by role (pm, founder, designer, marketer, engineer).",
      inputSchema: {
        type: "object" as const,
        properties: {
          role: {
            type: "string",
            enum: ["pm", "founder", "designer", "marketer", "engineer"],
            description: "Filter capabilities by role. Omit for all.",
          },
        },
      },
    },
    {
      name: "get_project_status",
      description:
        "Get a plain-English project health summary from git history, PRs, and issues.",
      inputSchema: {
        type: "object" as const,
        properties: {
          project_path: {
            type: "string",
            description: "Absolute path to the project directory.",
          },
        },
        required: ["project_path"],
      },
    },
    {
      name: "get_templates",
      description:
        "List all available template types (product-brief, launch-plan, status-report, etc.) with descriptions.",
      inputSchema: {
        type: "object" as const,
        properties: {},
      },
    },
    {
      name: "run_template",
      description:
        "Get the agent and prompt needed to execute a specific template. Returns instructions for generating the deliverable.",
      inputSchema: {
        type: "object" as const,
        properties: {
          type: {
            type: "string",
            description:
              "Template type: product-brief, launch-plan, status-report, design-critique, meeting-briefing, blog-post, or user-persona.",
          },
          topic: {
            type: "string",
            description:
              "The subject for the template (e.g., 'user notifications', 'dark mode launch').",
          },
        },
        required: ["type", "topic"],
      },
    },
    {
      name: "get_agent_info",
      description:
        "Get detailed information about a specific agent, including its description, frameworks, and when to use it.",
      inputSchema: {
        type: "object" as const,
        properties: {
          agent_name: {
            type: "string",
            description:
              "The agent name (e.g., 'product-manager', 'competitive-analyst', 'content-strategist').",
          },
        },
        required: ["agent_name"],
      },
    },
  ],
}));

server.setRequestHandler(CallToolRequestSchema, async (request) => {
  const { name, arguments: args } = request.params;

  try {
    switch (name) {
      case "list_capabilities": {
        const role = (args as { role?: string }).role;
        const result = listCapabilities(TOOLKIT_ROOT, role);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      }

      case "get_project_status": {
        const { project_path } = args as { project_path: string };
        const result = getProjectStatus(project_path);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      }

      case "get_templates": {
        const result = getTemplates();
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      }

      case "run_template": {
        const { type, topic } = args as { type: string; topic: string };
        const result = runTemplate(type, topic);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      }

      case "get_agent_info": {
        const { agent_name } = args as { agent_name: string };
        const result = getAgentInfo(TOOLKIT_ROOT, agent_name);
        return { content: [{ type: "text", text: JSON.stringify(result, null, 2) }] };
      }

      default:
        return {
          content: [{ type: "text", text: `Unknown tool: ${name}` }],
          isError: true,
        };
    }
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    return {
      content: [{ type: "text", text: `Error: ${message}` }],
      isError: true,
    };
  }
});

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
}

main().catch((error) => {
  console.error("Server failed to start:", error);
  process.exit(1);
});
