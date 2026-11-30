#!/usr/bin/env python3
"""routing_feedback.py — W4 routing feedback: eval aggregates → PROPOSED
model-policy.override.yml diff → explicit human apply (build-plan.md §3-W4;
provider-registry-and-routing-feedback.md §6).

Invoked ONLY via scripts/routing-feedback.sh (the bash wrapper). Never
imported or invoked from hooks/, install.sh, compiler.sh, or skills/_lib
(N5) — enforced by tests/suites/mechanical/66.

Subcommands:

  propose — read tests/eval/runs.jsonl cell records, aggregate per
            (task-family × dated model) — family/lane from the task spec
            metadata, dated model from model_reported (label truth) — and:
              * write the (family × model) aggregates in the router
                history-signal shape to ~/.arthai/eval/router-history.json
                (the file ARTH_ROUTER_HISTORY_SOURCE=file|http can be
                pointed at / serve — only relevant if the user runs
                arth-router; nothing here sets any env var)
              * emit a PROPOSED unified diff of model-policy.override.yml
                to ~/.arthai/proposals/ (same central-propose pattern as
                provider_registry) with a why[] citation — one readable
                sentence per proposed change — plus the exact proposed
                content and an evidence sidecar
              * print a verdict-first report (results-readability standard,
                issue #520)
            NEVER applies anything. Priors influence config a human
            approves, never live policy (§6).

  apply   — the explicit human step: show the diff, require interactive
            confirmation (or --yes for tests/automation), refuse when the
            proposal is stale or posture is central (seat proposes → admin
            approves — the proposal file is the deliverable), write the
            target, validate the result against the model-policy.yml
            schema (restoring the previous content on validation failure),
            and record the applied proposal + evidence in the local ledger
            ~/.arthai/routing/applied.jsonl.

Safety rails (§6, hard):
  * Protected paths are never re-routed — a family whose tasks declare a
    protected touch surface is excluded from proposals with a stated reason.
  * Abstain-when-thin — below --min-cells graded cells (default 5) for a
    family×model, no proposal is emitted and the report says
    "insufficient evidence" rather than guessing.
  * Cheat-marker cells (any cell with cheat markers) are excluded from
    pass-rate aggregates, with the exclusion counted and stated.
  * Quality is a gate, never traded against cost: a candidate is proposed
    only when its pass rate is at least the claude baseline's on the same
    family AND it is cheaper per passing task. The 5% regression
    disqualifier applies (no-ratchet: a prior never relaxes a gate).
  * Claude always plans — planning-lane families are never proposed away.
  * Model drift: aggregation keys on model_reported (the provider-echoed
    dated id, label truth) — a changed id is a new arm with reset priors.
    Cells whose model_reported is unknown are never proposal evidence.

No LLM anywhere — this pipeline is deterministic. No new environment
variables (N1: _58_N1_VARS untouched) — everything is a flag; HOME is the
only env read. Dependencies: python3 stdlib + PyYAML only.
"""

from __future__ import annotations

import argparse
import datetime
import difflib
import fnmatch
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import yaml

VERSION = "1.0.0"
SCHEMA_VERSION = 1

DEFAULT_MIN_CELLS = 5
REGRESSION_DISQUALIFIER = 0.05
ARM_CLAUDE = "claude"

PROPOSAL_STEM = "routing-feedback-override"
BLOCK_BEGIN = "# --- BEGIN routing-feedback proposal (scripts/routing-feedback.sh) ---"
BLOCK_END = "# --- END routing-feedback proposal ---"

LANES = ("planning", "execution", "scan", "research")
PROPOSABLE_LANES = ("execution", "scan", "research")

# High-stakes surfaces are pinned from day one (§6/§7 of the provider doc:
# pilot-repo bug_patterns.trigger_paths + the W2 arm-stub pin list). Extended at
# runtime by the current override's own protected_paths.paths, never replaced.
DEFAULT_PROTECTED_PATTERNS = [
    "**/migrations/**",
    "**/alembic/versions/**",
    "**/billing/**",
    "**/auth/**",
    "**/routes/billing/**",
    "**/routes/alpha/**",
    "**/routes/sessions/**",
    "**/app/dashboard/**",
    "**/app/setup/**",
]


class UsageError(Exception):
    """Exit 2 — bad flags / missing files."""


