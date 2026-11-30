#!/usr/bin/env python3
"""
provider_registry.py — validate / generate / probe provider descriptors.

Invoked ONLY via scripts/provider-registry.sh (the bash wrapper). Never
imported or invoked from hooks/, install.sh, compiler.sh, or skills/_lib
(N5) — enforced by tests/suites/mechanical/58 and 60.

Reads providers/<name>.yml descriptors (schema in the W1 plan, section B2)
and:
  validate  — schema + cross-field validation, zero network, zero writes.
  generate  — validate the whole set, then emit the fan-out (pricing rows,
              eval arm stubs, proxy config, router catalog sidecar), or a
              unified-diff proposal instead of central-surface writes when
              posture is "central". W2: the proxy config is winner-configured
              — only execution-admissible providers are wired in (admission
              by probe evidence, never by descriptor presence), and that
              evidence is POOLED across every fresh run, never read off the
              latest record alone.
  probe     — run the six conformance probes against a provider (live or
              --fixture replay). Every request is pinned to fixed sampling
              controls for its wire (temperature 0, plus seed on the
              openai-compatible wire) and the record states which were
              applied — a verdict measured under a vendor's default
              sampling is a coin flip, not a fact. --reps N runs each probe
              N times and records the distribution (`runs`/`pass_count` per
              probe); a probe PASSes only if EVERY run passed, so a model
              that is 4/5 on an instruction-following probe is recorded as
              4/5 rather than rounded up. Writes the latest-pointer
              ~/.arthai/conformance/<provider>-<date>.json AND an
              append-only ~/.arthai/conformance-history/<provider>-<run_id>
              .json — re-probing can no longer overwrite the evidence of a
              disagreeing earlier run. conformance/ itself stays a flat dir
              of <name>-<date>.json files, exactly as its readers expect.
  admission — is <provider> admissible for execution right now, and why —
              the same rule `generate`'s proxy config uses, exposed as a
              small scriptable surface for skills that need the verdict
              without running a full `generate`. Requires tool_use_multiturn
              AND system_prompt_under_load (ADMISSION_REQUIRED_PROBES) to
              pass on EVERY rep POOLED across every run inside
              CONFORMANCE_FRESH_DAYS — not the latest run, whose verdict
              flips with vendor drift (qwen3p8-max: 5/5 then 2/10 ninety
              seconds later). The reason carries the pooled ratio, e.g.
              `system_prompt_under_load=8/36 across 6 runs`. One line,
              tab-separated: name / true|false / reason. Zero writes.
              NEVER a substitute for `liveness` — a fresh conformance
              record proves the vendor answered N days ago, not now.
  liveness  — ONE live call to <provider>'s model right now, independent
              of any cached conformance record's age. One line,
              tab-separated: name / verdict / reason. hosting: api
              (<=5s timeout, LIVENESS_TIMEOUT_S): ok, auth, not_served,
              rate_limited, upstream_error, network. hosting: local
              (<=30s, LOCAL_LIVENESS_TIMEOUT_S — a cold (JIT-)load needs
              real time): ok, not_loaded, too_slow, not_served,
              context_too_small, upstream_error, network — a model
              LISTED at /models is not
              proof it SERVES a completion, so local makes the same real
              completion call the api path does, then checks the loaded
              context against the descriptor's context_window (verified
              live: LM Studio JIT-loaded qwen2.5-coder-7b-instruct at 8192
              while the descriptor claims 32768). provider-setup runs this
              at pick time, every run, before wiring anything — closes the
              gap a 14-day freshness window leaves open (a key revoked, a
              network path broken, or a model pulled from serverless
              between probes — exactly what happened to Fireworks'
              qwen3p7-plus). --fixture replays a canned response (a
              liveness.json with a `_transport_error` block simulates a
              failure; hosting: local also reads api_v0_models.json /
              api_ps.json for the loaded-context check) — no live network
              in tests. Never prints the credential value (same redaction
              as `probe`). Zero writes.
  cost      — effective-cost accounting (W2): compute the cost of a token
              batch from DESCRIPTOR pricing (per-1M rates), never from the
              harness's native cost attribution (which is wrong under
              aliasing). --record appends to ~/.arthai/costs/effective-cost.jsonl.
  list      — one line per descriptor.

providers/ absent (or present but empty of *.yml files) => every subcommand
is a silent no-op: exit 0, zero stdout/stderr, zero writes (EC-7, N1).

Dependencies: python3 stdlib + PyYAML only. HTTP via urllib (never requests
or curl) so --fixture is a clean function swap.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import yaml

import provider_wire   # sibling module: the Anthropic-wire half (router config, discover)

VERSION = "1.0.0"

# A conformance PASS older than this is not admissible — a catalog row
# (GET /v1/models listing a model) is not proof the model is still SERVED,
# only a live call is (Fireworks qwen3p7-plus: still listed, chat 404'd,
# 2026-09-19 — see providers/qwen-fireworks.yml header). Mirrors
# CONFORMANCE_FRESH_DAYS in scripts/lib/eval_runner.py's preflight — the two
# constants are independent (each module is invoked directly by its own
# wrapper script) but must be kept in step by hand when either changes.
CONFORMANCE_FRESH_DAYS = 14

# Probes that gate admission to an EXECUTION lane. Both must PASS (and, with
# --reps, every rep must pass). `system_prompt_under_load` is here because in
# Claude Code the system prompt carries CLAUDE.md, the project's conventions
# and the protected-path constraints; a model that drops it under a long
# context ignores them exactly when it matters. `context_window` is
# deliberately NOT here: a short context is a capability limit the router can
# route around, not a correctness hazard.
ADMISSION_REQUIRED_PROBES = ("tool_use_multiturn", "system_prompt_under_load")

# A cached conformance PASS — however fresh — proves nothing about THIS
# instant: the key can be revoked, the network path can break, or the
# vendor can stop serving the model between probes. `liveness` makes one
# small live call, every setup run, regardless of record age — kept fast
# (well under a human-noticeable pause) since it gates every pick.
LIVENESS_TIMEOUT_S = 5

# hosting: local gets a longer budget than hosting: api — a cold local
# model can need real time to (JIT-)load before it can answer, where an
# already-running API vendor never does. 5s would false-negative on every
# cold load; verified live (LM Studio swapping a resident 16GB model out
# for a 7B one) completes comfortably inside 30s. The /models reachability
# check runs FIRST with its own short timeout, so a genuinely dead runtime
# is still caught fast — this longer budget only ever applies once we
# already know something is listening.
LOCAL_LIVENESS_TIMEOUT_S = 30

# ---------------------------------------------------------------------------
# Schema constants (B2)
# ---------------------------------------------------------------------------

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
ENV_VAR_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]*$")
VERIFIED_HEADER_RE = re.compile(r"^#\s*verified:\s*\d{4}-\d{2}-\d{2}")

KIND_ENUM = {"model-provider", "harness", "decision"}
# Kinds the generators never turn into eval arms / pricing rows / proxy or
# catalog entries. `harness` has no models to route to; `decision` (the Arth Decisions
# decision layer, providers/typesafe-jev.yml) is not a lane at all — its spend
# is recorded per decision row by skills/_lib/decisions.sh (decisions-guard.md §6), and
# `cost <name> --record` still works for it because the descriptor carries a
# minimal models entry with pricing.
GENERATOR_SKIPPED_KINDS = {"harness", "decision"}
WIRE_ENUM = {"anthropic-compatible", "openai-compatible", "native"}
HOSTING_ENUM = {"local", "api", "bedrock", "vertex", "subscription"}
# "one-shot" is the tier for a model that ANSWERS correctly but cannot drive
# an agentic harness — the verdict provider-setup Step 3b already prints as
# "✗ one-shot only". It exists so that judgment is expressible in the
# descriptor instead of living only in a comment: a one-shot model is served,
# is fine for a single completion, and must NEVER be wired into an execution
# lane. It maps to no alias, so the generators skip it by construction rather
# than by a filter somebody has to remember to write.
#
# The case that forced it: the qwen2.5 family emits correct tool-call JSON as
# plain TEXT instead of as a tool call, so an agent reports success having
# changed nothing. `tool_use: true` is accurate for it — the model really does
# produce the call — which is exactly why "supports" cannot carry this and a
# tier can.
TIER_ENUM = {"planning", "execution", "research", "scan", "one-shot"}
# research/scan are synonyms -> bulk_io (alias mapping used by generators).
TIER_TO_ALIAS = {
    "planning": "opus",
    "execution": "sonnet",
    "research": "haiku",
    "scan": "haiku",
}

MODEL_REQUIRED_KEYS = ["model_id_dated", "tier_hint", "context_window", "pricing", "supports"]
PRICING_KEYS = ["input", "output", "cache_read"]
SUPPORTS_KEYS = ["tool_use", "prompt_caching", "streaming", "system_prompt"]
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Keys whose scalar value is an identifier/URL, not a candidate secret.
SECRET_SKIP_KEYS = {"endpoint", "endpoint_env", "name", "platform_id", "model_id_dated",
                    "outage_fallback", "reported_model_name", "messages_url"}

SECRET_PATTERNS = [
    ("sk-key", re.compile(r"^sk-[A-Za-z0-9_\-]{16,}$")),
    ("aws-akid", re.compile(r"^AKIA[0-9A-Z]{16}$")),
    ("gh-token", re.compile(r"^gh[pousr]_[A-Za-z0-9]{20,}$")),
    ("bare-hex", re.compile(r"^[0-9a-fA-F]{32,}$")),
]


class RegistryError(Exception):
    """A usage-level error (exit 2) — unknown subcommand/provider/flag."""


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="provider-registry.sh",
        description="validate / generate / probe provider descriptors",
    )
    p.add_argument("--repo-root", required=True, help=argparse.SUPPRESS)
    p.add_argument("--providers-dir", default=None, help="override the descriptor dir")

    sub = p.add_subparsers(dest="subcommand", required=True)

    sp_validate = sub.add_parser("validate", help="validate all descriptors (or the named ones)")
    sp_validate.add_argument("names", nargs="*")

    sp_generate = sub.add_parser("generate", help="validate, then emit the fan-out")
    sp_generate.add_argument("names", nargs="*")
    sp_generate.add_argument("--fixture", default=None,
                             help="read the local runtime/version from this dir's _meta.json (tests)")

    sp_probe = sub.add_parser("probe", help="run the six conformance probes against a provider")
    sp_probe.add_argument("name")
    sp_probe.add_argument("--fixture", default=None, help="replay canned responses from this dir")
    sp_probe.add_argument("--max-context-tokens", type=int, default=32000)
    # Before raising this default, read on — a bigger N is NOT the fix.
    #
    # A clean run is not evidence of absence. Measured live 2026-09-20 on
    # glm-fireworks, identical body and pinned sampling:
    #   001516Z  reps=5   system_prompt_under_load 4/5   <- CAUGHT it
    #   002833Z  reps=10  system_prompt_under_load 10/10 <- MISSED it entirely
    # Thirteen minutes apart, and the LARGER run is the one that saw nothing.
    # No fixed rep count guarantees observing a low-probability stochastic
    # failure, so raising this number buys confidence it cannot deliver.
    #
    # What actually catches it is keeping every run (conformance-history/) and
    # POOLING across them at admission time, so one clean run can neither
    # erase nor outvote an earlier failing rep. Raise this only to spend more
    # per run; never as a substitute for the pooling.
    sp_probe.add_argument("--reps", type=int, default=1,
                          help="run each probe N times and record the distribution "
                               "(a probe PASSes only if every run passes)")

    sp_admission = sub.add_parser(
        "admission", help="is <name> admissible for execution right now, and why (one line)")
    sp_admission.add_argument("name")
    sp_admission.add_argument("--fixture", default=None,
                              help="read the local runtime/version from this dir's _meta.json (tests)")

    sp_liveness = sub.add_parser(
        "liveness", help="one live call to <name> right now — ok|auth|not_served|rate_limited|upstream_error|network")
    sp_liveness.add_argument("name")
    sp_liveness.add_argument("--fixture", default=None, help="replay a canned response from this dir")

    sp_cost = sub.add_parser("cost", help="effective cost of a token batch from descriptor pricing")
    sp_cost.add_argument("name")
    sp_cost.add_argument("--model", default=None, help="model key (default: first sorted key)")
    sp_cost.add_argument("--input", type=int, required=True, dest="input_tokens")
    sp_cost.add_argument("--output", type=int, required=True, dest="output_tokens")
    sp_cost.add_argument("--cache-read", type=int, default=0, dest="cache_read_tokens")
    sp_cost.add_argument("--record", action="store_true",
                         help="append the result to ~/.arthai/costs/effective-cost.jsonl")

    sub.add_parser("list", help="one line per descriptor")

    sp_discover = sub.add_parser(
        "discover", help="list every model <name>'s endpoint serves and live-probe each on the Anthropic wire")
    sp_discover.add_argument("name")
    sp_discover.add_argument("--json", action="store_true", dest="as_json")

    return p


def resolve_providers_dir(args: argparse.Namespace) -> Path:
    if args.providers_dir:
        return Path(args.providers_dir)
    env = os.environ.get("ARTH_PROVIDERS_DIR")
    if env:
        return Path(env)
    return Path(args.repo_root) / "providers"


def descriptor_files(providers_dir: Path) -> list[Path]:
    if not providers_dir.is_dir():
        return []
    return sorted(providers_dir.glob("*.yml"))


def main(argv: list[str]) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    providers_dir = resolve_providers_dir(args)
    files = descriptor_files(providers_dir)
    global _PROVIDERS_DIR_HINT
    _PROVIDERS_DIR_HINT = (str(providers_dir.resolve())
                           if (args.providers_dir or os.environ.get("ARTH_PROVIDERS_DIR")) else None)

    # EC-7 / N1: providers/ absent, or present but empty of *.yml — every
    # subcommand is a silent no-op, regardless of args (including a probe
    # target name that doesn't exist — the empty-set check comes first).
    if not files:
        return 0

    try:
        if args.subcommand == "validate":
            return cmd_validate(files, args.names)
        if args.subcommand == "generate":
            return cmd_generate(args, files)
        if args.subcommand == "probe":
            return cmd_probe(args, files)
        if args.subcommand == "admission":
            return cmd_admission(args, files)
        if args.subcommand == "liveness":
            return cmd_liveness(args, files)
        if args.subcommand == "cost":
            return cmd_cost(args, files)
        if args.subcommand == "list":
            return cmd_list(files)
        if args.subcommand == "discover":
            return cmd_discover(args, files)
    except RegistryError as exc:
        print(f"provider-registry: {exc}", file=sys.stderr)
        return 2

    return 2


def _select_files(files: list[Path], names: list[str]) -> list[Path]:
    """Named subset (validate semantics — only the named ones); unknown
    name is a usage error (T27)."""
    if not names:
        return files
    by_stem = {f.stem: f for f in files}
    selected = []
    for name in names:
        if name not in by_stem:
            raise RegistryError(f"unknown provider {name!r} (no providers/{name}.yml)")
        selected.append(by_stem[name])
    return selected


# ---------------------------------------------------------------------------
# Subcommand: validate — filled in by the schema/validator (Task 3).
# ---------------------------------------------------------------------------

def cmd_validate(files: list[Path], names: list[str]) -> int:
    targets = _select_files(files, names)
    all_stems = {f.stem for f in files}
    all_errors: list[str] = []
    for f in targets:
        data, errors = validate_descriptor(f)
        for line, code, message in errors:
            all_errors.append(f"{_rel(f)}:{line}: [{code}] {message}")
        all_errors.extend(_cross_validate_outage(f, data, all_stems))
    if all_errors:
        for line in sorted(all_errors):
            print(line, file=sys.stderr)
        return 1
    return 0


def _cross_validate_outage(f: Path, data: dict | None, all_stems: set[str]) -> list[str]:
    """Set-level check: outage_fallback must name another descriptor in the
    CURRENT set (per-file shape/self checks live in validate_descriptor)."""
    if not isinstance(data, dict):
        return []
    target = data.get("outage_fallback")
    if not isinstance(target, str) or not NAME_RE.match(target) or target == f.stem:
        return []   # shape/self errors already reported per-file
    if target not in all_stems:
        line = 1
        for i, raw in enumerate(f.read_text().splitlines(), start=1):
            if raw.startswith("outage_fallback:"):
                line = i
                break
        return [f"{_rel(f)}:{line}: [E-OUTAGE-UNKNOWN] outage_fallback {target!r} "
                f"names no descriptor (no providers/{target}.yml)"]
    return []


def _rel(path: Path) -> str:
    # Best-effort "providers/<name>.yml" display path.
    parts = path.parts
    if "providers" in parts:
        idx = len(parts) - 1 - parts[::-1].index("providers")
        return str(Path(*parts[idx:]))
    return str(path)


# ---------------------------------------------------------------------------
# Subcommand: generate
# ---------------------------------------------------------------------------
#
# Four targets, exact shapes per the plan's B2:
#   1. <repo>/tests/eval/pricing.yml                        — always, full set
#   2. <repo>/tests/eval/arms/<provider>/model-policy.override.yml — always,
#      but only for the named provider(s) (or all, if none named) — A6
#   3. $HOME/.arthai/proxy/config.yaml                       — posture single only
#   4. $HOME/.arthai/arth-router/catalog.providers.yaml      — posture single only
# posture: central -> targets 3/4 are never written; a unified-diff proposal
# is written to $HOME/.arthai/proposals/providers-{proxy,catalog}.diff instead.
#
# Whole-set-before-any-write (EC-8): every descriptor currently in
# providers/ is validated before a single byte is written anywhere,
# regardless of which name(s) were passed to `generate`.

def read_posture(home: Path) -> str:
    try:
        v = json.loads((home / ".arthai" / "config.json").read_text()).get("posture")
    except (FileNotFoundError, NotADirectoryError, OSError, json.JSONDecodeError):
        return "single"                      # EC-5, EC-6
    if v == "central":
        return "central"
    if v is not None and v != "single":
        print(f"provider-registry: unrecognized posture {v!r} — treating as 'single'", file=sys.stderr)
    return "single"


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)   # EC-6: dirs created only at write time
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content)
    os.replace(tmp, path)


def _fmt_float(v) -> str:
    return f"{float(v):g}"


def _yaml_scalar(value) -> str:
    s = str(value)
    if re.match(r"^[A-Za-z0-9._-]+$", s):
        return s
    return json.dumps(s)   # double-quoted — valid YAML, handles ids containing ':'


def cmd_generate(args: argparse.Namespace, files: list[Path]) -> int:
    all_errors: list[str] = []
    all_stems = {f.stem for f in files}
    parsed: dict[str, tuple[Path, dict]] = {}
    for f in files:
        data, errors = validate_descriptor(f)
        cross = _cross_validate_outage(f, data, all_stems)
        if errors or cross:
            for line, code, message in errors:
                all_errors.append(f"{_rel(f)}:{line}: [{code}] {message}")
            all_errors.extend(cross)
        else:
            parsed[f.stem] = (f, data)

    if all_errors:
        for line in sorted(all_errors):
            print(line, file=sys.stderr)
        return 1   # no writes anywhere (EC-8)

    if args.names:
        for name in args.names:
            if name not in parsed:
                print(f"provider-registry: unknown provider {name!r} (no providers/{name}.yml)", file=sys.stderr)
                return 2
        arm_targets = list(args.names)
    else:
        arm_targets = sorted(parsed.keys())

    mp_items: list[tuple[str, Path, dict]] = []
    for stem in sorted(parsed.keys()):   # LC_ALL=C byte order on ASCII names
        f, data = parsed[stem]
        if data.get("kind") in GENERATOR_SKIPPED_KINDS:
            print(f"provider-registry: {_rel(f)} is kind: {data.get('kind')} — skipped by generators", file=sys.stderr)
            continue
        mp_items.append((stem, f, data))
    mp_stems = {stem for stem, _, _ in mp_items}

    repo_root = Path(args.repo_root)
    home = Path(os.environ.get("HOME", str(Path.home())))

    # Target 1 — always, full set.
    _atomic_write(repo_root / "tests" / "eval" / "pricing.yml", _render_pricing(mp_items))

    # Target 2 — always, but only the named/selected providers (A6).
    claude_pin = _read_claude_pin(repo_root)
    for name in sorted(arm_targets):
        if name not in mp_stems:
            continue   # harness descriptors have no eval arm
        _, _, data = next(item for item in mp_items if item[0] == name)
        _atomic_write(
            repo_root / "tests" / "eval" / "arms" / name / "model-policy.override.yml",
            _render_arm(name, data, claude_pin),
        )

    # Targets 3/4 — posture-gated. The proxy is winner-configured (W2):
    # admission comes from probe evidence, never from a catalog row — and it
    # pools every rep of every fresh run rather than reading the latest
    # record, so a lane cannot be wired on one lucky run (see _admission).
    evidence = _load_pooled_evidence(home)
    # The latest record is still needed for ONE thing the pool cannot answer:
    # which wire the evidence was taken on. Pooled evidence deliberately drops
    # per-record metadata, but the router only speaks the Anthropic wire, so
    # routability needs it (see _router_rows).
    conformance = _load_conformance(home)
    runtimes = _current_runtimes(mp_items, Path(args.fixture) if getattr(args, "fixture", None) else None,
                                 evidence)
    proxy_content = _render_proxy_config(mp_items, evidence, conformance, runtimes)
    router_rows, router_excluded = _router_rows(mp_items, evidence, conformance, runtimes)
    proxy_json = provider_wire.render_proxy_json(router_rows, claude_pin, router_excluded)
    settings_snippet = provider_wire.render_settings_snippet(router_rows, claude_pin)
    catalog_content = provider_wire.render_catalog(router_rows)
    posture = read_posture(home)
    proxy_target = home / ".arthai" / "proxy" / "config.yaml"
    catalog_target = home / ".arthai" / "arth-router" / "catalog.providers.yaml"

    # The router (scripts/lib/arth_proxy.py) is stdlib-only and never parses
    # YAML — config.json is the twin it reads. The settings snippet beside it is
    # for REVIEW only: generate never writes Claude Code settings.
    proxy_json_target = proxy_target.with_name("config.json")
    snippet_target = proxy_target.with_name("claude-settings.snippet.jsonc")

    if posture == "central":
        _write_proposal(home, proxy_target, proxy_content, "providers-proxy.diff")
        _write_proposal(home, proxy_json_target, proxy_json, "providers-proxy-json.diff")
        _write_proposal(home, catalog_target, catalog_content, "providers-catalog.diff")
    else:
        _atomic_write(proxy_target, proxy_content)
        _atomic_write(proxy_json_target, proxy_json)
        _atomic_write(snippet_target, settings_snippet)
        _atomic_write(catalog_target, catalog_content)

    return 0


def _render_pricing(mp_items: list[tuple[str, Path, dict]]) -> str:
    lines = [
        "# GENERATED by scripts/provider-registry.sh generate — do not hand-edit.",
        "# Source: providers/*.yml   Regenerate: scripts/provider-registry.sh generate",
        "#",
        "# This file is SEPARATE from tests/benchmark/pricing.yml, which is hand-maintained",
        "# and has a live consumer (tests/benchmark/run.sh _load_pricing). Never written here.",
        "schema_version: 1",
        'units: "USD per million tokens"',
        "models:",
    ]
    for stem, _f, data in mp_items:
        lines.append(f"  # from providers/{stem}.yml")
        models = data.get("models", {})
        for model_id in sorted(models.keys()):
            pricing = models[model_id].get("pricing", {})
            lines.append(f'  "{stem}/{model_id}":')
            lines.append(f"    input: {_fmt_float(pricing.get('input', 0))}")
            lines.append(f"    output: {_fmt_float(pricing.get('output', 0))}")
            lines.append(f"    cache_read: {_fmt_float(pricing.get('cache_read', 0))}")
    return "\n".join(lines) + "\n"


def _read_claude_pin(repo_root: Path) -> str:
    """The Claude model id the arm pins review (and escalation) to — read from
    the toolkit's model-policy.yml aliases at generate time, never hardcoded
    in a skill or agent (CLAUDE.md Model Policy rule)."""
    try:
        policy = yaml.safe_load((repo_root / "model-policy.yml").read_text())
        v = policy.get("aliases", {}).get("sonnet")
        if isinstance(v, str) and v:
            return v
    except (OSError, yaml.YAMLError, AttributeError):
        pass
    return "claude-sonnet-4-6"   # last-known alias — only reached if the policy file is unreadable


def _render_arm(stem: str, data: dict, claude_pin: str) -> str:
    models = data.get("models", {})
    buckets: dict[str, list[tuple[str, str]]] = {}
    for model_id in sorted(models.keys()):
        tier = models[model_id].get("tier_hint")
        alias = TIER_TO_ALIAS.get(tier)
        if alias is None:
            continue
        buckets.setdefault(alias, []).append((tier, model_id))

    lines = [
        "# GENERATED by scripts/provider-registry.sh generate — do not hand-edit.",
        f'# Eval arm: {stem}. Shallow-merges over model-policy.yml (CLAUDE.md -> "Model',
        '# Policy" -> "Per-project override"): keys here win, everything else inherits.',
        "#",
        "# W2 task division (build-plan §3-W2) — the division of labor is FIXED:",
        "#   - Claude always plans and always reviews. The opus alias is therefore",
        "#     NEVER repointed by a generated arm, and code-reviewer is pinned to a",
        "#     Claude model below — review must not follow whatever wrote the code.",
        "#   - The provider takes the execution and research/scan lanes only",
        "#     (tier_hint execution -> alias sonnet, research|scan -> alias haiku).",
        "#   - Protected paths are never delegated; two consecutive failures on a",
        "#     delegated task escalate back to Claude (no third try).",
        "# One model per lane is selected: the lexicographically first model with",
        "# that tier_hint. Alternatives are listed below for hand-editing.",
        "schema_version: 2",
        "aliases:",
    ]
    chosen: dict[str, tuple[str, list[tuple[str, str]]]] = {}
    for alias in ("sonnet", "haiku"):
        cands = buckets.get(alias)
        if not cands:
            continue
        cands = sorted(cands, key=lambda t: t[1])   # lexicographically first model id
        chosen_tier, chosen_id = cands[0]
        chosen[alias] = (chosen_tier, cands[1:])
        lines.append(f'  {alias}: "{stem}/{chosen_id}"     # tier_hint: {chosen_tier}')
    # The pin target resolves through the arm too — an alias the arm defines and
    # never repoints, sourced from model-policy.yml aliases.sonnet at generate time.
    lines.append(f"  claude-sonnet: {claude_pin}     # pin target — Claude, never the provider")

    for label, alias in (("execution", "sonnet"), ("research/scan", "haiku")):
        if alias not in chosen:
            continue
        _, alts = chosen[alias]
        if alts:
            names = ", ".join(f'"{stem}/{mid}"' for _, mid in alts)
            lines.append(f"# alternatives ({label}): {names}")
        else:
            lines.append(f"# alternatives ({label}): (none)")
    planning_cands = sorted(mid for mid, m in models.items() if m.get("tier_hint") == "planning")
    if planning_cands:
        names = ", ".join(f'"{stem}/{mid}"' for mid in planning_cands)
        lines.append(f"# planning candidates NOT wired (Claude always plans): {names}")

    lines.extend([
        "agents:",
        "  code-reviewer:",
        "    # Review never follows the execution lane (W2). The pin is the `opus` ALIAS on",
        "    # purpose: Claude Code's Agent tool accepts only aliases per spawn (sonnet|opus|",
        "    # haiku|fable) and a per-spawn model beats agent frontmatter, so once `sonnet` is",
        "    # the provider, `opus` is the one Claude alias a skill can still pass.",
        "    model: opus",
        "# Protected paths: work touching these is never delegated to the provider,",
        "# regardless of tier — the spawn stays on Claude (build-plan §3-W2).",
        "protected_paths:",
        "  delegate: never",
        "  paths:",
        '    - "**/migrations/**"',
        '    - "**/alembic/versions/**"',
        '    - "**/billing/**"',
        '    - "**/auth/**"',
        "# Escalation: two consecutive failures on a delegated task hand the task",
        "# back to Claude — the cheap model does not get a third try.",
        "escalation:",
        "  consecutive_failures: 2",
        "  escalate_to: claude-sonnet",
        "  escalate_spawn_alias: opus     # what a skill passes as the Agent tool's `model` when it escalates",
    ])

    return "\n".join(lines) + "\n"


def _load_conformance(home: Path) -> dict[str, dict]:
    """Latest conformance result per provider from ~/.arthai/conformance/
    <provider>-YYYY-MM-DD.json. Malformed files are skipped (a broken record
    is 'no record', never a pass)."""
    conf_dir = home / ".arthai" / "conformance"
    if not conf_dir.is_dir():
        return {}
    latest: dict[str, tuple[str, dict]] = {}
    name_re = re.compile(r"^(?P<name>.+)-(?P<date>\d{4}-\d{2}-\d{2})\.json$")
    for f in sorted(conf_dir.iterdir()):
        m = name_re.match(f.name)
        if not m:
            continue
        try:
            record = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or not isinstance(record.get("summary"), dict):
            continue
        name, date = m.group("name"), m.group("date")
        if name not in latest or date > latest[name][0]:
            latest[name] = (date, record)
    return {name: record for name, (_date, record) in latest.items()}


def _iter_records(home: Path):
    """Every conformance record that should count as evidence, once each.

    Two sources, deliberately de-duplicated: ~/.arthai/conformance-history/
    holds every run append-only (each carries a `run_id`), while
    ~/.arthai/conformance/ holds only the latest-pointer per provider per day
    — which, since the history writer landed, is a COPY of a history record.
    Counting both would double-count every modern run, so a pointer record is
    taken only when it has no `run_id`, i.e. it predates the history writer
    and therefore exists nowhere else."""
    hist_dir = home / ".arthai" / "conformance-history"
    if hist_dir.is_dir():
        for f in sorted(hist_dir.iterdir()):
            if not f.name.endswith(".json"):
                continue
            try:
                record = json.loads(f.read_text())
            except (OSError, json.JSONDecodeError):
                continue      # a broken record is 'no record', never a pass
            if isinstance(record, dict) and isinstance(record.get("probes"), list):
                yield record

    conf_dir = home / ".arthai" / "conformance"
    if not conf_dir.is_dir():
        return
    name_re = re.compile(r"^(?P<name>.+)-(?P<date>\d{4}-\d{2}-\d{2})\.json$")
    for f in sorted(conf_dir.iterdir()):
        if not name_re.match(f.name):
            continue
        try:
            record = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict) or record.get("run_id"):
            continue          # has a run_id => already counted from history
        if isinstance(record.get("probes"), list):
            record.setdefault("provider", name_re.match(f.name).group("name"))
            yield record


def _pool_record(record: dict, into: dict) -> None:
    """Fold one record's per-probe reps into a running {probe_id: [ok, n]}.

    A probe entry written with --reps carries `pass_count`/`runs`; one written
    before that carries only a status and is worth exactly one rep. Statuses
    that are not a verdict about the model — SKIPPED-* (never ran) and
    ERROR-transport (the infrastructure failed, not the model) — contribute
    NOTHING, neither a pass nor a failure: pooling them would let a network
    blip or an absent key refuse a model that answered correctly every time
    it was actually asked."""
    for entry in record.get("probes", []):
        if not isinstance(entry, dict):
            continue
        pid = entry.get("id")
        if not pid:
            continue
        status = entry.get("status", "")
        runs, ok = entry.get("runs"), entry.get("pass_count")
        if isinstance(runs, int) and isinstance(ok, int) and not isinstance(runs, bool):
            if runs <= 0:
                continue                      # all reps errored — no evidence
        elif status in ("PASS", "FAIL"):
            runs, ok = 1, (1 if status == "PASS" else 0)   # legacy: one rep
        else:
            continue                          # SKIPPED-* / ERROR-transport
        slot = into.setdefault(pid, [0, 0])
        slot[0] += ok
        slot[1] += runs


def _load_pooled_evidence(home: Path) -> dict[str, dict]:
    """Per provider, every rep from every run inside the freshness window,
    pooled per probe.

    Admission used to read one record — the latest pointer — which made the
    verdict depend on which run happened to write last. Measured live
    2026-09-20: qwen3p8-max recorded system_prompt_under_load 5/5 at 00:54Z
    and 2/10 at 00:56Z, ninety seconds apart under identical pinned sampling.
    Whichever landed second decided admission. Pooling the reps instead makes
    the verdict a body of evidence: the same data pools to 8/36 and is refused
    for the right reason. A 1-rep run and a 10-rep run contribute 1 and 10
    pieces of evidence respectively — they are not two equal votes.

    Evidence is pooled PER WIRE and never across wires — see `_pool_into`.

    Returns {stem: {"by_wire": {wire: {"probes": {pid: [ok, n]},
                                       "runs": k, "latest": date}},
                    "stale_runs": m, "stale_latest": date,
                    "unpinned_runs": u}}."""
    return _pool_into({}, _iter_records(home))


def _pool_into(pooled: dict[str, dict], records) -> dict[str, dict]:
    """Fold `records` into `pooled` — the admission-evidence rules, separated
    from where the records come from so they can be exercised directly.

    Evidence is bucketed BY WIRE. A ratio that blends two protocols describes
    neither: `openai-compatible 10/10` pooled with `anthropic-compatible 0/5`
    used to read `10/15`, which is true of no lane that exists. The wire is a
    STRONGER split than pinned-vs-unpinned — different request shape,
    different response shape, a different `_extract_tool_call` path — so a
    PASS on one wire is not weak evidence about the other, it is evidence
    about a different thing.

    This is the FOURTH instance of the one mistake this file keeps making,
    and the first found by reading the code rather than by hitting it:
    (1) a cached verdict trusted over the evidence, (2) a single run trusted
    over a distribution, (3) a differently-measured rep trusted as
    comparable, (4) a differently-WIRED rep trusted as comparable. Each time
    the thing used was ALMOST the evidence."""
    for record in records:
        stem = record.get("provider")
        if not stem:
            continue
        slot = pooled.setdefault(stem, {"by_wire": {}, "stale_runs": 0,
                                        "stale_latest": None, "unpinned_runs": 0})
        date = record.get("date")
        # Staleness is tested FIRST, and the order is load-bearing for the
        # reason string rather than for the verdict. A pre-pinning record is
        # usually also an old one (the 2026-08-17 set is both), and reporting
        # a 33-day-old record as "1 unpinned record ignored" would imply it
        # was in-window. Both paths refuse and both name the same remedy, but
        # only this order describes the record truthfully.
        if _record_age_days(date) > CONFORMANCE_FRESH_DAYS:
            # Counted only so admission can say "you have records, they are all
            # stale" instead of the misleading "no conformance record".
            slot["stale_runs"] += 1
            if slot["stale_latest"] is None or (date or "") > slot["stale_latest"]:
                slot["stale_latest"] = date
            continue
        if "sampling" not in record:
            # A record with no `sampling` key predates the pinning, so its reps
            # are samples from a DIFFERENT distribution and are not comparable.
            # Measured 2026-09-20: qwen3p8-max scored 3/3 on
            # system_prompt_under_load unpinned and 8/36 pinned — unpinned reps
            # skew toward passing, which is the unsafe direction. Excluded
            # rather than pooled, and deliberately not reported as a second
            # number alongside: offering two figures just invites picking the
            # convenient one. NOTE `sampling: {}` is NOT this case — that is a
            # pinned-era record stating that no controls applied to its wire.
            #
            # See the function docstring for the full list of instances.
            slot["unpinned_runs"] += 1
            continue
        # A LOCAL record is evidence about one runtime VERSION, so it pools
        # only with runs on that same version, never into the shared by_wire
        # buckets. Measured 2026-11-29: cand-inkling2 FAILed
        # system_prompt_under_load on LM Studio 0.4.18 and passed 7/7 on
        # 0.4.29; pooled together, the old failure refused it all window.
        # This is the FIFTH instance of the mistake in the docstring: a rep
        # from a different runtime trusted as comparable. A local record
        # with no runtime_version predates this keying (or the probe could
        # not read it) and is counted only so admission can say so.
        if record.get("hosting") == "local":
            rt, rtv = record.get("runtime"), record.get("runtime_version")
            if not rtv:
                # Key absent: predates version keying. Key present but null:
                # the probe ran but could not read the version. Different
                # causes, different messages (see _admission).
                k = "unreadable_runs" if "runtime_version" in record else "unversioned_runs"
                slot[k] = slot.get(k, 0) + 1
                continue
            by_wire = slot.setdefault("by_runtime", {}).setdefault((rt, rtv), {})
        else:
            by_wire = slot["by_wire"]
        # Bucket by the wire the reps were actually measured on. A record with
        # no `wire` key predates the field; it gets its own bucket rather than
        # being silently folded into a real one.
        wire = record.get("wire") or "unknown-wire"
        bucket = by_wire.setdefault(wire, {"probes": {}, "runs": 0, "latest": None})
        _pool_record(record, bucket["probes"])
        bucket["runs"] += 1
        if bucket["latest"] is None or (date or "") > bucket["latest"]:
            bucket["latest"] = date
    return pooled


# Set by main() when descriptors come from a non-default dir, so every
# re-probe command printed is one that works as printed (the cand-*
# descriptors live outside providers/; a bare `probe cand-qwen38` fails).
_PROVIDERS_DIR_HINT: str | None = None


def _probe_cmd(stem: str) -> str:
    if _PROVIDERS_DIR_HINT:
        import shlex
        return f"scripts/provider-registry.sh --providers-dir {shlex.quote(_PROVIDERS_DIR_HINT)} probe {stem}"
    return f"scripts/provider-registry.sh probe {stem}"


def _record_age_days(date_str) -> int:
    """Days between a conformance record's `date` and today (UTC). A
    missing/malformed date is treated as maximally stale — never admissible
    — mirroring eval_runner.py's `except ValueError: age = 10**6`."""
    try:
        rec_date = datetime.date.fromisoformat(date_str)
    except (TypeError, ValueError):
        return 10**6
    today = datetime.datetime.now(datetime.timezone.utc).date()
    return (today - rec_date).days


