"""registry.py — Adapter auto-discovery and dispatch.

Reads ~/.claude.json mcpServers keys and project .mcp.json (if present)
to determine which diagramming MCP servers are connected. No tool-call probing.

Usage:
    from adapters.registry import get_adapter, detect_connected_mcps, AdapterNotAvailable

    adapter = get_adapter("pencil")
    result = adapter.push(graph, target=None)
"""

import importlib
import json
import os
import pkgutil
import sys
from pathlib import Path
from typing import Optional, Set

from .base import ADAPTER_REGISTRY, DiagramAdapter


class AdapterNotAvailable(Exception):
    """Raised when the requested adapter is not connected or not registered."""

    def __init__(self, name: str, connected: Set[str]):
        available = ", ".join(sorted(connected)) if connected else "(none detected)"
        super().__init__(
            f"MCP server '{name}' not connected or adapter not registered.\n"
            f"Connected diagramming MCPs: [{available}].\n"
            f"Configure the server in the active host, then verify its actual tools are available."
        )
        self.name = name
        self.connected = connected


def detect_connected_mcps() -> Set[str]:
    """Return set of mcp server names from ~/.claude.json + project .mcp.json."""
    connected: Set[str] = set()
    if os.environ.get('ARTH_HARNESS') == 'codex-cli':
        try:
            import tomllib
        except ImportError as error:
            raise RuntimeError('Codex MCP discovery requires Python 3.11 or newer') from error
        home = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
        servers = {}
        for config in (home / 'config.toml', Path.cwd() / '.codex/config.toml'):
            try:
                if config.stat().st_size > 1024 * 1024:
                    continue
                values = tomllib.loads(config.read_text()).get('mcp_servers', {})
                if isinstance(values, dict):
                    for name, settings in values.items():
                        if isinstance(settings, dict):
                            servers[name] = {**servers.get(name, {}), **settings}
            except (OSError, ValueError):
                continue
        return {name for name, settings in servers.items() if settings.get('enabled', True) is not False}

    # 1. User-level: ~/.claude.json
    user_claude = Path.home() / ".claude.json"
    if user_claude.exists():
        try:
            data = json.loads(user_claude.read_text(encoding="utf-8"))
            mcp_servers = data.get("mcpServers", {})
            connected.update(mcp_servers.keys())
        except (json.JSONDecodeError, OSError):
            pass

    # 2. Project-level: cwd/.mcp.json
    project_mcp = Path.cwd() / ".mcp.json"
    if project_mcp.exists():
        try:
            data = json.loads(project_mcp.read_text(encoding="utf-8"))
            mcp_servers = data.get("mcpServers", {})
            connected.update(mcp_servers.keys())
        except (json.JSONDecodeError, OSError):
            pass

    return connected


def _load_all_adapters() -> None:
    """Import all adapter modules (except base, registry, __init__) so they self-register."""
    adapters_pkg_dir = os.path.dirname(__file__)
    for finder, module_name, _ in pkgutil.iter_modules([adapters_pkg_dir]):
        if module_name in ("base", "registry"):
            continue
        full_name = f"adapters.{module_name}"
        if full_name not in sys.modules:
            try:
                importlib.import_module(f".{module_name}", package="adapters")
            except ImportError:
                pass


def get_adapter(name: str) -> DiagramAdapter:
    """Return the DiagramAdapter for the given name, or raise AdapterNotAvailable.

    'auto' picks the first available adapter whose MCP is connected.
    """
    _load_all_adapters()
    connected = detect_connected_mcps()

    if name == "auto":
        # Pick first adapter whose MCP is connected
        for adapter in ADAPTER_REGISTRY:
            if adapter.mcp_server_id in connected:
                return adapter
        raise AdapterNotAvailable("auto", connected)

    # Exact name match
    for adapter in ADAPTER_REGISTRY:
        if adapter.name == name:
            if adapter.is_available():
                return adapter
            raise AdapterNotAvailable(name, connected)

    # Name not in registry at all
    raise AdapterNotAvailable(name, connected)