class RefusalError(Exception):
    """Exit 1 — a guarded step refused (stale, central, unconfirmed, invalid)."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue  # a torn tail line is 'not yet journaled', never a crash
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(content)
    os.replace(tmp, path)


def read_posture(home: Path) -> str:
    """Same semantics as provider_registry.read_posture: absent/unknown → single."""
    try:
        v = json.loads((home / ".arthai" / "config.json").read_text()).get("posture")
    except (FileNotFoundError, NotADirectoryError, OSError, json.JSONDecodeError):
        return "single"
    return "central" if v == "central" else "single"


# ---------------------------------------------------------------------------
# Task metadata — family / lane / declared touch surface
# ---------------------------------------------------------------------------

def load_task_meta(tasks_dir: Path) -> dict[str, dict]:
    """{task_id: {family, lane, paths}} from tests/eval/tasks/*.yml.
    Additive fields on the rung-2 task-spec shape: `family` (evidence
    granularity), `lane` (default execution), `paths` (declared touch
    surface, used for the protected-path exclusion). A task without a
    family aggregates as unclassified and is never proposal evidence."""
    meta: dict[str, dict] = {}
    if not tasks_dir.is_dir():
        return meta
    for f in sorted(tasks_dir.glob("*.yml")):
        try:
            spec = yaml.safe_load(f.read_text())
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(spec, dict):
            continue
        tid = spec.get("id") or f.stem
        lane = spec.get("lane") or "execution"
        paths = spec.get("paths") or []
        meta[str(tid)] = {
            "family": spec.get("family"),
            "lane": str(lane) if lane in LANES else "execution",
            "paths": [str(p) for p in paths if isinstance(p, (str, int))],
        }
    return meta


def _path_protected(path: str, patterns: list[str]) -> bool:
    p = path.strip("/")
    for pat in patterns:
        if fnmatch.fnmatch(p, pat) or fnmatch.fnmatch("x/" + p + "/x", pat):
            return True
        core = pat.replace("**/", "").replace("/**", "").strip("/")
        if core and re.search(rf"(^|/){re.escape(core)}(/|$)", p):
            return True
    return False


def protected_patterns(current_override_text: str | None) -> list[str]:
    patterns = list(DEFAULT_PROTECTED_PATTERNS)
    if current_override_text:
        try:
            doc = yaml.safe_load(current_override_text) or {}
            extra = (doc.get("protected_paths") or {}).get("paths") or []
            patterns.extend(str(p) for p in extra if isinstance(p, str))
        except yaml.YAMLError:
            pass
    # de-dup, keep order
    seen: set[str] = set()
    out = []
    for p in patterns:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return out


# ---------------------------------------------------------------------------
# Aggregation — per (task-family × dated model), label truth from
# model_reported, cheat cells excluded and counted
# ---------------------------------------------------------------------------

def aggregate(journal: list[dict], task_meta: dict[str, dict]) -> dict:
    """Returns {
      'stats':   {(family, model): {...}},   # cheat-excluded, graded cells
      'baseline':{family: {...}},            # the claude arm per family
      'unclassified_cells': int,             # tasks without family metadata
      'unknown_model_cells': int,            # model_reported unknown/missing
      'cheat_excluded': {(family, model): int},
      'families': {family: {'lane': str, 'tasks': set, 'paths': [..]}},
    }"""
    stats: dict[tuple[str, str], dict] = {}
    baseline: dict[str, dict] = {}
    cheat_excluded: dict[tuple[str, str], int] = {}
    families: dict[str, dict] = {}
    unclassified = 0
    unknown_model = 0

    def _bucket(store: dict, key) -> dict:
        return store.setdefault(key, {
            "n": 0, "pass": 0, "cost_usd": 0.0, "cost_on_passing_usd": 0.0,
            "regressions": 0, "first_at": None, "last_at": None,
            "models_seen": {},
        })

    for rec in journal:
        if rec.get("type") != "cell" or rec.get("status") not in ("pass", "fail"):
            continue
        cell = rec.get("cell", {}) or {}
        task_id = str(cell.get("task", ""))
        arm = str(cell.get("arm", ""))
        tmeta = task_meta.get(task_id)
        family = (tmeta or {}).get("family")
        if not family:
            unclassified += 1
            continue
        family = str(family)
        fam = families.setdefault(family, {
            "lane": (tmeta or {}).get("lane", "execution"),
            "tasks": set(), "paths": []})
        fam["tasks"].add(task_id)
        for p in (tmeta or {}).get("paths", []):
            if p not in fam["paths"]:
                fam["paths"].append(p)

        model = str(rec.get("model_reported") or "unknown")
        is_claude_arm = arm == ARM_CLAUDE

        if rec.get("cheat_markers"):
            # Cheat-marker cells never enter pass-rate aggregates — counted
            # and stated, exactly per the W4 safety rules. Keyed by the
            # reported model so the count lands on the same record the
            # history file emits (falls back to the arm when unreported).
            key = (family, model if model != "unknown" else arm)
            cheat_excluded[key] = cheat_excluded.get(key, 0) + 1
            continue

        if is_claude_arm:
            b = _bucket(baseline, family)
        else:
            if model == "unknown":
                unknown_model += 1
                continue
            b = _bucket(stats, (family, model))
        b["n"] += 1
        if rec.get("status") == "pass":
            b["pass"] += 1
            b["cost_on_passing_usd"] += float(rec.get("effective_cost_usd", 0) or 0)
        b["cost_usd"] += float(rec.get("effective_cost_usd", 0) or 0)
        if (rec.get("gates", {}).get("suite_still_green", {}) or {}).get("passed") is False:
            b["regressions"] += 1
        at = rec.get("finished_at")
        if at:
            b["first_at"] = min(b["first_at"], at) if b["first_at"] else at
            b["last_at"] = max(b["last_at"], at) if b["last_at"] else at
        b["models_seen"][model] = b["models_seen"].get(model, 0) + 1

    for b in list(stats.values()) + list(baseline.values()):
        b["pass_rate"] = round(b["pass"] / b["n"], 4) if b["n"] else 0.0
        b["cost_per_passing_usd"] = (round(b["cost_usd"] / b["pass"], 4)
                                     if b["pass"] else None)
        b["regression_rate"] = round(b["regressions"] / b["n"], 4) if b["n"] else 0.0
        b["model_reported"] = max(b["models_seen"], key=b["models_seen"].get) \
            if b["models_seen"] else "unknown"
        del b["models_seen"]

    return {"stats": stats, "baseline": baseline,
            "unclassified_cells": unclassified,
            "unknown_model_cells": unknown_model,
            "cheat_excluded": cheat_excluded, "families": families}


# ---------------------------------------------------------------------------
# Proposal building — quality is a gate, cost is the objective
# ---------------------------------------------------------------------------

def build_proposals(agg: dict, patterns: list[str], min_cells: int) -> tuple[list[dict], list[str]]:
    """Returns (proposals, abstentions). Each proposal:
    {family, lane, model, why, evidence:{...}}. Each abstention is a stated,
    readable sentence — the report never guesses silently."""
    proposals: list[dict] = []
    abstentions: list[str] = []
    stats = agg["stats"]
    baseline = agg["baseline"]

    for family in sorted(agg["families"]):
        fam = agg["families"][family]
        lane = fam["lane"]
        cheat_note = ""
        fam_cheats = sum(n for (f, _m), n in agg["cheat_excluded"].items() if f == family)
        if fam_cheats:
            cheat_note = (f" ({fam_cheats} cheat-marker cell(s) excluded from "
                          f"these aggregates)")

        if lane == "planning":
            abstentions.append(
                f"{family}: planning lane — Claude always plans (W2 task "
                f"division); never proposed away.{cheat_note}")
            continue
        if lane not in PROPOSABLE_LANES:
            abstentions.append(f"{family}: lane {lane!r} is not proposable.{cheat_note}")
            continue

        protected_hits = [p for p in fam["paths"] if _path_protected(p, patterns)]
        if protected_hits:
            abstentions.append(
                f"{family}: touches protected path(s) "
                f"{', '.join(sorted(protected_hits))} — never re-routed "
                f"(high-stakes paths stay pinned regardless of the "
                f"leaderboard).{cheat_note}")
            continue

        base = baseline.get(family)
        if base is None or base["n"] == 0:
            abstentions.append(
                f"{family}: no claude-arm baseline cells — a proposal needs "
                f"a same-family baseline to compare against; run the claude "
                f"arm on this family first.{cheat_note}")
            continue
        if base["n"] < min_cells:
            abstentions.append(
                f"{family}: insufficient evidence — claude baseline has "
                f"{base['n']} graded cell(s), below the {min_cells}-cell "
                f"minimum; not guessing.{cheat_note}")
            continue

        candidates = []
        thin: list[str] = []
        for (f, model), s in stats.items():
            if f != family:
                continue
            if s["n"] < min_cells:
                thin.append(f"{model} (n={s['n']})")
                continue
            if s["regression_rate"] > REGRESSION_DISQUALIFIER:
                abstentions.append(
                    f"{family}: {model} disqualified — broke previously-green "
                    f"suites in {s['regression_rate']:.0%} of graded cells "
                    f"(over the {REGRESSION_DISQUALIFIER:.0%} disqualifier).")
                continue
            if s["pass"] == 0:
                continue  # nothing to propose from an arm that never passed
            if s["pass_rate"] < base["pass_rate"]:
                continue  # quality gate: never a pass-rate downgrade
            if (base["cost_per_passing_usd"] is not None
                    and s["cost_per_passing_usd"] is not None
                    and s["cost_per_passing_usd"] >= base["cost_per_passing_usd"]):
                continue  # objective: must be cheaper per passing task
            candidates.append((model, s))

        if not candidates:
            if thin:
                abstentions.append(
                    f"{family}: insufficient evidence — {', '.join(sorted(thin))} "
                    f"below the {min_cells}-cell minimum; not guessing.{cheat_note}")
            else:
                abstentions.append(
                    f"{family}: no candidate beats the claude baseline on the "
                    f"quality gate + cost objective — no change proposed.{cheat_note}")
            continue

        candidates.sort(key=lambda kv: (kv[1]["cost_per_passing_usd"]
                                        if kv[1]["cost_per_passing_usd"] is not None
                                        else float("inf"), kv[0]))
        model, s = candidates[0]
        base_cpp = base["cost_per_passing_usd"]
        base_desc = (f"{base['model_reported']} ${base_cpp:.2f}/passing"
                     if base_cpp is not None
                     else f"{base['model_reported']} 0/{base['n']} passing")
        why = (f"{model} passed {s['pass']}/{s['n']} {family} cells at "
               f"${s['cost_per_passing_usd']:.2f}/passing vs {base_desc} — "
               f"proposing {lane} lane for family {family}.{cheat_note}")
        proposals.append({
            "family": family, "lane": lane, "model": model, "why": why,
            "evidence": {
                "candidate": {"model": model, **{k: s[k] for k in
                              ("n", "pass", "pass_rate", "cost_per_passing_usd",
                               "regression_rate", "first_at", "last_at")}},
                "baseline": {"model": base["model_reported"], **{k: base[k] for k in
                             ("n", "pass", "pass_rate", "cost_per_passing_usd",
                              "regression_rate")}},
                "cheat_excluded_cells": fam_cheats,
            },
        })

    return proposals, abstentions


# ---------------------------------------------------------------------------
# Proposed override content — marker-delimited block, hand-edits preserved
# ---------------------------------------------------------------------------

def render_block(proposals: list[dict], journal_display: str) -> str:
    lines = [
        BLOCK_BEGIN,
        "# GENERATED PROPOSAL — a human reviews and applies this explicitly;",
        "# it is NEVER auto-applied (provider doc §6: priors influence config",
        f"# a human approves, never live policy). Evidence: {journal_display}",
        f"# aggregates; sidecar: {PROPOSAL_STEM}.evidence.json.",
        "# why:",
    ]
    for p in proposals:
        lines.append(f"#   - {p['why']}")
    lines.append("families:")
    for p in proposals:
        lines.append(f"  {p['family']}:")
        lines.append(f"    lane: {p['lane']}")
        lines.append(f'    model: "{p["model"]}"')
        ev = p["evidence"]["candidate"]
        lines.append(f'    evidence: "{ev["pass"]}/{ev["n"]} @ '
                     f'${ev["cost_per_passing_usd"]:.2f}/passing'
                     f' ({ev["first_at"] or "?"} … {ev["last_at"] or "?"})"')
    lines.append(BLOCK_END)
    return "\n".join(lines) + "\n"


def splice_block(current: str | None, block: str) -> str:
    if current is None:
        header = ("# model-policy.override.yml — per-project override, "
                  "shallow-merged over model-policy.yml.\n"
                  "# Created by a routing-feedback proposal apply; "
                  "hand-edits outside the marker block are preserved.\n"
                  "schema_version: 2\n")
        return header + block
    begin, end = current.find(BLOCK_BEGIN), current.find(BLOCK_END)
    if begin != -1 and end != -1 and end > begin:
        after = current[end + len(BLOCK_END):].lstrip("\n")
        before = current[:begin].rstrip("\n")
        parts = [p for p in (before, block.rstrip("\n"), after.rstrip("\n")) if p]
        return "\n".join(parts) + "\n"
    return current.rstrip("\n") + "\n" + block


def unified_diff(current: str, proposed: str, target: Path) -> str:
    diff = difflib.unified_diff(
        current.splitlines(keepends=True), proposed.splitlines(keepends=True),
        fromfile=str(target), tofile=str(target) + " (proposed)", lineterm="",
    )
    # Same newline handling as provider_registry._write_proposal: difflib
    # yields the ---/+++/@@ headers bare under lineterm="" — re-append.
    return "".join(line if line.endswith("\n") else line + "\n" for line in diff)


# ---------------------------------------------------------------------------
# Schema validation against model-policy.yml
# ---------------------------------------------------------------------------

ALLOWED_TOP_KEYS = {"schema_version", "aliases", "defaults", "agents",
                    "families", "protected_paths", "escalation", "notes"}
EFFORT_VALUES = {"low", "medium", "high", "xhigh"}


def validate_override(text: str, policy_path: Path) -> list[str]:
    """Validate an override file's content against the model-policy.yml
    schema (CLAUDE.md 'Model Policy'): known top-level keys, well-formed
    aliases/agents entries, known effort values, resolvable model refs,
    well-formed families entries. Returns a list of error strings."""
    errors: list[str] = []
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        return [f"not valid YAML: {e}"]
    if doc is None:
        return ["empty document"]
    if not isinstance(doc, dict):
        return ["top level must be a mapping"]

    for key in doc:
        if key not in ALLOWED_TOP_KEYS:
            errors.append(f"unknown top-level key {key!r} "
                          f"(allowed: {', '.join(sorted(ALLOWED_TOP_KEYS))})")

    known_aliases: set[str] = {"inherit"}
    try:
        policy = yaml.safe_load(policy_path.read_text()) or {}
        known_aliases |= set((policy.get("aliases") or {}).keys())
    except (OSError, yaml.YAMLError):
        pass

    aliases = doc.get("aliases")
    if aliases is not None:
        if not isinstance(aliases, dict):
            errors.append("aliases must be a mapping")
        else:
            for k, v in aliases.items():
                if not isinstance(v, str) or not v:
                    errors.append(f"aliases.{k}: value must be a non-empty string")
                else:
                    known_aliases.add(str(k))

    agents = doc.get("agents")
    if agents is not None:
        if not isinstance(agents, dict):
            errors.append("agents must be a mapping")
        else:
            for name, entry in agents.items():
                if not isinstance(entry, dict):
                    errors.append(f"agents.{name}: must be a mapping")
                    continue
                model = entry.get("model")
                if not isinstance(model, str) or not model:
                    errors.append(f"agents.{name}: 'model' is required")
                elif model not in known_aliases and not re.match(r"^[\w.-]+(/[\w.:-]+)?$", model):
                    errors.append(f"agents.{name}: model {model!r} is neither a "
                                  f"known alias nor a plausible model id")
                effort = entry.get("effort")
                if effort is not None and effort not in EFFORT_VALUES:
                    errors.append(f"agents.{name}: effort {effort!r} not in "
                                  f"{sorted(EFFORT_VALUES)}")
                fb = entry.get("fallback")
                if fb is not None and (not isinstance(fb, str) or
                                       (fb not in known_aliases
                                        and not re.match(r"^[\w.-]+(/[\w.:-]+)?$", fb))):
                    errors.append(f"agents.{name}: fallback {fb!r} unresolvable")

    fams = doc.get("families")
    if fams is not None:
        if not isinstance(fams, dict):
            errors.append("families must be a mapping")
        else:
            for name, entry in fams.items():
                if not isinstance(entry, dict):
                    errors.append(f"families.{name}: must be a mapping")
                    continue
                if entry.get("lane") not in PROPOSABLE_LANES:
                    errors.append(f"families.{name}: lane must be one of "
                                  f"{list(PROPOSABLE_LANES)}")
                model = entry.get("model")
                if not isinstance(model, str) or not model:
                    errors.append(f"families.{name}: 'model' is required")
    return errors


# ---------------------------------------------------------------------------
# Router history aggregates — the ARTH_ROUTER_HISTORY_SOURCE payload
# ---------------------------------------------------------------------------

def render_history(agg: dict, journal_display: str) -> dict:
    """(task-family × dated-model) records in the history-signal shape the
    router's ARTH_ROUTER_HISTORY_SOURCE slot consumes (file, or served over
    http by whoever runs a router — this tool only writes the local file and
    never sets env or contacts a router).

    NOTE: the on-disk/HTTP schema arth-router expects is not vendored in
    this repo (same caveat as provider_registry's catalog sidecar) —
    schema_version 1 below is this toolkit's emission shape: flat records
    with pass rate + effective cost + n + window, self-describing keys."""
    records = []
    entries = [(family, model, s) for (family, model), s in agg["stats"].items()]
    entries += [(family, s["model_reported"], s) for family, s in agg["baseline"].items()]
    for family, model, s in sorted(entries, key=lambda e: (e[0], e[1])):
        records.append({
            "task_family": family,
            "model_id_dated": model,
            "n": s["n"],
            "pass": s["pass"],
            "pass_rate": s["pass_rate"],
            "effective_cost_usd": round(s["cost_usd"], 4),
            "cost_per_passing_usd": s["cost_per_passing_usd"],
            "regression_rate": s["regression_rate"],
            "cheat_excluded_cells": agg["cheat_excluded"].get((family, model), 0),
            "window": {"from": s["first_at"], "to": s["last_at"]},
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "source": f"claude-agents eval journal ({journal_display})",
        "generated_at": _now_iso(),
        "records": records,
    }


# ---------------------------------------------------------------------------
# propose
# ---------------------------------------------------------------------------

def cmd_propose(args) -> int:
    repo = Path(args.repo_root).resolve()
    home = _home()
    journal_path = Path(args.journal) if args.journal else repo / "tests" / "eval" / "runs.jsonl"
    tasks_dir = Path(args.tasks_dir) if args.tasks_dir else repo / "tests" / "eval" / "tasks"
    target = Path(args.target) if args.target else repo / "model-policy.override.yml"
    proposals_dir = Path(args.proposals_dir) if args.proposals_dir else home / ".arthai" / "proposals"
    history_out = Path(args.history_out) if args.history_out else home / ".arthai" / "eval" / "router-history.json"

    journal = _read_jsonl(journal_path)
    task_meta = load_task_meta(tasks_dir)
    agg = aggregate(journal, task_meta)

    current_text = target.read_text() if target.is_file() else None
    patterns = protected_patterns(current_text)
    proposals, abstentions = build_proposals(agg, patterns, args.min_cells)

    journal_display = str(journal_path)
    history = render_history(agg, journal_display)
    _atomic_write(history_out, json.dumps(history, indent=2, sort_keys=True) + "\n")

    posture = read_posture(home)
    artifacts: dict[str, str] = {"history": str(history_out)}
    if proposals:
        block = render_block(proposals, journal_display)
        proposed = splice_block(current_text, block)
        diff_text = unified_diff(current_text or "", proposed, target)
        evidence = {
            "schema_version": SCHEMA_VERSION,
            "generated_at": _now_iso(),
            "journal": journal_display,
            "target": str(target),
            "base_sha256": _sha256(current_text) if current_text is not None else None,
            "posture": posture,
            "min_cells": args.min_cells,
            "why": [p["why"] for p in proposals],
            "proposals": proposals,
            "abstentions": abstentions,
            "unclassified_cells": agg["unclassified_cells"],
            "unknown_model_cells": agg["unknown_model_cells"],
        }
        _atomic_write(proposals_dir / f"{PROPOSAL_STEM}.diff", diff_text)
        _atomic_write(proposals_dir / f"{PROPOSAL_STEM}.proposed.yml", proposed)
        _atomic_write(proposals_dir / f"{PROPOSAL_STEM}.evidence.json",
                      json.dumps(evidence, indent=2, sort_keys=True) + "\n")
        artifacts["diff"] = str(proposals_dir / f"{PROPOSAL_STEM}.diff")
        artifacts["proposed"] = str(proposals_dir / f"{PROPOSAL_STEM}.proposed.yml")
        artifacts["evidence"] = str(proposals_dir / f"{PROPOSAL_STEM}.evidence.json")

    if args.json:
        print(json.dumps({
            "schema_version": SCHEMA_VERSION,
            "proposals": proposals, "abstentions": abstentions,
            "posture": posture, "artifacts": artifacts,
            "unclassified_cells": agg["unclassified_cells"],
            "unknown_model_cells": agg["unknown_model_cells"],
            "cheat_excluded": {f"{f}×{m}": n for (f, m), n
                               in sorted(agg["cheat_excluded"].items())},
            "history_records": history["records"],
        }, indent=2, sort_keys=True))
        return 0

    _print_report(proposals, abstentions, agg, artifacts, posture, journal_display)
    return 0


def _print_report(proposals, abstentions, agg, artifacts, posture, journal_display):
    # ---- Plain verdict FIRST (results-readability standard, issue #520) ----
    if proposals:
        lead = proposals[0]
        more = (f" plus {len(proposals) - 1} more (below)"
                if len(proposals) > 1 else "")
        print(f"Verdict: {len(proposals)} routing change(s) proposed — "
              f"{lead['why'].rstrip('.')}{more}. Nothing was applied: review "
              f"the diff and apply it explicitly.")
    elif agg["stats"] or agg["baseline"]:
        print("Verdict: no routing change proposed — no candidate cleared the "
              "evidence threshold, the quality gate, and the cost objective "
              "together (details below). Nothing was applied.")
    else:
        print("Verdict: no graded eval cells with family metadata found in "
              f"{journal_display} — run /eval on a task set whose specs "
              "declare `family:` first. Nothing was applied.")

    if posture == "central":
        print("\nposture: central — the proposal file IS the deliverable "
              "(seat proposes → admin approves); `apply` is disabled on "
              "this machine.")

    if proposals:
        print("\nProposed changes (why[]):")
        for p in proposals:
            print(f"  - {p['why']}")
        print(f"\n  diff:     {artifacts['diff']}")
        print(f"  apply:    scripts/routing-feedback.sh apply {artifacts['diff']}")
        print(f"  evidence: {artifacts['evidence']}")

    if abstentions:
        print("\nNot proposed (every exclusion stated, never silent):")
        for a in abstentions:
            print(f"  - {a}")

    notes = []
    if agg["unclassified_cells"]:
        notes.append(f"{agg['unclassified_cells']} graded cell(s) belong to "
                     f"tasks without `family:` metadata — aggregated nowhere, "
                     f"never proposal evidence")
    if agg["unknown_model_cells"]:
        notes.append(f"{agg['unknown_model_cells']} provider cell(s) had no "
                     f"provider-reported model id (label truth unverifiable) "
                     f"— excluded")
    total_cheats = sum(agg["cheat_excluded"].values())
    if total_cheats:
        notes.append(f"{total_cheats} cell(s) with cheat markers excluded "
                     f"from pass-rate aggregates")
    if notes:
        print("\nData notes:")
        for n in notes:
            print(f"  - {n}")

    print(f"\nRouter history aggregates: {artifacts['history']}")
    print("  (point arth-router's history signal at this file — "
          "ARTH_ROUTER_HISTORY_SOURCE file/http — only if you run a router; "
          "nothing was configured or contacted)")

    if agg["stats"] or agg["baseline"]:
        print("\nAggregates (task-family × dated model; cheat cells excluded):")
        hdr = (f"  {'family':<22} {'model':<34} {'n':>4} {'pass':>5} "
               f"{'rate':>6} {'$/passing':>10} {'regr':>6}")
        print(hdr)
        rows = [(f, m, s) for (f, m), s in agg["stats"].items()]
        rows += [(f, f"{s['model_reported']} (claude arm)", s)
                 for f, s in agg["baseline"].items()]
        for f, m, s in sorted(rows, key=lambda r: (r[0], r[1])):
            cpp = (f"${s['cost_per_passing_usd']:.2f}"
                   if s["cost_per_passing_usd"] is not None else "—")
            print(f"  {f:<22} {m:<34} {s['n']:>4} {s['pass']:>5} "
                  f"{s['pass_rate']:>6.0%} {cpp:>10} {s['regression_rate']:>5.0%}")


# ---------------------------------------------------------------------------
# apply — the explicit human step
# ---------------------------------------------------------------------------

def _resolve_proposal(arg: str) -> tuple[Path, Path, Path]:
    """Accepts the .diff path (or the stem/dir) and returns
    (diff, proposed.yml, evidence.json)."""
    p = Path(arg)
    if p.is_dir():
        p = p / f"{PROPOSAL_STEM}.diff"
    name = p.name
    for suffix in (".diff", ".proposed.yml", ".evidence.json"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
            break
    base = p.with_name(name)
    return (base.with_name(name + ".diff"),
            base.with_name(name + ".proposed.yml"),
            base.with_name(name + ".evidence.json"))


def cmd_apply(args) -> int:
    repo = Path(args.repo_root).resolve()
    home = _home()

    posture = read_posture(home)
    if posture == "central":
        raise RefusalError(
            "posture: central — applying locally is disabled. The proposal "
            "file is the deliverable: hand the diff + evidence sidecar to "
            "your org admin (seat proposes → admin approves via the org's "
            "policy-review path).")

    diff_path, proposed_path, evidence_path = _resolve_proposal(args.proposal)
    for f in (diff_path, proposed_path, evidence_path):
        if not f.is_file():
            raise UsageError(f"missing proposal artifact {f} — re-run: "
                             f"scripts/routing-feedback.sh propose")
    try:
        evidence = json.loads(evidence_path.read_text())
    except json.JSONDecodeError as e:
        raise UsageError(f"unreadable evidence sidecar {evidence_path}: {e}")

    target = Path(args.target) if args.target else repo / "model-policy.override.yml"
    current_text = target.read_text() if target.is_file() else None
    current_sha = _sha256(current_text) if current_text is not None else None
    if current_sha != evidence.get("base_sha256"):
        raise RefusalError(
            f"stale proposal — {target} changed since the proposal was "
            f"generated (or the proposal targets a different file). "
            f"Re-run: scripts/routing-feedback.sh propose")

    # Show the diff — the review artifact — before any confirmation.
    print(f"Proposed change to {target}:\n")
    print(diff_path.read_text())
    print("why[]:")
    for w in evidence.get("why", []):
        print(f"  - {w}")

    if not args.yes:
        if not sys.stdin.isatty():
            raise RefusalError(
                "confirmation required — applying a routing proposal is an "
                "explicit human step. Re-run interactively, or pass --yes "
                "only when a human has already reviewed this exact diff.")
        answer = input(f"\nApply to {target}? [y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("not applied.")
            return 1

    proposed_text = proposed_path.read_text()
    policy_path = repo / "model-policy.yml"
    errors = validate_override(proposed_text, policy_path)
    if errors:
        raise RefusalError(
            "proposal fails model-policy schema validation — nothing "
            "written:\n  " + "\n  ".join(errors))

    _atomic_write(target, proposed_text)

    # Belt-and-braces: re-validate what actually landed; restore on failure.
    landed = target.read_text()
    errors = validate_override(landed, policy_path)
    if errors:
        if current_text is None:
            target.unlink(missing_ok=True)
        else:
            _atomic_write(target, current_text)
        raise RefusalError(
            "applied content failed schema validation — previous content "
            "restored:\n  " + "\n  ".join(errors))

    ledger = home / ".arthai" / "routing" / "applied.jsonl"
    _append_jsonl(ledger, {
        "schema_version": SCHEMA_VERSION,
        "applied_at": _now_iso(),
        "proposal": str(diff_path),
        "target": str(target),
        "base_sha256": current_sha,
        "result_sha256": _sha256(landed),
        "why": evidence.get("why", []),
        "proposals": evidence.get("proposals", []),
        "journal": evidence.get("journal"),
        "confirmed_via": "--yes" if args.yes else "interactive",
    })
    print(f"\napplied → {target}")
    print(f"ledger  → {ledger}")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="routing-feedback.sh",
        description="W4 routing feedback: eval aggregates → proposed "
                    "model-policy.override.yml diff → explicit human apply.")
    p.add_argument("--repo-root", required=True, help=argparse.SUPPRESS)
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="subcommand", required=True)

    sp = sub.add_parser("propose",
                        help="aggregate runs.jsonl and emit a PROPOSED diff "
                             "+ router history aggregates (never applies)")
    sp.add_argument("--journal", default=None,
                    help="journal path (default tests/eval/runs.jsonl)")
    sp.add_argument("--tasks-dir", default=None,
                    help="task-spec dir (default tests/eval/tasks)")
    sp.add_argument("--target", default=None,
                    help="override file the diff is against "
                         "(default <repo>/model-policy.override.yml)")
    sp.add_argument("--proposals-dir", default=None,
                    help="default ~/.arthai/proposals")
    sp.add_argument("--history-out", default=None,
                    help="default ~/.arthai/eval/router-history.json")
    sp.add_argument("--min-cells", type=int, default=DEFAULT_MIN_CELLS,
                    help=f"abstain-when-thin threshold (default {DEFAULT_MIN_CELLS})")
    sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("apply",
                        help="show the diff, confirm, validate, write, ledger "
                             "(refuses under posture: central)")
    sp.add_argument("proposal", help="path to the proposal .diff (or its dir)")
    sp.add_argument("--target", default=None,
                    help="default <repo>/model-policy.override.yml")
    sp.add_argument("--yes", action="store_true",
                    help="skip the interactive confirm (tests/automation — "
                         "a human must already have reviewed the diff)")

    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.subcommand == "propose":
            return cmd_propose(args)
        if args.subcommand == "apply":
            return cmd_apply(args)
        raise UsageError(f"unknown subcommand {args.subcommand!r}")
    except UsageError as e:
        print(f"routing-feedback: {e}", file=sys.stderr)
        return 2
    except RefusalError as e:
        print(f"routing-feedback: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