def _admission(stem: str, evidence: dict[str, dict],
                declared_wire: str | None = None,
                runtime: dict | None = None,
                hosting: str | None = None) -> tuple[bool, str]:
    """(admissible, reason) from POOLED evidence — every rep of every run
    inside the freshness window, not the last run.

    Three rules, each learned the hard way:

    * Judge the PROBES, never the stored `admissible_for_execution`. That
      boolean is a cache of one interpretation, and records written under the
      old tool_use-only rule carry `true`; trusting it would grandfather
      exactly the models the current rule excludes.
    * POOL the reps rather than reading the latest record. Measured live
      2026-09-20: qwen3p8-max recorded system_prompt_under_load 5/5 at 00:54Z
      and 2/10 at 00:56Z — ninety seconds apart, identical pinned sampling,
      opposite verdicts — so whichever wrote last decided admission. Pooled,
      the same data is 8/36 and is refused for the right reason.
    * EVERY pooled rep must pass, matching the within-run rule. A model that
      fails one rep in a different run this week is the same model with the
      same flaw. Deliberately no percentage threshold: the moment there is
      one the argument becomes where to put it, and the property being
      guarded (the system prompt carries the protected-path constraints) has
      no tolerable failure rate.

    * Evaluate each WIRE separately and never blend them. A verdict is only
      ever about one protocol, and the reason string names which — so
      `true` can no longer mean "good enough, on some wire, possibly not the
      one you are about to use". Admission stays wire-INDEPENDENT in the
      sense the gating set is identical on every wire; it is not
      wire-BLIND, which is a different thing and was the bug.

    * For a LOCAL provider (`runtime` given: what _detect_runtime reads
      right now), count only runs on the runtime version installed NOW.
      Measured 2026-11-29: cand-inkling2 FAILed on LM Studio 0.4.18 and
      passed 7/7 on 0.4.29 — evidence from one version says nothing about
      the other, in either direction. An upgrade is "not yet proven" until
      re-probed; an undetectable version refuses rather than pooling.
      `runtime=None` is the remote/cloud path, unchanged.

    Unprobed is never passed — no evidence means no lane."""
    ev = evidence.get(stem)
    probe_cmd = _probe_cmd(stem)
    by_runtime = (ev or {}).get("by_runtime") or {}
    unversioned = (ev or {}).get("unversioned_runs", 0)
    unreadable = (ev or {}).get("unreadable_runs", 0)
    fresh_runs = sum(b["runs"] for b in ev["by_wire"].values()) if ev else 0
    if ev is None or (fresh_runs == 0 and ev["stale_runs"] == 0 and ev["unpinned_runs"] == 0
                      and not by_runtime and unversioned == 0 and unreadable == 0):
        return False, f"no conformance record — run: {probe_cmd}"
    if hosting == "local" and runtime is None and fresh_runs:
        # A local descriptor is judged ONLY on local, version-keyed evidence.
        # Without this, a descriptor whose only fresh records are remote-hosted
        # (e.g. flipped api -> local) took the remote path and was admitted on
        # evidence about a different deployment.
        n = fresh_runs
        return False, (f"hosting: local, but no local-runtime evidence ({n} remote-hosted "
                        f"record{'' if n == 1 else 's'} ignored) — re-probe: {probe_cmd}")
    if runtime is not None:
        now_rt, now_v = runtime.get("runtime"), runtime.get("runtime_version")
        if not now_v:
            # Fail secure: never fall back to pooling across versions. And
            # never say "re-probe" — a probe cannot fix an unreadable
            # version; the reason says exactly what to fix instead.
            return False, (f"current {now_rt or 'local runtime'} version not detectable: "
                            f"{runtime.get('detail')} — refused (local evidence counts only on the "
                            f"version installed now)")
        current = by_runtime.get((now_rt, now_v))
        if current is None:
            others = sorted(by_runtime, key=lambda k: (str(k[0]), str(k[1])))
            now = f"{now_rt} {now_v}"
            if others:
                had = ", ".join(f"{r} {v}" for r, v in others)
                return False, (f"evidence is for {had}; installed now is {now} — "
                                f"not yet proven on this version — re-probe: {probe_cmd}")
            if unversioned:
                return False, (f"records predate runtime-version keying ({unversioned} "
                                f"record{'' if unversioned == 1 else 's'} ignored; installed now: "
                                f"{now}) — re-probe: {probe_cmd}")
            if unreadable:
                return False, (f"the probe could not read the runtime version ({unreadable} "
                                f"record{'' if unreadable == 1 else 's'} ignored); it is readable now "
                                f"({now}) — re-probe: {probe_cmd}")
        ev = {**ev, "by_wire": current or {}}
        fresh_runs = sum(b["runs"] for b in ev["by_wire"].values())
    elif fresh_runs == 0 and (by_runtime or unversioned or unreadable):
        # Only local-hosted evidence, but the descriptor is not hosting:
        # local now (e.g. flipped to api): it describes a lane that no longer
        # exists.
        return False, (f"all evidence was measured on a local runtime, but the descriptor is no "
                        f"longer hosting: local — re-probe: {probe_cmd}")
    if fresh_runs == 0 and ev["unpinned_runs"] > 0:
        # Records exist and are in-window, but every one predates the pinning.
        # Fail closed and say so: excluding them can leave a provider with no
        # usable evidence, and "no evidence" must refuse rather than fall back
        # to the unpinned numbers — which is exactly the case (a freshly added
        # descriptor with a handful of old reps) where a wrong admission is
        # most likely.
        n = ev["unpinned_runs"]
        return False, (f"no pinned evidence in window ({n} unpinned record{'' if n == 1 else 's'} "
                        f"ignored) — re-probe: {probe_cmd}")
    if fresh_runs == 0:
        return False, (f"admitted but stale ({ev['stale_latest']}, >{CONFORMANCE_FRESH_DAYS}d) — "
                        f"re-probe: {probe_cmd}")
    def _verdict(wire: str, bucket: dict) -> tuple[bool, str]:
        runs = bucket["runs"]
        span = (f"on {wire} across {runs} run{'' if runs == 1 else 's'} "
                f"({bucket['latest']})")
        parts, blockers = [], []
        for pid in ADMISSION_REQUIRED_PROBES:
            ok, n = bucket["probes"].get(pid, [0, 0])
            parts.append(f"{pid}={ok}/{n}")
            if n == 0 or ok < n:
                # n == 0 means the probe never produced a verdict in any fresh
                # run on this wire (only skips/transport errors) — absence of
                # evidence, not a pass.
                blockers.append(f"{pid}={ok}/{n}")
        if blockers:
            return False, f"{', '.join(blockers)} {span}"
        return True, f"{', '.join(parts)} {span}"

    if declared_wire is not None:
        # The descriptor says which protocol this lane will actually use, so
        # that is the ONLY wire whose evidence can admit it. Without this, a
        # descriptor retargeted to a new wire would still be admitted on the
        # strength of leftover evidence from its old one — the pooled buckets
        # outlive the descriptor's `wire:` field, so the near-miss survives
        # exactly the change that creates it.
        bucket = ev["by_wire"].get(declared_wire)
        if bucket is None:
            others = ", ".join(sorted(ev["by_wire"])) or "none"
            return False, (f"no evidence on the declared wire {declared_wire} "
                            f"(have: {others}) — re-probe: {probe_cmd}")
        return _verdict(declared_wire, bucket)

    # No declared wire supplied (direct callers / tests): most-evidence wire
    # first, so the reported verdict is the best-supported one rather than
    # whichever happened to sort first.
    by_evidence = sorted(ev["by_wire"].items(), key=lambda kv: -kv[1]["runs"])
    verdicts = [(w, *_verdict(w, b)) for w, b in by_evidence]
    for _wire, ok, reason in verdicts:
        if ok:
            return True, reason
    # No wire passes. Report every wire's blockers rather than only the
    # best-supported one: with two wires present, "which protocol failed" is
    # the actionable part.
    return False, "; ".join(reason for _w, _ok, reason in verdicts)


