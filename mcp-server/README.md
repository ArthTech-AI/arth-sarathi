# Claude Agents MCP Server

Exposes the claude-agents toolkit to Claude Desktop via the Model Context Protocol (MCP).

## What It Does

Provides 5 tools to Claude Desktop:

| Tool | Description |
|---|---|
| `list_capabilities` | List available agents and skills, filtered by role |
| `get_project_status` | Plain-English project health from git/GitHub data |
| `get_templates` | Available template types (product brief, launch plan, etc.) |
| `run_template` | Get the prompt needed to execute a specific template |
| `get_agent_info` | Details about a specific agent (frameworks, when to use) |

## Setup

### 1. Install dependencies

```bash
cd mcp-server
npm install
```

### 2. Build

```bash
npm run build
```

### 3. Configure Claude Desktop

Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "claude-agents": {
      "command": "node",
      "args": ["/path/to/claude-agents/mcp-server/dist/index.js"],
      "env": {
        "CLAUDE_AGENTS_HOME": "/path/to/claude-agents"
      }
    }
  }
}
```

Replace `/path/to/claude-agents` with the actual path to your claude-agents installation (typically `~/.claude-agents`).

### 4. Restart Claude Desktop

The MCP server will appear in Claude Desktop's tool list.

## Development

```bash
npm run dev  # Run with tsx (no build needed)
```

## How It Works

- Reads `portable.manifest` to discover available agents and skills
- Parses YAML frontmatter from `.md` files to extract metadata
- Runs `git` and `gh` commands for project status
- All tools are read-only — nothing is modified
- Communicates via stdio (standard MCP transport)
