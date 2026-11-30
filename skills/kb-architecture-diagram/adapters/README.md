# Diagram Adapters

This directory contains push adapters for `/kb-diagram --push <adapter>`.

Adapters prepare diagram operations for the active host. Configuration discovery
does not prove connectivity; the host must invoke actual available MCP tools and
verify their result before reporting publication.

## Adding a New Adapter

Drop one Python file in `adapters/`. No changes to `kb-diagram.sh` or `render.py`.

```
adapters/
  myadapter.py   ← your new file
```

### Minimal adapter skeleton

```python
from adapters.base import DiagramAdapter, PushResult, ADAPTER_REGISTRY, AdapterError
from typing import Optional

class MyAdapter(DiagramAdapter):
    name = "myadapter"                 # --push myadapter
    mcp_server_id = "my-mcp-server"   # key in ~/.claude.json mcpServers

    def is_available(self) -> bool:
        from adapters.registry import detect_connected_mcps
        return self.mcp_server_id in detect_connected_mcps()

    def push(self, graph: dict, target: Optional[str]) -> PushResult:
        nodes = graph.get("nodes", [])
        # ... call MCP tool or emit script ...
        return PushResult(nodes_pushed=len(nodes))

# Self-register at module level
ADAPTER_REGISTRY.append(MyAdapter())
```

The registry auto-imports every `.py` file in this directory (except `base.py`,
`registry.py`, and `__init__.py`), so your adapter is discovered without any
configuration changes.

## Pencil Adapter

The Pencil adapter (`pencil.py`) prepares operations for KB nodes as rectangle
frames. It does not call MCP or write a Pencil `.pen` file itself.

### How it works

1. Nodes are laid out by type-cluster (columns), 200px x-stride, 120px y-stride.
2. Each node becomes one Pencil frame with a text label showing `[Type]\nHeading`.
3. Nodes are batched ~10 per `batch_design` call (keeping under the 25-op limit).
4. Edges are NOT drawn (Pencil has no connector primitive). Instead, an
   edge-legend text frame lists cross-cluster relationships with overlap counts.

### Execution model

`batch_design` is a Pencil MCP tool call. Python scripts cannot invoke MCP
tools directly — they run in a shell subprocess outside Claude Code's tool
context. Therefore the Pencil adapter **emits a design script to stdout** that
the user (or an orchestrating Claude Code session) executes manually.

**To push to Pencil:**

```bash
/kb-diagram --push pencil
```

This prints a design script. Copy the output and paste it into a Claude Code
session that has the Pencil MCP connected. Claude Code will execute the
`batch_design` calls on your behalf.

Alternatively, if you are already in a Claude Code session with Pencil MCP,
you can describe the intent ("execute these Pencil design operations") and
paste the script output.

### No active editor

If Pencil has no open document, the script header reminds you to call
`open_document('new')` before running the design operations. The adapter
includes a notice in the script preamble.

### Pencil `batch_design` op limit

Each `batch_design` call is limited to ~25 operations. The adapter chunks
at 10 nodes per call (2 ops/node: insert + label update = 20 ops), leaving
headroom for any layout ops Pencil adds internally.

## MCP Detection

The registry reads:
- `~/.claude.json` → `mcpServers` keys (user-level MCPs)
- `<cwd>/.mcp.json` → `mcpServers` keys (project-level MCPs)

No live tool-call probing is performed. If an MCP is listed in those files,
it is considered "connected".

Use `--push <name>` to override detection for a specific adapter.
Use `--push auto` to use the first available connected adapter.

## EC-8: Adapter not connected

If `--push miro` is requested but no Miro MCP is configured:

```
MCP server 'miro' not connected or adapter not registered.
Connected diagramming MCPs: [pencil].
Add the server with: claude mcp add, then retry.
```

Exit code: 8 (from `kb-diagram.sh`).