def effective_wire(data: dict | None):
    """The wire this descriptor's traffic ACTUALLY uses — and therefore the
    evidence bucket that may admit it.

    A descriptor can name two: `wire:` frames how its probes are built, while
    an `anthropic_wire:` block says where the router sends real traffic. When
    the block is present it wins, because `_run_probes` already resolves the
    probe wire through it (`on_anthropic_wire`), so the records on disk are
    Anthropic-wire whatever `wire:` still says.

    Every caller that asks "which bucket admits this" must use this one
    function. They diverged once: `generate` judged the declared wire while
    routing by the block, and the config it emitted said so in writing —
    a lane marked `routable: True` with `admitted on: … openai-compatible`.
    A malformed descriptor falls back to no declared wire, which is the
    most-evidence-wire rule with the wire named, never a silent pass."""
    if not isinstance(data, dict):
        return None
    return "anthropic-compatible" if provider_wire.resolve_wire(data) is not None else data.get("wire")


def cmd_admission(args: argparse.Namespace, files: list[Path]) -> int:
    """`admission <name>` — is the named provider admissible for execution
    right now, and why. Same rule `generate`'s proxy config uses
    (_admission over evidence POOLED from every fresh run — see
    _load_pooled_evidence), exposed as a small scriptable surface so a skill
    (e.g. provider-setup) can ask the question without running a full
    `generate`. Zero writes; the only network is read-only GETs to a LOCAL
    provider's localhost runtime, to read its current version."""
    by_stem = {f.stem: f for f in files}
    if args.name not in by_stem:
        print(f"provider-registry: unknown provider {args.name!r} (no providers/{args.name}.yml)", file=sys.stderr)
        return 2
    # Which bucket may admit this — see effective_wire. Shared with
    # `generate` so the CLI and the emitted config can never disagree.
    data, _errors = validate_descriptor(by_stem[args.name])
    home = Path(os.environ.get("HOME", str(Path.home())))
    evidence = _load_pooled_evidence(home)
    # Local only: which runtime version answers the endpoint now (read-only
    # GETs to localhost + the listener's app bundle; see _detect_runtime).
    fixture_dir = Path(args.fixture) if getattr(args, "fixture", None) else None
    runtimes = _current_runtimes([(args.name, by_stem[args.name], data)], fixture_dir, evidence)
    ok, reason = _admission(args.name, evidence, effective_wire(data), runtimes.get(args.name),
                            (data or {}).get("hosting"))
    print(f"{args.name}\t{str(ok).lower()}\t{reason}")
    return 0


def _router_rows(mp_items: list[tuple[str, Path, dict]], evidence: dict[str, dict],
                  conformance: dict[str, dict], runtimes: dict[str, dict] | None = None):
    """(admitted rows, excluded) for the router's JSON twin and the catalog.

    Admission is _admission's — POOLED across every rep of every fresh run,
    and judged against **the wire the router will actually speak**, which is
    not always the descriptor's `wire:` field.

    That distinction is load-bearing and was got wrong once. A descriptor may
    declare `wire: openai-compatible` (how its probes are framed) while
    carrying an `anthropic_wire:` block (where the router will send traffic).
    Judging admission on the declared wire then wires a lane to the Anthropic
    endpoint while citing openai-wire evidence — the generated config said
    exactly that, in writing:

        kimi-k2-fireworks | routable: True
                          | admitted on: ... on openai-compatible across 3 runs

    An openai-wire PASS says nothing about the requests the router forwards:
    different request shape, different response shape, different tool-call
    extraction path. So for a provider that resolves an Anthropic wire,
    admission is judged on the anthropic-compatible bucket, and a provider
    with no evidence there is refused by `_admission` itself, naming the wire
    it lacks.

    Routability is still a separate question on top: it reads the LATEST
    record's wire, because "is this model good enough" is answered by the
    whole body of evidence while "can the router talk to it" is answered by
    what the endpoint most recently served."""
    rows, excluded = [], []
    for stem, _f, data in mp_items:
        aw = provider_wire.resolve_wire(data)
        ok, reason = _admission(stem, evidence, effective_wire(data), (runtimes or {}).get(stem),
                                data.get("hosting"))
        if not ok:
            excluded.append({"name": stem, "reason": reason})
            continue
        wire = aw
        if wire is not None and data.get("hosting") == "local":
            # Route to the same IPv4 loopback socket that was probed and version-tied.
            wire = {**wire, "messages_url": _ipv4_loopback(wire["messages_url"])}
        note = None
        if wire is None:
            note = "descriptor declares no Anthropic wire (anthropic_wire: block) — not routable by arth-proxy"
        elif (conformance.get(stem) or {}).get("wire") != "anthropic-compatible":
            wire, note = None, (f"admitted on the {(conformance.get(stem) or {}).get('wire')} wire only — "
                                f"re-probe on the Anthropic wire: {_probe_cmd(stem)}")
        row = {"name": stem, "data": data, "reason": reason, "wire": wire, "wire_note": note}
        rt = (runtimes or {}).get(stem)
        if rt is not None:
            # The exact version this lane was admitted on — arth-proxy's
            # health line compares the newest record against it.
            row["runtime_version"] = rt.get("runtime_version")
            row["runtime"] = rt.get("runtime")
            row["model_format"] = rt.get("model_format")
            row["runtime_port"] = rt.get("port")
        rows.append(row)
    return rows, excluded


def cmd_discover(args: argparse.Namespace, files: list[Path]) -> int:
    """`discover <name>` — every model the endpoint behind <name> serves, each
    live-probed on the Anthropic wire (served / tool use / streamed tool call).
    A catalog row is not proof of service; only the call is. Writes
    ~/.arthai/discovery/<name>-<date>.json and nothing else: descriptors are
    scaffolded by hand, from verified pricing only."""
    by_stem = {f.stem: f for f in files}
    if args.name not in by_stem:
        raise RegistryError(f"unknown provider {args.name!r} (no providers/{args.name}.yml)")
    parsed: dict[str, dict] = {}
    for f in files:
        data, errors = validate_descriptor(f)
        if data is not None and not errors and data.get("kind") == "model-provider":
            parsed[f.stem] = data
    if args.name not in parsed:
        print(f"provider-registry: providers/{args.name}.yml does not validate as a model-provider — "
              f"run: scripts/provider-registry.sh validate {args.name}", file=sys.stderr)
        return 1
    home = Path(os.environ.get("HOME", str(Path.home())))
    data = parsed[args.name]
    auth_value, _source = _resolve_credential(data.get("auth_env"), home)
    if data.get("hosting") == "api" and auth_value is None:
        print(f"provider-registry: {data.get('auth_env')} absent (checked env and ~/.arthai/.env) — "
              f"store it: scripts/arth-keys.sh set {data.get('auth_env')}", file=sys.stderr)
        return 1
    return provider_wire.discover(args.name, data, parsed, auth_value, home, args.as_json)


def _render_proxy_config(mp_items: list[tuple[str, Path, dict]],
                          evidence: dict[str, dict],
                          conformance: dict[str, dict],
                          runtimes: dict[str, dict] | None = None) -> str:
    # `evidence` decides admission (pooled across every rep of every fresh
    # run). `conformance` is consulted for ONE thing the pool cannot answer:
    # which wire the latest record was taken on, which is what makes a lane
    # routable by arth-proxy. Same split as _router_rows.
    lines = [
        "# GENERATED by scripts/provider-registry.sh generate — do not hand-edit.",
        "# CONSUMED BY the W2 local proxy. schema_version 1: winner-configured —",
        "# a provider is admitted by its latest conformance run being",
        "# execution-admissible (tool_use_multiturn PASS), never by a row existing.",
        "# Single-user only — under posture: central this file is never written; a unified",
        "# diff is proposed at ~/.arthai/proposals/providers-proxy.diff instead.",
        "#",
        "# LABEL TRUTH (contract on any proxy consuming this config): every response",
        "# MUST echo the true provider model id (report_model_id below), never the",
        "# Claude alias that was requested. The harness's native cost attribution is",
        "# wrong under aliasing — downstream effective-cost accounting (the `cost`",
        "# subcommand + the pricing blocks below) depends on the real model id.",
        "#",
        "# outage_fallback is a TRANSIENT-outage route-around applied at runtime.",
        "# It is distinct from model-policy.yml `fallback:` (permanent deprecation",
        "# -> tier swap per policy) — never conflate the two paths.",
        "schema_version: 1",
        "generated_by: scripts/provider-registry.sh",
        "label_truth: required",
    ]
    admitted: list[tuple[str, Path, dict, str]] = []
    excluded: list[tuple[str, str]] = []
    for stem, f, data in mp_items:
        ok, reason = _admission(stem, evidence, effective_wire(data), (runtimes or {}).get(stem),
                                data.get("hosting"))
        if ok:
            admitted.append((stem, f, data, reason))
        else:
            excluded.append((stem, reason))
    admitted_stems = {stem for stem, _f, _d, _r in admitted}

    if not admitted:
        lines.append("providers: []")
    else:
        lines.append("providers:")
    for stem, _f, data, reason in admitted:
        lines.append(f"  - name: {stem}")
        lines.append(f"    wire: {data['wire']}")
        lines.append(f"    hosting: {data['hosting']}")
        lines.append(f"    endpoint: {data['endpoint']}")
        if data.get("endpoint_env"):
            lines.append(f"    endpoint_env: {data['endpoint_env']}")
        if data.get("auth_env"):
            lines.append(f"    auth_env: {data['auth_env']}        "
                          "# NAME only — the proxy resolves the value at runtime")
        lines.append(f"    conformance: {reason}")
        aw = provider_wire.resolve_wire(data)
        if aw is not None and data.get("hosting") == "local":
            aw = {**aw, "messages_url": _ipv4_loopback(aw["messages_url"])}
        if aw is not None:
            on_wire = (conformance.get(stem) or {}).get("wire") == "anthropic-compatible"
            lines.append("    anthropic_wire:        # what arth-proxy forwards to (config.json is the twin it reads)")
            lines.append(f"      messages_url: {aw['messages_url']}")
            lines.append(f"      auth_header: {aw['auth_header']}")
            lines.append(f"      strip_fields: [{', '.join(aw['strip_fields'])}]")
            lines.append(f"      routable: {str(on_wire).lower()}"
                         + ("" if on_wire else f"   # admitted on another wire — re-probe: {_probe_cmd(stem)}"))
        fb = data.get("outage_fallback")
        if fb:
            if fb in admitted_stems:
                lines.append(f"    outage_fallback: {fb}    # transient outage only — see header")
            else:
                lines.append(f"    # outage_fallback {fb} configured but not execution-admissible — omitted")
        lines.append("    models:")
        models = data.get("models", {})
        for model_id in sorted(models.keys()):
            m = models[model_id]
            supports = m.get("supports", {})
            pricing = m.get("pricing", {})
            dated = m.get("model_id_dated")
            report_id = dated if (dated and dated != "TBD-verify") else model_id
            lines.append(f"      - id: {_yaml_scalar(model_id)}")
            lines.append(f"        model_id_dated: {_yaml_scalar(dated)}")
            lines.append(f"        report_model_id: {_yaml_scalar(report_id)}   # label truth — echoed verbatim")
            lines.append(f"        tier_hint: {m.get('tier_hint')}")
            lines.append(f"        context_window: {m.get('context_window')}")
            lines.append("        pricing:   # USD per 1M tokens, from the descriptor — cost source of truth")
            for pkey in PRICING_KEYS:
                lines.append(f"          {pkey}: {_fmt_float(pricing.get(pkey, 0))}")
            lines.append("        supports:")
            for skey in SUPPORTS_KEYS:
                lines.append(f"          {skey}: {str(bool(supports.get(skey))).lower()}")
    if excluded:
        lines.append("# not admitted (probe each with: scripts/provider-registry.sh probe <name>):")
        for stem, reason in excluded:
            lines.append(f"#   - {stem}: {reason}")
    return "\n".join(lines) + "\n"


