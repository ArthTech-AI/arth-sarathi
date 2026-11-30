"""base.py — DiagramAdapter abstract base class.

All diagram push adapters must inherit from DiagramAdapter and implement
is_available() and push(). Self-register in ADAPTER_REGISTRY at module level.

Example minimal adapter:

    from adapters.base import DiagramAdapter, PushResult, ADAPTER_REGISTRY
    from dataclasses import dataclass

    class MyAdapter(DiagramAdapter):
        name = "myadapter"
        mcp_server_id = "my-mcp-server-name"   # key in ~/.claude.json mcpServers

        def is_available(self) -> bool:
            from adapters.registry import detect_connected_mcps
            return self.mcp_server_id in detect_connected_mcps()

        def push(self, graph: dict, target=None) -> PushResult:
            nodes = graph.get("nodes", [])
            # ... push logic ...
            return PushResult(nodes_pushed=len(nodes))

    ADAPTER_REGISTRY.append(MyAdapter())
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class PushResult:
    """Returned by DiagramAdapter.push() on success."""
    nodes_pushed: int = 0
    pen_path: Optional[str] = None   # Pencil-specific; None for other adapters
    extra: dict = field(default_factory=dict)


class DiagramAdapter(ABC):
    """Base class for all diagram push adapters."""

    #: Adapter identifier used with --push <name>
    name: str = ""

    #: MCP server key as it appears in ~/.claude.json mcpServers
    mcp_server_id: str = ""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if this adapter's MCP is currently connected."""
        ...

    @abstractmethod
    def push(self, graph: dict, target: Optional[str]) -> PushResult:
        """Push graph to the diagramming tool.

        Args:
            graph: dict with key 'nodes' (list of node dicts from graph.jsonl).
            target: optional adapter-specific target (e.g. file path, board id).

        Returns:
            PushResult with at minimum nodes_pushed count.

        Raises:
            AdapterError: on push failure (caller prints and exits non-zero).
        """
        ...


class AdapterError(Exception):
    """Raised by adapters on push failure."""


# Module-level registry — adapters self-register here on import.
ADAPTER_REGISTRY: list = []
