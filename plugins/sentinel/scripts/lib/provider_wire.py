#!/usr/bin/env python3
"""
provider_wire.py — the Anthropic-wire half of the provider registry.

Imported by provider_registry.py (never run on its own, never imported from
hooks/, install.sh, compiler.sh or skills/_lib — same N5 rule). Holds what the
local model router (scripts/lib/arth_proxy.py) needs from a descriptor:

  anthropic_wire:            optional descriptor block — WHERE the provider
    messages_url: <url>      serves the Anthropic Messages API and how to
    auth_header: x-api-key   authenticate there. Claude Code speaks only this
    strip_fields: [..]       wire, so a provider that declares it is probed —
    count_tokens: false      and admitted for the execution lane — ON it.

  - validate_anthropic_wire  schema + cross-field checks (zero network)
  - resolve_wire             the effective wire: the block, or derived from
                             `wire: anthropic-compatible` + endpoint
  - probe_claude_code_shape  7th conformance probe: a faithful miniature of the
                             request Claude Code actually sends (captured from
                             claude-cli 2.1.278 on 2026-09-19), streamed, with a
                             21-tool list — strip_fields applied exactly as the
                             router applies them
  - render_proxy_json        the JSON twin of proxy/config.yaml (the router is
                             stdlib-only and never parses YAML)
  - render_settings_snippet  the REVIEWABLE Claude Code settings the router
                             needs — emitted next to the config, never applied
  - render_catalog           arth-router catalog rows in the router's real schema
                             (ModelEntry / PlatformEntry), admitted providers only
  - discover                 list every model an endpoint serves and live-probe
                             each on the Anthropic wire (RAM-gated for local)

Dependencies: python3 stdlib only.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
AUTH_HEADER_ENUM = {"x-api-key", "bearer", "none"}
FIELD_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
# Fields the router may never strip — without them the request is not a request.
UNSTRIPPABLE = {"model", "messages", "max_tokens", "tools", "system", "stream", "tool_choice"}
WIRE_KEYS = {"messages_url", "auth_header", "strip_fields", "count_tokens", "resolved_model_from"}

# What claude-cli 2.1.278 sent on 2026-09-19 (captured against a local capture
# server; see docs/guides/open-models-with-claude-code.md). The set grows with
# Claude Code releases — re-capture when the probe starts failing on a release.
CC_SHAPE_SOURCE = "claude-cli/2.1.278, captured 2026-09-19"
CC_BETAS = ("claude-code-20250219,oauth-2025-04-20,context-1m-2025-08-07,interleaved-thinking-2025-05-14,"
            "thinking-token-count-2026-05-13,context-management-2025-06-27,prompt-caching-scope-2026-01-05,"
            "mid-conversation-system-2026-04-07,per-turn-control-2026-07-01,mid-conversation-tool-changes-2026-07-01,"
            "advisor-tool-2026-03-01,effort-2025-11-24,fallback-credit-2026-06-01,dangerous-tool-use-2026-09-03,"
            "afk-mode-2026-01-31,extended-cache-ttl-2025-04-11")
EXTRA_FIELD_RE = re.compile(r"Extra inputs are not permitted, field: '([A-Za-z0-9_]+)'")

TOOL_DEF = {"name": "get_time", "description": "Get the current time in a named city.",
            "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}}
TOOL_PROMPT = "What time is it in Tokyo? Use the get_time tool."


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def validate_anthropic_wire(data: dict, line) -> list[tuple]:
    """(line, code, message) tuples. `line(*path)` maps a key path to a line."""
    if "anthropic_wire" not in data:
        return []
    errors: list[tuple] = []
    aw = data.get("anthropic_wire")
    here = line("anthropic_wire")
    if data.get("kind") != "model-provider":
        return [(here, "E-ANTHROPIC-WIRE", "anthropic_wire is only valid for kind: model-provider")]
    if not isinstance(aw, dict):
        return [(here, "E-ANTHROPIC-WIRE", "anthropic_wire must be a mapping")]
    for key in aw:
        if key not in WIRE_KEYS:
            errors.append((line("anthropic_wire", key), "E-ANTHROPIC-WIRE",
                           f"anthropic_wire.{key} is not a known key (known: {sorted(WIRE_KEYS)})"))
    hosting = data.get("hosting")
    url = aw.get("messages_url")
    if not isinstance(url, str) or not url:
        errors.append((here, "E-ANTHROPIC-WIRE", "anthropic_wire.messages_url is required"))
    else:
        parsed = urlparse(url)
        uline = line("anthropic_wire", "messages_url")
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            errors.append((uline, "E-ANTHROPIC-WIRE", "anthropic_wire.messages_url must be an http(s) URL"))
        elif not parsed.path.endswith("/v1/messages") or parsed.query:
            errors.append((uline, "E-ANTHROPIC-WIRE",
                           "anthropic_wire.messages_url must be the full Messages endpoint (ends in /v1/messages, no "
                           "query) — the router posts to it verbatim"))
        elif hosting == "local" and parsed.hostname not in LOCAL_HOSTS:
            errors.append((uline, "E-LOCAL-HOST",
                           f"hosting: local anthropic_wire.messages_url host {parsed.hostname!r} is not one of {sorted(LOCAL_HOSTS)}"))
        elif hosting == "api" and parsed.scheme != "https" and parsed.hostname not in LOCAL_HOSTS:
            errors.append((uline, "E-ANTHROPIC-WIRE",
                           "hosting: api anthropic_wire.messages_url must be https — a credential travels on it"))
    auth = aw.get("auth_header", "x-api-key" if hosting == "api" else "none")
    aline = line("anthropic_wire", "auth_header")
    if auth not in AUTH_HEADER_ENUM:
        errors.append((aline, "E-ANTHROPIC-WIRE", f"anthropic_wire.auth_header {auth!r} must be one of {sorted(AUTH_HEADER_ENUM)}"))
    elif hosting == "api" and auth == "none":
        errors.append((aline, "E-ANTHROPIC-WIRE", "hosting: api requires anthropic_wire.auth_header x-api-key or bearer"))
    elif hosting == "local" and auth != "none":
        errors.append((aline, "E-ANTHROPIC-WIRE", "hosting: local has no credential — anthropic_wire.auth_header must be none"))
    strip = aw.get("strip_fields", [])
    sline = line("anthropic_wire", "strip_fields")
    if not isinstance(strip, list) or not all(isinstance(f, str) and FIELD_NAME_RE.match(f) for f in strip):
        errors.append((sline, "E-ANTHROPIC-WIRE", "anthropic_wire.strip_fields must be a list of top-level request field names"))
    else:
        bad = sorted(set(strip) & UNSTRIPPABLE)
        if bad:
            errors.append((sline, "E-ANTHROPIC-WIRE", f"anthropic_wire.strip_fields may not strip {bad} — the request would not be a request"))
    if "count_tokens" in aw and not isinstance(aw.get("count_tokens"), bool):
        errors.append((line("anthropic_wire", "count_tokens"), "E-ANTHROPIC-WIRE", "anthropic_wire.count_tokens must be a bool"))
    if "resolved_model_from" in aw:
        rmf = aw.get("resolved_model_from")
        if rmf != "body.model":
            errors.append((line("anthropic_wire", "resolved_model_from"), "E-ANTHROPIC-WIRE",
                           "anthropic_wire.resolved_model_from must be 'body.model' (a response header is never read: nothing consumes one)"))
    return errors


def resolve_wire(data: dict):
    """The effective Anthropic wire of a descriptor, or None when it has none."""
    hosting = data.get("hosting")
    aw = data.get("anthropic_wire")
    if isinstance(aw, dict) and aw.get("messages_url"):
        return {"messages_url": aw["messages_url"],
                "auth_header": aw.get("auth_header", "x-api-key" if hosting == "api" else "none"),
                "strip_fields": list(aw.get("strip_fields") or []),
                "count_tokens": bool(aw.get("count_tokens", False)),
                "source": "anthropic_wire"}
    if data.get("wire") == "anthropic-compatible" and isinstance(data.get("endpoint"), str):
        return {"messages_url": data["endpoint"].rstrip("/") + "/v1/messages",
                "auth_header": "x-api-key" if hosting == "api" else "none",
                "strip_fields": [], "count_tokens": False, "source": "wire: anthropic-compatible"}
    return None


def auth_headers(wire: dict, auth_value) -> dict:
    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    if auth_value:
        if wire.get("auth_header") == "bearer":
            headers["Authorization"] = f"Bearer {auth_value}"
        else:
            headers["x-api-key"] = auth_value
    return headers


# ---------------------------------------------------------------------------
# HTTP (stdlib) — returns (status, text); never raises on HTTP errors
# ---------------------------------------------------------------------------

def _http(method: str, url: str, headers: dict, body=None, timeout: float = 60.0):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        return 0, f"{type(exc).__name__}: {getattr(exc, 'reason', exc)}"


# ---------------------------------------------------------------------------
# The Claude Code shape probe
# ---------------------------------------------------------------------------

def synthetic_tools(n: int = 20) -> list[dict]:
    tools = []
    for i in range(n):
        tools.append({
            "name": f"tool_{i:02d}_op",
            "description": f"Synthetic operation number {i}. Use only when asked for operation {i}.",
            "input_schema": {"$schema": "https://json-schema.org/draft/2020-12/schema", "type": "object",
                             "properties": {"path": {"type": "string", "description": "absolute path"},
                                            "limit": {"type": "integer", "minimum": 0},
                                            "mode": {"type": "string", "enum": ["a", "b", "c"]},
                                            "opts": {"type": "object", "properties": {"deep": {"type": "boolean"}},
                                                     "additionalProperties": False},
                                            "items": {"type": "array", "items": {"type": "string"}}},
                             "required": ["path"], "additionalProperties": False}})
    tools.append(TOOL_DEF)
    return tools


def cc_shape_body(model_key: str, strip_fields) -> dict:
    ttl = {"type": "ephemeral", "ttl": "1h"}
    body = {
        "model": model_key,
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "<system-reminder>probe</system-reminder>"},
                                         {"type": "text", "text": TOOL_PROMPT, "cache_control": ttl}]},
            {"role": "system", "content": [{"type": "text", "text": "SessionStart hook: answer by calling the tool.",
                                            "cache_control": ttl}]},
        ],
        "system": [{"type": "text", "text": "x-anthropic-billing-header: cc_version=probe; cc_entrypoint=sdk-cli;"},
                   {"type": "text", "text": "You are a Claude agent, built on Anthropic's Claude Agent SDK.", "cache_control": ttl},
                   {"type": "text", "text": "You are an interactive agent that helps users with software engineering tasks.",
                    "cache_control": ttl}],
        "tools": synthetic_tools(20),
        "metadata": {"user_id": json.dumps({"device_id": "probe", "account_uuid": "probe", "session_id": "probe"})},
        "max_tokens": 4096,
        "thinking": {"type": "adaptive", "display": "omitted"},
        "context_management": {"edits": [{"type": "clear_thinking_20251015", "keep": "all"}]},
        "safeguards": [{"type": "dangerous_tool_use",
                        "classifier_context": {"v": 1, "permission_mode": "default", "platform": "probe"}}],
        "output_config": {"effort": "high"},
        "stream": True,
    }
    for f in strip_fields or []:
        body.pop(f, None)
    return body


def eval_cc_shape(status: int, text: str):
    """(PASS|FAIL|ERROR-transport, reason) for a streamed Claude Code-shaped
    tool call.

    status == 0 means the request never reached the upstream (DNS, connect,
    timeout — see _http). That is ERROR-transport, never FAIL: the
    infrastructure failed, not the model. Recording it as a model verdict
    would stain the record and pool as a failing rep, which is precisely what
    the ERROR-transport bucket exists to prevent. Same convention as
    _run_one_probe in provider_registry."""
    if status == 0:
        return "ERROR-transport", f"transport: {text[:120]}"
    if status != 200:
        m = EXTRA_FIELD_RE.search(text or "")
        if m:
            return "FAIL", (f"HTTP {status}: upstream rejects the request field {m.group(1)!r} — "
                            f"add it to anthropic_wire.strip_fields")
        return "FAIL", f"HTTP {status}"
    types, partial, tool_name, err = [], "", None, None
    for line in text.splitlines():
        if not line.startswith("data:"):
            continue
        try:
            d = json.loads(line[5:].strip())
        except ValueError:
            continue
        t = d.get("type")
        types.append(t)
        if t == "error":
            err = (d.get("error") or {}).get("message", "")[:160]
        if t == "content_block_start" and (d.get("content_block") or {}).get("type") == "tool_use":
            tool_name = d["content_block"].get("name")
        if t == "content_block_delta" and (d.get("delta") or {}).get("type") == "input_json_delta":
            partial += d["delta"].get("partial_json", "")
    if err is not None:
        return "FAIL", f"in-stream error: {err}"
    for need in ("message_start", "content_block_start", "content_block_stop", "message_delta", "message_stop"):
        if need not in types:
            return "FAIL", f"SSE sequence lacks {need}"
    if tool_name != "get_time":
        return "FAIL", "no streamed tool_use block for get_time (21-tool list)"
    try:
        args = json.loads(partial)
    except ValueError:
        return "FAIL", "streamed input_json_delta did not assemble into valid JSON"
    if not isinstance(args, dict) or not args.get("city"):
        return "FAIL", "streamed tool input lacks the required arg"
    return "PASS", f"streamed tool call accepted in the Claude Code request shape ({CC_SHAPE_SOURCE})"


def probe_claude_code_shape(wire: dict, model_key: str, auth_value):
    headers = auth_headers(wire, auth_value)
    headers["anthropic-beta"] = CC_BETAS
    headers["x-app"] = "cli"
    # Probe what arth-proxy actually delivers: it folds inline system turns
    # (arth_proxy.fold_inline_system) just as it applies strip_fields.
    from arth_proxy import fold_inline_system   # sibling module, stdlib only
    body = cc_shape_body(model_key, wire.get("strip_fields"))
    body["messages"], _ = fold_inline_system(body["messages"])
    status, text = _http("POST", wire["messages_url"] + "?beta=true", headers, body, timeout=120)
    return eval_cc_shape(status, text)


# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------

def render_proxy_json(rows: list[dict], claude_pin: str, excluded: list[dict]) -> str:
    """rows: admitted providers, each {name, data, reason, wire|None, wire_note}."""
    providers = []
    admitted_router = {r["name"] for r in rows if r.get("wire")}
    for r in rows:
        data = r["data"]
        models = []
        for model_id in sorted(data.get("models", {})):
            m = data["models"][model_id]
            dated = m.get("model_id_dated")
            models.append({"id": model_id,
                           "report_model_id": dated if (dated and dated != "TBD-verify") else model_id,
                           "tier_hint": m.get("tier_hint"), "context_window": m.get("context_window"),
                           "pricing": {k: float(m.get("pricing", {}).get(k, 0)) for k in ("input", "output", "cache_read")}})
        row = {"name": r["name"], "hosting": data["hosting"], "conformance": r["reason"],
               "anthropic_wire": ({k: r["wire"][k] for k in ("messages_url", "auth_header", "strip_fields", "count_tokens")}
                                  if r.get("wire") else None),
               "models": models}
        if not r.get("wire"):
            row["router_note"] = r.get("wire_note") or "no Anthropic wire — not routable by arth-proxy"
        if data.get("auth_env"):
            row["auth_env"] = data["auth_env"]          # NAME only — resolved at request time
        if r.get("runtime_version"):
            row["runtime_version"] = r["runtime_version"]   # local: the version admission counted
            for k in ("runtime", "model_format", "runtime_port"):   # lets arth-proxy re-derive it, files only
                if r.get(k):
                    row[k] = r[k]
        fb = data.get("outage_fallback")
        if fb and fb in admitted_router:
            row["outage_fallback"] = fb
        providers.append(row)
    doc = {
        "_comment": ("GENERATED by scripts/provider-registry.sh generate — do not hand-edit. JSON twin of config.yaml, "
                     "consumed by scripts/lib/arth_proxy.py (stdlib only). Same contracts as the YAML header: "
                     "winner-configured admission, LABEL TRUTH, outage_fallback is transient-only."),
        "schema_version": 1,
        "generated_by": "scripts/provider-registry.sh",
        "label_truth": "required",
        "claude_pin": claude_pin,
        "providers": providers,
        "not_admitted": excluded,
    }
    return json.dumps(doc, indent=2) + "\n"


def render_settings_snippet(rows: list[dict], claude_pin: str, port: int = 4000) -> str:
    """The settings the router needs, for REVIEW. Never applied by the generator."""
    routable = [r for r in rows if r.get("wire")]
    lines = [
        "# GENERATED by scripts/provider-registry.sh generate — a REVIEWABLE snippet, not applied anywhere.",
        "# /arth-setup (provider-setup) shows it and merges it into the project's",
        "# .claude/settings.local.json only after the end-to-end check through the router passed and",
        "# you confirmed. `provider-setup off` removes exactly these keys.",
        "#",
        "# Mechanism (verified against claude-cli 2.1.278 — docs/guides/open-models-with-claude-code.md):",
        "#   ANTHROPIC_BASE_URL              every request goes to the local router; your Claude login",
        "#                                   (subscription or API key) is forwarded to Anthropic unchanged.",
        "#   ANTHROPIC_DEFAULT_SONNET_MODEL  the `sonnet` alias — what the toolkit's execution agents and",
        "#                                   skill spawns use — resolves to the open model.",
        "# Planning (opus), the main loop and code review stay on Claude: the opus alias is never remapped,",
        f"# the generated model-policy.override.yml pins code-reviewer to opus, and the router re-points any",
        f"# provider-model request that is NOT from a sub-agent (main loop, auto-mode safety classifier) to",
        f"# {claude_pin}.",
    ]
    if not routable:
        lines.append("# No admitted provider serves the Anthropic wire yet — nothing to point Claude Code at.")
        return "\n".join(lines) + "\n"
    lines.append("#")
    lines.append("# One block per admitted provider — use exactly one:")
    for r in routable:
        data = r["data"]
        exec_models = sorted(mid for mid, m in data.get("models", {}).items() if m.get("tier_hint") == "execution")
        if not exec_models:
            continue
        snippet = {"env": {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{port}",
                           "ANTHROPIC_DEFAULT_SONNET_MODEL": f"{r['name']}/{exec_models[0]}"}}
        lines.append(f"# --- {r['name']} ({r['reason']})")
        lines.extend(json.dumps(snippet, indent=2).splitlines())
    return "\n".join(lines) + "\n"


def render_catalog(rows: list[dict]) -> str:
    """arth-router catalog rows in the router's REAL schema
    (arth-router src/arth_router/types.py: ModelEntry, PlatformEntry). Admitted
    providers only — the catalog must never offer a lane the proxy refuses."""

    def scalar(value) -> str:
        s = str(value)
        return s if re.match(r"^[A-Za-z0-9._-]+$", s) else json.dumps(s)

    lines = [
        "# GENERATED by scripts/provider-registry.sh generate — do not hand-edit.",
        "# SIDECAR for the Arth Router catalog. Row shape follows arth-router",
        "# src/arth_router/types.py (checked 2026-09-19): ModelEntry{id, provider, aliases, tier,",
        "# pricing{input,output,cache_read,cache_write}, context_window, quality, latency_class,",
        "# capabilities, status, successor} and PlatformEntry{id, kind, hosting, provider, models[],",
        "# pools[], status, health_url}. ADMITTED providers only (latest conformance run is",
        "# execution-admissible and fresh) — the same admission as ~/.arthai/proxy/config.yaml.",
        "#",
        "# NOT WIRED: Catalog.load() reads ONE yaml file, so this sidecar is never loaded by itself and a",
        "# hand-edited catalog.yaml is never touched. To use it:",
        "#   1. append the `models:` and `platforms:` rows below to your catalog.yaml lists, and",
        "#   2. add the platform ids listed under `harness_platforms_to_add` to the `claude-code`",
        "#      harness row's `platforms:` list — Claude Code can drive them once arth-proxy runs",
        "#      (ANTHROPIC_BASE_URL=http://127.0.0.1:4000).",
        "# Proposed upstream instead: let Catalog.load() merge `catalog.d/*.yaml` overlays (models and",
        "# platforms appended; a `harness_platforms_to_add` map unioned into the named harness).",
        "#",
        "# `tier` is omitted on purpose (the router derives it from price class). `quality` is omitted on",
        "# purpose too: the schema default (0.5) applies until an eval aggregate supplies a measured prior —",
        "# this generator never invents one.",
        "schema_version: 1",
    ]
    model_rows, platform_rows = [], []
    for r in rows:
        data, stem = r["data"], r["name"]
        hosting = "local" if data["hosting"] == "local" else "cloud"
        platform_id = data.get("platform_id") or stem
        ids = []
        for model_id in sorted(data.get("models", {})):
            m = data["models"][model_id]
            full = f"{stem}/{model_id}"
            ids.append(full)
            pricing = m.get("pricing", {})
            supports = m.get("supports", {})
            caps = (["coding"] if m.get("tier_hint") == "execution" else []) + (["agentic"] if supports.get("tool_use") else [])
            model_rows.append((full, [
                f"  - id: {scalar(full)}",
                f"    provider: {stem}",
                f"    pricing: {{ input: {float(pricing.get('input', 0)):g}, output: {float(pricing.get('output', 0)):g}, "
                f"cache_read: {float(pricing.get('cache_read', 0)):g}, cache_write: 0 }}",
                f"    context_window: {m.get('context_window')}",
                f"    capabilities: [{', '.join(caps)}]",
                "    status: active",
            ]))
        prow = [f"  - id: {platform_id}", "    kind: api", f"    hosting: {hosting}", f"    provider: {stem}",
                "    models: [" + ", ".join(json.dumps(i) for i in ids) + "]", "    pools: []", "    status: active"]
        if hosting == "local" and data.get("endpoint"):
            prow.append(f"    health_url: {json.dumps(data['endpoint'].rstrip('/') + '/models')}")
        platform_rows.append((platform_id, prow, bool(r.get("wire"))))

    lines.append("models:" if model_rows else "models: []")
    for _id, row in sorted(model_rows):
        lines.extend(row)
    lines.append("platforms:" if platform_rows else "platforms: []")
    for _id, row, _routable in sorted(platform_rows):
        lines.extend(row)
    # Only platforms the model router can actually reach are claimed for the claude-code harness.
    ids = sorted(pid for pid, _row, routable in platform_rows if routable)
    lines.append("harness_platforms_to_add:" if ids else "harness_platforms_to_add: {}")
    if ids:
        lines.append("  claude-code: [" + ", ".join(ids) + "]")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# discover
# ---------------------------------------------------------------------------

def total_ram_gb():
    try:
        if os.uname().sysname == "Darwin":
            return int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                      timeout=5).stdout.strip()) / 1073741824
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) / 1048576
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def list_models(data: dict, auth_value):
    """[{id, context_length, note, probe: bool, skip_reason}] for the endpoint a
    descriptor points at. Local runtimes are RAM-gated (a probe LOADS the model)."""
    endpoint = (data.get("endpoint") or "").rstrip("/")
    hosting = data.get("hosting")
    out = []
    if hosting == "local":
        base = endpoint[:-3] if endpoint.endswith("/v1") else endpoint
        headroom = None
        ram = total_ram_gb()
        if ram is not None:
            headroom = ram - 12          # provider-setup's mechanical rule: a local model may claim total RAM - 12 GB
        status, text = _http("GET", base + "/api/tags", {}, timeout=3)          # Ollama
        if status == 200:
            for m in json.loads(text).get("models", []):
                size_gb = (m.get("size") or 0) / 1e9
                fam = ((m.get("details") or {}).get("family") or "")
                row = {"id": m.get("name"), "context_length": None, "note": f"installed, {size_gb:.1f} GB", "probe": True}
                if "bert" in fam or "embed" in (m.get("name") or ""):
                    row.update(probe=False, skip_reason="embedding model")
                elif headroom is not None and size_gb > headroom:
                    row.update(probe=False, skip_reason=f"needs ~{size_gb:.0f} GB, RAM headroom is {headroom:.0f} GB")
                out.append(row)
            return "ollama", out
        status, text = _http("GET", base + "/api/v0/models", {}, timeout=3)     # LM Studio
        if status == 200:
            for m in json.loads(text).get("data", []):
                row = {"id": m.get("id"), "context_length": m.get("loaded_context_length") or m.get("max_context_length"),
                       "note": f"{m.get('state')}, {m.get('quantization') or '?'}", "probe": True}
                if m.get("type") not in ("llm", "vlm"):
                    row.update(probe=False, skip_reason=f"type {m.get('type')}")
                elif m.get("state") != "loaded":
                    # Probing would make LM Studio load it; whether it fits is the user's call in the GUI.
                    row.update(probe=False, skip_reason="not loaded — load it in LM Studio, then re-run discover")
                out.append(row)
            return "lmstudio", out
        return "local", None
    headers = {"Authorization": f"Bearer {auth_value}"} if auth_value else {}
    status, text = _http("GET", endpoint + "/models", headers, timeout=20)
    if status != 200:
        return "api", None
    for m in json.loads(text).get("data", []):
        row = {"id": m.get("id"), "context_length": m.get("context_length"), "note": m.get("kind") or "", "probe": True}
        if m.get("supports_chat") is False or "EMBEDDING" in str(m.get("kind")):
            row.update(probe=False, skip_reason="not a chat model")
        elif m.get("supports_tools") is False:
            row.update(probe=False, skip_reason="catalog says no tool support")
        out.append(row)
    return "api", out


def probe_model(wire: dict, model_id: str, auth_value) -> dict:
    """served / tool_use (two turns) / streamed tool call — three small live calls."""
    headers = auth_headers(wire, auth_value)
    url = wire["messages_url"]
    res = {"served": False, "tool_use": "-", "streaming": "-", "detail": ""}
    turn1 = {"model": model_id, "max_tokens": 2048, "tools": [TOOL_DEF],
             "messages": [{"role": "user", "content": TOOL_PROMPT}]}
    t0 = time.monotonic()
    status, text = _http("POST", url, headers, turn1, timeout=120)
    res["latency_ms"] = int((time.monotonic() - t0) * 1000)
    if status != 200:
        res["detail"] = f"HTTP {status}" if status else text[:80]
        return res
    res["served"] = True
    try:
        obj = json.loads(text)
    except ValueError:
        res["detail"] = "non-JSON body"
        return res
    res["model_echo"] = obj.get("model")
    tool = next((b for b in obj.get("content", []) if isinstance(b, dict) and b.get("type") == "tool_use"
                 and b.get("name") == "get_time" and b.get("input")), None)
    if tool is None:
        res["tool_use"] = "FAIL"
        res["detail"] = "turn 1: no tool_use block"
        return res
    turn2 = dict(turn1, messages=turn1["messages"] + [
        {"role": "assistant", "content": obj["content"]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool["id"], "content": "14:07 JST"}]}])
    status, text = _http("POST", url, headers, turn2, timeout=120)
    ok2 = False
    if status == 200:
        try:
            ok2 = any(b.get("type") == "text" and b.get("text") for b in json.loads(text).get("content", []))
        except ValueError:
            ok2 = False
    res["tool_use"] = "PASS" if ok2 else "FAIL"
    if not ok2:
        res["detail"] = f"turn 2: HTTP {status}, no text after tool_result"
    status, text = _http("POST", url, headers, dict(turn1, stream=True), timeout=120)
    verdict, reason = eval_cc_shape(status, text)
    res["streaming"] = verdict
    if verdict != "PASS" and not res["detail"]:
        res["detail"] = "stream: " + reason
    return res


def discover(name: str, data: dict, all_descriptors: dict, auth_value, home: Path, as_json: bool) -> int:
    wire = resolve_wire(data)
    if wire is None:
        print(f"provider-registry: {name} declares no Anthropic wire (anthropic_wire: block or wire: anthropic-compatible) "
              "— nothing to discover for the router", flush=True)
        return 1
    runtime, models = list_models(data, auth_value)
    if models is None:
        print(f"provider-registry: could not list models at {data.get('endpoint')} "
              f"({'runtime not answering' if data.get('hosting') == 'local' else 'HTTP error or missing key'})")
        return 1

    # Which descriptors already price a model served by this same endpoint?
    priced: dict[str, str] = {}
    for stem, d in all_descriptors.items():
        if d.get("endpoint") == data.get("endpoint"):
            for mid in d.get("models", {}):
                priced.setdefault(mid, stem)

    todo = [m for m in models if m["probe"]]
    workers = 1 if data.get("hosting") == "local" else 6     # local: serial residency, one model at a time
    with ThreadPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(lambda m: probe_model(wire, m["id"], auth_value), todo))
    by_id = {m["id"]: r for m, r in zip(todo, results)}

    rows = []
    for m in sorted(models, key=lambda x: str(x["id"])):
        r = by_id.get(m["id"])
        rows.append({
            "model": m["id"], "context_length": m.get("context_length"), "note": m.get("note"),
            "served": (r["served"] if r else None), "tool_use": (r["tool_use"] if r else "-"),
            "streaming": (r["streaming"] if r else "-"),
            "latency_ms": (r or {}).get("latency_ms"), "model_echo": (r or {}).get("model_echo"),
            "detail": (r["detail"] if r else m.get("skip_reason", "")),
            "descriptor": priced.get(m["id"]),
            "lane": ("descriptor: " + priced[m["id"]]) if m["id"] in priced else
                    ("free (local) — no descriptor" if data.get("hosting") == "local" else "unpriced — not admitted"),
        })
    now = datetime.datetime.now(datetime.timezone.utc)
    record = {"schema_version": 1, "via": name, "runtime": runtime, "endpoint": data.get("endpoint"),
              "messages_url": wire["messages_url"], "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "models": rows}
    out_dir = home / ".arthai" / "discovery"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{name}-{now.strftime('%Y-%m-%d')}.json"
    out_path.write_text(json.dumps(record, indent=2) + "\n")

    if as_json:
        print(json.dumps(record, indent=2))
        return 0
    print(f"discover via {name} — {wire['messages_url']} ({runtime}), {now.strftime('%Y-%m-%d')}")
    print(f"{'model':58} {'served':7} {'tools':6} {'stream':7} {'context':>9}  lane / detail")
    for r in rows:
        served = "-" if r["served"] is None else ("yes" if r["served"] else "NO")
        ctx = str(r["context_length"]) if r["context_length"] else "n/p"
        tail = r["lane"] + (f" · {r['detail']}" if r["detail"] else "")
        print(f"{str(r['model'])[:58]:58} {served:7} {r['tool_use']:6} {r['streaming']:7} {ctx:>9}  {tail}")
    print(f"n/p = context length not published by the endpoint. Record: {out_path}")
    return 0