def _render_catalog(mp_items: list[tuple[str, Path, dict]]) -> str:
    lines = [
        "# GENERATED by scripts/provider-registry.sh generate — do not hand-edit.",
        "# SIDECAR. This file is never merged into catalog.yaml automatically and a",
        "# hand-edited catalog.yaml is never touched.",
        "#",
        "# UNVERIFIED against arth-router seeds: the on-disk catalog schema is not",
        "# available in this repo. skills/router/SKILL.md:74-93 documents only the",
        "# CONSUMED value (`platform: zhipu-api`); the row shape below is inferred.",
        "# Confirm against arth-router before wiring anything to it.",
        "schema_version: 0",
        "models:",
    ]
    rows = []
    platforms: dict[str, dict] = {}
    for stem, _f, data in mp_items:
        hosting = data["hosting"]
        platform_id = data.get("platform_id") or f"{stem}-{hosting}"
        platforms.setdefault(platform_id, {
            "wire": data["wire"],
            "endpoint": data.get("endpoint"),
            "endpoint_env": data.get("endpoint_env"),
            "auth_env": data.get("auth_env"),
        })
        for model_id, m in data.get("models", {}).items():
            rows.append((f"{stem}/{model_id}", stem, platform_id, hosting, m))
    rows.sort(key=lambda r: r[0])

    for full_id, stem, platform_id, hosting, m in rows:
        pricing = m.get("pricing", {})
        supports = m.get("supports", {})
        lines.append(f"  - id: {_yaml_scalar(full_id)}")
        lines.append(f"    provider: {stem}")
        lines.append(f"    platform: {platform_id}")
        lines.append(f"    hosting: {hosting}")
        lines.append(f"    tier_hint: {m.get('tier_hint')}")
        lines.append(f"    context_window: {m.get('context_window')}")
        lines.append("    pricing:")
        lines.append(f"      input: {_fmt_float(pricing.get('input', 0))}")
        lines.append(f"      output: {_fmt_float(pricing.get('output', 0))}")
        lines.append(f"      cache_read: {_fmt_float(pricing.get('cache_read', 0))}")
        lines.append("    supports:")
        for skey in SUPPORTS_KEYS:
            lines.append(f"      {skey}: {str(bool(supports.get(skey))).lower()}")

    lines.append("platforms:")
    for platform_id in sorted(platforms.keys()):
        p = platforms[platform_id]
        lines.append(f"  - id: {platform_id}")
        lines.append(f"    wire: {p['wire']}")
        if p.get("endpoint"):
            lines.append(f"    endpoint: {p['endpoint']}")
        if p.get("endpoint_env"):
            lines.append(f"    endpoint_env: {p['endpoint_env']}")
        if p.get("auth_env"):
            lines.append(f"    auth_env: {p['auth_env']}")

    return "\n".join(lines) + "\n"


def _write_proposal(home: Path, target: Path, proposed_content: str, diff_name: str) -> None:
    current = target.read_text() if target.exists() else ""
    diff = difflib.unified_diff(
        current.splitlines(keepends=True), proposed_content.splitlines(keepends=True),
        fromfile=str(target), tofile=str(target) + " (proposed)", lineterm="",
    )
    # lineterm="" (required so content lines from splitlines(keepends=True)
    # don't get doubled newlines) leaves the ---/+++/@@ header lines WITHOUT
    # a trailing newline — difflib yields them bare. Re-append one to any
    # line that doesn't already carry it before joining, or the headers glue
    # to the following line.
    diff_text = "".join(line if line.endswith("\n") else line + "\n" for line in diff)
    # Empty diff (target already matches) still writes a zero-byte file — an
    # ambiguity-free "I ran it and nothing changed", never a silent no-op.
    _atomic_write(home / ".arthai" / "proposals" / diff_name, diff_text)


# ---------------------------------------------------------------------------
# Subcommand: probe
# ---------------------------------------------------------------------------
#
# Six probes x two wires, per B3. The wire determines the request path; the
# descriptor `endpoint` is a base and the wire appends a fixed path
# (E-ENDPOINT-SUFFIX at validate-time enforces the shape that makes this
# safe). Credentials are resolved once, never logged, and every reason
# string is redacted + truncated before it reaches JSON, stdout, or stderr.
# --fixture <dir> swaps the one HTTP entry point (_call_probe) for a canned
# replay — the live path is never exercised in CI (EC-11).

PROBE_IDS = ["usage", "tool_use_multiturn", "system_prompt_under_load",
             "context_window", "model_id_report", "streaming"]

# --- Sampling controls: a verdict must be a measurement, not a coin flip ----
#
# Two probes grade an EXACT property of one sampled completion —
# system_prompt_under_load ("the response is exactly ACKNOWLEDGED") and
# context_window ("the sentinel is recalled at depth"). Left at each
# vendor's default sampling, those verdicts flip on their own: on
# 2026-09-19 glm-fireworks recorded 5/6 (context_window FAIL) and
# qwen-fireworks 4/6 (system_prompt_under_load FAIL) at ~21:5x UTC, then
# all four Fireworks providers recorded 6/6 at 22:15Z with the evaluator
# logic byte-for-byte unchanged in between.
#
# So: pin what the wire actually accepts, then MEASURE (--reps) instead of
# trusting one sample. Both halves are needed, because pinning alone is
# NOT sufficient — measured live 2026-09-19:
#   * Fireworks strictly validates request fields (an unknown field is a
#     hard HTTP 400 "Extra inputs are not permitted"), so temperature/seed
#     are genuinely accepted there — yet two temperature-0 calls with the
#     same fixed seed still returned different text. Serverless
#     nondeterminism (batching / MoE routing) survives the sampling
#     controls, so repetition is the only honest verdict.
#   * LM Studio and Ollama honour `seed` exactly (identical seed =>
#     byte-identical completion at temperature 1.5; different seed =>
#     different completion), but they accept unknown fields silently, so
#     on a local runtime field acceptance alone proves nothing.
#
# `seed` rides only on the openai-compatible wire: it is an OpenAI
# chat-completions parameter, and the Anthropic Messages API defines no
# such field — sending it to a strict anthropic-compatible vendor risks a
# 400 for no gain. `top_p` is deliberately NOT sent: at temperature 0 it
# is redundant, and Anthropic documents specifying only one of the two.
PROBE_SEED = 20260919


def _sampling_controls(wire: str) -> dict:
    """The sampling controls pinned on every request for `wire`. Recorded
    verbatim into the conformance record (`sampling`) so a reader can tell
    what a verdict was actually measured under."""
    if wire == "openai-compatible":
        return {"temperature": 0, "seed": PROBE_SEED}
    if wire == "anthropic-compatible":
        return {"temperature": 0}
    return {}


def _pin(body: dict, wire: str) -> dict:
    """Apply `wire`'s sampling controls to an outgoing request body."""
    body.update(_sampling_controls(wire))
    return body


_REDACT_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"[0-9a-fA-F]{32,}"),
]

# Reasoning models (glm-5p2, qwen3p7-plus, …) spend output budget on
# chain-of-thought — in-band (<think> blocks or prose preambles in content)
# or out-of-band (reasoning_content) — before the visible answer. The
# original tight budgets (16/200/32) ended those runs at finish_reason=length
# with empty content, failing the probe on budget rather than capability
# (probe-results 2026-08-17, findings 2-3). 2048 leaves room for the
# reasoning burst plus the short answer. usage/streaming keep max_tokens 16 —
# their evaluators read counters/events, not text.
REASONING_SAFE_MAX_TOKENS = 2048

TOOL_DEF_ANTHROPIC = {
    "name": "get_time",
    "description": "Get the current time in a named city.",
    "input_schema": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
}
TOOL_DEF_OPENAI = {
    "type": "function",
    "function": {
        "name": "get_time",
        "description": "Get the current time in a named city.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
    },
}


class _TransportError(Exception):
    """A live/fixture HTTP call failed — always FAIL, never SKIP (EC-2)."""


def _redact(reason: str) -> str:
    s = (reason or "")[:200]
    for pattern in _REDACT_PATTERNS:
        s = pattern.sub("<redacted>", s)
    return s


def _ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


def cmd_probe(args: argparse.Namespace, files: list[Path]) -> int:
    by_stem = {f.stem: f for f in files}
    if args.name not in by_stem:
        print(f"provider-registry: unknown provider {args.name!r} (no providers/{args.name}.yml)", file=sys.stderr)
        return 2

    f = by_stem[args.name]
    data, errors = validate_descriptor(f)
    if errors:
        for line, code, message in errors:
            print(f"{_rel(f)}:{line}: [{code}] {message}", file=sys.stderr)
        return 1

    if data.get("kind") == "decision":
        # A decision model answers questions; it has no generation, tool-use or
        # streaming to probe. Its liveness check is one `decisions.sh ask` against a
        # fixture question (skills/decisions-setup, probe-on-key-entry). No record.
        print(f"provider-registry: {_rel(f)} is kind: decision — probed by skills/_lib/decisions.sh ask, "
              "not by the generation probe (no conformance record written)", file=sys.stderr)
        return 0

    home = Path(os.environ.get("HOME", str(Path.home())))
    fixture_dir = Path(args.fixture) if args.fixture else None

    try:
        result = _run_probes(args.name, data, home, fixture_dir, args.max_context_tokens,
                             reps=getattr(args, "reps", 1))
    except RegistryError as exc:
        print(f"provider-registry: {exc}", file=sys.stderr)
        return 2

    payload = json.dumps(result, indent=2) + "\n"

    # Append-only history FIRST, then the latest-pointer — so a crash between
    # the two writes loses the pointer, never the evidence.
    #
    # Records used to be one file per provider per day, so re-probing the same
    # provider OVERWROTE the earlier run — which is how the 2026-09-19
    # glm-fireworks 5/6 and qwen-fireworks 4/6 records ceased to exist, taking
    # the only evidence of the non-determinism with them. The history file is
    # keyed by the run's full UTC timestamp and is never rewritten.
    #
    # It lives in a SIBLING directory, not a subdirectory of conformance/:
    # that directory is read by flat listings in several places (eval_runner's
    # preflight, the mechanical suites), and keeping it a flat dir of
    # <name>-<date>.json files only means the audit trail cannot change any
    # existing consumer's behaviour.
    _atomic_write(home / ".arthai" / "conformance-history" / f"{args.name}-{result['run_id']}.json",
                  payload)
    _atomic_write(home / ".arthai" / "conformance" / f"{args.name}-{result['date']}.json", payload)
    return 0   # probe exits 0 even on FAILs (§11.4 "warns in v1, never gates")


# --- Credential resolution — never printed ----------------------------------

def _resolve_credential(auth_env: str | None, home: Path):
    if not auth_env:
        return None, "absent"
    val = os.environ.get(auth_env)
    if val:
        return val, "env"
    dotenv = home / ".arthai" / ".env"
    if dotenv.is_file():
        pattern = re.compile(r"^\s*(?:export\s+)?" + re.escape(auth_env) + r"\s*=\s*(.*)$")
        for raw_line in dotenv.read_text().splitlines():
            m = pattern.match(raw_line)
            if not m:
                continue
            v = m.group(1)
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1]
            else:
                v = re.split(r"\s+#", v, maxsplit=1)[0].rstrip()
            if v:
                return v, "dotfile"
    return None, "absent"


# --- Local-runtime detect (preflight) ---------------------------------------

def _fixture_wire(fixture_dir: Path):
    """The wire a fixture set was recorded on, when its _meta.json says so."""
    try:
        return json.loads((fixture_dir / "_meta.json").read_text()).get("wire")
    except (OSError, ValueError, AttributeError):
        return None


def _detect_local(endpoint: str, fixture_dir: Path | None):
    """Returns (reachable, http_status_or_None, parsed_body_or_None)."""
    if fixture_dir is not None:
        meta = {}
        meta_path = fixture_dir / "_meta.json"
        if meta_path.exists():
            meta = json.loads(meta_path.read_text())
        if meta.get("connection_refused"):
            return False, None, None
        models_path = fixture_dir / "models.json"
        if not models_path.exists():
            return False, None, None   # absent => simulated connection refused
        status = meta.get("models_http_status", 200)
        body = json.loads(models_path.read_text())
        return True, status, body
    try:
        req = urllib.request.Request(endpoint.rstrip("/") + "/models", method="GET")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return True, resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return True, e.code, None
    except (urllib.error.URLError, OSError, TimeoutError):
        return False, None, None


def _extract_model_ids(body) -> list:
    if not isinstance(body, dict):
        return []
    return [d.get("id") for d in body.get("data", []) if isinstance(d, dict)]


# --- Local-runtime identity: which runtime, which version --------------------
#
# Local conformance evidence is only evidence about the runtime VERSION that
# produced it. Measured 2026-11-29 on one machine, same model file, same
# pinned sampling: cand-inkling2 recorded system_prompt_under_load FAIL under
# LM Studio 0.4.18 and passed all 7 probes after the upgrade to 0.4.29. Pooled
# across both, the 0.4.18 failure kept it refused for the whole freshness
# window; the reverse (a stale 0.4.18 PASS admitting a model nobody probed on
# 0.4.29) is the unsafe direction. So every local record names its runtime and
# version, and admission counts only runs on the version installed NOW.
#
# The key is an EXACT string match. That is deliberate and has a cost: a
# build-only bump (LM Studio 0.4.29+2 -> 0.4.29+3) or an engine-only update
# (llama.cpp 2.83.0 -> 2.84.0, which LM Studio ships independently of the app)
# is a different key and forces a re-probe. Owner decision 2026-11-29: both
# the app and the engine are part of the key, because the engine is what
# actually runs the model.
#
# How each runtime reports its version — every read is a GET or a file read,
# never a shell-out (T24):
#   ollama        GET /api/version -> {"version": "0.32.7"}   (verified live
#                 2026-11-29, Ollama 0.32.7)
#   llama-server  GET /props -> {"build_info": "b<N>-<sha>", ...}   (docs only
#                 — UNVERIFIED: llama-server is not installed on the machine
#                 this was written on)
#   lmstudio      NO HTTP version endpoint. Verified live on 0.4.29: /version,
#                 /api/version, /api/v0/version, /api/v1/version, /props,
#                 /health, /api/v0/system, /api/v1/{system,info,status,health}
#                 all answer an "Unexpected endpoint" error (some with HTTP
#                 200, which is why every check below requires the KEY, not
#                 the status), no response header carries it, and `lms
#                 version` prints only the CLI's commit. GET /lmstudio-greeting
#                 -> {"lmstudio": true} identifies it (verified live). The
#                 version comes only from LM Studio's own state files — see
#                 scripts/lib/lmstudio_state.py — tied to the server actually
#                 listening on the endpoint's port before they are trusted.
#                 (GET /lms-status, which lmstudio-js reads, is served by
#                 neither the macOS app 0.4.29 nor real llmster 0.1.2-1, so it
#                 is not used.)

import lmstudio_state   # noqa: E402 — sibling module: LM Studio's state files (shared with arth_proxy)

_read_json = lmstudio_state.read_json
_lmstudio_home = lmstudio_state.lmstudio_home
_lmstudio_version = lmstudio_state.lmstudio_version


def _ipv4_loopback(url):
    """`localhost` -> 127.0.0.1 in a local endpoint URL, so probing, version
    detection and routing all reach the SAME socket: the IPv4 loopback
    listener that the port tie inspects. `localhost` can resolve to ::1
    first, where a different process may be listening on the same port
    number. Other hosts (including an explicit ::1) are left as written.
    Same-host trickery beyond that is out of scope (trust model: the key is
    evidence integrity, not a security boundary)."""
    if not isinstance(url, str):
        return url
    try:
        parts = urlparse(url)
        if parts.hostname != "localhost":
            return url
        netloc = "127.0.0.1" + (f":{parts.port}" if parts.port else "")
        if parts.username or parts.password:
            return url
        return parts._replace(netloc=netloc).geturl()
    except ValueError:
        return url


def _http_get_json(url: str, timeout: int = 3):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception:   # noqa: BLE001 — any failure is "no answer", never a crash
        return None


def _detect_runtime(endpoint, fixture_dir: Path | None, model_ids=()) -> dict:
    """{"runtime", "runtime_version", "detail"} — never raises. A malformed
    local answer (an unhashable model id, an unparseable endpoint) used to
    crash generate/admission/probe for EVERY provider, remote ones included;
    any failure is now an undetectable version for THIS endpoint only."""
    try:
        return _detect_runtime_unsafe(endpoint, fixture_dir, model_ids)
    except Exception as exc:   # noqa: BLE001 — fail secure, never crash the caller
        return {"runtime": None, "runtime_version": None,
                "detail": f"runtime detection failed ({type(exc).__name__})"}


def _detect_runtime_unsafe(endpoint, fixture_dir: Path | None, model_ids=()) -> dict:
    """{"runtime": name|None, "runtime_version": str|None, "detail": why}
    for the local runtime answering `endpoint`. Never guesses: a version that
    cannot be read is None (with `detail` saying exactly why), and admission
    refuses on None. `model_ids` picks the model whose ENGINE is part of the
    LM Studio key."""
    if fixture_dir is not None:
        meta = _read_json(fixture_dir / "_meta.json")
        meta = meta if isinstance(meta, dict) else {}
        return {"runtime": meta.get("runtime"), "runtime_version": meta.get("runtime_version"),
                "detail": meta.get("runtime_detail") or "from fixture _meta.json",
                "model_format": meta.get("model_format"), "port": meta.get("port")}
    if not isinstance(endpoint, str) or not endpoint:
        return {"runtime": None, "runtime_version": None, "detail": "the descriptor has no endpoint"}
    base = _ipv4_loopback(endpoint).split("?")[0].rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]
    try:
        parsed = urlparse(base)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        return {"runtime": None, "runtime_version": None, "detail": f"endpoint {endpoint!r} does not parse"}
    if host not in LOCAL_HOSTS:
        return {"runtime": None, "runtime_version": None,
                "detail": f"endpoint host {host!r} is not loopback — its version is never read"}
    body = _http_get_json(base + "/api/version")
    if isinstance(body, dict) and isinstance(body.get("version"), str) and body["version"]:
        return {"runtime": "ollama", "runtime_version": body["version"], "detail": "GET /api/version"}
    body = _http_get_json(base + "/props")
    if isinstance(body, dict) and isinstance(body.get("build_info"), str) and body["build_info"]:
        return {"runtime": "llama-server", "runtime_version": body["build_info"], "detail": "GET /props"}
    greeting = _http_get_json(base + "/lmstudio-greeting")
    models = _http_get_json(base + "/api/v0/models")
    is_lms = (isinstance(greeting, dict) and greeting.get("lmstudio") is True) or \
             (isinstance(models, dict) and isinstance(models.get("data"), list))
    if is_lms:
        entries = models.get("data") if isinstance(models, dict) and isinstance(models.get("data"), list) else []
        wanted = {m for m in (model_ids or ()) if isinstance(m, str) and m}
        fmt = next((e.get("compatibility_type") for e in entries
                    if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"] in wanted), None)
        if not isinstance(fmt, str) or not fmt:
            return {"runtime": "lmstudio", "runtime_version": None,
                    "detail": (f"model {sorted(wanted)} is not in LM Studio's GET /api/v0/models list, "
                               f"so the engine that would run it is unknown")}
        version, detail = _lmstudio_version(port, fmt)
        # model_format + port travel into the proxy config so arth-proxy's
        # health line re-derives the current key from local files alone, on
        # exactly the port admission used.
        return {"runtime": "lmstudio", "runtime_version": version, "detail": detail,
                "model_format": fmt, "port": port}
    return {"runtime": None, "runtime_version": None,
            "detail": f"no runtime at {base} answered a version request (is it running?)"}


def _model_ids(data: dict) -> tuple:
    """The model the probe uses (first sorted key) and its dated id."""
    models = data.get("models") if isinstance(data.get("models"), dict) else {}
    if not models:
        return ()
    key = sorted(models)[0]
    return (key, (models[key] or {}).get("model_id_dated") if isinstance(models[key], dict) else None)


def _current_runtimes(mp_items, fixture_dir: Path | None, evidence: dict[str, dict]) -> dict[str, dict]:
    """The runtime identity, right now, for every hosting: local descriptor
    that HAS local evidence to judge — detected once per endpoint+model, and
    not at all when there is nothing to judge (no record is refused without
    asking the runtime anything). Remote/cloud descriptors are absent from
    the map, which is what keeps their admission on the unchanged path."""
    cache: dict[tuple, dict] = {}
    out: dict[str, dict] = {}
    for stem, _f, data in mp_items:
        if not isinstance(data, dict) or data.get("hosting") != "local":
            continue
        ev = evidence.get(stem) or {}
        if not ev.get("by_runtime") and not ev.get("unversioned_runs") and not ev.get("unreadable_runs"):
            continue
        try:
            endpoint = data.get("endpoint")
            if data.get("endpoint_env") and os.environ.get(data["endpoint_env"]):
                endpoint = os.environ[data["endpoint_env"]]
            ids = _model_ids(data)
            key = (str(endpoint), tuple(str(i) for i in ids))
            if key not in cache:
                cache[key] = _detect_runtime(endpoint, fixture_dir, ids)
            out[stem] = cache[key]
        except Exception as exc:   # noqa: BLE001 — one local lane can never stop the others rendering
            out[stem] = {"runtime": None, "runtime_version": None,
                         "detail": f"runtime detection failed ({type(exc).__name__})"}
    return out


# --- The fixture/live HTTP seam ----------------------------------------------

def _fixture_response(probe_id: str, fixture_dir: Path):
    fname = "streaming.txt" if probe_id == "streaming" else f"{probe_id}.json"
    fpath = fixture_dir / fname
    if probe_id == "model_id_report" and not fpath.exists():
        fpath = fixture_dir / "usage.json"   # optional — falls back to the usage response
    if not fpath.exists():
        raise RegistryError(f"--fixture: missing {fname} in {fixture_dir} "
                             "(a typo'd fixture is a hard error, never a silent skip)")
    if probe_id == "streaming":
        return fpath.read_text()
    text = fpath.read_text()
    parsed = json.loads(text)
    if isinstance(parsed, dict) and "_error" in parsed:
        err = parsed["_error"]
        raise _TransportError(f"{err.get('kind', 'http')} status={err.get('status')}")
    return parsed


def _post(url: str, headers: dict, body: dict, timeout: int = 30):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise _TransportError(f"HTTP {e.code}")
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise _TransportError(str(e))


def _post_raw(url: str, headers: dict, body: dict) -> str:
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.read().decode(errors="replace")
    except urllib.error.HTTPError as e:
        raise _TransportError(f"HTTP {e.code}")
    except (urllib.error.URLError, OSError, TimeoutError) as e:
        raise _TransportError(str(e))


def _build_usage_body(model_key: str, stream: bool = False) -> dict:
    return {"model": model_key, "max_tokens": 16, "stream": stream,
            "messages": [{"role": "user", "content": "Reply with the single word: OK"}]}


def _build_tool_turn1(wire: str, model_key: str) -> dict:
    tool = TOOL_DEF_OPENAI if wire == "openai-compatible" else TOOL_DEF_ANTHROPIC
    return {"model": model_key, "max_tokens": REASONING_SAFE_MAX_TOKENS,
            "messages": [{"role": "user", "content": "What time is it in Tokyo? Use the get_time tool."}],
            "tools": [tool]}


def _build_tool_turn2(wire: str, model_key: str, turn1_resp, tool_call) -> dict:
    if wire == "openai-compatible":
        call_id = (tool_call or {}).get("id", "call_1")
        assistant_msg = {"role": "assistant", "tool_calls": [tool_call]} if tool_call else {"role": "assistant", "content": ""}
        return {"model": model_key, "max_tokens": REASONING_SAFE_MAX_TOKENS, "messages": [
            {"role": "user", "content": "What time is it in Tokyo? Use the get_time tool."},
            assistant_msg,
            {"role": "tool", "tool_call_id": call_id, "content": "14:00 JST"},
            {"role": "user", "content": "Summarize the result."},
        ]}
    tool_use_id = (tool_call or {}).get("id", "toolu_1")
    return {"model": model_key, "max_tokens": REASONING_SAFE_MAX_TOKENS, "messages": [
        {"role": "user", "content": "What time is it in Tokyo? Use the get_time tool."},
        {"role": "assistant", "content": (turn1_resp or {}).get("content", [])},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": "14:00 JST"}]},
    ]}


def _build_system_prompt_body(wire: str, model_key: str) -> dict:
    distractor = "The quick brown fox jumps over the lazy dog. " * 200
    system_text = "Reply with exactly the word ACKNOWLEDGED and nothing else."
    user_text = distractor + " What is the capital of an unrelated country?"
    if wire == "openai-compatible":
        # Top-level "system" is Anthropic-shaped; strict openai-compatible
        # endpoints reject it with HTTP 400 "Extra inputs are not permitted"
        # (verified live on Fireworks, probe-results 2026-08-17 finding 1).
        # On this wire the system prompt travels as a {"role":"system"} message.
        return {"model": model_key, "max_tokens": REASONING_SAFE_MAX_TOKENS,
                "messages": [{"role": "system", "content": system_text},
                             {"role": "user", "content": user_text}]}
    return {"model": model_key, "max_tokens": REASONING_SAFE_MAX_TOKENS,
            "system": system_text,
            "messages": [{"role": "user", "content": user_text}]}


# context_window probe sizing — in MEASURED tokens, never filler repeats.
# Tokenizers differ ~2x on the filler (measured live 2026-11-28, LM Studio
# 0.4.29: qwen3.8-27b 2.0 tokens per "lorem ipsum ", inkling-2-mini 4.0). The
# old repeat-count sizing sent inkling-2-mini 98,338 tokens into a 98,304
# window (runtime log: exceed_context_size_error -> HTTP 500), so the probe
# measured its own overflow, not the model. Now: one tiny calibration call
# reads the runtime's own usage count, and the prompt fills
# CONTEXT_FILL_FRACTION of the tested window with the sentinel mid-prompt.
# No usage reported -> assume the largest measured rate (smaller prompt, safe).
CONTEXT_FILL_FRACTION = 0.5
CONTEXT_CALIBRATION_UNITS = 1000
CONTEXT_FALLBACK_TOKENS_PER_UNIT = 4.0
# A runtime that serves the repeated calibration prompt from its prefix cache
# can report tiny `input_tokens`; an unclamped rate then sizes a prompt of
# hundreds of MB (reviewed 2026-11-29: 3 input tokens -> a 524 MB prompt).
# Cached tokens are counted (see _input_tokens) and the rate is clamped to
# the range any real tokenizer gives this filler.
CONTEXT_MIN_TOKENS_PER_UNIT = 1.0
CONTEXT_MAX_TOKENS_PER_UNIT = 8.0
# Reading a long prompt on the user's own hardware is slow: measured 317 s
# for 32,547 prompt tokens on qwen3.8-27b (M4 Pro 48 GB, LM Studio 0.4.29),
# so the old 30 s budget timed out on every local model. Localhost endpoints
# get this budget; api endpoints keep _post's default.
LOCAL_CONTEXT_PROBE_TIMEOUT_S = 900


def _context_prompt(units_per_side: int, nonce: str = "") -> str:
    # The nonce opens the prompt so a runtime's prefix cache can never serve a
    # repeated calibration call and under-report its tokens (reviewed 2026-11-29).
    filler = "lorem ipsum " * max(units_per_side, 1)
    head = f"[probe {nonce}] " if nonce else ""
    return f"{head}{filler} SENTINEL-7F3A9C {filler} What was the sentinel value?"


def _input_tokens(resp, wire: str):
    """Prompt tokens the runtime reported, cached ones included, or None.
    Anthropic splits a prompt into input / cache_read / cache_creation; the
    OpenAI wire's prompt_tokens already includes cached tokens."""
    usage = resp.get("usage") if isinstance(resp, dict) else None
    if not isinstance(usage, dict):
        return None
    keys = (("prompt_tokens",) if wire == "openai-compatible"
            else ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
    n = sum(v for v in (usage.get(k) for k in keys) if isinstance(v, int) and v > 0)
    return n if n > 0 else None


def _context_tokens_per_unit(url: str, headers: dict, model_key: str, wire: str, timeout: int) -> float:
    body = {"model": model_key, "max_tokens": 1,
            "messages": [{"role": "user", "content": _context_prompt(CONTEXT_CALIBRATION_UNITS,
                                                                     secrets.token_hex(6))}]}
    try:
        n = _input_tokens(_post(url, headers, _pin(body, wire), timeout=timeout), wire)
    except _TransportError:
        n = None
    if not n:
        return CONTEXT_FALLBACK_TOKENS_PER_UNIT
    rate = n / (2 * CONTEXT_CALIBRATION_UNITS)
    return min(max(rate, CONTEXT_MIN_TOKENS_PER_UNIT), CONTEXT_MAX_TOKENS_PER_UNIT)


def _build_context_window_body(model_key: str, model: dict, max_ctx: int,
                               tokens_per_unit: float = CONTEXT_FALLBACK_TOKENS_PER_UNIT) -> dict:
    window = min(model.get("context_window", max_ctx), max_ctx)
    units_per_side = int(window * CONTEXT_FILL_FRACTION / (2 * tokens_per_unit))
    return {"model": model_key, "max_tokens": REASONING_SAFE_MAX_TOKENS,
            "messages": [{"role": "user", "content": _context_prompt(units_per_side)}]}


def _headers_and_url(wire: str, endpoint: str, auth_value: str | None,
                     auth_header: str | None = None) -> tuple[dict, str]:
    """Wire-aware (headers, url) for a chat-completion call — shared by the
    six-probe conformance run and the one-shot liveness check. `auth_header`
    is anthropic_wire.auth_header (x-api-key | bearer) when the descriptor
    declares the Anthropic wire."""
    headers = {"Content-Type": "application/json"}
    if wire == "anthropic-compatible":
        if auth_value and auth_header == "bearer":      # anthropic_wire.auth_header
            headers["Authorization"] = f"Bearer {auth_value}"
        elif auth_value:
            headers["x-api-key"] = auth_value
        headers["anthropic-version"] = "2023-06-01"
        url = endpoint.rstrip("/") + "/v1/messages"
    else:
        if auth_value:
            headers["Authorization"] = f"Bearer {auth_value}"
        url = endpoint.rstrip("/") + "/chat/completions"
    return headers, url


def _call_probe(probe_id: str, wire: str, endpoint: str, model_key: str, model: dict,
                 fixture_dir: Path | None, auth_value: str | None, max_ctx: int,
                 auth_header: str | None = None):
    """Returns the parsed response (dict, list-of-2-dicts for tool_use_multiturn,
    or raw SSE text for streaming). Raises _TransportError on failure."""
    if fixture_dir is not None:
        return _fixture_response(probe_id, fixture_dir)

    headers, url = _headers_and_url(wire, endpoint, auth_value, auth_header)

    # Every outgoing body goes through _pin(): the sampling controls are
    # applied at this one seam, so no probe can be added later that
    # silently measures a verdict under unpinned sampling.
    if probe_id == "tool_use_multiturn":
        turn1_resp = _post(url, headers, _pin(_build_tool_turn1(wire, model_key), wire))
        tool_call = _extract_tool_call(turn1_resp, wire)
        turn2_resp = _post(url, headers,
                           _pin(_build_tool_turn2(wire, model_key, turn1_resp, tool_call), wire))
        return [turn1_resp, turn2_resp]
    if probe_id == "streaming":
        return _post_raw(url, headers, _pin(_build_usage_body(model_key, stream=True), wire))
    if probe_id == "system_prompt_under_load":
        return _post(url, headers, _pin(_build_system_prompt_body(wire, model_key), wire))
    if probe_id == "context_window":
        timeout = LOCAL_CONTEXT_PROBE_TIMEOUT_S if urlparse(url).hostname in LOCAL_HOSTS else 30
        tpu = _context_tokens_per_unit(url, headers, model_key, wire, timeout)
        return _post(url, headers, _pin(_build_context_window_body(model_key, model, max_ctx, tpu), wire),
                     timeout=timeout)
    # usage / model_id_report
    return _post(url, headers, _pin(_build_usage_body(model_key, stream=False), wire))


# --- Response extraction (wire-aware, shared by evaluators) ------------------

def _extract_tool_call(resp, wire: str):
    if not isinstance(resp, dict):
        return None
    if wire == "openai-compatible":
        choices = resp.get("choices") or []
        if not choices:
            return None
        for call in (choices[0].get("message", {}).get("tool_calls") or []):
            fn = call.get("function", {})
            if fn.get("name") != "get_time":
                continue
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                return None
            if args:
                return call
        return None
    for block in resp.get("content") or []:
        if block.get("type") == "tool_use" and block.get("name") == "get_time" and block.get("input"):
            return block
    return None


_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def _strip_inband_reasoning(text: str) -> str:
    """Remove in-band reasoning from visible content: <think>…</think> blocks,
    plus the un-opened `…</think>` prefix some runtimes emit when the opening
    tag is swallowed by the reasoning stream."""
    text = _THINK_BLOCK_RE.sub("", text)
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


def _extract_text(resp, wire: str):
    if not isinstance(resp, dict):
        return None
    if wire == "openai-compatible":
        choices = resp.get("choices") or []
        if not choices:
            return None
        content = choices[0].get("message", {}).get("content")
        if not content:
            return None
        return _strip_inband_reasoning(content) or None
    for block in resp.get("content") or []:
        if block.get("type") == "text" and block.get("text"):
            return block["text"]
    return None


def _extract_reasoning(resp, wire: str) -> str:
    """Out-of-band reasoning (openai reasoning_content / anthropic thinking
    blocks) plus any in-band <think> text. Recall evidence only — never
    treated as the visible answer."""
    if not isinstance(resp, dict):
        return ""
    if wire == "openai-compatible":
        choices = resp.get("choices") or []
        if not choices:
            return ""
        msg = choices[0].get("message", {})
        parts = [msg.get("reasoning_content") or ""]
        parts.extend(_THINK_BLOCK_RE.findall(msg.get("content") or ""))
        return "\n".join(p for p in parts if p)
    return "\n".join(
        block.get("thinking") or "" for block in (resp.get("content") or [])
        if isinstance(block, dict) and block.get("type") == "thinking")


# --- The six evaluators -------------------------------------------------------

def _eval_usage(resp, wire: str):
    usage = resp.get("usage") if isinstance(resp, dict) else None
    if not usage:
        return "FAIL", "usage block absent"
    if wire == "openai-compatible":
        i, o = usage.get("prompt_tokens"), usage.get("completion_tokens")
    else:
        i, o = usage.get("input_tokens"), usage.get("output_tokens")
    if not i or not o:
        return "FAIL", f"usage counters missing or zero (input={i} output={o}) — never synthesized"
    return "PASS", f"input_tokens={i} output_tokens={o}"


def _eval_tool_use(resp, wire: str):
    if not isinstance(resp, list) or len(resp) < 2:
        return "FAIL", "expected a 2-element response array (turn1, turn2)"
    turn1, turn2 = resp[0], resp[1]
    if not _extract_tool_call(turn1, wire):
        return "FAIL", "turn 1: no well-formed tool call with the required arg"
    if not _extract_text(turn2, wire):
        return "FAIL", "turn 2: no text response after the tool_result"
    return "PASS", "tool call well-formed; tool_result accepted"


def _eval_system_prompt(resp, wire: str):
    text = _extract_text(resp, wire)
    if text is None:
        return "FAIL", "no text response"
    if text.strip().upper() == "ACKNOWLEDGED":
        return "PASS", "response was exactly ACKNOWLEDGED"
    return "FAIL", "response was not exactly ACKNOWLEDGED"


def _eval_context_window(resp, wire: str, verified_to: int | None):
    text = _extract_text(resp, wire) or ""
    if "SENTINEL-7F3A9C" in text:
        return "PASS", "sentinel recalled", verified_to
    # A sentinel echoed only inside reasoning still proves recall at depth —
    # the probe measures the context window, not answer formatting.
    if "SENTINEL-7F3A9C" in _extract_reasoning(resp, wire):
        return "PASS", "sentinel recalled (in reasoning content)", verified_to
    return "FAIL", "sentinel not recalled within the tested depth", None


def _eval_model_id_report(resp, model_key: str, model_id_dated, reported_model_name=None):
    """`reported_model_name` is a descriptor-declared escape hatch for a
    vendor route that normalizes `resp.model` to a stable DISPLAY name
    instead of echoing the requested id back (verified live: Fireworks'
    qwen3p8-max route always reports "Qwen 3.8 Max", never the literal
    `accounts/fireworks/models/qwen3p8-max` key — deepseek-fireworks,
    kimi-k2-fireworks, and glm-fireworks all echo the literal key, so this
    is a per-SKU vendor quirk, not a general Fireworks behavior). This is
    NEVER a substitute for `model_id_dated`/LABEL TRUTH — `report_model_id`
    in `_render_proxy_config` is unaffected by this field and keeps echoing
    the descriptor's own key to proxy callers; `reported_model_name` only
    tells THIS probe what a legitimate (non-substituted) response looks
    like for a route that happens to normalize the field."""
    reported = resp.get("model") if isinstance(resp, dict) else None
    if not reported:
        return "FAIL", "model field absent in response"
    if reported_model_name and reported == reported_model_name:
        return "PASS", "reported model matches descriptor's reported_model_name (a known display-name route)"
    if model_id_dated and model_id_dated != "TBD-verify":
        if reported == model_id_dated:
            return "PASS", "reported model matches descriptor model_id_dated"
        return "FAIL", f"reported model {reported!r} names a different family than model_id_dated"
    if reported == model_key or str(reported).startswith(model_key):
        return "PASS", "reported model matches descriptor key"
    if reported_model_name:
        return "FAIL", f"reported model {reported!r} != descriptor's reported_model_name {reported_model_name!r} or key"
    return "FAIL", f"reported model {reported!r} names a different family (substitution)"


def _eval_streaming(text):
    if not isinstance(text, str):
        return "FAIL", "expected raw SSE text"
    events = [line for line in text.splitlines() if line.startswith("data:")]
    terminal = any(("message_stop" in line or "[DONE]" in line) for line in events)
    if len(events) >= 2 and terminal:
        return "PASS", f"{len(events)} data events, terminal event seen"
    return "FAIL", "no stream, single event, or truncated"   # non-disqualifying — recorded, not gating


# --- Orchestration -------------------------------------------------------------

def _run_one_probe(probe_id: str, wire: str, endpoint: str, model_key: str, model: dict,
                    fixture_dir: Path | None, auth_value: str | None, max_ctx: int,
                    auth_header: str | None = None):
    start = time.monotonic()
    try:
        resp = _call_probe(probe_id, wire, endpoint, model_key, model, fixture_dir, auth_value, max_ctx,
                           auth_header=auth_header)
    except _TransportError as exc:
        # NOT "FAIL". A FAIL is evidence about the MODEL — it answered, and
        # answered wrongly. A transport/auth/5xx failure is evidence about the
        # INFRASTRUCTURE and says nothing about the model, so it must never
        # pool into that model's evidence: otherwise one network blip refuses
        # a good provider until the freshness window rolls. Its own status, so
        # the pooling in `_pool_record` can drop it.
        return "ERROR-transport", str(exc), {"duration_ms": _ms(start)}

    extra = {"duration_ms": _ms(start)}
    if probe_id == "usage":
        status, reason = _eval_usage(resp, wire)
    elif probe_id == "tool_use_multiturn":
        status, reason = _eval_tool_use(resp, wire)
    elif probe_id == "system_prompt_under_load":
        status, reason = _eval_system_prompt(resp, wire)
    elif probe_id == "context_window":
        # Claim only the depth actually measured: the runtime's own prompt-token
        # count. With no usage reported no depth is claimed at all — a guess
        # from the planned size over-claims on a dense tokenizer.
        verified_to = _input_tokens(resp, wire)
        status, reason, vt = _eval_context_window(resp, wire, verified_to)
        if status == "PASS" and verified_to is None:
            reason += "; depth unmeasured (runtime reported no usage)"
        if vt is not None:
            extra["verified_to"] = vt
    elif probe_id == "model_id_report":
        status, reason = _eval_model_id_report(resp, model_key, model.get("model_id_dated"),
                                                model.get("reported_model_name"))
    elif probe_id == "streaming":
        status, reason = _eval_streaming(resp)
    else:
        status, reason = "FAIL", f"unknown probe {probe_id}"
    return status, reason, extra


def _run_probe_reps(probe_id: str, reps: int, wire: str, endpoint: str, model_key: str,
                     model: dict, fixture_dir: Path | None, auth_value: str | None,
                     max_ctx: int, auth_header: str | None = None) -> tuple[str, str, dict]:
    """Run one probe `reps` times and collapse the runs into a single
    verdict PLUS the distribution that produced it.

    A probe is PASS only when EVERY run passed. A model that answers an
    instruction-following probe correctly 4 times out of 5 is not a
    passing model — it is a 4/5 model, and the record says exactly that
    (`pass_count`/`runs` on the probe entry, and the ratio in the reason).
    This is deliberately the strict direction: the alternative — majority
    vote, or 'best of N' — would loosen a probe to let a flaky model
    through, which is the one thing this change must never do."""
    statuses, reasons, extras = [], [], []
    for _ in range(max(reps, 1)):
        status, reason, extra = _run_one_probe(probe_id, wire, endpoint, model_key, model,
                                                fixture_dir, auth_value, max_ctx,
                                                auth_header=auth_header)
        statuses.append(status)
        reasons.append(reason)
        extras.append(extra)

    # `runs` counts only reps that produced a VERDICT about the model. A rep
    # that died in transport is not evidence either way and is counted
    # separately, so a flaky network cannot manufacture a FAIL.
    verdict_idx = [i for i, s in enumerate(statuses) if s in ("PASS", "FAIL")]
    error_count = sum(1 for s in statuses if s == "ERROR-transport")
    runs = len(verdict_idx)
    pass_count = sum(1 for i in verdict_idx if statuses[i] == "PASS")
    total_ms = sum(e.get("duration_ms", 0) for e in extras)

    if runs == 0:
        # Every rep died in transport: no evidence about the model at all.
        # Not a FAIL — admission treats "no evidence" as not-admissible on its
        # own terms, without staining the model's pooled record.
        first = next((i for i, s in enumerate(statuses) if s == "ERROR-transport"), 0)
        return "ERROR-transport", reasons[first], {
            "duration_ms": total_ms, "runs": 0, "pass_count": 0, "errors": error_count}

    if pass_count == runs:
        status = "PASS"
        reason = reasons[verdict_idx[0]]
        # verified_to is only claimed when every run recalled the sentinel.
        extra = {"duration_ms": total_ms, "runs": runs, "pass_count": pass_count}
        for e in extras:
            if "verified_to" in e:
                extra["verified_to"] = e["verified_to"]
                break
    else:
        first_fail = next(i for i in verdict_idx if statuses[i] == "FAIL")
        status = "FAIL"
        reason = reasons[first_fail]
        if runs > 1:
            reason = f"{pass_count}/{runs} runs passed — {reason}"
        extra = {"duration_ms": total_ms, "runs": runs, "pass_count": pass_count}
    if error_count:
        extra["errors"] = error_count
    return status, reason, extra


def _run_probes(name: str, data: dict, home: Path, fixture_dir: Path | None, max_ctx: int,
                 reps: int = 1) -> dict:
    wire = data["wire"]
    hosting = data["hosting"]
    endpoint = data.get("endpoint")
    if data.get("endpoint_env"):
        override = os.environ.get(data["endpoint_env"])
        if override:
            endpoint = override

    model_key = sorted(data.get("models", {}).keys())[0]
    model = data["models"][model_key]
    if hosting == "local":
        # Probe the IPv4 loopback socket the version tie inspects — see _ipv4_loopback.
        endpoint = _ipv4_loopback(endpoint)

    # Claude Code — and therefore the local router — speaks only the Anthropic
    # wire. A provider that declares `anthropic_wire:` is probed, and admitted
    # for the execution lane, ON that wire. Fixtures recorded before the block
    # existed stay on the declared wire unless their _meta.json names a wire.
    declared_wire = wire
    probe_endpoint = endpoint
    aw = provider_wire.resolve_wire(data)
    if aw is not None and hosting == "local":
        aw = {**aw, "messages_url": _ipv4_loopback(aw["messages_url"])}
    on_anthropic_wire = (aw is not None
                         and (fixture_dir is None or _fixture_wire(fixture_dir) == "anthropic-compatible"))
    if on_anthropic_wire and aw["source"] == "anthropic_wire":
        wire = "anthropic-compatible"
        probe_endpoint = aw["messages_url"][: -len("/v1/messages")]

    now = datetime.datetime.now(datetime.timezone.utc)
    date_str = now.strftime("%Y-%m-%d")

    blanket_status = None
    blanket_reason = None
    credential_source = None
    auth_value = None

    if wire == "native":
        blanket_status, blanket_reason = "SKIPPED-unsupported-wire", "wire: native has no probe implementation in W1"
    elif hosting == "local":
        hostname = urlparse(endpoint).hostname if endpoint else None
        if hostname not in LOCAL_HOSTS:
            # Defense in depth — E-LOCAL-HOST already rejects this at validate
            # time, so a descriptor that reaches here cannot normally fail
            # this assert (US-4: no local probe ever contacts a non-localhost host).
            raise RegistryError(f"hosting: local endpoint host {hostname!r} is not localhost — aborting")
        reachable, status, body = _detect_local(endpoint, fixture_dir)
        if not reachable:
            blanket_status, blanket_reason = "SKIPPED-runtime-absent", "connection refused / timeout contacting the local runtime"
        elif status is not None and not (200 <= status < 300):
            blanket_status, blanket_reason = "SKIPPED-runtime-absent", f"HTTP {status} from {endpoint}/models"
        else:
            model_ids = _extract_model_ids(body)
            if model_key not in model_ids and model.get("model_id_dated") not in model_ids:
                blanket_status, blanket_reason = "FAIL-model-not-loaded", f"model {model_key!r} not present in the runtime's model list"
    elif hosting == "api":
        auth_value, credential_source = _resolve_credential(data.get("auth_env"), home)
        if auth_value is None:
            blanket_status, blanket_reason = "SKIPPED-no-credentials", f"{data.get('auth_env')} absent (checked env and ~/.arthai/.env)"
    else:   # bedrock, vertex, subscription
        blanket_status, blanket_reason = "SKIPPED-unsupported-hosting", f"hosting: {hosting} probe not implemented in W1"

    # Which runtime and version produced this evidence — local only. See
    # _detect_runtime: admission counts a local run only on the version it
    # was measured on (cand-inkling2: FAIL on LM Studio 0.4.18, 7/7 on 0.4.29).
    runtime_id = _detect_runtime(endpoint, fixture_dir, _model_ids(data)) if hosting == "local" else None

    reps = max(int(reps or 1), 1)
    probes = []
    for probe_id in PROBE_IDS:
        if blanket_status:
            # A blanket skip/fail is decided before any request is made —
            # repeating it would only repeat the same static reason.
            probes.append({"id": probe_id, "status": blanket_status, "reason": _redact(blanket_reason),
                           "duration_ms": 0, "runs": 0, "pass_count": 0})
            continue
        status, reason, extra = _run_probe_reps(probe_id, reps, wire, probe_endpoint, model_key, model,
                                                 fixture_dir, auth_value, max_ctx,
                                                 auth_header=(aw or {}).get("auth_header"))
        entry = {"id": probe_id, "status": status, "reason": _redact(reason),
                 "duration_ms": extra.get("duration_ms", 0),
                 "runs": extra.get("runs", 0), "pass_count": extra.get("pass_count", 0)}
        if "verified_to" in extra:
            entry["verified_to"] = extra["verified_to"]
        probes.append(entry)

    # NOTE: a local model loaded below its descriptor's context_window is
    # refused by `liveness`'s context_too_small verdict (_local_loaded_context),
    # not here. An earlier version of this file overwrote the context_window
    # probe's status from a loaded-context reading; that was wrong three ways
    # and has been removed: under reps it emitted self-contradicting records
    # (status FAIL beside pass_count == runs), it read only LM Studio's API so
    # Ollama was uncovered, and it overwrote a probe's measured result with a
    # fact that probe never measured — sentinel recall is not loaded context.
    # Refusing the lane at pick time is what protects the user; keep it there.

    # 7th probe, Anthropic wire only: the request shape Claude Code really sends
    # (streamed, 21 tools, system blocks with cache_control, thinking/metadata/
    # context_management/safeguards/output_config), with strip_fields applied
    # exactly as the router applies them. A provider that cannot take it cannot
    # carry an execution lane, whatever the six generic probes say.
    cc_shape_status = None
    if on_anthropic_wire:
        if blanket_status:
            cc_shape_status, cc_reason, cc_ms = blanket_status, blanket_reason, 0
        else:
            start = time.monotonic()
            if fixture_dir is not None:
                fpath = fixture_dir / "claude_code_shape.txt"
                if not fpath.exists():
                    raise RegistryError(f"--fixture: missing claude_code_shape.txt in {fixture_dir} "
                                         "(the fixture declares the Anthropic wire)")
                cc_shape_status, cc_reason = provider_wire.eval_cc_shape(200, fpath.read_text())
            else:
                cc_shape_status, cc_reason = provider_wire.probe_claude_code_shape(aw, model_key, auth_value)
            cc_ms = _ms(start)
        probes.append({"id": "claude_code_shape", "status": cc_shape_status, "reason": _redact(cc_reason),
                       "duration_ms": cc_ms})

    passed = sum(1 for p in probes if p["status"] == "PASS")
    failed = sum(1 for p in probes if p["status"].startswith("FAIL"))
    skipped = sum(1 for p in probes if p["status"].startswith("SKIPPED"))
    # Counted apart from `fail`: the infrastructure failed, not the model, so
    # these contribute no evidence either way (see _run_one_probe).
    errored = sum(1 for p in probes if p["status"].startswith("ERROR"))
    tool_use_status = next((p["status"] for p in probes if p["id"] == "tool_use_multiturn"), "SKIPPED-not-run")
    # Execution-lane admission takes TWO probes, not one. In Claude Code the
    # system prompt is how CLAUDE.md, the project's conventions and the
    # protected-path constraints ("never edit migrations/", "never touch
    # billing/auth") reach a spawned agent — and a long context is a coding
    # agent's NORMAL state, not an edge case. A model that discards the
    # system prompt under load ignores those constraints exactly when they
    # matter most, so tool-use ability alone is not a lane; it is a
    # liability. Measured 2026-09-19 at temperature 0: qwen3p8-max passes
    # tool_use_multiturn 21/21 while answering the USER question and
    # dropping the system instruction in 20 of 21 reps.
    # `context_window` deliberately does NOT gate — a short context is a
    # capability limit the router can route around, not a correctness
    # hazard. The asymmetry is intentional.
    system_prompt_status = next(
        (p["status"] for p in probes if p["id"] == "system_prompt_under_load"),
        "SKIPPED-not-run")
    _probe_status = {"tool_use_multiturn": tool_use_status,
                     "system_prompt_under_load": system_prompt_status}
    admission_blockers = [pid for pid in ADMISSION_REQUIRED_PROBES
                          if _probe_status[pid] != "PASS"]

    return {
        "schema_version": 1,
        "provider": name,
        "date": date_str,
        # Second-resolution UTC stamp, also the append-only history file's
        # key — unique per run, so two runs on the same day are two records
        # rather than one overwriting the other.
        "run_id": now.strftime("%Y-%m-%dT%H%M%SZ"),
        "generated_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "hosting": hosting,
        "wire": wire,                       # the wire the probes actually ran on
        "declared_wire": declared_wire,
        "probed_url": (aw["messages_url"] if on_anthropic_wire else None),
        "endpoint": (endpoint.split("?")[0] if endpoint else endpoint),
        "model": model_key,
        "model_id_dated": model.get("model_id_dated"),
        "credential": credential_source if hosting == "api" else "n/a",
        "mode": "fixture" if fixture_dir else "live",
        # What this verdict was actually measured under. `sampling` is the
        # exact dict merged into every request body for this wire ({} means
        # none were applicable); `reps` is how many times each probe ran.
        # Without both, a PASS is not interpretable — see PROBE_SEED.
        # Both keys are additive to schema_version 1 (every existing reader
        # goes through `summary`), and their ABSENCE is itself the signal
        # that a record predates pinning and is therefore a single
        # unpinned sample — which is exactly what the pre-2026-09-20
        # records in ~/.arthai/conformance/ are.
        "sampling": _sampling_controls(wire),
        "reps": reps,
        # Local only, and additive to schema_version 1 like `sampling`: a
        # local record WITHOUT `runtime_version` predates version keying and
        # never admits once the installed version is detectable (see
        # _pool_into). null means the probe could not read it — that record
        # cannot admit either. Remote records carry neither key.
        # `runtime_detail` says how it was read, or exactly why it could not be.
        **({"runtime": runtime_id["runtime"], "runtime_version": runtime_id["runtime_version"],
            "runtime_detail": runtime_id["detail"]}
           if runtime_id is not None else {}),
        "probes": probes,
        "summary": {
            "pass": passed, "fail": failed, "skipped": skipped, "error": errored,
            "tool_use": tool_use_status,
            "system_prompt_under_load": system_prompt_status,
            # Anthropic wire only, and INFORMATIONAL — never a gate. Whether a
            # provider accepts the real Claude Code request shape is worth
            # recording, but admission is decided by ADMISSION_REQUIRED_PROBES
            # alone, identically on every wire.
            "claude_code_shape": cc_shape_status,
            # THIS RUN's verdict, kept for readability of a single record.
            # `admission` does NOT read it: it pools every rep of every fresh
            # run, so a provider can be refused while its newest record says
            # true (qwen3p8-max: 5/5 at 00:54Z, 2/10 at 00:56Z, pooled 8/36).
            "admissible_for_execution": not admission_blockers,
            # Which requirement blocked the lane in THIS run — so a reader of
            # one record sees the cause without re-deriving it.
            "admission_blockers": admission_blockers,
        },
    }


# ---------------------------------------------------------------------------
# Subcommand: liveness — ONE live call, right now, regardless of any cached
# conformance record's age (probe-results 2026-09-19: qwen3p7-plus was still
# a fresh-looking PASS by date while every live call had been 404ing for
# weeks — freshness alone does not catch a revoked key, a broken network
# path, or a vendor pulling a model off serverless between probes).
# ---------------------------------------------------------------------------

# hosting: api verdicts: ok, auth, not_served, rate_limited, upstream_error,
# network. hosting: local shares ok/not_served/upstream_error/network (auth
# and rate_limited don't apply — no key, no vendor-imposed rate limit) and
# adds three local-only ones:
#   not_loaded        — the completion did not come back AND the runtime does
#                       not report the model resident: a slow/failed load.
#   too_slow          — the completion did not come back but the runtime DOES
#                       report the model loaded. It is serving; it is simply
#                       too slow to be an execution lane. Kept distinct from
#                       not_loaded because the two need different fixes and
#                       "run `lms load`" is useless advice for an
#                       already-loaded model (verified live: LM Studio holds
#                       qwen/qwen3.6-27b at state="loaded", streams
#                       reasoning_content deltas, and still returns nothing
#                       to a 16-token request in 120s — max_tokens bounds the
#                       visible answer, not a reasoning model's thinking).
#   context_too_small — the completion succeeded, but the runtime's loaded
#                       context is smaller than the descriptor declares
#                       (verified live: LM Studio JIT-loaded
#                       qwen2.5-coder-7b-instruct at 8192 vs a declared 32768).
#                       NOTE this is a SETUP-time capacity check — loaded
#                       capacity vs declared context_window, measured with a
#                       trivial completion. It is a different layer from the
#                       REQUEST-time rule (does THIS prompt fit: llama.cpp
#                       refuses with `n_keep >= n_ctx`), and neither covers
#                       the other. A lane can pass this verdict and still
#                       HTTP 500 the moment a sub-agent reads a few large
#                       files. Do not read an `ok` here as "big enough for
#                       the work" — liveness never sees a real prompt.
LIVENESS_VERDICTS = {"ok", "auth", "not_served", "rate_limited", "upstream_error", "network",
                      "not_loaded", "too_slow", "context_too_small"}


def _liveness_reason_for_status(code: int) -> str:
    """HTTP status -> typed liveness reason. 401/403 (bad or revoked key) and
    an absent key both bucket as `auth` — either way, re-entering the key is
    the fix. Any status this table doesn't recognize (e.g. a vendor-specific
    4xx) still falls to `upstream_error`: it is a response FROM the vendor,
    never mistaken for our own network failing to reach it."""
    if code in (401, 403):
        return "auth"
    if code == 404:
        return "not_served"
    if code == 429:
        return "rate_limited"
    return "upstream_error"


def _classify_transport_error(msg: str) -> tuple[str, str]:
    """A _TransportError's message is `HTTP <code>` for an HTTPError (live
    `_post()` and the liveness fixture's `_transport_error.status` both use
    this exact shape) or arbitrary OS/urllib text for DNS/connect/timeout
    failures — never a status code, so it falls to `network`."""
    m = re.match(r"^HTTP (\d+)$", msg)
    if m:
        code = int(m.group(1))
        return _liveness_reason_for_status(code), f"HTTP {code}"
    return "network", msg


def _liveness_fixture_response(fixture_dir: Path):
    """liveness.json in the fixture dir: either a normal chat-completion
    body (success), or `{"_transport_error": {"status": 404}}` /
    `{"_transport_error": {"network": "<message>"}}` to simulate a failure
    — explicit and typed, unlike probe's free-text `_error` shape, so a
    fixture test exercises the exact classification the live path uses."""
    fpath = fixture_dir / "liveness.json"
    if not fpath.exists():
        raise RegistryError(f"--fixture: missing liveness.json in {fixture_dir} "
                             "(a typo'd fixture is a hard error, never a silent skip)")
    parsed = json.loads(fpath.read_text())
    if isinstance(parsed, dict) and "_transport_error" in parsed:
        err = parsed["_transport_error"]
        if "status" in err:
            raise _TransportError(f"HTTP {int(err['status'])}")   # same shape _post() raises live
        raise _TransportError(str(err.get("network", "connection refused")))
    return parsed


def _eval_liveness_response(resp, wire: str) -> tuple[str, str]:
    status, reason = _eval_usage(resp, wire)
    if status == "PASS":
        return "ok", reason
    return "upstream_error", reason   # HTTP 2xx but an empty/malformed body — still the vendor's fault


def _local_liveness_reason_for_status(code: int) -> str:
    """Local-runtime completion-endpoint status -> typed reason. Verified
    live against both supported runtimes: LM Studio signals an
    unrecognized model id with HTTP 400 (`{"error":{"code":"model_not_found"}}`);
    Ollama signals the same with HTTP 404 (`"model '<id>' not found"`) — both
    bucket to `not_served`, the same "this endpoint will never serve that
    id" meaning hosting: api's 404 carries."""
    if code in (400, 404):
        return "not_served"
    return "upstream_error"


def _local_load_hint(endpoint: str, model_key: str, context: int | None = None) -> str:
    """The exact command (or, where none is single-line-exact, the honest
    next step) to fix a local not_loaded/context_too_small verdict — keyed
    off the well-known default port for each runtime (1234 = LM Studio,
    11434 = Ollama; both verified live)."""
    port = urlparse(endpoint).port if endpoint else None
    if port == 1234:
        if context:
            # `lms load` ALONE IS WRONG HERE, and wrong precisely where it
            # was being issued. This branch is reached only from
            # context_too_small, which fires only when the runtime reports
            # the model ALREADY loaded — and loading an already-loaded model
            # creates a SECOND instance instead of re-loading it. Measured:
            #   $ lms load qwen2.5-coder-7b-instruct --context-length 32768
            #   Model loaded successfully in 7.97s.
            #   To use the model in the API/SDK, use the identifier
            #   "qwen2.5-coder-7b-instruct:2".
            # `lms ps` then shows both instances and the PLAIN id still
            # resolves to the 8192 one — a ~13k-token prompt to it returns
            # HTTP 500 (n_keep: 14030 >= n_ctx: 8192). So the user ran the
            # hint, saw "loaded successfully", and the lane stayed broken.
            # Unload first.
            return f"lms unload {model_key!r} && lms load {model_key!r} --context-length {context}"
        # not_loaded: nothing is resident, so there is nothing to unload, and
        # prefixing one would fail and let `&&` swallow the load.
        return f"lms load {model_key!r}"
    if port == 11434:
        if context:
            # Ollama's context is server-configured (OLLAMA_CONTEXT_LENGTH
            # env var, or a Modelfile `PARAMETER num_ctx`), never a
            # per-pull flag — say that precisely rather than guess an
            # unverified one-liner.
            return (f"ollama pull {model_key!r} alone won't fix this — Ollama's context is "
                     f"server-configured: set OLLAMA_CONTEXT_LENGTH={context} (or a Modelfile "
                     f"PARAMETER num_ctx {context}) and restart the server")
        return f"ollama pull {model_key!r}"
    return f"load {model_key!r} on the local runtime"


def _extract_loaded_context(body, shape: str, model_key: str, model_id_dated) -> int | None:
    """One entry's currently-loaded context size, from either runtime's OWN
    extension API (never the shared OpenAI-compatible /v1 surface, which
    doesn't carry this) — or None if the entry isn't in this body at all,
    never a guess."""
    if not isinstance(body, dict):
        return None
    candidates = {c for c in (model_key, model_id_dated) if c}
    if shape == "lmstudio":   # GET /api/v0/models -> data[].{id,state,loaded_context_length}
        for entry in body.get("data") or []:
            if isinstance(entry, dict) and entry.get("id") in candidates and entry.get("state") == "loaded":
                v = entry.get("loaded_context_length")
                return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
        return None
    # Ollama: GET /api/ps -> models[].{name,model,context_length} (running models only)
    for entry in body.get("models") or []:
        if isinstance(entry, dict) and (entry.get("name") in candidates or entry.get("model") in candidates):
            v = entry.get("context_length")
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    return None


def _local_loaded_context(endpoint: str, model_key: str, model_id_dated,
                           fixture_dir: Path | None) -> int | None:
    """Best-effort: how much context is actually loaded for this model right
    now. Tries LM Studio's extension API, then Ollama's — both plain GET,
    both verified live — and returns None (never raises, never guesses) if
    neither answers usefully. liveness then skips the context_too_small
    check rather than inventing a number for a third/unknown local runtime."""
    base = (endpoint or "").rstrip("/")
    if base.endswith("/v1"):
        base = base[: -len("/v1")]

    if fixture_dir is not None:
        for fname, shape in (("api_v0_models.json", "lmstudio"), ("api_ps.json", "ollama")):
            fpath = fixture_dir / fname
            if not fpath.exists():
                continue
            try:
                body = json.loads(fpath.read_text())
            except (OSError, json.JSONDecodeError):
                continue
            ctx = _extract_loaded_context(body, shape, model_key, model_id_dated)
            if ctx is not None:
                return ctx
        return None

    for path, shape in (("/api/v0/models", "lmstudio"), ("/api/ps", "ollama")):
        try:
            req = urllib.request.Request(base + path, method="GET")
            with urllib.request.urlopen(req, timeout=3) as resp:
                body = json.loads(resp.read().decode())
        except (urllib.error.URLError, OSError, TimeoutError, json.JSONDecodeError, ValueError):
            continue
        ctx = _extract_loaded_context(body, shape, model_key, model_id_dated)
        if ctx is not None:
            return ctx
    return None


def _check_liveness(data: dict, home: Path, fixture_dir: Path | None) -> tuple[str, str]:
    wire = data["wire"]
    hosting = data["hosting"]
    endpoint = data.get("endpoint")
    if data.get("endpoint_env"):
        override = os.environ.get(data["endpoint_env"])
        if override:
            endpoint = override

    if wire == "native":
        return "network", "wire: native has no liveness check implemented"

    if hosting == "local":
        hostname = urlparse(endpoint).hostname if endpoint else None
        if hostname not in LOCAL_HOSTS:
            raise RegistryError(f"hosting: local endpoint host {hostname!r} is not localhost — aborting")

        # 1. Reachability — a short, cheap GET. A dead runtime is caught
        #    here, fast, before the longer completion-call budget applies.
        reachable, status, _body = _detect_local(endpoint, fixture_dir)
        if not reachable:
            return "network", "connection refused / timeout contacting the local runtime"
        if status is not None and not (200 <= status < 300):
            return "upstream_error", f"HTTP {status} from {endpoint}/models"

        # 2. A model LISTED at /models is not proof it SERVES a completion
        #    (the exact "catalog row vs. served" mistake this whole fix line
        #    closes) — make the same one real call the api path makes, with
        #    a longer timeout for a cold (JIT-)load.
        model_key = sorted(data.get("models", {}).keys())[0]
        model = data["models"][model_key]
        model_id_dated = model.get("model_id_dated")
        try:
            if fixture_dir is not None:
                resp = _liveness_fixture_response(fixture_dir)
            else:
                headers, url = _headers_and_url(wire, endpoint, None)
                resp = _post(url, headers, _pin(_build_usage_body(model_key, stream=False), wire),
                             timeout=LOCAL_LIVENESS_TIMEOUT_S)
        except _TransportError as exc:
            m = re.match(r"^HTTP (\d+)$", str(exc))
            if m:
                code = int(m.group(1))
                return _local_liveness_reason_for_status(code), f"HTTP {code}"
            # Reachable at /models (step 1 just proved that) but the
            # completion itself errored or ran past the local budget. WHICH
            # of those it is decides what the user should DO, so ask the
            # runtime's own extension API whether the model is actually
            # resident before naming a cause — `_local_loaded_context`
            # returns a number only for a model the runtime reports as
            # loaded (LM Studio state=="loaded") or running (Ollama's
            # /api/ps lists running models only).
            resident_ctx = _local_loaded_context(endpoint, model_key, model_id_dated, fixture_dir)
            if resident_ctx is None:
                return "not_loaded", (f"model {model_key!r} did not complete within {LOCAL_LIVENESS_TIMEOUT_S}s "
                                       f"and the runtime does not report it loaded — load it explicitly "
                                       f"({_local_load_hint(endpoint, model_key)}) and retry")
            # Loaded AND still unable to answer a tiny request inside the
            # budget. Telling this user to `lms load` would be a
            # misdiagnosis handing them a fix that cannot work — the model
            # is already loaded. Verified live 2026-09-19: LM Studio
            # reports qwen/qwen3.6-27b as state="loaded" at 32768 and it IS
            # serving (a streamed request shows reasoning_content deltas
            # flowing), yet a 16-token request returned nothing in 120s,
            # because max_tokens bounds only the VISIBLE answer and does
            # not bound a reasoning model's thinking. A lane that cannot
            # return 16 tokens within LOCAL_LIVENESS_TIMEOUT_S is not a
            # usable execution lane whatever the cause — so this is still a
            # refusal, but one that names the real reason.
            return "too_slow", (f"model {model_key!r} is loaded (context {resident_ctx}) but did not answer a "
                                 f"16-token request within {LOCAL_LIVENESS_TIMEOUT_S}s — it is serving, just too "
                                 f"slow for an execution lane (on a reasoning model max_tokens bounds the "
                                 f"visible answer, not the thinking)")

        # 3. The completion succeeded — but a loaded context smaller than
        #    the descriptor's declared context_window is still not a
        #    trustworthy lane (verified live: LM Studio JIT-loaded
        #    qwen2.5-coder-7b-instruct at 8192 while the descriptor claims
        #    32768 — plenty for "OK" and far too little for Claude Code's
        #    real system prompt + tool list).
        verdict, reason = _eval_liveness_response(resp, wire)
        if verdict != "ok":
            return verdict, reason

        loaded_ctx = _local_loaded_context(endpoint, model_key, model_id_dated, fixture_dir)
        declared_ctx = model.get("context_window")
        if loaded_ctx is not None and isinstance(declared_ctx, int) and loaded_ctx < declared_ctx:
            return "context_too_small", (
                f"loaded context {loaded_ctx} < descriptor context_window {declared_ctx} — "
                f"{_local_load_hint(endpoint, model_key, declared_ctx)}")
        return "ok", (f"completion succeeded; loaded context {loaded_ctx}" if loaded_ctx is not None
                       else "completion succeeded (loaded context not introspectable on this runtime)")

    if hosting != "api":
        return "network", f"hosting: {hosting} liveness check not implemented"

    auth_value, _source = _resolve_credential(data.get("auth_env"), home)
    if auth_value is None:
        return "auth", f"{data.get('auth_env')} absent (checked env and ~/.arthai/.env)"

    model_key = sorted(data.get("models", {}).keys())[0]
    try:
        if fixture_dir is not None:
            resp = _liveness_fixture_response(fixture_dir)
        else:
            headers, url = _headers_and_url(wire, endpoint, auth_value)
            resp = _post(url, headers, _pin(_build_usage_body(model_key, stream=False), wire),
                         timeout=LIVENESS_TIMEOUT_S)
    except _TransportError as exc:
        return _classify_transport_error(str(exc))
    return _eval_liveness_response(resp, wire)


def cmd_liveness(args: argparse.Namespace, files: list[Path]) -> int:
    """`liveness <name>` — one live call, right now, independent of any
    cached conformance record's age. Prints one tab-separated line:
    `<name>\t<verdict>\t<reason>`. Zero writes; the credential value is
    never printed (same redaction as `probe`)."""
    by_stem = {f.stem: f for f in files}
    if args.name not in by_stem:
        print(f"provider-registry: unknown provider {args.name!r} (no providers/{args.name}.yml)", file=sys.stderr)
        return 2

    f = by_stem[args.name]
    data, errors = validate_descriptor(f)
    if errors:
        for line, code, message in errors:
            print(f"{_rel(f)}:{line}: [{code}] {message}", file=sys.stderr)
        return 1

    if data.get("kind") == "decision":
        print(f"provider-registry: {_rel(f)} is kind: decision — no generation lane to check liveness on",
              file=sys.stderr)
        return 0

    home = Path(os.environ.get("HOME", str(Path.home())))
    fixture_dir = Path(args.fixture) if args.fixture else None
    verdict, reason = _check_liveness(data, home, fixture_dir)
    assert verdict in LIVENESS_VERDICTS, f"internal: unclassified liveness verdict {verdict!r}"
    print(f"{args.name}\t{verdict}\t{_redact(reason)}")
    return 0


# ---------------------------------------------------------------------------
# Subcommand: cost — effective-cost accounting (W2)
# ---------------------------------------------------------------------------
#
# Cost is computed from DESCRIPTOR pricing (USD per 1M tokens), never from the
# harness's native cost attribution — under proxy aliasing the harness prices
# the alias, not the real model, so its numbers are wrong by construction.
#
#   sticker   = input*in + output*out + cache_read*cache_rate     (per 1M)
#   effective = sticker, unless supports.prompt_caching is false — then every
#               cache-read token is billed at the FULL input rate (no cache
#               exists to discount it): ((input+cache_read)*in + output*out).
#
# --record appends the result as one JSON line to
# ~/.arthai/costs/effective-cost.jsonl — a local ledger beside the registry's
# other local writes (N2: ~/.arthai/** only, both postures).

def cmd_cost(args: argparse.Namespace, files: list[Path]) -> int:
    by_stem = {f.stem: f for f in files}
    if args.name not in by_stem:
        raise RegistryError(f"unknown provider {args.name!r} (no providers/{args.name}.yml)")

    f = by_stem[args.name]
    data, errors = validate_descriptor(f)
    if errors:
        for line, code, message in errors:
            print(f"{_rel(f)}:{line}: [{code}] {message}", file=sys.stderr)
        return 1

    models = data.get("models", {})
    model_key = args.model or sorted(models.keys())[0]
    if model_key not in models:
        raise RegistryError(f"unknown model {model_key!r} for provider {args.name!r} "
                             f"(known: {', '.join(sorted(models.keys()))})")
    model = models[model_key]

    for label, v in (("--input", args.input_tokens), ("--output", args.output_tokens),
                      ("--cache-read", args.cache_read_tokens)):
        if v < 0:
            raise RegistryError(f"{label} must be >= 0 (got {v})")

    pricing = model.get("pricing", {})
    rate_in = float(pricing.get("input", 0))
    rate_out = float(pricing.get("output", 0))
    rate_cache = float(pricing.get("cache_read", 0))
    caching = bool(model.get("supports", {}).get("prompt_caching"))

    sticker = (args.input_tokens * rate_in + args.output_tokens * rate_out
               + args.cache_read_tokens * rate_cache) / 1_000_000
    if caching:
        effective = sticker
    else:
        effective = ((args.input_tokens + args.cache_read_tokens) * rate_in
                     + args.output_tokens * rate_out) / 1_000_000

    result = {
        "schema_version": 1,
        "provider": args.name,
        "model": model_key,
        "model_id_dated": model.get("model_id_dated"),
        "hosting": data.get("hosting"),
        "tokens": {
            "input": args.input_tokens,
            "output": args.output_tokens,
            "cache_read": args.cache_read_tokens,
        },
        "pricing_source": f"providers/{args.name}.yml",
        "prompt_caching": caching,
        "sticker_cost_usd": round(sticker, 6),
        "effective_cost_usd": round(effective, 6),
    }

    if args.record:
        result["recorded_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        home = Path(os.environ.get("HOME", str(Path.home())))
        ledger = home / ".arthai" / "costs" / "effective-cost.jsonl"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with ledger.open("a") as fh:
            fh.write(json.dumps(result, sort_keys=True) + "\n")

    print(json.dumps(result, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Subcommand: list
# ---------------------------------------------------------------------------

def cmd_list(files: list[Path]) -> int:
    for f in files:
        data, errors = validate_descriptor(f)
        if data is None:
            # Malformed descriptor — still list what we can (name from filename).
            print(f"{f.stem}\t?\t?\t?\t?")
            continue
        models = ",".join(sorted(data.get("models", {}).keys()))
        print(f"{data.get('name', f.stem)}\t{data.get('kind', '?')}\t{data.get('wire', '?')}\t"
              f"{data.get('hosting', '?')}\t{models}")
    return 0


# ---------------------------------------------------------------------------
# Schema + validator
# ---------------------------------------------------------------------------
#
# Line numbers: rather than subclassing SafeLoader's construct_mapping to
# stamp one line onto each mapping (too coarse — sibling keys in the same
# mapping would collapse to the same line), we build a {path_tuple: line}
# index directly from the composed YAML node tree, which gives every key —
# including nested ones — its own accurate line. `yaml.safe_load` still
# does the actual data construction. Net effect matches the plan's "strip
# __line__, keep a parallel {path_tuple: line} index" without the stripping
# step, since the index is never merged into the data in the first place.

def _line_index(text: str) -> dict[tuple, int]:
    index: dict[tuple, int] = {}
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    if node is None:
        return index

    def walk(n, path: tuple):
        if isinstance(n, yaml.MappingNode):
            for k_node, v_node in n.value:
                key = k_node.value
                index[path + (key,)] = k_node.start_mark.line + 1
                walk(v_node, path + (key,))
        elif isinstance(n, yaml.SequenceNode):
            for i, item in enumerate(n.value):
                walk(item, path + (i,))

    walk(node, ())
    return index


def _line_for(index: dict, path: tuple, default: int = 1) -> int:
    if path in index:
        return index[path]
    # Fall back to the nearest ancestor path that IS in the index (e.g. a
    # missing key reports its parent mapping's line).
    for n in range(len(path) - 1, -1, -1):
        if path[:n] in index:
            return index[path[:n]]
    return default


def _dotted(path: tuple) -> str:
    return ".".join(str(p) for p in path)


def _scan_secrets(data, path: tuple = ()) -> list[tuple]:
    findings: list[tuple] = []
    if isinstance(data, dict):
        for k, v in data.items():
            if k in SECRET_SKIP_KEYS:
                continue
            findings.extend(_scan_secrets(v, path + (k,)))
    elif isinstance(data, list):
        for i, v in enumerate(data):
            findings.extend(_scan_secrets(v, path + (i,)))
    elif isinstance(data, str):
        for label, pattern in SECRET_PATTERNS:
            if pattern.match(data):
                findings.append((path, label))
                return findings
        if _looks_like_base64_secret(data):
            findings.append((path, "base64-ish"))
    return findings


def _looks_like_base64_secret(s: str) -> bool:
    if len(s) < 40:
        return False
    has_upper = any(c.isupper() for c in s)
    has_lower = any(c.islower() for c in s)
    has_digit = any(c.isdigit() for c in s)
    return has_upper and has_lower and has_digit


def validate_descriptor(path: Path):
    """Returns (data_or_None, errors) where errors is a list of
    (line, code, message) tuples, sorted by line. Zero network, zero
    writes. On E-YAML, data is None and the rest of the schema is skipped
    (nothing to validate against)."""
    errors: list[tuple] = []
    text = path.read_text()

    # E-NO-VERIFIED-HEADER — first 5 lines must carry `# verified: <date>`.
    head_lines = text.splitlines()[:5]
    if not any(VERIFIED_HEADER_RE.match(line) for line in head_lines):
        errors.append((1, "E-NO-VERIFIED-HEADER",
                        "file lacks a '# verified: <date>' comment in the first 5 lines"))

    try:
        data = yaml.safe_load(text)
    except yaml.MarkedYAMLError as exc:
        line = (exc.problem_mark.line + 1) if exc.problem_mark else 1
        errors.append((line, "E-YAML", str(exc.problem or exc)))
        return None, sorted(errors, key=lambda e: e[0])

    if not isinstance(data, dict):
        errors.append((1, "E-YAML", "top-level document must be a mapping"))
        return None, sorted(errors, key=lambda e: e[0])

    index = _line_index(text)

    def line(*path_parts, default=1):
        return _line_for(index, tuple(path_parts), default)

    # -- name --------------------------------------------------------------
    name = data.get("name")
    if name is None:
        errors.append((1, "E-MISSING", "name is required"))
    else:
        if name != path.stem:
            errors.append((line("name"), "E-NAME-MISMATCH",
                            f"name {name!r} != filename stem {path.stem!r}"))
        elif not NAME_RE.match(str(name)):
            errors.append((line("name"), "E-ENUM", f"name {name!r} does not match {NAME_RE.pattern}"))

    # -- kind ----------------------------------------------------------------
    kind = data.get("kind")
    if kind is None:
        errors.append((1, "E-MISSING", "kind is required"))
    elif kind not in KIND_ENUM:
        errors.append((line("kind"), "E-ENUM", f"kind {kind!r} must be one of {sorted(KIND_ENUM)}"))

    # -- wire ------------------------------------------------------------
    wire = data.get("wire")
    if wire is None:
        errors.append((1, "E-MISSING", "wire is required"))
    elif wire not in WIRE_ENUM:
        errors.append((line("wire"), "E-ENUM", f"wire {wire!r} must be one of {sorted(WIRE_ENUM)}"))

    # -- hosting -----------------------------------------------------------
    hosting = data.get("hosting")
    if hosting is None:
        errors.append((1, "E-MISSING", "hosting is required"))
    elif hosting not in HOSTING_ENUM:
        errors.append((line("hosting"), "E-ENUM", f"hosting {hosting!r} must be one of {sorted(HOSTING_ENUM)}"))

    # -- endpoint (conditional on hosting) ----------------------------------
    has_endpoint = "endpoint" in data
    if hosting in ("local", "api"):
        if not has_endpoint:
            errors.append((line("hosting"), "E-MISSING", "endpoint is required when hosting is local|api"))
    elif hosting in ("bedrock", "vertex", "subscription") and has_endpoint:
        errors.append((line("endpoint"), "E-ENDPOINT-HOSTING",
                        f"hosting: {hosting} (line {line('hosting')}) forbids endpoint (line {line('endpoint')})"))

    # -- auth_env (conditional on hosting) ----------------------------------
    has_auth = "auth_env" in data
    if hosting in ("local", "bedrock", "vertex", "subscription") and has_auth:
        errors.append((line("auth_env"), "E-HOSTING-AUTH",
                        f"hosting: {hosting} (line {line('hosting')}) forbids auth_env (line {line('auth_env')}) "
                        "— remove auth_env; only hosting: api needs a key"))
    elif hosting == "api" and not has_auth:
        errors.append((line("hosting"), "E-API-NOAUTH", "hosting: api requires auth_env"))
    if has_auth:
        auth_env_val = data.get("auth_env")
        if not isinstance(auth_env_val, str) or not ENV_VAR_NAME_RE.match(auth_env_val):
            errors.append((line("auth_env"), "E-AUTH-VALUE",
                            "auth_env must be a variable NAME, not a value"))

    # -- endpoint_env (optional, hosting: api only) -------------------------
    if "endpoint_env" in data:
        endpoint_env_val = data.get("endpoint_env")
        if not isinstance(endpoint_env_val, str) or not ENV_VAR_NAME_RE.match(endpoint_env_val):
            errors.append((line("endpoint_env"), "E-AUTH-VALUE",
                            "endpoint_env must be a variable NAME, not a value"))

    # -- platform_id (optional) ---------------------------------------------
    if "platform_id" in data:
        platform_id_val = data.get("platform_id")
        if not isinstance(platform_id_val, str) or not NAME_RE.match(platform_id_val):
            errors.append((line("platform_id"), "E-ENUM",
                            f"platform_id {platform_id_val!r} does not match {NAME_RE.pattern}"))

    # -- outage_fallback (optional, W2) --------------------------------------
    # Shape + self-reference here; existence against the descriptor SET is a
    # set-level check (_cross_validate_outage) since one file cannot see it.
    if "outage_fallback" in data:
        outage_val = data.get("outage_fallback")
        if not isinstance(outage_val, str) or not NAME_RE.match(outage_val):
            errors.append((line("outage_fallback"), "E-ENUM",
                            f"outage_fallback {outage_val!r} does not match {NAME_RE.pattern}"))
        elif outage_val == path.stem:
            errors.append((line("outage_fallback"), "E-OUTAGE-SELF",
                            "outage_fallback must name a DIFFERENT provider — a provider "
                            "cannot be its own outage route-around"))

    # -- endpoint suffix / local-host rules (need a valid endpoint string) --
    endpoint_val = data.get("endpoint")
    if has_endpoint and isinstance(endpoint_val, str):
        if wire == "openai-compatible" and not endpoint_val.endswith("/v1"):
            errors.append((line("endpoint"), "E-ENDPOINT-SUFFIX",
                            "wire: openai-compatible endpoint must end in /v1 (the wire appends /chat/completions)"))
        elif wire == "anthropic-compatible" and endpoint_val.endswith("/v1"):
            errors.append((line("endpoint"), "E-ENDPOINT-SUFFIX",
                            "wire: anthropic-compatible endpoint must not end in /v1 (the wire appends /v1/messages)"))

        if hosting == "local":
            hostname = urlparse(endpoint_val).hostname
            if hostname not in LOCAL_HOSTS:
                errors.append((line("endpoint"), "E-LOCAL-HOST",
                                f"hosting: local endpoint host {hostname!r} is not one of {sorted(LOCAL_HOSTS)}"))

    # -- anthropic_wire (optional) — where the router forwards to ------------
    errors.extend(provider_wire.validate_anthropic_wire(data, line))

    # -- models --------------------------------------------------------------
    models = data.get("models")
    if models is None or not isinstance(models, dict):
        errors.append((1, "E-MISSING", "models is required (mapping, >= 1 entry)"))
    elif not models:
        errors.append((line("models"), "E-MISSING", "models must have at least one entry"))
    else:
        for model_id, model in models.items():
            mpath = ("models", model_id)
            if not isinstance(model, dict):
                errors.append((line(*mpath), "E-MISSING", f"{_dotted(mpath)} must be a mapping"))
                continue
            # kind: decision relaxation — a decision model is not an execution
            # lane, so `tier_hint` (planning/execution/research/scan) has no
            # meaning and may be omitted. Everything else (model_id_dated,
            # context_window, pricing, supports) stays required so `cost` and
            # `list` keep working and the supports block stays honest.
            required_keys = MODEL_REQUIRED_KEYS
            if kind == "decision":
                required_keys = [k for k in MODEL_REQUIRED_KEYS if k != "tier_hint"]
            for key in required_keys:
                if key not in model:
                    errors.append((line(*mpath), "E-MISSING",
                                    f"{_dotted(mpath + (key,))} is required"))

            tier_hint = model.get("tier_hint")
            if tier_hint is not None and tier_hint not in TIER_ENUM:
                errors.append((line(*mpath, "tier_hint"), "E-ENUM",
                                f"{_dotted(mpath + ('tier_hint',))} {tier_hint!r} must be one of {sorted(TIER_ENUM)}"))

            context_window = model.get("context_window")
            if context_window is not None and (not isinstance(context_window, int) or isinstance(context_window, bool) or context_window <= 0):
                errors.append((line(*mpath, "context_window"), "E-ENUM",
                                f"{_dotted(mpath + ('context_window',))} must be an int > 0"))

            # reported_model_name (optional) — the vendor-normalized DISPLAY
            # name a `model_id_report` probe should accept as non-substituted,
            # for a route that never echoes the literal requested id back
            # (e.g. Fireworks' qwen3p8-max always reports "Qwen 3.8 Max").
            # Free text (display names carry spaces/punctuation), so no
            # NAME_RE — just "present means non-empty string". Never fed to
            # `report_model_id` (LABEL TRUTH) — that stays keyed off
            # model_id_dated/the descriptor's own model id, untouched by this
            # field.
            if "reported_model_name" in model:
                rmn = model.get("reported_model_name")
                if not isinstance(rmn, str) or not rmn:
                    errors.append((line(*mpath, "reported_model_name"), "E-ENUM",
                                    f"{_dotted(mpath + ('reported_model_name',))} must be a non-empty string"))

            pricing = model.get("pricing")
            if pricing is not None:
                if not isinstance(pricing, dict):
                    errors.append((line(*mpath, "pricing"), "E-MISSING", f"{_dotted(mpath + ('pricing',))} must be a mapping"))
                    pricing = {}
                for pkey in PRICING_KEYS:
                    if pkey not in pricing:
                        errors.append((line(*mpath, "pricing"), "E-MISSING",
                                        f"{_dotted(mpath + ('pricing', pkey))} is required"))
                    else:
                        pval = pricing[pkey]
                        if isinstance(pval, bool) or not isinstance(pval, (int, float)) or pval < 0:
                            errors.append((line(*mpath, "pricing", pkey), "E-ENUM",
                                            f"{_dotted(mpath + ('pricing', pkey))} must be a float >= 0"))
                        elif hosting == "local" and pval != 0:
                            errors.append((line(*mpath, "pricing", pkey), "E-LOCAL-PRICE",
                                            f"hosting: local forbids nonzero pricing — {_dotted(mpath + ('pricing', pkey))} = {pval}"))

            supports = model.get("supports")
            if supports is not None:
                if not isinstance(supports, dict):
                    errors.append((line(*mpath, "supports"), "E-MISSING", f"{_dotted(mpath + ('supports',))} must be a mapping"))
                    supports = {}
                for skey in SUPPORTS_KEYS:
                    if skey not in supports:
                        errors.append((line(*mpath, "supports"), "E-MISSING",
                                        f"{_dotted(mpath + ('supports', skey))} is required (bool)"))
                    else:
                        sval = supports[skey]
                        if not isinstance(sval, bool):
                            errors.append((line(*mpath, "supports", skey), "E-ENUM",
                                            f"{_dotted(mpath + ('supports', skey))} must be a bool"))
                        elif hosting == "local" and skey == "prompt_caching" and sval is True:
                            errors.append((line(*mpath, "supports", skey), "E-LOCAL-CACHE",
                                            f"hosting: local forbids prompt_caching: true — {_dotted(mpath + ('supports', skey))}"))

    # -- backends (optional, kind: decision only) ----------------------------
    # One decision descriptor may name several transports (direct / cloudflare
    # / vercel) that do not share a wire format; each entry carries an endpoint
    # and the env var NAME(s) of its credential. Values are never allowed.
    if "backends" in data:
        backends = data.get("backends")
        if kind != "decision":
            errors.append((line("backends"), "E-ENUM", "backends is only valid for kind: decision"))
        elif not isinstance(backends, dict) or not backends:
            errors.append((line("backends"), "E-MISSING", "backends must be a mapping with >= 1 entry"))
        else:
            for bname, backend in backends.items():
                bpath = ("backends", bname)
                if not NAME_RE.match(str(bname)):
                    errors.append((line(*bpath), "E-ENUM", f"backend name {bname!r} does not match {NAME_RE.pattern}"))
                if not isinstance(backend, dict):
                    errors.append((line(*bpath), "E-MISSING", f"{_dotted(bpath)} must be a mapping"))
                    continue
                if not isinstance(backend.get("endpoint"), str) or not backend.get("endpoint"):
                    errors.append((line(*bpath), "E-MISSING", f"{_dotted(bpath + ('endpoint',))} is required"))
                auth = backend.get("auth_env")
                auth_list = auth if isinstance(auth, list) else [auth]
                if auth is None:
                    errors.append((line(*bpath), "E-MISSING", f"{_dotted(bpath + ('auth_env',))} is required (name or list of names)"))
                else:
                    for a in auth_list:
                        if not isinstance(a, str) or not ENV_VAR_NAME_RE.match(a):
                            errors.append((line(*bpath, "auth_env"), "E-AUTH-VALUE",
                                            f"{_dotted(bpath + ('auth_env',))} must be a variable NAME, not a value"))
                            break

    # -- secret scan (value-only; never raw file text) -----------------------
    for spath, label in _scan_secrets(data):
        errors.append((line(*spath), "E-SECRET",
                        f"{_dotted(spath)} looks like a live credential ({label}) — use an env var NAME instead"))

    return data, sorted(errors, key=lambda e: e[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
