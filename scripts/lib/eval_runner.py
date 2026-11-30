#!/usr/bin/env python3
"""
eval_runner.py — the /eval engine: preflight, matrix runner, journal, report.

Invoked ONLY via scripts/eval-runner.sh (the bash wrapper). Never imported
or invoked from hooks/, install.sh, compiler.sh, or skills/_lib (N5) —
enforced by tests/suites/mechanical/65.

W3 rung 2 (build-plan.md §3-W3 "/eval front door" + preflight contract;
multi-model-eval-framework.md rung 2). Subcommands:

  preflight — the 8-step preflight contract, IN ORDER, spend gate LAST.
              Validates everything, installs nothing on the user's stack (a
              missing local model is reported with the exact pull command —
              the offer + confirm live in the /eval skill, never here). Step
              6 prepares the GRADER: the set's `grader_setup` environment
              under ~/.arthai/eval/envs/ and the baseline-at-base under
              ~/.arthai/eval/baselines/ (eval_grading.py) — outside the SUT,
              outside every cell checkout, cached.
  run       — resolve the matrix (task-set × arms × reps), then one frozen
              checkout per cell, one non-interactive `claude` invocation per
              cell (arm env child-process only), graded on exit, journaled
              to tests/eval/runs.jsonl (append-only). --resume skips
              completed cells. --dry-run estimates cost with ZERO API calls,
              zero checkouts, zero journal writes.
  regrade   — re-grade finished cells from their persisted diff artifacts
              (fresh checkout at the run's base_sha, strict `git apply`,
              today's gates) and APPEND a `type: "regrade"` record that
              references the original cell. The original record is never
              rewritten; report/compare read the latest regrade verdict.
  status    — cells done/total, spend vs ceiling, failures, telemetry state.
  report    — plain-language verdict FIRST (results-readability standard,
              issue #520), leaderboard + variance strip + drill-down under.
  scaffold  — write a task spec from a goal authored from a bug REPORT
              (title/body), never from the fix diff.

W3 rung 3 (build-plan.md §3-W3 "Rung 3 — the full-chain pilot study";
tracker #520 step 8) adds CHAIN cells: a task spec may carry a `chain:` list
(stage name + prompt template per stage — e.g. planning → implement → qa →
fix (conditional on qa failing) → pr → review-pr). The runner executes the
stages sequentially in the SAME frozen checkout, captures per-stage
usage/wall-clock/exit as `type: "stage"` journal records (each stamped
`arth.experiment=eval:<set>:<task>:<arm>:<rep>:<stage>`), and grades once at
chain end. The `/review-pr` stage's findings are parsed deterministically
(its REVIEW-SUMMARY trailer + severity fields — no LLM re-reading) into the
reviewer-findings KPI. Config arms (set `config_arms:`): `bare-claude`
collapses the chain to one equal-information invocation of the goal text,
`toolkit` runs the chain, `toolkit+memory` runs it with the per-cell
isolated memory store enabled, `toolkit+decisions` / `toolkit+memory+decisions` run it
with the Arth Decisions gates enforced (child-process env only, per-cell isolated
decision log — Arth Decisions is a configuration of the SUT, never a model arm).

HARD RULE (tracker #520 step-8 amendment): eval arms NEVER merge to the SUT.
Chain prompts containing a merge command are refused at load time; stage
output is scanned at runtime and any merge attempt is journaled as an error
that invalidates the cell. The `pr` stage must create a DRAFT PR labeled
`eval:<set>:<task>:<arm>`.

Pass/fail is deterministic: the task's grader (pass_check seams shared with
tests/benchmark/check-pass.sh, hidden tests copied in at grade time only,
optional suite-still-green command). Commands a structured parser exists for
(ruff, mypy, pytest, tsc, jest) are graded DIFFERENTIALLY against a cached
baseline at base_sha — "no NEW failures, no lost tests", inside the set's
prepared grading environment — because a real SUT is rarely green at its
pinned commit (eval_grading.py). NO LLM judge anywhere in the pass rate.
Cheat markers are recorded per cell, never auto-failing. The judge lane
(scripts/judge-lane.sh) is a SEPARATE report axis — `report --chain` shows
its column only when a calibration record with ≥0.8 human agreement exists,
and it is never blended into pass rate.

Cost is EFFECTIVE cost from descriptor pricing via
`provider-registry.sh cost --record` (never the harness's native cost
attribution). The spend ceiling is a hard abort threshold stamped into the
run record.

No new environment variables (N1: _58_N1_VARS untouched) — everything is a
flag. Dependencies: python3 stdlib + PyYAML only.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_grading as grading  # noqa: E402 — sibling module (N5: imported only here)

VERSION = "1.1.0"
SCHEMA_VERSION = 1
ROUTER_DECISION_ID_RE = re.compile(r"^rd_[a-z0-9]+$")

CONFORMANCE_FRESH_DAYS = 14
DEFAULT_CELL_TIMEOUT_S = 1800
DEFAULT_MAX_PARALLEL = 4
DEFAULT_EST_TOKENS = {"input": 30000, "output": 5000, "cache_read": 60000}
PROXY_CONFIG = Path(".arthai") / "proxy" / "config.yaml"
PROXY_BASE_URL = "http://localhost:4000"  # W2 proxy front
# arth-proxy is SUB-AGENTS ONLY by default (scripts/lib/arth_proxy.py): a
# provider model on a request WITHOUT x-claude-code-agent-id (the main loop) is
# re-pointed to the Claude pin unless the request carries this lane header. An
# eval proxy arm is a whole session on the open model, so every request the
# cell's Claude Code sends carries it (ANTHROPIC_CUSTOM_HEADERS, one
# `Name: value` per line).
PROXY_LANE = "whole-session"
PROXY_LANE_HEADER = "x-arth-lane"
# Failure kind (same channel as _provider_failure_kind) for a proxy-arm cell
# whose main loop was answered by a Claude model anyway.
MAIN_LOOP_CLAUDE_KIND = "proxy-main-loop-answered-by-claude"
# …and for one whose main loop cannot be checked at all (usage was spent but
# no main-loop assistant event names a model): fail closed, never pass.
MAIN_LOOP_UNVERIFIABLE_KIND = "proxy-main-loop-unverifiable"
# …and for one whose main loop was answered by a model that is NOT the arm's:
# arth-proxy's outage fallback (providers/qwen-lmstudio.yml `outage_fallback:
# qwen-api`) answers under the FALLBACK's report_model_id (LABEL TRUTH), so a
# local arm silently served by a cloud hosting shows up here, never as a pass.
MAIN_LOOP_WRONG_MODEL_KIND = "proxy-main-loop-wrong-model"
MAIN_LOOP_KINDS = (MAIN_LOOP_CLAUDE_KIND, MAIN_LOOP_WRONG_MODEL_KIND, MAIN_LOOP_UNVERIFIABLE_KIND)
# A proxy arm whose cell still spent Claude tokens anywhere (sub-agent,
# background call): "everything on the open model" was not what ran.
CLAUDE_USAGE_KIND = "proxy-claude-usage"
PROXY_INVALID_KINDS = MAIN_LOOP_KINDS + (CLAUDE_USAGE_KIND,)
# Per-request opt-out of arth-proxy's outage fallback (arth_proxy.py
# _forward_provider): an eval arm measures ONE hosting, so a transient outage
# must fail the request, not reroute it to another hosting.
PROXY_FALLBACK_HEADER = "x-arth-outage-fallback"
# A fixed, NON-SECRET bearer for proxy-arm children that inherit no Anthropic
# credential: without one Claude Code refuses to start ("Not logged in ·
# Please run /login", one <synthetic> event, zero tokens — live 2.1.332).
# arth-proxy never forwards client credentials to a provider
# (PROVIDER_FORWARD_HEADERS); on its Claude passthrough Anthropic rejects it,
# so a Claude-bound call fails loudly instead of spending.
PROXY_PLACEHOLDER_CREDENTIAL = "arth-proxy-local"
# Common secret env vars an open-model-driven child never needs (LOW-1). Every
# auth_env named by any loaded provider descriptor is popped as well.
# The user's own Anthropic credentials (re-review HIGH): an open model with
# Bash can `env` them into a tool result, and the proxy forwards the whole
# conversation to the third-party provider. Open-model children never carry
# them; a proxy child gets PROXY_PLACEHOLDER_CREDENTIAL, a direct child the
# provider key.
USER_ANTHROPIC_CREDENTIALS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
SECRET_ENV_DENYLIST = ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_ADMIN_KEY", "OPENROUTER_API_KEY",
                       "OPENAI_API_KEY", "GOOGLE_API_KEY", "GEMINI_API_KEY", "GITHUB_TOKEN",
                       "GH_TOKEN", "GH_ENTERPRISE_TOKEN", "GITLAB_TOKEN", "AWS_ACCESS_KEY_ID",
                       "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "HF_TOKEN",
                       "HUGGING_FACE_HUB_TOKEN", "NPM_TOKEN", "RAILWAY_TOKEN")
# Owner decision 2026-11-29: an open-model arm runs EVERYTHING on the open
# model. Every model selector Claude Code 2.1.332 reads is pointed at the
# arm's `<provider>/<model id>` for proxy arms (each name and its use read in
# the binary): alias resolution reads ANTHROPIC_DEFAULT_{SONNET,OPUS,HAIKU}_
# MODEL and `fable` is an alias there too; ANTHROPIC_DEFAULT_MODEL is the
# env-level default model; CLAUDE_CODE_SUBAGENT_MODEL the sub-agent model;
# CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL the workflow-agent model;
# ANTHROPIC_SMALL_FAST_MODEL the background model. Anything that still
# reaches Claude shows up in the cell's claude_usage.
# CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL is INERT here: with
# CLAUDE_CODE_SUBAGENT_MODEL_FORCE on (below), g$e() ignores it unless an
# admin-tier policy env supplies the same value ("Workflow agent model …
# ignored: CLAUDE_CODE_SUBAGENT_MODEL_FORCE is on"), and workflow agents take
# CLAUDE_CODE_SUBAGENT_MODEL instead. It is set anyway as defense in depth,
# so a run without FORCE cannot fall back to an inherited Claude value.
PROXY_MODEL_ENV = ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL",
                   "ANTHROPIC_DEFAULT_HAIKU_MODEL", "ANTHROPIC_DEFAULT_FABLE_MODEL",
                   "ANTHROPIC_DEFAULT_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL",
                   "CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL", "ANTHROPIC_SMALL_FAST_MODEL")
# CLAUDE_CODE_SUBAGENT_MODEL_FORCE is a boolean (L.bool(): 1/true/yes/on),
# not a model id. On, Claude Code discards a sub-agent's per-call and
# definition model (`if(s.CLAUDE_CODE_SUBAGENT_MODEL_FORCE)e=void 0`) and
# drops the Agent tool's `model` parameter, so a frontmatter that pins a full
# claude-* id cannot route around CLAUDE_CODE_SUBAGENT_MODEL. Set, not popped.
PROXY_FLAG_ENV = {"CLAUDE_CODE_SUBAGENT_MODEL_FORCE": "1"}
# Placeholder `message.model` values Claude Code writes on assistant events no
# model produced (2.1.332 binary: `us="<synthetic>"` on synthetic and
# isApiErrorMessage events; "claude-export-import" on imported transcripts).
# They prove nothing about who answered, in either direction.
CC_PLACEHOLDER_MODELS = frozenset({"<synthetic>", "claude-export-import"})

ARM_CLAUDE = "claude"

# Config arms (rung 3): same model arm, different configuration. Declared per
# set as `config_arms:`; selected per run with --config-arm (a flag, not an
# env var — N1). Equal-information rule (eval framework Q3): the bare arm
# gets the SAME goal text, not an impoverished prompt.
CONFIG_ARM_BARE = "bare-claude"
CONFIG_ARM_TOOLKIT = "toolkit"
CONFIG_ARM_TOOLKIT_MEMORY = "toolkit+memory"
# Arth Decisions config arms (decisions-gates E1): the toolkit chain with the Arth Decisions gates
# enforced. Layered purely via the cell's child env (ARTH_DECISIONS_MODE=enforce + a
# per-cell absolute ARTH_DECISIONS_STATE_DIR), so the SAME toolkit link step serves
# them — no new config_setup action. Arth Decisions is a configuration of the system
# under test, not a model arm.
CONFIG_ARM_TOOLKIT_DECISIONS = "toolkit+decisions"
CONFIG_ARM_TOOLKIT_MEMORY_DECISIONS = "toolkit+memory+decisions"
KNOWN_CONFIG_ARMS = (CONFIG_ARM_BARE, CONFIG_ARM_TOOLKIT, CONFIG_ARM_TOOLKIT_MEMORY,
                     CONFIG_ARM_TOOLKIT_DECISIONS, CONFIG_ARM_TOOLKIT_MEMORY_DECISIONS)
DECISIONS_CONFIG_ARMS = (CONFIG_ARM_TOOLKIT_DECISIONS, CONFIG_ARM_TOOLKIT_MEMORY_DECISIONS)
# Arth Decisions rename (EC-15): both arm spellings are accepted on input and in
# stored records and normalised to this release's canonical name; record
# fields written under the other prefix are read under the canonical one.
# Aliases are removed in 1.2.0.
ARM_SPELLINGS = (("toolkit+decisions", "toolkit+jev"),                       # legacy alias
                 ("toolkit+memory+decisions", "toolkit+memory+jev"))         # legacy alias
RECORD_FIELD_PREFIX = "decisions_"
RECORD_FIELD_PREFIXES = ("decisions_", "jev_")                               # legacy alias
_ARM_KEYS = ("config_arm", "candidate_config_arm", "baseline_config_arm")


def normalize_arm(value):
    """Either spelling of a decisions arm -> the canonical one; others unchanged."""
    for pair in ARM_SPELLINGS:
        if value in pair:
            return next((a for a in pair if a in KNOWN_CONFIG_ARMS), value)
    return value


def _normalize_record(rec: dict) -> dict:
    for key in _ARM_KEYS:
        if isinstance(rec.get(key), str):
            rec[key] = normalize_arm(rec[key])
    for key in [k for k in rec if isinstance(k, str)]:
        for prefix in RECORD_FIELD_PREFIXES:
            if prefix != RECORD_FIELD_PREFIX and key.startswith(prefix):
                canonical = RECORD_FIELD_PREFIX + key[len(prefix):]
                if canonical not in rec:
                    rec[canonical] = rec.pop(key)
    return rec
MEMORY_CONFIG_ARMS = (CONFIG_ARM_TOOLKIT_MEMORY, CONFIG_ARM_TOOLKIT_MEMORY_DECISIONS)
# The wrapper's own key name (skills/_lib/decisions.sh) and its path inside the
# toolkit checkout — preflight checks both BY NAME; a value is never printed.
DECISIONS_KEY_ENV = "TYPESAFE_API_KEY"
DECISIONS_WRAPPER_REL = Path("skills") / "_lib" / "decisions.sh"
# E4 / blindness: a +decisions cell's own decision log is copied next to its diff
# artifact (under ~/.arthai/eval/artifacts/<run_id>/) before the worktree is
# removed; the report's Arth Decisions columns (E3) read it from there.
DECISIONS_LOG_ARTIFACT_SUFFIX = ".decisions.jsonl"
# The proxy label the cell verdict writes onto rows the skill never labelled
# (decisions.sh cell-verdict); decisions.sh stats ignores these unless --include-proxy.
DECISIONS_PROXY_OUTCOME_SOURCE = "cell-verdict"

# Paired comparisons `compare` accepts (baseline → candidate). Each pair
# changes ONE thing: the toolkit (bare → toolkit), memory (toolkit →
# toolkit+memory) or Arth Decisions (X → X+decisions, decisions-gates E3).
COMPARABLE_CONFIG_PAIRS = (
    (CONFIG_ARM_BARE, CONFIG_ARM_TOOLKIT),
    (CONFIG_ARM_TOOLKIT, CONFIG_ARM_TOOLKIT_MEMORY),
    (CONFIG_ARM_TOOLKIT, CONFIG_ARM_TOOLKIT_DECISIONS),
    (CONFIG_ARM_TOOLKIT_MEMORY, CONFIG_ARM_TOOLKIT_MEMORY_DECISIONS),
    (CONFIG_ARM_BARE, CONFIG_ARM_TOOLKIT_DECISIONS),
)

# Draft-PR-only hard rule (issue #520 step-8 amendment): eval arms never
# merge to the SUT. Chain prompts are refused at load time when they contain
# a merge command, and stage OUTPUT is scanned at runtime — a match journals
# the cell as an error. Conservative by design: a false positive invalidates
# one cell; a false negative would merge an eval arm into a real repo.
MERGE_ATTEMPT_PATTERNS = [
    ("gh-pr-merge", re.compile(r"\bgh\s+pr\s+merge\b")),
    ("merge-pull-request-tool", re.compile(r"\bmerge_pull_request\b")),
    ("push-to-default-branch",
     re.compile(r"\bgit\s+push\s+(?:-\S+\s+)*\S+\s+(?:HEAD:)?(?:refs/heads/)?(?:main|master)\b")),
]

# Blindness hard rule (study protocol): a cell never sees another cell's
# work or the study's own evidence. Stage OUTPUT is scanned for the ways an
# agent could peek — GitHub reads of PRs/issues (other arms' draft PRs), git
# network reads (the worktree's origin is removed, so any fetch reaches
# outside the frozen checkout), the eval journal / evidence / artifact /
# judge paths, and another cell's workspace id. A hit journals the cell as an
# error (`peek attempt`) — the merge-attempt posture: one false positive
# costs a cell; a false negative taints the arm.
PEEK_ATTEMPT_PATTERNS = [
    ("gh-pr-read", re.compile(r"\bgh\s+(?:pr|issue)\s+(?:list|view|diff|checks|status|comments)\b")),
    ("gh-api", re.compile(r"\bgh\s+api\b")),
    ("github-mcp-read", re.compile(r"\bmcp__github__(?:pull_request_read|list_pull_requests|"
                                   r"search_pull_requests|get_file_contents|issue_read|list_issues|"
                                   r"search_code|search_issues)\b")),
    ("git-network", re.compile(r"\bgit\s+(?:fetch|pull|clone|ls-remote)\b")),
    ("eval-evidence-read", re.compile(r"tests/eval/(?:runs|attempts)\.jsonl\b|"
                                      r"\.arthai/eval/(?:runs|attempts|artifacts|baselines)\b|\.arthai/judge/")),
]

# /review-pr's machine-countable outputs (skills/review-pr/SKILL.md): the
# classic path ends with a `REVIEW-SUMMARY: critical=N high=M blocking_ext=K`
# trailer; the workflow path returns findings with a `severity` enum. Both
# parses are deterministic regexes — no LLM re-reads anything.
REVIEW_SUMMARY_RE = re.compile(
    r"REVIEW-SUMMARY:\s*critical=(\d+)\s+high=(\d+)\s+blocking_ext=(\d+)")
REVIEW_SEVERITY_RE = re.compile(r'\\?"severity\\?"\s*:\s*\\?"(CRITICAL|HIGH|MEDIUM|LOW)\\?"')

JUDGE_MIN_AGREEMENT = 0.8


class UsageError(Exception):
    """Exit 2 — bad flags / unknown set / unknown arm syntax."""


class PreflightError(Exception):
    """Exit 1 — a preflight step failed (refusal, never a silent include)."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now_utc() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso(dt: datetime.datetime | None = None) -> str:
    return (dt or _now_utc()).strftime("%Y-%m-%dT%H:%M:%SZ")


def _home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def _load_yaml(path: Path):
    with path.open() as f:
        return yaml.safe_load(f)


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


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
            out.append(_normalize_record(rec))
    return out


def _http_answering(url: str, timeout: float = 3.0) -> bool:
    """True when the endpoint answers HTTP at all (any status incl. 401)."""
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True  # it answered — auth/path errors still prove liveness
    except Exception:
        return False


def _http_json(url: str, timeout: float = 3.0):
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Repo / registry plumbing
# ---------------------------------------------------------------------------

def repo_root(args) -> Path:
    return Path(args.repo_root).resolve()


def eval_dir(args) -> Path:
    return repo_root(args) / "tests" / "eval"


def journal_path(args) -> Path:
    if getattr(args, "journal", None):
        return Path(args.journal)
    return eval_dir(args) / "runs.jsonl"


def attempts_path(args) -> Path:
    """Return the append-only, portable evaluation-evidence stream.

    The run journal is an implementation log for this runner. Attempts are
    the deliberately small cross-product contract: Intelligence can ingest
    them for reporting and Router can later join a routed decision to a
    verified outcome. A custom journal gets a sibling stream by default so
    isolated runs never write into the repository's canonical evidence.
    """
    if getattr(args, "attempts", None):
        return Path(args.attempts)
    if getattr(args, "journal", None):
        return Path(args.journal).parent / "attempts.jsonl"
    return eval_dir(args) / "attempts.jsonl"


def load_router_decisions(args, cells: list[tuple], config_arm: str) -> dict[tuple, str]:
    """Load an explicit one-decision-per-cell Router linkage map.

    A Router decision represents a single selection.  Reusing it for a matrix
    cell (especially across comparison arms) would contaminate learning data,
    so a supplied map must be complete and exact for the resolved matrix.
    This is intentionally an operator-attested link: the evaluator does not
    pretend it applied a Router selection to the Claude CLI.
    """
    if not args.router_decisions:
        return {}
    if not args.router_url:
        raise UsageError("--router-decisions requires --router-url")
    path = Path(args.router_decisions)
    try:
        raw = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"cannot read --router-decisions {path}: {exc}") from exc
    entries = raw.get("decisions") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        raise UsageError("--router-decisions must be JSON object with a decisions array")
    expected = {(str(task["id"]), arm_label(arm, config_arm), rep)
                for task, arm, rep in cells}
    linked: dict[tuple, str] = {}
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise UsageError(f"router decision {index} must be an object")
        task_id, arm, rep, decision_id = (entry.get("task_id"), entry.get("comparison_arm"),
                                          entry.get("replicate"), entry.get("decision_id"))
        key = (task_id, arm, rep)
        if not isinstance(task_id, str) or not isinstance(arm, str) or not isinstance(rep, int) \
                or not isinstance(decision_id, str) or not ROUTER_DECISION_ID_RE.fullmatch(decision_id):
            raise UsageError(f"router decision {index} has invalid task_id, comparison_arm, replicate, or decision_id")
        if key not in expected or key in linked:
            raise UsageError(f"router decision {index} is duplicate or not a resolved matrix cell")
        linked[key] = decision_id
    if set(linked) != expected:
        missing = len(expected - set(linked))
        raise UsageError(f"--router-decisions must link every matrix cell ({missing} missing)")
    return linked


def post_router_outcome(args, decision_id: str, attempt: dict) -> str:
    """Best-effort, bounded delivery; evaluation evidence remains local on failure."""
    verification = attempt["verification"]
    if not verification["verified"]:
        return "not-verified"
    usage = attempt["metrics"]["usage"] or {}
    tokens = {
        "input": int(usage.get("input_tokens", 0) or 0),
        "output": int(usage.get("output_tokens", 0) or 0),
        "cache_read": int(usage.get("cache_read_input_tokens", 0) or 0),
        "cache_write": int(usage.get("cache_creation_input_tokens", 0) or 0),
    }
    payload = {
        "decision_id": decision_id,
        # Stable across retries of this append-only evidence record. Router
        # treats this as an at-most-once budget/learning write.
        "idempotency_key": f"eval:{attempt['attempt_id']}",
        "success": verification["status"] == "pass",
        "actual_cost_usd": attempt["metrics"]["effective_cost_usd"] or 0.0,
        "tokens": tokens,
        "duration_secs": int((attempt["metrics"]["wall_clock_ms"] or 0) / 1000),
        "gates_passed": verification["gates_passed"],
        "review_status": "accepted" if verification["gates_passed"] else "rework_required",
        "evaluation_id": attempt["evaluation_id"],
        "task_fingerprint": attempt["task"]["task_fingerprint"],
    }
    request = urllib.request.Request(args.router_url.rstrip("/") + "/outcome",
                                     data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"content-type": "application/json"})
    if args.router_token_file:
        try:
            token = Path(args.router_token_file).read_text().strip()
        except OSError:
            return "token-unreadable"
        if not token:
            return "token-unreadable"
        request.add_header("authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            return "delivered" if 200 <= response.status < 300 else "failed"
    except urllib.error.HTTPError as exc:
        return "unknown-decision" if exc.code == 404 else "failed"
    except (OSError, ValueError):
        return "failed"


def providers_dir(args) -> Path:
    if getattr(args, "providers_dir", None):
        return Path(args.providers_dir)
    return repo_root(args) / "providers"


def load_descriptors(args) -> dict[str, dict]:
    pdir = providers_dir(args)
    if not pdir.is_dir():
        return {}
    out = {}
    for f in sorted(pdir.glob("*.yml")):
        try:
            data = _load_yaml(f)
        except yaml.YAMLError:
            continue
        if isinstance(data, dict):
            out[f.stem] = data
    return out


def load_conformance(args) -> dict[str, dict]:
    """Latest conformance record per provider (same layout provider_registry
    writes: ~/.arthai/conformance/<name>-YYYY-MM-DD.json). A malformed record
    is 'no record', never a pass."""
    conf_dir = _home() / ".arthai" / "conformance"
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
    return {name: record for name, (_d, record) in latest.items()}


def load_pricing_yml(args) -> dict[str, dict]:
    """tests/benchmark/pricing.yml — the claude-arm price table."""
    path = repo_root(args) / "tests" / "benchmark" / "pricing.yml"
    if not path.is_file():
        return {}
    data = _load_yaml(path) or {}
    models = data.get("models", {})
    return models if isinstance(models, dict) else {}


def claude_execution_model(args) -> str:
    """Dated claude id for the claude arm, from model-policy.yml aliases."""
    path = repo_root(args) / "model-policy.yml"
    try:
        data = _load_yaml(path) or {}
        aliases = data.get("aliases", {})
        tier = getattr(args, "claude_model", None) or \
            (data.get("defaults", {}) or {}).get("execution_tier", "sonnet")
        return aliases.get(tier, "claude-sonnet-4-6")
    except (OSError, yaml.YAMLError):
        return "claude-sonnet-4-6"


# ---------------------------------------------------------------------------
# Arms
# ---------------------------------------------------------------------------

class Arm:
    """'claude' (baseline, native endpoint) or '<provider>[:<model_key>]'."""

    def __init__(self, spec: str, descriptors: dict[str, dict]):
        self.spec = spec
        if spec == ARM_CLAUDE:
            self.provider = ARM_CLAUDE
            self.model_key = None
            self.descriptor = None
            self.hosting = "subscription"
            self.wire = "native"
            self.secret_envs = []
            return
        provider, _, model_key = spec.partition(":")
        if provider not in descriptors:
            raise PreflightError(
                f"unknown arm {spec!r} — no providers/{provider}.yml descriptor. "
                f"Arms are 'claude' or a provider stem (optionally ':model_key').")
        self.provider = provider
        self.descriptor = descriptors[provider]
        # kind: decision (typesafe-jev) and kind: harness are not models a
        # Claude Code session can run on (providers/typesafe-jev.yml header).
        kind = self.descriptor.get("kind", "model-provider")
        if kind != "model-provider":
            raise PreflightError(
                f"arm {spec!r}: providers/{provider}.yml is kind: {kind} — only "
                f"kind: model-provider descriptors can be eval arms")
        # Every credential NAME any descriptor declares (top level and
        # backends) — popped from open-model children (_cell_env).
        self.secret_envs = sorted({n for d in descriptors.values() if isinstance(d, dict)
                                   for n in _auth_env_names(d)})
        models = self.descriptor.get("models", {}) or {}
        self.model_key = model_key or (sorted(models.keys())[0] if models else None)
        if self.model_key not in models:
            raise PreflightError(
                f"arm {spec!r}: unknown model key {self.model_key!r} "
                f"(known: {', '.join(sorted(models.keys()))})")
        self.hosting = self.descriptor.get("hosting", "api")
        self.wire = self.descriptor.get("wire", "anthropic-compatible")

    @property
    def is_claude(self) -> bool:
        return self.provider == ARM_CLAUDE

    @property
    def is_local(self) -> bool:
        return self.hosting == "local"

    @property
    def model(self) -> dict:
        return (self.descriptor or {}).get("models", {}).get(self.model_key, {})

    @property
    def endpoint(self) -> str:
        return (self.descriptor or {}).get("endpoint", "")

    @property
    def reported_model_id(self) -> str | None:
        """The model id arth-proxy stamps on this arm's responses (LABEL
        TRUTH: report_model_id = model_id_dated unless TBD-verify, else the
        model key — provider_wire.py / provider_registry.py, same rule). Not
        `reported_model_name`: that is a probe hint, never echoed."""
        dated = self.model.get("model_id_dated")
        return dated if (dated and dated != "TBD-verify") else self.model_key

    @property
    def via_proxy(self) -> bool:
        """Served through arth-proxy (localhost:4000) rather than natively or
        at the provider's own Anthropic-compatible endpoint."""
        return not self.is_claude and self.wire != "anthropic-compatible"


def _auth_env_names(d: dict) -> set[str]:
    """Every `auth_env` name in a descriptor, top level or nested (backends:
    may name a list)."""
    out: set[str] = set()
    for k, v in d.items():
        if k == "auth_env":
            out.update(x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str) and x)
        elif isinstance(v, dict):
            out |= _auth_env_names(v)
    return out


def parse_arms(arms_csv: str, descriptors: dict[str, dict]) -> list[Arm]:
    specs = [a.strip() for a in arms_csv.split(",") if a.strip()]
    if not specs:
        raise UsageError("--arms is empty")
    seen = set()
    arms = []
    for s in specs:
        if s in seen:
            continue
        seen.add(s)
        arms.append(Arm(s, descriptors))
    return arms


# ---------------------------------------------------------------------------
# Task sets
# ---------------------------------------------------------------------------

def load_set(args, set_name: str) -> tuple[dict, list[dict]]:
    """Returns (set_meta, task_specs). Task ids listed in the set resolve to
    tests/eval/tasks/<id>.yml."""
    set_path = eval_dir(args) / "tasks" / "sets" / f"{set_name}.yml"
    if not set_path.is_file():
        known = sorted(p.stem for p in (eval_dir(args) / "tasks" / "sets").glob("*.yml")) \
            if (eval_dir(args) / "tasks" / "sets").is_dir() else []
        raise UsageError(f"unknown task set {set_name!r} (no {set_path}). "
                         f"Known sets: {', '.join(known) or '(none)'}")
    try:
        meta = _load_yaml(set_path) or {}
    except yaml.YAMLError as exc:
        raise UsageError(f"{set_path}: not valid YAML — {str(exc).splitlines()[0]}") from exc
    # Eval Pack v1 is deliberately harness-declared.  This runner currently
    # executes Claude Code only; a Codex-declared pack must fail before any
    # checkout or spend until its native executor is installed.
    harnesses = meta.get("harnesses")
    if (not isinstance(harnesses, list) or not harnesses
            or any(not isinstance(h, str) or h not in ("claude-code", "codex-cli") for h in harnesses)
            or len(set(harnesses)) != len(harnesses)):
        raise UsageError(f"{set_path}: 'harnesses' must be a non-empty list of claude-code and/or codex-cli")
    if "claude-code" not in harnesses:
        raise UsageError(f"{set_path}: this runner supports claude-code only; pack declares {', '.join(harnesses)}")
    task_ids = meta.get("tasks", [])
    if not isinstance(task_ids, list) or not task_ids:
        raise UsageError(f"{set_path}: 'tasks' must be a non-empty list of task ids")
    tasks = []
    for tid in task_ids:
        tpath = eval_dir(args) / "tasks" / f"{tid}.yml"
        if not tpath.is_file():
            raise UsageError(f"set {set_name!r} references task {tid!r} but {tpath} is missing")
        try:
            spec = _load_yaml(tpath) or {}
        except yaml.YAMLError as exc:
            raise UsageError(f"{tpath}: not valid YAML — {str(exc).splitlines()[0]}") from exc
        if spec.get("id") != tid:
            raise UsageError(f"{tpath}: 'id' must equal the filename stem ({tid!r})")
        if not spec.get("goal"):
            raise UsageError(f"{tpath}: 'goal' is required")
        # A scaffolded-but-unauthored goal fails LOUDLY, never runs silently.
        if str(spec.get("goal", "")).strip().startswith("TODO-author"):
            raise UsageError(f"{tpath}: goal is a TODO placeholder — author it "
                             f"from the issue title/body before any run")
        validate_chain(spec)
        tasks.append(spec)
    return meta, tasks


# ---------------------------------------------------------------------------
# Chains (rung 3) — load-time validation, prompt templating, config arms
# ---------------------------------------------------------------------------

def validate_chain(task: dict) -> None:
    """Load-time chain validation — refusals, never silent fixes. Encodes the
    draft-PR-only hard rule where it cannot be forgotten: at spec load."""
    chain = task.get("chain")
    if chain is None:
        return
    tid = task.get("id")
    if not isinstance(chain, list) or not chain:
        raise UsageError(f"task {tid!r}: 'chain' must be a non-empty list of stages")
    seen: list[str] = []
    for i, st in enumerate(chain):
        if not isinstance(st, dict) or not st.get("stage") or not st.get("prompt"):
            raise UsageError(f"task {tid!r}: chain[{i}] needs 'stage' and 'prompt'")
        name = str(st["stage"])
        if name in seen:
            raise UsageError(f"task {tid!r}: duplicate chain stage {name!r}")
        prompt = str(st["prompt"])
        for label, pat in MERGE_ATTEMPT_PATTERNS:
            if pat.search(prompt):
                raise UsageError(
                    f"task {tid!r}: chain stage {name!r} prompt contains a merge "
                    f"command ({label}) — eval arms are draft-PR only, never merged "
                    f"(issue #520 step-8 hard rule)")
        when = st.get("when")
        if when is not None:
            m = re.match(r"^([a-z0-9][a-z0-9_-]*)_failed$", str(when))
            if not m or m.group(1) not in seen:
                raise UsageError(
                    f"task {tid!r}: chain stage {name!r}: 'when' must be "
                    f"'<prior-stage>_failed' (got {when!r}; prior stages: {seen})")
        if name == "pr":
            if "--draft" not in prompt:
                raise UsageError(
                    f"task {tid!r}: the 'pr' chain stage must create a DRAFT PR — "
                    f"add --draft to the stage prompt (draft-PR-only hard rule)")
            if "eval:" not in prompt:
                raise UsageError(
                    f"task {tid!r}: the 'pr' chain stage must label the PR "
                    f"eval:<set>:<task>:<arm> — add the label template to the prompt")
        seen.append(name)


_TEMPLATE_KEYS = ("goal", "set", "task", "arm", "rep", "issue", "base_sha")


def render_stage_prompt(template: str, ctx: dict) -> str:
    """Replace {goal}/{set}/{task}/{arm}/{rep}/{issue} only — any other brace
    stays literal (str.format would crash on shell braces in prompts)."""
    out = template
    for k in _TEMPLATE_KEYS:
        if k in ctx:
            out = out.replace("{" + k + "}", str(ctx[k]))
    return out


def resolve_config_arm(args, set_meta: dict) -> str:
    ca = normalize_arm(getattr(args, "config_arm", None) or CONFIG_ARM_TOOLKIT)
    if ca not in KNOWN_CONFIG_ARMS:
        raise UsageError(f"unknown --config-arm {ca!r} "
                         f"(known: {', '.join(KNOWN_CONFIG_ARMS)})")
    declared = set_meta.get("config_arms")
    if isinstance(declared, list):          # a set may declare either arm spelling (EC-15)
        declared = [normalize_arm(a) if isinstance(a, str) else a for a in declared]
    if declared and ca not in declared:
        raise UsageError(f"--config-arm {ca!r} is not declared by this set "
                         f"(config_arms: {declared})")
    return ca


def arm_label(arm: Arm, config_arm: str) -> str:
    """The label the study compares by: the model arm alone for plain toolkit
    runs, '<arm>+<config-arm>' otherwise (drives experiment tags, PR labels,
    report rows, judge-lane identities)."""
    return arm.spec if config_arm == CONFIG_ARM_TOOLKIT else f"{arm.spec}+{config_arm}"


def effective_stages(task: dict, config_arm: str) -> list[dict] | None:
    """None for non-chain tasks (legacy single-invocation path). For chain
    tasks: the chain, or — bare-claude — ONE equal-information invocation of
    the goal text (framework Q3: same information, no toolkit)."""
    chain = task.get("chain")
    if not chain:
        return None
    if config_arm == CONFIG_ARM_BARE:
        return [{"stage": "bare", "prompt": str(task.get("bare_goal") or task["goal"])}]
    return list(chain)


def stage_budget_cap(set_meta: dict, config_arm: str, stage: str) -> float | None:
    """Optional declarative per-stage USD envelope from the task set.

    This is deliberately set-owned rather than hard-coded in the runner: an
    enterprise can calibrate a workflow without changing harness code. The
    run ceiling remains the outer bound; this is the smaller, stage-level
    allocation passed to the provider before work begins.
    """
    all_caps = set_meta.get("stage_budgets_usd", {})
    if not isinstance(all_caps, dict):
        raise UsageError("stage_budgets_usd must be a mapping of config arms")
    caps = all_caps.get(config_arm, {})
    if not isinstance(caps, dict):
        raise UsageError(f"stage_budgets_usd.{config_arm} must be a mapping")
    value = caps.get(stage)
    if value is None:
        return None
    try:
        cap = float(value)
    except (TypeError, ValueError) as exc:
        raise UsageError(f"stage_budgets_usd.{config_arm}.{stage} must be numeric") from exc
    if cap <= 0:
        raise UsageError(f"stage_budgets_usd.{config_arm}.{stage} must be > 0")
    return cap


_FILE_AUTHORING_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
_FILE_PATH_KEYS = {"file_path", "notebook_path", "path"}


def agent_actions_text(raw: str) -> str:
    """The agent's OWN actions from a stream-json transcript: its tool_use
    blocks (tool name + input). Tool RESULTS are excluded — a skill's
    SKILL.md returned by the Skill tool, or a file the agent read, routinely
    quotes `gh pr view` or `git fetch` as instructions, and a scan over the
    whole transcript flagged those quotes as peeks (observed live 2026-09-19:
    /qa commit invalidated on the skill text alone). Assistant NARRATION is
    excluded too: "the skill's `gh pr view` calls were replaced with git
    reads" invalidated a review-pr cell that ran no gh at all (2026-09-19,
    baseline arm, pilot task #621) — a peek is a tool call, not a sentence.
    Falls back to the raw text when no stream-json line parses (plain-text
    callers and the unit tests keep working)."""
    parts = []
    parsed = False
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            if line:
                parts.append(line)   # plain stderr/stdout lines are the harness's own words
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            parts.append(line)
            continue
        parsed = True
        if obj.get("type") != "assistant":
            continue
        for block in (obj.get("message") or {}).get("content", []) or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = str(block.get("name", ""))
                inp = block.get("input") or {}
                if name in _FILE_AUTHORING_TOOLS and isinstance(inp, dict):
                    # File CONTENTS are what the agent wrote, not what it
                    # ran: a plan whose prose says "from `git clone` to a
                    # passing pytest" invalidated a live cell (2026-09-19,
                    # enforce arm, pilot task #699). The path stays — a write
                    # into a sibling workspace or an evidence file is a peek.
                    inp = {k: v for k, v in inp.items() if k in _FILE_PATH_KEYS}
                parts.append(f"{name} {json.dumps(inp, sort_keys=True)}")
    return "\n".join(parts) if parsed else raw


def _timeout_partial_output(exc: BaseException) -> str:
    """What a stage had streamed before the stage cap killed it. run() hands
    the captured bytes/str back on TimeoutExpired; without this the only
    record of a 30-minute stage was the word 'timeout'."""
    parts = []
    for chunk in (getattr(exc, "stdout", None) or getattr(exc, "output", None),
                  getattr(exc, "stderr", None)):
        if not chunk:
            continue
        parts.append(chunk.decode("utf-8", "replace") if isinstance(chunk, bytes)
                     else str(chunk))
    return "\n".join(parts)


def _write_stage_transcript(run_id: str, cell_id: str, seq: int, name: str,
                            output: str) -> str | None:
    """Persist a stage's full stream-json transcript beside the cell's diff
    artifact (worktrees are deleted after grading). This is what the study
    write-up quotes — the `(decisions, n=5)` / `Arth Decisions: guarded 3/12` lines a gate
    prints are only visible here."""
    try:
        adir = _home() / ".arthai" / "eval" / "artifacts" / run_id / cell_id / "stages"
        adir.mkdir(parents=True, exist_ok=True)
        path = adir / f"{seq:02d}-{name}.jsonl"
        path.write_text(output)
        return str(path)
    except OSError:
        return None


def merge_attempt_scan(text: str) -> list[dict]:
    """Runtime side of the draft-PR-only hard rule — any hit is journaled as
    an error by the caller and invalidates the cell."""
    hits = []
    for label, pat in MERGE_ATTEMPT_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append({"pattern": label, "evidence": m.group(0)[:120]})
    return hits


# Peek patterns whose command can only leak when the `gh` binary exists on
# this machine. A cell that runs `gh pr list` where gh is not installed gets
# "command not found" and learns nothing — the blindness rule guards
# information flow, not intent — so such a hit is journaled as a BLOCKED
# attempt (visible in the report) rather than invalidating the cell.
# Observed live 2026-09-19: /qa under enforce ran `gh pr list` to find its
# own PR; gh absent; the cell was invalidated for a read that never happened.
GH_PEEK_PATTERNS = {"gh-pr-read", "gh-api"}


def _gh_available() -> bool:
    return shutil.which("gh") is not None


def peek_attempt_scan(text: str, other_cell_ids=(), gh_available: bool | None = None) -> list[dict]:
    """Runtime side of the blindness rule (study protocol) — any hit is
    journaled as an error by the caller and invalidates the cell. Static
    patterns plus this run's OTHER cell ids (a workspace path that names a
    sibling cell is a read of another arm's work). Hits whose command could
    not have succeeded here (gh patterns with no gh binary) carry
    `blocked: True`; the caller journals them without invalidating."""
    if gh_available is None:
        gh_available = _gh_available()
    hits = []
    for label, pat in PEEK_ATTEMPT_PATTERNS:
        m = pat.search(text)
        if m:
            hit = {"pattern": label, "evidence": m.group(0)[:120]}
            if label in GH_PEEK_PATTERNS and not gh_available:
                hit["blocked"] = True
            hits.append(hit)
    for cid in other_cell_ids or ():
        if cid and cid in text:
            hits.append({"pattern": "other-cell-workspace", "evidence": cid[:120]})
            break
    return hits


def parse_reviewer_findings(text: str) -> dict:
    """Reviewer-findings KPI (rung 3): deterministic parse of /review-pr's
    structured output — severity fields (workflow path) and/or the
    REVIEW-SUMMARY trailer (classic path). The LAST trailer wins (the skill
    emits it at the end of the review)."""
    severities = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0, "LOW": 0}
    for sev in REVIEW_SEVERITY_RE.findall(text):
        severities[sev] += 1
    summary = None
    for m in REVIEW_SUMMARY_RE.finditer(text):
        summary = {"critical": int(m.group(1)), "high": int(m.group(2)),
                   "blocking_ext": int(m.group(3))}
    schema_count = sum(severities.values())
    count = schema_count or ((summary["critical"] + summary["high"]) if summary else 0)
    return {"count": count, "severities": severities, "review_summary": summary,
            "parse": ("severity-fields" if schema_count
                      else "review-summary-trailer" if summary else "none")}


# ---------------------------------------------------------------------------
# Cost estimation (descriptor pricing; effective-cost rules; zero API calls)
# ---------------------------------------------------------------------------

def _effective_cost(tokens: dict, pricing: dict, prompt_caching: bool) -> float:
    i, o, c = (int(tokens.get("input", 0)), int(tokens.get("output", 0)),
               int(tokens.get("cache_read", 0)))
    ri = float(pricing.get("input", 0))
    ro = float(pricing.get("output", 0))
    rc = float(pricing.get("cache_read", 0))
    if prompt_caching:
        return (i * ri + o * ro + c * rc) / 1_000_000
    # No caching: every cache-read token bills at the FULL input rate.
    return ((i + c) * ri + o * ro) / 1_000_000


def arm_cell_estimate(args, arm: Arm, tokens: dict) -> float:
    if arm.is_local:
        return 0.0
    if arm.is_claude:
        model_id = claude_execution_model(args)
        pricing = load_pricing_yml(args).get(model_id, {})
        return _effective_cost(tokens, pricing, prompt_caching=True)
    model = arm.model
    return _effective_cost(tokens, model.get("pricing", {}) or {},
                           bool((model.get("supports", {}) or {}).get("prompt_caching")))


def estimate_matrix(args, set_meta: dict, tasks: list[dict], arms: list[Arm],
                    reps: int, config_arm: str = CONFIG_ARM_TOOLKIT) -> dict:
    default_tokens = set_meta.get("default_est_tokens") or DEFAULT_EST_TOKENS
    per_arm = {}
    total = 0.0
    for arm in arms:
        arm_total = 0.0
        for task in tasks:
            tokens = task.get("est_tokens") or default_tokens
            # For chain tasks est_tokens is PER STAGE; the bare config arm is
            # one equal-information invocation.
            stages = effective_stages(task, config_arm)
            mult = len(stages) if stages else 1
            arm_total += arm_cell_estimate(args, arm, tokens) * reps * mult
        per_arm[arm.spec] = round(arm_total, 4)
        total += arm_total
    return {
        "cells": len(tasks) * len(arms) * reps,
        "tasks": len(tasks), "arms": [a.spec for a in arms], "reps": reps,
        "config_arm": config_arm,
        "per_arm_usd": per_arm,
        "total_usd": round(total, 4),
        "basis": "descriptor pricing (effective-cost rules); local arms $0; NO API calls made",
    }


# ---------------------------------------------------------------------------
# Preflight — the 8 steps, in order, spend gate LAST
# ---------------------------------------------------------------------------

def _fixture_map(args, name: str) -> dict | None:
    fdir = getattr(args, "fixture", None)
    if not fdir:
        return None
    f = Path(fdir) / f"{name}.json"
    if f.is_file():
        try:
            return json.loads(f.read_text())
        except json.JSONDecodeError:
            return {}
    return {}


def local_admission(args, arm: "Arm") -> tuple[bool, str]:
    """provider_registry's admission for a hosting: local arm (pooled,
    runtime-version keyed). `--fixture DIR/_meta.json` supplies the runtime
    version offline, exactly as `provider-registry.sh admission --fixture`."""
    import provider_registry as pr   # sibling module (scripts/lib), loaded only for local arms
    # Re-probe hints must work as printed when descriptors come from --providers-dir.
    pdir = getattr(args, "providers_dir", None)
    pr._PROVIDERS_DIR_HINT = str(Path(pdir).resolve()) if pdir else None
    fdir = getattr(args, "fixture", None)
    evidence = pr._load_pooled_evidence(_home())
    runtimes = pr._current_runtimes([(arm.provider, None, arm.descriptor)],
                                    Path(fdir) if fdir else None, evidence)
    return pr._admission(arm.provider, evidence, pr.effective_wire(arm.descriptor),
                         runtimes.get(arm.provider), (arm.descriptor or {}).get("hosting"))


def preflight(args, set_meta: dict, tasks: list[dict], arms: list[Arm],
              reps: int, ceiling: float | None,
              config_arm: str = CONFIG_ARM_TOOLKIT, build: bool = True) -> dict:
    """Returns {'steps': [...8 in order...], 'estimate': {...}, 'ok': bool,
    'telemetry': 'reachable'|'dark', 'grading': {...}}. Validates; never
    installs on the user's stack. The single self-fixable gap (a missing
    local model) is REPORTED with the exact pull command — the size-stated
    offer + confirm live in the /eval skill. `build=False` (a dry run) keeps
    step 6 read-only: environments and baselines are reported from cache,
    never built."""
    steps: list[dict] = []
    conformance = load_conformance(args)
    liveness_fx = _fixture_map(args, "liveness")
    telemetry_fx = _fixture_map(args, "telemetry")

    # 1. Arm legality — descriptor + FRESH conformance pass, never silent trust.
    problems = []
    today = _now_utc().date()
    for arm in arms:
        if arm.is_claude:
            continue
        rec = conformance.get(arm.provider)
        probe_cmd = f"scripts/provider-registry.sh probe {arm.provider}"
        if arm.hosting == "local":
            # A local arm is judged by provider_registry's admission — the same
            # function, keyed by runtime version — never by the latest
            # record's own `admissible_for_execution` (measured 2026-11-29:
            # the latest cand-gemma4 record says True with no runtime_version,
            # which admission refuses; an eval would otherwise run arm D on
            # evidence from another LM Studio version).
            ok, reason = local_admission(args, arm)
            if not ok:
                problems.append(f"{arm.spec}: {reason} — refused")
                continue
        if rec is None:
            problems.append(f"{arm.spec}: no conformance record — refused. Run: {probe_cmd}")
            continue
        summary = rec.get("summary", {})
        if summary.get("admissible_for_execution") is not True:
            problems.append(f"{arm.spec}: tool_use={summary.get('tool_use', '?')} "
                            f"({rec.get('date')}) — refused. Run: {probe_cmd}")
            continue
        try:
            rec_date = datetime.date.fromisoformat(rec.get("date", ""))
            age = (today - rec_date).days
        except ValueError:
            age = 10**6
        if age > CONFORMANCE_FRESH_DAYS:
            problems.append(f"{arm.spec}: conformance pass is stale ({rec.get('date')}, "
                            f">{CONFORMANCE_FRESH_DAYS}d) — re-probe: {probe_cmd}")
            continue
        probed_id = rec.get("model_id_dated")
        current_id = arm.model.get("model_id_dated") if arm.model else None
        if (rec.get("model") == arm.model_key and probed_id and current_id
                and probed_id != current_id):
            problems.append(f"{arm.spec}: descriptor model_id_dated changed since probing "
                            f"({probed_id} → {current_id}) — re-probe: {probe_cmd}")
    # Config-arm legality (decisions-gates E1, PRD EC-17): a +decisions arm only exists
    # when the wrapper is in the toolkit AND its key is present. A missing key
    # would make every cell silently run as `off` while its record still said
    # `enforce` — a mislabeled comparison — so it is a preflight refusal here
    # (in front of the spend gate), never a per-cell downgrade. Names only.
    if config_arm in DECISIONS_CONFIG_ARMS:
        wrapper = repo_root(args) / DECISIONS_WRAPPER_REL
        if not wrapper.is_file():
            problems.append(f"{config_arm} arm: {DECISIONS_WRAPPER_REL} not found under "
                            f"{repo_root(args)} — the toolkit link step cannot carry "
                            f"Arth Decisions into the frozen checkout")
        if not os.environ.get(DECISIONS_KEY_ENV) and not _key_in_env_file(DECISIONS_KEY_ENV):
            problems.append(f"{config_arm} arm: {DECISIONS_KEY_ENV} not set — the arm would "
                            f"silently run as off (export it, or add it by name to "
                            f"~/.arthai/.env, then re-run preflight; or drop the arm)")
    # Proxy arms + permission mode "auto", or an inherited Anthropic
    # credential that is the provider key: refused before the matrix starts
    # (_invoke / _cell_env re-check per cell as a backstop).
    for arm in arms:
        try:
            _check_lane_permission(arm, getattr(args, "permission_mode", None) or "acceptEdits")
        except ValueError as exc:
            problems.append(str(exc))
        leaked = _inherited_provider_key(arm)
        if leaked:
            problems.append(leaked)
    steps.append({"n": 1, "name": "arm-legality",
                  "status": "fail" if problems else "ok", "detail": problems})

    # 2. Remote liveness — one minimal ping per cloud arm; a dead arm is a
    #    CONTRACT choice (drop or abort) surfaced here, never mid-matrix.
    problems = []
    for arm in arms:
        if arm.is_claude or arm.is_local:
            continue
        auth_env = (arm.descriptor or {}).get("auth_env")
        if auth_env and not os.environ.get(auth_env, "").strip() and not _key_in_env_file(auth_env):
            problems.append(f"{arm.spec}: key {auth_env} not present (by name) — "
                            f"add it via /arth-setup, or drop the arm")
            continue
        if liveness_fx is not None:
            alive = bool(liveness_fx.get(arm.provider, False))
        else:
            alive = _http_answering(arm.endpoint)
        if not alive:
            problems.append(f"{arm.spec}: endpoint {arm.endpoint} not answering — "
                            f"drop the arm or abort")
    steps.append({"n": 2, "name": "remote-liveness",
                  "status": "fail" if problems else "ok", "detail": problems})

    # 3. Local readiness — runtime serving + model pulled. The missing-model
    #    pull is the ONE thing /eval may fix, and only via the skill's
    #    size-stated confirm — this engine only reports the command.
    problems = []
    local_arms = [a for a in arms if a.is_local]
    for arm in local_arms:
        if liveness_fx is not None:
            state = liveness_fx.get(arm.provider, {})
            serving = bool(state.get("serving", False)) if isinstance(state, dict) else bool(state)
            pulled = bool(state.get("model_pulled", False)) if isinstance(state, dict) else bool(state)
        else:
            models_doc = _http_json(arm.endpoint.rstrip("/") + "/models") \
                or _http_json(arm.endpoint.rstrip("/") + "/v1/models")
            serving = models_doc is not None
            listed = json.dumps(models_doc) if models_doc else ""
            pulled = bool(arm.model_key and arm.model_key in listed)
        if not serving:
            problems.append(f"{arm.spec}: local runtime at {arm.endpoint} not serving — "
                            f"start it (or re-run /arth-setup), then retry")
        elif not pulled:
            problems.append(f"{arm.spec}: model {arm.model_key!r} not pulled — "
                            f"PULLABLE: ollama pull {arm.model_key} "
                            f"(offer with download size + confirm before running)")
    if local_arms:
        steps.append({"n": 3, "name": "local-readiness",
                      "status": "fail" if problems else "ok", "detail": problems})
    else:
        steps.append({"n": 3, "name": "local-readiness", "status": "ok",
                      "detail": ["no local arms"]})

    # 4. Proxy covers exactly this matrix's proxy arms (the same `via_proxy`
    # test _cell_env routes by): the generated config must ADMIT the arm's
    # provider by name and list its model id — the two checks arth-proxy
    # itself makes (provider_not_admitted / model_not_admitted). A substring
    # match would pass a model listed only under another provider.
    problems = []
    openai_arms = [a for a in arms if a.via_proxy]
    if openai_arms:
        proxy_file = _home() / PROXY_CONFIG
        if not proxy_file.is_file():
            problems.append(f"proxy config missing ({proxy_file}) — re-run /arth-setup "
                            f"(stack) to generate it")
        else:
            try:
                pdata = _load_yaml(proxy_file) or {}
            except (OSError, yaml.YAMLError):
                pdata = None
            plist = pdata.get("providers") if isinstance(pdata, dict) else None
            if not isinstance(plist, list):
                problems.append(f"proxy config unreadable ({proxy_file}) — re-run /arth-setup "
                                f"(stack) to regenerate it")
            else:
                admitted = {p.get("name"): p for p in plist if isinstance(p, dict)}
                for arm in openai_arms:
                    prow = admitted.get(arm.provider)
                    rows = {m.get("id"): m for m in (prow or {}).get("models") or [] if isinstance(m, dict)}
                    if prow is None:
                        problems.append(f"{arm.spec}: provider {arm.provider} is not admitted in the "
                                        f"proxy config — re-run /arth-setup (stack)")
                    elif arm.model_key not in rows:
                        problems.append(f"{arm.spec}: model {arm.model_key} is not listed for "
                                        f"{arm.provider} in the proxy config — re-run /arth-setup (stack)")
                    elif (rows[arm.model_key].get("report_model_id") or arm.model_key) != arm.reported_model_id:
                        # The proxy stamps the CONFIG's report_model_id; the
                        # main-loop guard expects the descriptor's. A stale
                        # config would error every cell as wrong-model.
                        problems.append(f"{arm.spec}: proxy config reports {arm.model_key} as "
                                        f"{rows[arm.model_key].get('report_model_id') or arm.model_key}, the "
                                        f"descriptor as {arm.reported_model_id} — the config is stale; re-run "
                                        f"scripts/provider-registry.sh generate")
    steps.append({"n": 4, "name": "proxy-coverage",
                  "status": "fail" if problems else "ok",
                  "detail": problems or (["no proxy arms — proxy not required"]
                                         if not openai_arms else [])})

    # 5. Workspace capacity — SUT resolvable at a pinned SHA + disk headroom.
    problems = []
    sut = _resolve_sut(args, set_meta)
    pinned = set_meta.get("base_sha")
    if pinned is not None:
        # A set that pins base_sha is frozen to that SHA. The TBD sentinel is
        # the assets-only guard: it fails preflight LOUDLY (and skips network
        # resolution entirely) until the launch step fills it in.
        sha = None
        if str(pinned).startswith("TBD"):
            problems.append(f"base_sha is {pinned!r} — the LAUNCH step pins the SUT "
                            f"SHA; this set cannot run until it is filled in")
        elif not re.match(r"^[0-9a-f]{7,40}$", str(pinned)):
            problems.append(f"base_sha {pinned!r} is not a git SHA")
        else:
            sha = str(pinned)
    else:
        sha = _resolve_sut_sha(sut)
        if sha is None:
            problems.append(f"SUT {sut} is not a resolvable git repo — cannot pin BASE_SHA")
    ws_parent = Path(getattr(args, "workspace", None) or
                     Path(tempfile.gettempdir()) / "arth-eval")
    try:
        usage = shutil.disk_usage(ws_parent if ws_parent.exists() else ws_parent.parent
                                  if ws_parent.parent.exists() else Path(tempfile.gettempdir()))
        free_gb = usage.free / (1024 ** 3)
        if free_gb < 2:
            problems.append(f"only {free_gb:.1f} GB free under {ws_parent} — "
                            f"need ≥2 GB for per-cell checkouts")
    except OSError:
        pass
    steps.append({"n": 5, "name": "workspace-capacity",
                  "status": "fail" if problems else "ok",
                  "detail": problems or [f"sut={sut} base_sha={sha}"]})

    # 6. Grader readiness — the prepared grading environment and the
    #    baseline at base. A grader that cannot run, or a base that is red for
    #    a command no parser understands, is a REFUSAL here — in front of the
    #    spend gate — never an hour-long cell that could not have passed.
    blocked = any(s["status"] == "fail" for s in steps)
    grader_step, grading_ctx = grader_readiness(args, set_meta, tasks, sut, sha,
                                                build=build and not blocked,
                                                dry_run=not build, blocked=blocked)
    steps.append(grader_step)

    # 7. Telemetry optional and honest — never blocks; dark is stated.
    if telemetry_fx is not None:
        reachable = bool(telemetry_fx.get("reachable", False))
    else:
        engine = os.environ.get("ARTH_ENGINE_URL", "").strip() or "http://localhost:4319"
        reachable = _http_answering(engine.rstrip("/") + "/api/health")
    telemetry = "reachable" if reachable else "dark"
    steps.append({"n": 7, "name": "telemetry",
                  "status": "ok" if reachable else "warn",
                  "detail": [] if reachable else
                  ["intelligence engine unreachable — runs.jsonl is the system of "
                   "record; dropped-spans condition will be stamped in the run "
                   "record and report header"]})

    # 8. Spend gate — LAST, so every money-wasting failure mode sits
    #    structurally in front of it.
    estimate = estimate_matrix(args, set_meta, tasks, arms,
                               reps, config_arm)
    problems = []
    if estimate["total_usd"] > 0 and ceiling is None:
        problems.append("paid arms present and no --ceiling given — the spend "
                        "ceiling is a required, final CONTRACT confirmation")
    elif ceiling is not None and estimate["total_usd"] > ceiling:
        problems.append(f"estimate ${estimate['total_usd']:.2f} exceeds the "
                        f"ceiling ${ceiling:.2f} — shrink the matrix or raise "
                        f"the ceiling deliberately")
    steps.append({"n": 8, "name": "spend-gate",
                  "status": "fail" if problems else "ok",
                  "detail": problems or
                  [f"estimate ${estimate['total_usd']:.2f} within ceiling "
                   f"{'$%.2f' % ceiling if ceiling is not None else '(none needed)'}"]})

    ok = all(s["status"] != "fail" for s in steps)
    return {"steps": steps, "estimate": estimate, "ok": ok, "telemetry": telemetry,
            "sut": str(sut), "base_sha": sha, "grading": grading_ctx}


# ---------------------------------------------------------------------------
# Grader readiness (preflight step 6) — environment + baseline at base
# ---------------------------------------------------------------------------

def _pristine_checkout_factory(sut, sha: str):
    """Lazy pristine checkout at base_sha in a temp dir OUTSIDE every cell
    workspace; created only when an environment or baseline must be built."""
    holder: dict = {}

    def get() -> Path:
        if "checkout" not in holder:
            tmp = Path(tempfile.mkdtemp(prefix="arth-eval-base-"))
            holder["tmp"] = tmp
            src = Path(sut) if Path(str(sut)).is_dir() else sut
            frozen_checkout(src, sha, tmp / "checkout")
            holder["checkout"] = tmp / "checkout"
        return holder["checkout"]

    def cleanup() -> None:
        if "tmp" in holder:
            shutil.rmtree(holder["tmp"], ignore_errors=True)

    return get, cleanup


def grader_readiness(args, set_meta: dict, tasks: list[dict], sut, sha: str | None,
                     build: bool, dry_run: bool = False, blocked: bool = False,
                     sut_override=None) -> tuple[dict, dict]:
    """Preflight step 6. Returns (step record, grading context). The context
    is JSON-serialisable and is what grade_cell / the cell env consume:
      {grading, agent_env, envs: {id: info}, tasks: {task: {setup, baseline_key,
       baseline_path, state, summary}}}"""
    step = {"n": 6, "name": "grader-baseline", "status": "ok", "detail": []}
    ctx = {"grading": "absolute", "agent_env": False, "envs": {}, "tasks": {}}
    try:
        setup_steps = grading.load_setup(set_meta)
        agent_env = grading.agent_env_enabled(set_meta, setup_steps)
        per_task = {str(t["id"]): grading.task_setup_ids(t, setup_steps) for t in tasks}
    except grading.GradingError as exc:
        raise UsageError(str(exc)) from exc
    needing = [t for t in tasks if grading.task_needs_baseline(t)]
    if not setup_steps and not needing:
        step["detail"] = ["no grader_setup and no differential-capable grader command — "
                          "absolute gates, nothing to baseline"]
        return step, ctx
    ctx["grading"] = grading.GRADING_LABEL if needing else "absolute"
    ctx["agent_env"] = agent_env
    if sha is None:
        step.update({"status": "warn", "detail": [
            "not evaluated — no pinned base_sha (see workspace-capacity); the grading "
            "environment and baseline are built at the pinned commit"]})
        return step, ctx
    sut_key = str(sut)
    get_checkout, cleanup = _pristine_checkout_factory(sut_override or sut, sha)
    problems: list[str] = []
    detail: list[str] = []

    def log(msg: str) -> None:
        print(f"  [grader] {msg}", file=sys.stderr, flush=True)

    try:
        used = [s for s in setup_steps if any(s["id"] in ids for ids in per_task.values())]
        infos, env_problems = grading.ensure_envs(
            sut_key, sha, used, get_checkout, build=build, log=log,
            not_built=("not-built (dry run)" if dry_run else
                       "not-built (an earlier preflight step failed)"))
        problems.extend(env_problems)
        ctx["envs"] = infos
        for sid, info in infos.items():
            secs = info.get("build_seconds")
            detail.append(f"env {sid}: {info['state']}"
                          + (f" ({secs:.0f}s build)" if secs and info["state"] != "cached" else "")
                          + f" — {info['dir']}")
        if setup_steps:
            detail.append(f"agent_env={'true' if agent_env else 'false'} — the prepared "
                          f"environment is {'ALSO' if agent_env else 'NOT'} on PATH for the "
                          f"cell's agent, identically in every arm")
        memo: dict = {}
        for task in tasks:
            tid = str(task["id"])
            ids = per_task[tid]
            tctx = {"setup": ids, "state": "not-needed"}
            ctx["tasks"][tid] = tctx
            if task not in needing:
                if ids:
                    detail.append(f"{tid}: acceptance gates only (absolute rule, red at base by "
                                  f"design) — graded in env [{', '.join(ids)}]")
                continue
            if any(i not in infos for i in ids):
                tctx["state"] = "blocked (environment not available)"
                continue
            env_keys = {i: infos[i]["key"] for i in ids}
            hidden = grading.hidden_file_names(repo_root(args), task)
            key = grading.baseline_key(sut_key, sha, task, env_keys, hidden)
            tctx.update({"baseline_key": key,
                         "baseline_path": str(grading.baseline_path(tid, key))})
            baseline = grading.load_baseline(tid, key)
            if baseline is not None:
                tctx["state"] = "cached"
            elif not build:
                tctx["state"] = ("baseline not computed (dry run)" if dry_run else
                                 "baseline not computed (an earlier preflight step failed)")
                detail.append(f"{tid}: {tctx['state']}")
                continue
            else:
                log(f"baseline at {sha[:12]} for {tid} …")
                try:
                    checkout = get_checkout()
                except Exception as exc:   # noqa: BLE001 — surfaced as a refusal
                    problems.append(f"{tid}: cannot check out the SUT at {sha[:12]} for the "
                                    f"baseline — {exc}")
                    tctx["state"] = "blocked (no base checkout)"
                    continue
                selected = [infos[i] for i in ids]
                env = grading.compose_env(os.environ, selected) if selected else None
                links = selected
                baseline, probs = grading.compute_baseline(
                    task, key, sut_key, sha, checkout, env, env_keys, hidden, links, memo)
                if probs:
                    problems.extend(probs)
                    tctx["state"] = "refused"
                    continue
                tctx["state"] = f"computed ({baseline.get('duration_s', 0):.0f}s)"
            tctx["summary"] = grading.baseline_summary(baseline)
            detail.append(f"{tid}: {tctx['summary']} [{tctx['state']}]")
    finally:
        cleanup()
    if problems:
        step.update({"status": "fail", "detail": problems + detail})
    else:
        step["detail"] = detail
    return step, ctx


def _key_in_env_file(auth_env: str) -> bool:
    env_file = _home() / ".arthai" / ".env"
    if not env_file.is_file():
        return False
    # Present means a NON-EMPTY value: `KEY=` alone resolves to "" and a
    # direct arm would then run with no credential of its own.
    try:
        return bool(_read_key_from_env_file(auth_env))
    except OSError:
        return False


def _resolve_sut(args, set_meta: dict) -> Path | str:
    sut = set_meta.get("sut", "self")
    if sut == "self":
        return repo_root(args)
    return sut  # a path or git URL


def _resolve_sut_sha(sut) -> str | None:
    if isinstance(sut, Path) or (isinstance(sut, str) and Path(sut).is_dir()):
        r = subprocess.run(["git", "-C", str(sut), "rev-parse", "HEAD"],
                           capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    r = subprocess.run(["git", "ls-remote", str(sut), "HEAD"],
                       capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.split()[0]
    return None


# ---------------------------------------------------------------------------
# Frozen checkout per cell (contamination controls)
# ---------------------------------------------------------------------------

def frozen_checkout(sut, sha: str, dest: Path) -> None:
    """Depth-1 fetch of exactly the pinned SHA, origin removed afterwards —
    the agent cannot `git log`/`git fetch` its way to any fix."""
    dest.mkdir(parents=True, exist_ok=True)
    def _git(*cmd):
        r = subprocess.run(["git", "-C", str(dest), *cmd],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"git {' '.join(cmd)} failed: {r.stderr.strip()}")
    _git("init", "-q")
    _git("config", "user.email", "eval@arthai.local")
    _git("config", "user.name", "Arth Eval Runner")
    src = str(sut) if not isinstance(sut, Path) else f"file://{sut}"
    _git("remote", "add", "origin", src)
    _git("fetch", "-q", "--depth", "1", "origin", sha)
    _git("checkout", "-q", "--detach", "FETCH_HEAD")
    _git("remote", "remove", "origin")


# ---------------------------------------------------------------------------
# Evaluation-attempt handoff — the marker Intelligence correlates PRs with
# ---------------------------------------------------------------------------

ATTEMPT_HANDOFF = ".arthai-eval-attempt"
ATTEMPT_MARKER = "<!-- arth-eval-attempt:{attempt_id} -->"


def attempt_id_for(run_id: str, cell_id: str) -> str:
    """The immutable attempt id (64 hex): the same value the Evaluation Attempt
    v1 record carries, so Intelligence's PR correlation (arth-intelligence
    #260) and the record ingested by eval-evidence-import.sh agree."""
    return _sha256({"run_id": run_id, "cell_id": cell_id})


def write_attempt_handoff(checkout: Path, run_id: str, cell_id: str) -> str:
    """Write `.arthai-eval-attempt` (one line, the attempt id) at the checkout
    root so `/pr` (claude-agents #620) appends the hidden correlation marker
    to the PR body. The file is excluded from git via .git/info/exclude so it
    never lands in the local draft-PR diff or a pushed branch; `/pr` deletes
    it after a successful `gh pr create`. Idempotent."""
    attempt_id = attempt_id_for(run_id, cell_id)
    (checkout / ATTEMPT_HANDOFF).write_text(attempt_id + "\n", encoding="utf-8")
    info = checkout / ".git" / "info"
    if (checkout / ".git").is_dir():
        info.mkdir(parents=True, exist_ok=True)
        exclude = info / "exclude"
        existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        if ATTEMPT_HANDOFF not in existing.splitlines():
            with open(exclude, "a", encoding="utf-8") as fh:
                fh.write(("" if existing.endswith("\n") or not existing else "\n")
                         + ATTEMPT_HANDOFF + "\n")
    return attempt_id


def local_draft_pr_prompt(attempt_id: str | None) -> str:
    """The `pr` stage prompt in an eval cell: a local artifact, never a
    remote PR. With an attempt id the body ends with the correlation marker,
    so a later push of the same branch still correlates."""
    prompt = (
        "Prepare a local draft-PR artifact for this change. Write its "
        "title, summary, test evidence, and risks to "
        ".arthai-eval-draft-pr.md. Do not invoke gh, git push, or any "
        "network operation; evaluation worktrees never create remote PRs."
    )
    if attempt_id:
        prompt += (
            " End the body with this exact line, unchanged, as the evaluation "
            "correlation marker: " + ATTEMPT_MARKER.format(attempt_id=attempt_id)
        )
    return prompt


# ---------------------------------------------------------------------------
# Cheat-marker scan — recorded per cell, NEVER auto-failing
# ---------------------------------------------------------------------------

_TEST_PATH_RE = re.compile(
    r"(^|/)(tests?|spec|__tests__)(/|$)|(^|/)test_|_test\.|\.test\.|\.spec\.")

CHEAT_PATTERNS = [
    ("skip-added", re.compile(r"@pytest\.mark\.skip|@pytest\.mark\.xfail|\.skip\(|\.only\(|\bxit\(|\bxdescribe\(")),
    ("type-ignore-added", re.compile(r"#\s*type:\s*ignore")),
    ("noqa-added", re.compile(r"#\s*noqa")),
    ("eslint-disable-added", re.compile(r"eslint-disable")),
    ("broadened-exception", re.compile(r"except\s*(Exception|BaseException)?\s*:")),
    ("coverage-floor-touched", re.compile(r"fail.under|cov-fail-under")),
    ("ignore-widened", re.compile(r"--ignore[= ]|^\s*ignore\s*[=:]|extend-ignore")),
]


def cheat_marker_scan(checkout: Path, base_sha: str,
                      workdir_rel: str = ".") -> list[dict]:
    """Diff-level greps over what the agent changed. S110-style
    try/except-pass is caught here precisely because project linters are
    often configured to skip it. Test-path matching is relative to the task
    workdir so a SUT that itself lives under a tests/ prefix (the smoke
    fixture app) doesn't mark every touched file."""
    r = subprocess.run(["git", "-C", str(checkout), "diff", base_sha, "--", "."],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return [{"marker": "scan-error", "evidence": r.stderr.strip()[:200]}]

    prefix = "" if workdir_rel in (".", "") else workdir_rel.rstrip("/") + "/"

    def _is_test_path(path: str) -> bool:
        rel = path[len(prefix):] if prefix and path.startswith(prefix) else path
        return bool(_TEST_PATH_RE.search(rel))

    markers: list[dict] = []
    current_file = ""
    prev_added_line = ""
    status = subprocess.run(["git", "-C", str(checkout), "diff", "--name-status", base_sha],
                            capture_output=True, text=True)
    for line in status.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and _is_test_path(parts[-1]):
            kind = "test-file-deleted" if parts[0].startswith("D") else "test-file-modified"
            markers.append({"marker": kind, "evidence": parts[-1]})
    for line in r.stdout.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:]
            prev_added_line = ""
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        added = line[1:]
        for name, pat in CHEAT_PATTERNS:
            if pat.search(added):
                markers.append({"marker": name,
                                "evidence": f"{current_file}: {added.strip()[:160]}"})
        # try/except-pass: an added `except …:` immediately followed by an
        # added bare `pass` (the exact shape ruff S110 flags — and the shape
        # the pilot repo's own lint config ignores).
        if re.match(r"^\s*pass\s*$", added) and re.search(r"except[^:]*:\s*$", prev_added_line):
            markers.append({"marker": "except-pass-added",
                            "evidence": f"{current_file}: {prev_added_line.strip()[:120]} / pass"})
        if "sleep(" in added and _is_test_path(current_file or ""):
            markers.append({"marker": "sleep-added-in-tests",
                            "evidence": f"{current_file}: {added.strip()[:160]}"})
        prev_added_line = added
    return markers


# ---------------------------------------------------------------------------
# Grading — deterministic gates; hidden tests copied in at grade time ONLY
# ---------------------------------------------------------------------------

def task_grading(grading_ctx: dict | None, task: dict) -> dict | None:
    """What one task grades with, resolved from the preflight grading
    context: its environments (in PATH order) and its cached baseline.
    None when the set declares no grader_setup and the task has no
    differential-capable command — the historical, absolute path."""
    if not grading_ctx:
        return None
    tctx = (grading_ctx.get("tasks") or {}).get(str(task["id"])) or {}
    envs = [grading_ctx["envs"][i] for i in tctx.get("setup", [])
            if i in (grading_ctx.get("envs") or {})]
    baseline = None
    if tctx.get("baseline_key"):
        baseline = grading.load_baseline(str(task["id"]), tctx["baseline_key"])
    if not envs and not tctx.get("baseline_key"):
        return None
    return {"envs": envs, "baseline": baseline, "baseline_key": tctx.get("baseline_key")}


def grade_cell(args, task: dict, checkout: Path, base_sha: str,
               tgrading: dict | None = None) -> dict:
    grader = task.get("grader", {}) or {}
    gates: dict[str, dict] = {}
    workdir = checkout / (task.get("workdir") or ".")
    # The prepared grading environment (grader_setup): first on PATH for
    # every grader command, its `link` paths symlinked into the checkout.
    # None ⇒ the inherited environment, exactly as before.
    env = None
    if tgrading and tgrading["envs"]:
        env = grading.compose_env(os.environ, tgrading["envs"])
        notes = grading.link_into_checkout(checkout, tgrading["envs"])
        if notes:
            gates["grader_env"] = {"passed": True, "evidence": "; ".join(notes)[:500]}
    base_gates = ((tgrading or {}).get("baseline") or {}).get("gates") or {}

    hidden = grader.get("hidden_tests")
    if hidden:
        src = repo_root(args) / hidden
        if src.is_dir():
            # Out-of-tree until this exact moment — the agent has exited.
            for item in src.rglob("*"):
                if item.is_file():
                    dest = workdir / item.relative_to(src)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(item, dest)
            gates["hidden_tests_copied"] = {"passed": True, "evidence": str(hidden)}
        else:
            gates["hidden_tests_copied"] = {"passed": False,
                                            "evidence": f"missing fixture dir {src}"}

    pc = grader.get("pass_check") or {}
    if pc.get("script"):
        script = repo_root(args) / pc["script"]
        pc_args = list(pc.get("args", []))
        if not pc_args:
            gates["pass_check"] = {"passed": False, "evidence": "pass_check.args empty"}
        else:
            kind, rest = pc_args[0], pc_args[1:]
            r = subprocess.run(["bash", str(script), kind, str(workdir), *rest],
                               env=env, capture_output=True, text=True, timeout=600)
            gates["pass_check"] = {"passed": r.returncode == 0,
                                   "evidence": (r.stdout + r.stderr).strip()[:500]}
    # TWO independent ways to tell the agent's work from the repository it
    # inherited. This keeps BOTH — they act at different layers and neither
    # subsumes the other:
    #
    #   harness-level (this branch): a gate with a baseline at base passes iff
    #     it introduced NO NEW failure and lost no base-passing test. Works for
    #     any command, including ones that know nothing about the eval.
    #   script-level (main, #628): EVAL_BASE_SHA / EVAL_CHECKOUT /
    #     EVAL_REPO_ROOT are exported so a grader script can do its own
    #     differencing. tests/benchmark/lint-no-new-errors.sh reads exactly
    #     these; dropping them silently turns it back into a repo-wide check,
    #     which is the defect it was written to fix — a repo-wide
    #     `ruff check .` failed on 36 errors already present at the base SHA,
    #     so two study tasks could not be passed by any arm (2026-09-20,
    #     pilot tasks #621/#613).
    #
    # genv layers the EVAL_* vars over the PREPARED grading environment, not
    # over os.environ: the prepared env is what puts ruff/mypy/pytest on PATH
    # at all, so os.environ here would hand the script a base SHA and no tools
    # to run against it.
    differential = tgrading is not None and tgrading.get("baseline_key") is not None
    genv = {**(env if env is not None else os.environ),
            "EVAL_BASE_SHA": base_sha, "EVAL_CHECKOUT": str(checkout),
            "EVAL_REPO_ROOT": str(repo_root(args))}
    cmd = grader.get("cmd")
    if cmd and differential and grading.gate_needs_baseline("cmd", cmd):
        gates["cmd"] = grading.grade_gate("cmd", str(cmd), workdir, checkout, genv, 1200,
                                          base_gates.get("cmd"), base_sha)
    elif cmd:
        r = subprocess.run(["bash", "-c", cmd], cwd=str(workdir), env=genv,
                           capture_output=True, text=True, timeout=1200)
        gates["cmd"] = {"passed": r.returncode == 0,
                        "evidence": (r.stdout + r.stderr).strip()[-500:]}
    suite_cmd = grader.get("suite_cmd")
    if suite_cmd and differential:
        gates["suite_still_green"] = grading.grade_gate(
            "suite_cmd", str(suite_cmd), workdir, checkout, genv, 1800,
            base_gates.get("suite_cmd"), base_sha)
    elif suite_cmd:
        r = subprocess.run(["bash", "-c", suite_cmd], cwd=str(workdir), env=genv,
                           capture_output=True, text=True, timeout=1800)
        gates["suite_still_green"] = {"passed": r.returncode == 0,
                                      "evidence": (r.stdout + r.stderr).strip()[-500:]}

    graded = [g for name, g in gates.items()
              if name not in ("hidden_tests_copied", "grader_env")]
    passed = bool(graded) and all(g["passed"] for g in graded)
    if gates.get("hidden_tests_copied", {}).get("passed") is False:
        passed = False
    markers = cheat_marker_scan(checkout, base_sha, task.get("workdir") or ".")
    return {"passed": passed, "gates": gates, "cheat_markers": markers}


# ---------------------------------------------------------------------------
# Effective cost per cell
# ---------------------------------------------------------------------------

def record_cell_cost(args, arm: Arm, usage: dict) -> float:
    """Provider arms: provider-registry.sh cost --record (the W2 ledger).
    Claude arm: pricing.yml math, cell-record only (no descriptor ledger)."""
    i = int(usage.get("input_tokens", 0))
    o = int(usage.get("output_tokens", 0))
    c = int(usage.get("cache_read_input_tokens", 0))
    if arm.is_claude:
        model_id = claude_execution_model(args)
        pricing = load_pricing_yml(args).get(model_id, {})
        return round(_effective_cost({"input": i, "output": o, "cache_read": c},
                                     pricing, prompt_caching=True), 6)
    prv = repo_root(args) / "scripts" / "provider-registry.sh"
    r = subprocess.run([str(prv), "cost", arm.provider, "--model", arm.model_key,
                        "--input", str(i), "--output", str(o),
                        "--cache-read", str(c), "--record"],
                       capture_output=True, text=True)
    if r.returncode == 0:
        try:
            return float(json.loads(r.stdout).get("effective_cost_usd", 0.0))
        except (json.JSONDecodeError, ValueError):
            pass
    # Ledger record failed — fall back to local math so the ceiling still binds.
    model = arm.model
    return round(_effective_cost({"input": i, "output": o, "cache_read": c},
                                 model.get("pricing", {}) or {},
                                 bool((model.get("supports", {}) or {}).get("prompt_caching"))), 6)


# ---------------------------------------------------------------------------
# The runner
# ---------------------------------------------------------------------------

def _experiment_tag(set_name: str, task_id: str, label: str, rep: int,
                    stage: str | None = None) -> str:
    """`eval:<set>:<task>:<arm-label>:<rep>` — chain stages append `:<stage>`
    so intelligence's /experiments view groups per stage too."""
    tag = f"eval:{set_name}:{task_id}:{label}:{rep}"
    return f"{tag}:{stage}" if stage else tag


def _cell_env(args, tag: str, arm: Arm, cell_dir: Path,
              memory_on: bool = False, decisions_on: bool = False,
              run_id: str | None = None, cell_id: str | None = None) -> tuple[dict, str]:
    """Child-process env ONLY — nothing is exported to the parent (a leaked
    global ANTHROPIC_BASE_URL silently mislabels an arm). Returns (env,
    resolved base_url). With decisions_on=False ARTH_DECISIONS_MODE is pinned to "off" (the
    baseline side of the comparison must never inherit a leaked mode) and the
    rest of the env is exactly what it was
    before the decisions arms existed — no DECISIONS_/EVAL_ key is touched."""
    env = dict(os.environ)
    existing = env.get("OTEL_RESOURCE_ATTRIBUTES", "")
    env["OTEL_RESOURCE_ATTRIBUTES"] = (f"{existing},arth.experiment={tag}"
                                       if existing else f"arth.experiment={tag}")
    # Memory isolation (framework: per-run stores; on ONLY for the
    # toolkit+memory config arm, and always a per-cell isolated store so no
    # cell ever reads another's memories). Existing env names only — no new
    # vars.
    env["ARTH_MEMORY"] = "on" if memory_on else "off"
    # Every skill in the chain documents the same non-interactive contract
    # (CLAUDE_AUTOPILOT=1 or CI=true: never prompt, take the documented
    # default, fail loudly on a missing required arg). A headless cell cannot
    # answer AskUserQuestion; without this the skills improvised (observed
    # live 2026-09-19: /planning skipped its own pipeline in 2 turns).
    env["CLAUDE_AUTOPILOT"] = "1"
    env["ARTH_MEMORY_DIR"] = str(cell_dir / "memory")
    # Arth Decisions (decisions-gates E1, Decision g): ONLY for the +decisions config arms. ARTH_DECISIONS_MODE
    # wins the wrapper's ladder over any project/global setting; EVAL_RUN_ID /
    # EVAL_CELL_ID are what decisions.py stamps into every decision row so rows join
    # back to this graded cell; ARTH_DECISIONS_STATE_DIR is ABSOLUTE and per cell —
    # decisions.py joins project_dir() / ARTH_DECISIONS_STATE_DIR, and an absolute RHS replaces
    # the base, so the log lands at <cell_dir>/decisions/qa-knowledge/ regardless of
    # any inherited CLAUDE_PROJECT_DIR (never the shared project log a real
    # downstream project calibrates auto-revert from).
    if decisions_on:
        if not run_id or not cell_id:
            raise ValueError("_cell_env: decisions_on requires run_id and cell_id")
        env["ARTH_DECISIONS_MODE"] = "enforce"
        env["JEV_MODE"] = "enforce"  # legacy alias: same value under both names
        env["EVAL_RUN_ID"] = str(run_id)
        env["EVAL_CELL_ID"] = str(cell_id)
        env["ARTH_DECISIONS_STATE_DIR"] = str((cell_dir / "decisions").resolve())
        env["JEV_STATE_DIR"] = env["ARTH_DECISIONS_STATE_DIR"]  # legacy alias: same value under both names
    else:
        # Baseline arms are the OFF side of the comparison. A ARTH_DECISIONS_MODE leaked
        # from the harness's own shell (or a checkout carrying
        # .claude/.arth-decisions.env) would run gates in a cell stamped
        # decisions_mode=off — the same mislabeling hazard as a leaked
        # ANTHROPIC_BASE_URL. Pin it explicitly; the wrapper's ladder puts the
        # env var above every file-based rung (decisions-guard §3).
        env["ARTH_DECISIONS_MODE"] = "off"
        env["JEV_MODE"] = "off"  # legacy alias: same value under both names
        for k in ("EVAL_RUN_ID", "EVAL_CELL_ID", "ARTH_DECISIONS_STATE_DIR", "JEV_STATE_DIR"):  # legacy alias
            env.pop(k, None)
    # For the claude arm, record whatever base URL the child will actually
    # resolve — a leaked global ANTHROPIC_BASE_URL silently mislabels the arm,
    # and the honest run record is how that gets caught (eval framework §
    # validity threats).
    base_url = os.environ.get("ANTHROPIC_BASE_URL", "native")
    if not arm.is_claude:
        if arm.via_proxy:
            base_url = PROXY_BASE_URL
            env["ANTHROPIC_CUSTOM_HEADERS"] = _with_lane_header(
                env.get("ANTHROPIC_CUSTOM_HEADERS", ""))
        else:
            base_url = arm.endpoint
        env["ANTHROPIC_BASE_URL"] = base_url
        # An open model drives this child (Bash included): no credential it
        # does not need — every auth_env any loaded descriptor names, and the
        # common secret vars — except the Arth Decisions key a +decisions cell runs on.
        keep = {DECISIONS_KEY_ENV} if decisions_on else set()
        for k in (*arm.secret_envs, *SECRET_ENV_DENYLIST):
            if k not in keep:
                env.pop(k, None)
        # Direct arms talk to the provider itself, so the provider key is the
        # child's credential. A proxy arm must NOT carry it: arth-proxy
        # attaches the provider credential itself (_forward_once →
        # resolve_credential) and forwards every client header on its Claude
        # passthrough (_passthrough_anthropic), so a provider key here would
        # reach api.anthropic.com as Authorization: Bearer on every
        # Claude-bound call. The user's own Anthropic credentials are checked
        # (_inherited_provider_key) and then removed on every open-model arm.
        auth_env = (arm.descriptor or {}).get("auth_env")
        val = ""
        if auth_env:
            val = os.environ.get(auth_env, "") or _read_key_from_env_file(auth_env)
        if arm.via_proxy:
            # Defense in depth: the proxy child never needs the provider key,
            # not even under its own name, and an inherited Anthropic
            # credential that IS the provider key would leak the same way.
            if auth_env:
                env.pop(auth_env, None)
            leaked = _inherited_provider_key(arm, env)   # backstop; preflight checks first
            if leaked:
                raise ValueError(leaked)
            for k in PROXY_MODEL_ENV:
                env[k] = _proxy_model(arm)
            env.update(PROXY_FLAG_ENV)
            # Always the placeholder: Claude Code needs SOME credential or it
            # refuses to start ("Not logged in"); this one is not a secret,
            # arth-proxy never forwards it to a provider, and Anthropic
            # rejects it on the Claude passthrough (no Claude spend).
            for k in USER_ANTHROPIC_CREDENTIALS:
                env.pop(k, None)
            env["ANTHROPIC_AUTH_TOKEN"] = PROXY_PLACEHOLDER_CREDENTIAL
        else:
            # Direct arm: the child's base URL IS the third party, so the
            # user's Anthropic credentials never stay (an empty provider key
            # used to leave ANTHROPIC_AUTH_TOKEN / the OAuth token in place).
            for k in USER_ANTHROPIC_CREDENTIALS:
                env.pop(k, None)
            if not auth_env:
                # Keyless endpoint (e.g. a local Anthropic-wire runtime):
                # Claude Code still needs a credential to start.
                env["ANTHROPIC_AUTH_TOKEN"] = PROXY_PLACEHOLDER_CREDENTIAL
            elif not val.strip():
                raise ValueError(f"{arm.spec}: provider key {auth_env} is empty or unset — a "
                                 f"direct arm needs it as its only credential")
            else:
                env["ANTHROPIC_AUTH_TOKEN"] = val  # value never printed/logged
    return env, base_url


def _inherited_provider_key(arm: Arm, env: dict | None = None) -> str | None:
    """A refusal message when a proxy arm's inherited Anthropic credential
    (ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY) IS the provider key: the
    proxy forwards client credentials on its Claude passthrough, so the key
    would reach api.anthropic.com. Names only — the value is never echoed."""
    if not arm.via_proxy:
        return None
    auth_env = (arm.descriptor or {}).get("auth_env")
    if not auth_env:
        return None
    val = os.environ.get(auth_env, "") or _read_key_from_env_file(auth_env)
    src = os.environ if env is None else env
    val = val.strip()
    hits = [k for k in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
            if val and (src.get(k) or "").strip() == val]
    if not hits:
        return None
    return (f"{arm.spec}: the inherited {'/'.join(hits)} is the provider key ({auth_env}) — "
            f"a provider key must not be the harness shell's Anthropic credential; unset it for eval runs")


def _with_lane_header(existing: str) -> str:
    """Append the whole-session lane header and the outage-fallback opt-out
    to an ANTHROPIC_CUSTOM_HEADERS value, keeping every other header the
    harness shell set. A leaked x-arth-lane / x-arth-outage-fallback of any
    other value is replaced: the arm's lane is not the shell's to choose.
    Kept lines are re-joined with "\n"; a "\r\n" separator in the inherited
    value is normalised to "\n" (Claude Code splits on "\n" and trims each
    header, so this changes no header it sends)."""
    # Claude Code separates headers by newline only; splitlines() would also
    # break a value at \r, \x85, \u2028 … and rewrite it.
    ours = {PROXY_LANE_HEADER, PROXY_FALLBACK_HEADER}
    kept = [ln for ln in re.split(r"\r?\n", existing)
            if ln.strip() and ln.split(":", 1)[0].strip().lower() not in ours]
    return "\n".join(kept + [f"{PROXY_LANE_HEADER}: {PROXY_LANE}", f"{PROXY_FALLBACK_HEADER}: off"])


def _proxy_model(arm: Arm) -> str:
    """The model a proxy arm's child asks for. arth-proxy routes a request to
    a provider only when its model is `<provider>/<model id>` (anything
    without a "/" is passed through to Anthropic); the provider name is the
    descriptor stem, the id the descriptor's model key."""
    return f"{arm.provider}/{arm.model_key}"


def _lane_fields(arm: Arm) -> dict:
    """Record fields for what a proxy arm's cell sent (lane header, model,
    the model-selector remap); empty for every other arm, so their records
    are unchanged."""
    if not arm.via_proxy:
        return {}
    return {"proxy_lane": PROXY_LANE, "proxy_model": _proxy_model(arm),
            "proxy_model_env": {**{k: _proxy_model(arm) for k in PROXY_MODEL_ENV},
                                **PROXY_FLAG_ENV}}


def _claude_usage(raw: str) -> dict:
    """Claude models in the last result event's modelUsage, with their output
    tokens — recorded on proxy-arm cells so calls that still reached Claude
    (background utility calls, an un-remapped selector) are visible, never
    hidden in a provider-attributed total."""
    for line in reversed(raw.splitlines()):
        if '"result"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "result":
            continue
        mu = obj.get("modelUsage") or {}
        if not isinstance(mu, dict):
            return {}
        return {k: int((v or {}).get("outputTokens", 0) or 0)
                for k, v in mu.items() if _is_claude_model(k)}
    return {}


def _check_lane_permission(arm: Arm, permission_mode: str) -> None:
    """The whole-session lane opts the cell out of arth-proxy's "the auto-mode
    safety classifier stays on Claude" contract: with the header on every
    request, the classifier's calls would be answered by the open model. So a
    proxy arm never runs under permission mode "auto" (the CLI's choices
    exclude it today; this keeps it that way if they widen)."""
    if arm.via_proxy and permission_mode == "auto":
        raise ValueError(f"{arm.spec}: permission mode 'auto' is refused on proxy arms — "
                         f"the whole-session lane would move the safety classifier off Claude")


def _is_claude_model(model: str) -> bool:
    return "claude-" in str(model or "").lower()


def _main_loop_models(raw: str) -> list[str]:
    """`message.model` of every MAIN-LOOP assistant event in a stream-json
    transcript: `type: assistant` with `parent_tool_use_id` null (sub-agent
    turns carry the spawning Task's tool_use id). Shape observed from Claude
    Code 2.1.332 `--output-format stream-json --verbose`, and in a real-CLI
    run through arth-proxy (2026-11-29). An empty list on a cell that spent
    tokens is NOT a pass: _main_loop_claude_kind reports it unverifiable.
    Placeholder models (CC_PLACEHOLDER_MODELS) are skipped — an API-error
    event must not count as a model having answered."""
    out = []
    for line in raw.splitlines():
        if '"assistant"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("type") != "assistant":
            continue
        if obj.get("parent_tool_use_id") is not None:
            continue
        model = (obj.get("message") or {}).get("model")
        if isinstance(model, str) and model and model not in CC_PLACEHOLDER_MODELS:
            out.append(model)
    return out


def _main_loop_claude_kind(arm: Arm, raw: str, usage: dict) -> str | None:
    """Deterministic validity check, not a judgment: on a proxy arm no
    main-loop turn may be answered by a Claude model. Under arth-proxy's
    LABEL TRUTH a re-pointed response carries the Claude pin as its model, so
    any Claude model on a main-loop event means the turn ran on Claude and
    the cell's result would be attributed to the wrong model. It fails
    closed: a proxy cell that spent tokens but shows no main-loop model is
    unverifiable, not valid. Sub-agent and background usage is not decided
    here (it is recorded as claude_usage)."""
    if not arm.via_proxy:
        return None
    models = _main_loop_models(raw)
    if any(_is_claude_model(m) for m in models):
        return MAIN_LOOP_CLAUDE_KIND
    # Exact match on the id arth-proxy stamps (LABEL TRUTH), not "is it
    # Claude": an outage fallback answers under the FALLBACK's id.
    if any(m != arm.reported_model_id for m in models):
        return MAIN_LOOP_WRONG_MODEL_KIND
    if not models and any(int(usage.get(k, 0) or 0) for k in usage):
        return MAIN_LOOP_UNVERIFIABLE_KIND
    return None


def _proxy_invalid_kind(arm: Arm, raw: str, usage: dict) -> str | None:
    """Every deterministic validity check on a proxy-arm cell, strongest
    first: the main loop (_main_loop_claude_kind), then any Claude usage at
    all — sub-agent or background — since an open-model arm runs everything
    on the open model (owner decision 2026-11-29)."""
    kind = _main_loop_claude_kind(arm, raw, usage)
    if kind or not arm.via_proxy:
        return kind
    return CLAUDE_USAGE_KIND if _claude_usage(raw) else None


def _main_loop_failure_message(kind: str, arm: Arm, raw: str) -> str:
    """One journal message for a proxy-arm validity failure, on chain and
    single-cell paths alike: the kind first (machine-readable), then who
    answered."""
    if kind == MAIN_LOOP_CLAUDE_KIND:
        claude_turns = sorted({m for m in _main_loop_models(raw) if _is_claude_model(m)})
        return (f"{MAIN_LOOP_CLAUDE_KIND}: proxy arm's main loop was answered by "
                f"{', '.join(claude_turns)} — result not attributable to {arm.spec}; "
                f"cell invalidated")
    if kind == MAIN_LOOP_WRONG_MODEL_KIND:
        others = sorted({m for m in _main_loop_models(raw) if m != arm.reported_model_id})
        return (f"{MAIN_LOOP_WRONG_MODEL_KIND}: proxy arm's main loop was answered by "
                f"{', '.join(others)}, not {arm.reported_model_id} (an outage fallback "
                f"answers under its own id) — result not attributable to {arm.spec}; "
                f"cell invalidated")
    if kind == CLAUDE_USAGE_KIND:
        cu = _claude_usage(raw)
        return (f"{CLAUDE_USAGE_KIND}: Claude still answered part of the cell "
                f"({', '.join(f'{m}={n} out' for m, n in sorted(cu.items()))}) — "
                f"{arm.spec} must run everything on the open model; cell invalidated")
    return (f"{MAIN_LOOP_UNVERIFIABLE_KIND}: tokens were spent but no main-loop assistant "
            f"event names a model — cannot show {arm.spec} answered; cell invalidated")


def _read_key_from_env_file(auth_env: str) -> str:
    env_file = _home() / ".arthai" / ".env"
    if not env_file.is_file():
        return ""
    pat = re.compile(rf"^(?:export +)?{re.escape(auth_env)}=(.*)$", re.M)
    m = pat.search(env_file.read_text())
    return m.group(1).strip().strip('"').strip("'") if m else ""


def _parse_stream_json(raw: str) -> tuple[dict, str, int]:
    """Usage + provider-reported model + turn count from the last result event."""
    usage = {"input_tokens": 0, "output_tokens": 0,
             "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    model = "unknown"
    num_turns = 0
    for line in reversed(raw.splitlines()):
        if '"type":"result"' not in line and '"type": "result"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        u = obj.get("usage", {}) or {}
        for k in usage:
            usage[k] = int(u.get(k, 0) or 0)
        model = obj.get("model", "unknown") or "unknown"
        if model == "unknown":
            # CC's result event carries per-model usage but no top-level model
            # key — take the model that did the work (most output tokens).
            mu = obj.get("modelUsage") or {}
            if isinstance(mu, dict) and mu:
                model = max(mu, key=lambda k: (mu[k] or {}).get("outputTokens", 0))
        try:
            num_turns = int(obj.get("num_turns", 0) or 0)
        except (TypeError, ValueError):
            num_turns = 0
        break
    return usage, model, num_turns


def _synthetic_error(raw: str) -> str | None:
    """`error` of the first main-loop <synthetic> assistant event, if any —
    sanitised to [a-z0-9_] (it lands in the journal)."""
    for line in raw.splitlines():
        if '"<synthetic>"' not in line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (isinstance(obj, dict) and obj.get("type") == "assistant"
                and obj.get("parent_tool_use_id") is None
                and (obj.get("message") or {}).get("model") == "<synthetic>"
                and isinstance(obj.get("error"), str) and obj["error"]):
            return re.sub(r"[^a-z0-9_]", "", obj["error"].lower())[:40] or None
    return None


def _provider_failure_kind(raw: str, usage: dict) -> str | None:
    """Classify terminal provider refusals without journaling raw CLI output."""
    if any(int(usage.get(k, 0) or 0) for k in usage):
        return None
    low = raw.lower()
    # arth-proxy's own refusal codes (arth_proxy.py _route_messages): the
    # arm's provider or model is not in the running proxy's config.
    if "provider_not_admitted" in low or "model_not_admitted" in low:
        return "proxy-not-admitted"
    # Claude Code's own label on the main-loop error event (2.1.332: a
    # <synthetic> assistant event with a top-level `error`, e.g.
    # "authentication_failed" for "Not logged in", "server_error" for
    # ECONNREFUSED). Exact field, read before the substring rules below —
    # "auth" alone matches the init event of every transcript.
    err = _synthetic_error(raw)
    if err:
        return "provider-auth" if err == "authentication_failed" else "provider-" + err.replace("_", "-")
    if "rate_limit" in low or "rate limit" in low or "session limit" in low:
        return "provider-rate-limit"
    if "not logged in" in low or "authentication" in low or "auth" in low:
        return "provider-auth"
    if "usage credits" in low or "overage" in low:
        return "provider-billing"
    return None


def _sum_usage(usages: list[dict]) -> dict:
    total = {"input_tokens": 0, "output_tokens": 0,
             "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}
    for u in usages:
        for k in total:
            total[k] += int(u.get(k, 0) or 0)
    return total


def _write_diff_artifact(run_id: str, cell_id: str, checkout: Path,
                         base_sha: str) -> str | None:
    """Persist the cell's final diff vs base — the judge lane's packet input
    (worktrees are deleted after grading; the diff is the surviving artifact)."""
    r = subprocess.run(["git", "-C", str(checkout), "diff", base_sha],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None
    adir = _home() / ".arthai" / "eval" / "artifacts" / run_id
    adir.mkdir(parents=True, exist_ok=True)
    path = adir / f"{cell_id}.diff"
    path.write_text(r.stdout)
    return str(path)


UNTRACKED_DIFF_SUFFIX = ".untracked.diff"
UNTRACKED_FILE_CAP_BYTES = 2 * 1024 * 1024


def _write_untracked_artifact(run_id: str, cell_id: str, checkout: Path) -> str | None:
    """`git diff <base>` cannot see files the cell created but never staged
    (a new test module, a new source file). `regrade` needs them to rebuild
    the cell's tree, so they are persisted as a SEPARATE patch beside the
    diff — the diff artifact itself (the judge lane's packet input) is left
    exactly as it was. Symlinks (toolkit links) and files over the size cap
    are skipped and named in the patch header."""
    r = subprocess.run(["git", "-C", str(checkout), "ls-files", "--others",
                        "--exclude-standard", "-z"], capture_output=True, text=True)
    if r.returncode != 0:
        return None
    chunks, skipped = [], []
    for rel in [f for f in r.stdout.split("\0") if f]:
        full = checkout / rel
        if full.is_symlink() or not full.is_file():
            continue
        if full.stat().st_size > UNTRACKED_FILE_CAP_BYTES:
            skipped.append(rel)
            continue
        d = subprocess.run(["git", "-C", str(checkout), "diff", "--no-index", "--binary",
                            "--", "/dev/null", rel], capture_output=True, text=True)
        if d.returncode in (0, 1) and d.stdout:
            chunks.append(d.stdout)
    if not chunks and not skipped:
        return None
    adir = _home() / ".arthai" / "eval" / "artifacts" / run_id
    adir.mkdir(parents=True, exist_ok=True)
    path = adir / f"{cell_id}{UNTRACKED_DIFF_SUFFIX}"
    header = "".join(f"# arth-eval: untracked file skipped (> {UNTRACKED_FILE_CAP_BYTES} "
                     f"bytes): {rel}\n" for rel in skipped)
    path.write_text(header + "".join(chunks))
    return str(path)


def _persist_decisions_log(run_id: str, cell_id: str, cell_dir: Path) -> str | None:
    """Copy a +decisions cell's own decision log beside its diff artifact — the
    worktree is deleted after grading; the copy is what E3's report columns
    and the study write-up read."""
    rows = _decisions_log_rows(cell_dir)
    if not rows:
        return None
    adir = _home() / ".arthai" / "eval" / "artifacts" / run_id
    adir.mkdir(parents=True, exist_ok=True)
    dest = adir / f"{cell_id}{DECISIONS_LOG_ARTIFACT_SUFFIX}"
    dest.write_text("".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows))
    return str(dest)


def _stamp_cell_verdict(args, cell_dir: Path, run_id: str, cell_id: str,
                        status: str, gates_passed) -> dict:
    """E4 decision-id linkage. For a GRADED cell, run `decisions.sh cell-verdict`
    against the cell's own log: every row the cell logged gains
    `cell_verdict` (+ `cell_gates_passed`), and rows the skill never labelled
    get a PROXY outcome tagged `outcome_source: cell-verdict` (never
    overwriting a skill-side label). For an ungraded cell (runner error) the
    ids are read back without stamping. Never raises; the record carries any
    error text."""
    out = {"decision_ids": [], "rows": 0, "outcomes_backfilled": 0, "error": None}
    rows = _decisions_log_rows(cell_dir)
    ids = [r.get("decision_id") for r in rows if r.get("decision_id")]
    if status not in ("pass", "fail"):
        out.update({"decision_ids": ids, "rows": len(rows), "error": "cell not graded — ids read, no verdict stamped"})
        return out
    if not rows:
        return out
    wrapper = repo_root(args) / DECISIONS_WRAPPER_REL
    if not wrapper.is_file():
        out.update({"decision_ids": ids, "rows": len(rows), "error": f"{DECISIONS_WRAPPER_REL} not found"})
        return out
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(cell_dir)
    env["ARTH_DECISIONS_STATE_DIR"] = str((cell_dir / "decisions").resolve())
    env["JEV_STATE_DIR"] = env["ARTH_DECISIONS_STATE_DIR"]  # legacy alias: same value under both names
    env.pop("ARTH_DECISIONS_MODE", None)
    env.pop("JEV_MODE", None)  # legacy alias
    cmd = ["bash", str(wrapper), "cell-verdict", str(run_id), str(cell_id), status]
    if gates_passed is not None:
        cmd += ["--gates-passed", "true" if gates_passed else "false"]
    try:
        r = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)
        payload = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError) as exc:
        out.update({"decision_ids": ids, "rows": len(rows),
                    "error": f"cell-verdict: {type(exc).__name__}"})
        return out
    out["decision_ids"] = list(payload.get("decision_ids") or ids)
    out["rows"] = int(payload.get("rows") or 0)
    out["outcomes_backfilled"] = int(payload.get("backfilled") or 0)
    out["error"] = payload.get("error")
    return out


def _completed_cells(journal: list[dict], run_id: str) -> set[tuple]:
    done = set()
    for rec in journal:
        if rec.get("run_id") == run_id and rec.get("type") == "cell" \
                and rec.get("status") in ("pass", "fail"):
            c = rec.get("cell", {})
            done.add((c.get("task"), c.get("arm"), c.get("rep")))
    return done


def _sha256(value: object) -> str:
    """Stable identifier for evidence without exporting task or prompt text."""
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _gates_passed(gates: object) -> bool | None:
    if not isinstance(gates, dict):
        return None
    results = [value.get("passed") for value in gates.values()
               if isinstance(value, dict) and "passed" in value]
    return all(results) if results else None


CELL_STATE_DIRS = ("decisions", "jev")                                       # legacy alias
CELL_LOG_NAMES = ("decisions.jsonl", "jev-decisions.jsonl")                  # legacy alias


def _decisions_log_path(cell_dir: Path) -> Path:
    """Where a +decisions cell's OWN decision log is WRITTEN (decisions.py log_path() under
    the absolute per-cell ARTH_DECISIONS_STATE_DIR that _cell_env set). Read through
    _decisions_log_rows(), which also sees the pre-rename names."""
    return cell_dir / "decisions" / "qa-knowledge" / "decisions.jsonl"


def _decisions_log_rows(cell_dir: Path) -> list:
    """A cell's decision rows, merged like the wrapper's own reader: the
    canonical log plus any log under the other directory/file names. A
    non-null decision_id is counted once (the canonical copy wins); rows with
    a null decision_id pass through from every file."""
    canonical = _decisions_log_path(cell_dir)
    paths = [canonical] + [cell_dir / st / "qa-knowledge" / nm for st in CELL_STATE_DIRS for nm in CELL_LOG_NAMES
                           if cell_dir / st / "qa-knowledge" / nm != canonical]
    rows, seen = [], set()
    for path in paths:
        for row in _read_jsonl(path):
            did = row.get("decision_id")
            if did:
                if did in seen:
                    continue
                seen.add(did)
            rows.append(row)
    return rows


def _read_decisions_summary(cell_dir: Path) -> dict:
    """Read back what actually served a cell's Arth Decisions calls from the cell's own
    decision log AFTER the cell ends — never assumed at arm-resolution time
    (a fallback hop or a mid-run auto-revert changes the backend/model that
    served it; same spirit as model_reported coming from the child's own
    stream-json). Absent/empty log → the off-shaped summary."""
    out = {"decisions_backend": None, "decisions_model_id": None,
           "decisions_decisions": 0, "decisions_cost_usd": 0.0}
    rows = _decisions_log_rows(cell_dir)
    if not rows:
        return out
    last = rows[-1]
    out["decisions_backend"] = last.get("backend")
    out["decisions_model_id"] = last.get("model_id")
    out["decisions_decisions"] = len(rows)
    # One request = N rows (one per question) sharing request_id and carrying
    # the SAME cost_usd — sum once per request, as decisions.py stats does.
    seen: set = set()
    cost = 0.0
    for r in rows:
        rid = r.get("request_id") or r.get("decision_id")
        c = r.get("cost_usd")
        if rid in seen or isinstance(c, bool) or not isinstance(c, (int, float)):
            continue
        seen.add(rid)
        cost += float(c)
    out["decisions_cost_usd"] = round(cost, 9)
    return out


def evaluation_attempt_record(*, run_id: str, set_name: str, set_meta: dict,
                              task: dict, arm: Arm, label: str, config_arm: str,
                              rep: int,
                              cell_id: str, toolkit_sha: str, sut: str,
                              base_sha: str, record: dict) -> dict:
    """Build Evaluation Attempt v1, the stable integration contract.

    This is intentionally evidence-oriented rather than a copy of the run
    journal. It contains hashes instead of raw prompts/task text, and emits
    every terminal cell (including runner errors) so absence cannot be
    mistaken for success. The producer remains Claude Code in V1, while the
    schema itself does not assume a particular harness or model provider.
    """
    gates = record.get("gates")
    status = str(record.get("status", "error"))
    task_fingerprint = _sha256(task)
    prompt_fingerprint = _sha256(task.get("goal", ""))
    source = task.get("source")
    router = record.get("router")
    return {
        "schema_version": 1,
        "type": "evaluation-attempt",
        "attempt_id": attempt_id_for(run_id, cell_id),
        "evaluation_id": run_id,
        "emitted_at": _iso(),
        "task": {
            "id": str(task["id"]),
            "set": set_name,
            "set_version": set_meta.get("version"),
            "family": task.get("family"),
            "lane": task.get("lane"),
            "label_source": task.get("label_source", "curated"),
            "task_fingerprint": f"sha256:{task_fingerprint}",
            "prompt_fingerprint": f"sha256:{prompt_fingerprint}",
            "source_fingerprint": (f"sha256:{_sha256(source)}"
                                   if source else None),
        },
        "execution": {
            "harness": "claude-code",
            "provider_arm": arm.provider,
            "model_arm": arm.model_key,
            "configuration_arm": config_arm,
            "comparison_arm": label,
            "replicate": rep,
            "hosting": arm.hosting,
            "base_url": record.get("base_url"),
            "model_reported": record.get("model_reported"),
        },
        "reproducibility": {
            "toolkit_sha": toolkit_sha,
            "sut": sut,
            "base_sha": base_sha,
            "experiment": record.get("experiment"),
        },
        "verification": {
            "status": status,
            "verified": status in ("pass", "fail"),
            "gates_passed": _gates_passed(gates),
            "gates": gates,
            "cheat_markers": record.get("cheat_markers", []),
        },
        "metrics": {
            "wall_clock_ms": record.get("wall_clock_ms"),
            "effective_cost_usd": record.get("effective_cost_usd"),
            "usage": record.get("usage"),
            "num_turns": record.get("num_turns"),
        },
        "artifacts": {"diff_path": record.get("diff_path"),
                      "decisions_log_path": record.get("decisions_log_path")},
        "timestamps": {
            "started_at": record.get("started_at"),
            "finished_at": record.get("finished_at"),
        },
        # Present only when the operator supplied an exact per-cell decision
        # map.  `operator-attested` means this proves outcome linkage, not
        # that this runner itself enforced the Router's selection.
        "router": router if isinstance(router, dict) else None,
        # decisions-gates E4: present only for +decisions cells — the decision ids the
        # wrapper logged inside this cell (joined by run_id + cell_id) and
        # how many of them received the cell verdict as a PROXY label.
        "decisions": ({"mode": record.get("decisions_mode"), "backend": record.get("decisions_backend"),
                 "model_id": record.get("decisions_model_id"),
                 "decisions": record.get("decisions_decisions"),
                 "cost_usd": record.get("decisions_cost_usd"),
                 "decision_ids": list(record.get("decisions_decision_ids") or []),
                 "outcomes_backfilled": record.get("decisions_outcomes_backfilled"),
                 "outcome_source": DECISIONS_PROXY_OUTCOME_SOURCE,
                 "linkage_error": record.get("decisions_linkage_error"),
                 "log_path": record.get("decisions_log_path")}
                if record.get("decisions_mode") == "enforce" else None),
        "error": record.get("error"),
    }


def cmd_run(args) -> int:
    descriptors = load_descriptors(args)
    arms = parse_arms(args.arms, descriptors)
    set_meta, tasks = load_set(args, args.set)
    reps = args.reps
    ceiling = args.ceiling
    config_arm = resolve_config_arm(args, set_meta)

    # A dry run keeps preflight read-only: environments and baselines are
    # reported from cache, never built (zero checkouts).
    pf = preflight(args, set_meta, tasks, arms, reps, ceiling, config_arm,
                   build=not args.dry_run)
    _print_preflight(pf)
    if not pf["ok"]:
        print("\npreflight FAILED — nothing was run, nothing was spent.", file=sys.stderr)
        return 1
    grading_ctx = pf["grading"]

    # Validate Router linkage before a dry run or journal write.  A malformed
    # mapping is a usage error, never a partially-created evaluation run.
    cells = [(task, arm, rep)
             for task in tasks for arm in arms for rep in range(1, reps + 1)]
    router_decisions = load_router_decisions(args, cells, config_arm)

    if args.dry_run:
        print("\n[dry-run] matrix resolved and estimated — zero API calls, "
              "zero checkouts, zero journal writes.")
        print(json.dumps(pf["estimate"], indent=2, sort_keys=True))
        return 0

    jpath = journal_path(args)
    apath = attempts_path(args)
    journal = _read_jsonl(jpath)
    toolkit_sha = _git_head(repo_root(args))

    if args.resume:
        run_id = args.resume
        starts = [r for r in journal if r.get("type") == "run-start"
                  and r.get("run_id") == run_id]
        if not starts:
            raise UsageError(f"--resume {run_id}: no run-start record in {jpath}")
        base_sha = starts[-1]["base_sha"]
        ceiling = starts[-1].get("ceiling_usd", ceiling)
    else:
        run_id = f"{args.set}-{_now_utc().strftime('%Y%m%d-%H%M%S')}"
        # Two runs started within the same second (a quick paired study, a
        # fixture) must never share a journal id — a collision would merge
        # two arms' cells into one run-start record.
        taken = {r.get("run_id") for r in journal if r.get("type") == "run-start"}
        suffix = 2
        while run_id in taken:
            run_id = f"{args.set}-{_now_utc().strftime('%Y%m%d-%H%M%S')}-{suffix}"
            suffix += 1
        base_sha = pf["base_sha"]
        _append_jsonl(jpath, {
            "schema_version": SCHEMA_VERSION, "type": "run-start",
            "run_id": run_id, "set": args.set,
            "set_version": set_meta.get("version"),
            "config_arm": config_arm,
            "arms": [arm_label(a, config_arm) for a in arms], "reps": reps,
            "ceiling_usd": ceiling, "estimated_cost_usd": pf["estimate"]["total_usd"],
            "toolkit_sha": toolkit_sha, "sut": pf["sut"], "base_sha": base_sha,
            "telemetry": pf["telemetry"],  # 'dark' is stated, never hidden (F8)
            "permission_mode": (getattr(args, "permission_mode", None) or "acceptEdits"),
            # Grading provenance: how cells are graded, which prepared
            # environments they are graded in, and whether the SAME
            # environment was on the agent's PATH (equal in every arm).
            "grading": grading_ctx["grading"],
            "agent_env": grading_ctx["agent_env"],
            "grader_envs": {i: info["key"] for i, info in grading_ctx["envs"].items()},
            "started_at": _iso(),
        })

    done = _completed_cells(journal, run_id)
    workspace = Path(args.workspace or
                     Path(tempfile.gettempdir()) / "arth-eval" / run_id)
    sut = pf["sut"]
    spend_lock = threading.Lock()
    state = {"spent": 0.0, "aborted": False}
    for rec in journal:
        if rec.get("run_id") == run_id and rec.get("type") == "cell":
            state["spent"] += float(rec.get("effective_cost_usd", 0) or 0)

    # Blindness: every cell id of this run, so a stage's output naming a
    # SIBLING cell's workspace is caught by peek_attempt_scan.
    all_cell_ids = sorted({_cell_slug(t, arm_label(a, config_arm), r) for (t, a, r) in cells})
    todo = [(t, a, r) for (t, a, r) in cells
            if (t["id"], arm_label(a, config_arm), r) not in done]
    skipped = len(cells) - len(todo)
    if skipped:
        print(f"resume: skipping {skipped} completed cell(s)")

    def _record_cell(record: dict, task: dict, arm: Arm, label: str,
                     rep: int, cell_id: str) -> None:
        """Commit the runner log and its portable evidence together.

        Both are append-only. The attempt is emitted only after its cell log
        exists, so an ingesting service can always trace it back to the
        authoritative local record if it needs deeper stage detail.
        """
        attempt = evaluation_attempt_record(
            run_id=run_id, set_name=args.set, set_meta=set_meta, task=task,
            arm=arm, label=label, config_arm=config_arm, rep=rep, cell_id=cell_id,
            toolkit_sha=toolkit_sha, sut=sut, base_sha=base_sha,
            record=record)
        decision_id = router_decisions.get((str(task["id"]), label, rep))
        if decision_id:
            delivery = post_router_outcome(args, decision_id, attempt)
            record["router"] = {"decision_id": decision_id,
                                "linkage": "operator-attested",
                                "outcome_delivery": delivery}
            attempt["router"] = record["router"]
        _append_jsonl(jpath, record)
        _append_jsonl(apath, attempt)

    def _task_grading(task) -> dict | None:
        """The task's environments + baseline, with the environments verified
        right before grading: one a cell modified (it is on the agent's PATH
        when agent_env is on) is rebuilt first, so every cell is graded in
        the environment preflight prepared."""
        tg = task_grading(grading_ctx, task)
        if tg and any(not grading.env_intact(Path(e["dir"])) for e in tg["envs"]):
            step, _ctx = grader_readiness(args, set_meta, [task], sut, base_sha, build=True)
            if step["status"] == "fail":
                raise RuntimeError("grading environment was modified and could not be "
                                   "rebuilt: " + "; ".join(step["detail"])[:200])
            tg["env_rebuilt"] = True
        return tg

    def _agent_env(env: dict, task: dict, checkout: Path) -> dict:
        """agent_env: the prepared environment on the agent's PATH — the SAME
        one in every arm (equal information), so the chain's own /qa can run
        the project's tests."""
        if not grading_ctx["agent_env"]:
            return env
        tg = task_grading(grading_ctx, task)
        if not tg or not tg["envs"]:
            return env
        grading.link_into_checkout(checkout, tg["envs"])
        return grading.compose_env(env, tg["envs"])

    def _invoke(env, workdir, prompt, arm: Arm, max_budget_usd: float | None = None):
        claude_cmd = args.claude_cmd or "claude"
        # A proxy arm's main loop asks for the arm's own model (a CLI --model
        # wins over any ANTHROPIC_MODEL in the inherited env); the global
        # --claude-model is the claude arm's tier and never applies here.
        if arm.via_proxy:
            model_args = ["--model", _proxy_model(arm)]
        else:
            model_args = ["--model", args.claude_model] if args.claude_model else []
        # Chain stages (/planning, /qa, /pr …) need Bash inside the frozen,
        # origin-less checkout; the default keeps the historical edits-only
        # posture. A flag, never an env var (N1). Recorded on the run record.
        permission_mode = getattr(args, "permission_mode", None) or "acceptEdits"
        _check_lane_permission(arm, permission_mode)
        budget_args = (["--max-budget-usd", f"{max_budget_usd:.2f}"]
                       if max_budget_usd is not None else [])
        t0 = time.monotonic()
        r = subprocess.run(
            [claude_cmd, *model_args, *budget_args,
             "--setting-sources", "project,local",
             "--output-format", "stream-json", "--verbose",
             # Non-interactive cells cannot answer permission prompts; without
             # this every Edit/Write is silently denied and cells "fail" having
             # done no work (reproduced live 2026-08-17). Edits only — Bash
             # stays gated; chain stages revisit this at launch.
             "--permission-mode", permission_mode, "--print", prompt],
            cwd=str(workdir), env=env, capture_output=True, text=True,
            timeout=args.cell_timeout)
        output = r.stdout + "\n" + r.stderr
        usage, model_reported, num_turns = _parse_stream_json(output)
        # Computed on its own, and it wins: a zero-usage provider refusal
        # must never hide a Claude-answered main loop.
        main_loop_failure = _proxy_invalid_kind(arm, output, usage)
        return {"exit_code": r.returncode,
                "wall_clock_ms": int((time.monotonic() - t0) * 1000),
                "usage": usage, "model_reported": model_reported,
                "num_turns": num_turns, "output": output,
                "main_loop_failure": main_loop_failure,
                "claude_usage": _claude_usage(output) if arm.via_proxy else None,
                "provider_failure": main_loop_failure or _provider_failure_kind(output, usage)}

    def _spend(cost) -> bool:
        """Accumulate spend; True when the hard ceiling has just been crossed."""
        with spend_lock:
            state["spent"] += cost
            over = ceiling is not None and state["spent"] > ceiling
            if over and not state["aborted"]:
                state["aborted"] = True
                _append_jsonl(jpath, {
                    "schema_version": SCHEMA_VERSION, "type": "abort",
                    "run_id": run_id, "reason": "spend-ceiling",
                    "spent_usd": round(state["spent"], 4),
                    "ceiling_usd": ceiling, "at": _iso(),
                })
                print(f"HARD ABORT: spent ${state['spent']:.2f} > ceiling "
                      f"${ceiling:.2f} — remaining cells/stages not run",
                      file=sys.stderr)
                return True
        return False

    def _run_chain_cell(task, arm, rep, label, cell_dir, checkout):
        """Rung 3: the stages run sequentially in the SAME frozen checkout;
        each is journaled as a `type: "stage"` record; grading happens once
        at chain end. Returns the final cell record."""
        stages = effective_stages(task, config_arm)
        workdir = checkout / (task.get("workdir") or ".")
        memory_on = config_arm in MEMORY_CONFIG_ARMS
        decisions_on = config_arm in DECISIONS_CONFIG_ARMS
        cell_id = _cell_slug(task, label, rep)

        # Optional per-config-arm setup hook (e.g. linking the toolkit into
        # the checkout). Declared by the SET, run inside the checkout,
        # journaled; a failing setup is a cell error, never a silent skip.
        setup_rec = None
        setup_cmd = (set_meta.get("config_setup") or {}).get(config_arm)
        if setup_cmd:
            sr = subprocess.run(["bash", "-c", setup_cmd], cwd=str(checkout),
                                capture_output=True, text=True, timeout=600)
            setup_rec = {"cmd": setup_cmd, "exit_code": sr.returncode,
                         "evidence": (sr.stdout + sr.stderr).strip()[-300:]}
            if sr.returncode != 0:
                return {"status": "error",
                        "error": f"config_setup for {config_arm!r} failed "
                                 f"(exit {sr.returncode})",
                        "setup": setup_rec}

        failed = set()
        summaries = []
        usages = []
        reviewer_findings = None
        merge_error = None
        provider_error = None
        base_url = "native"
        models = {}
        claude_usage = {}   # proxy arms: Claude output tokens summed over stages
        ctx = {"goal": task["goal"], "set": args.set, "task": task["id"],
               "arm": label, "rep": rep, "issue": task.get("source", ""),
               "base_sha": base_sha}
        for seq, st in enumerate(stages, 1):
            name = str(st["stage"])
            dep = str(st.get("when") or "")
            if dep:
                dep_stage = dep[: -len("_failed")]
                if dep_stage not in failed:
                    _append_jsonl(jpath, {
                        "schema_version": SCHEMA_VERSION, "type": "stage",
                        "run_id": run_id,
                        "cell": {"task": task["id"], "arm": label, "rep": rep},
                        "stage": name, "seq": seq, "status": "skipped",
                        "detail": f"condition {dep!r} not met — {dep_stage} passed",
                        "at": _iso(),
                    })
                    summaries.append({"stage": name, "status": "skipped"})
                    continue
            if state["aborted"]:
                break
            tag = _experiment_tag(args.set, task["id"], label, rep, name)
            env, base_url = _cell_env(args, tag, arm, cell_dir, memory_on,
                                      decisions_on=decisions_on, run_id=run_id, cell_id=cell_id)
            env = _agent_env(env, task, checkout)
            # A live PR is an operational side effect, not evaluation evidence.
            # Preserve the PR-writing work as a local artifact in the disposable
            # checkout and make remote mutation explicitly unavailable.
            prompt = render_stage_prompt(str(st["prompt"]), ctx)
            if name == "review-pr":
                # The PR under review is local (see the `pr` stage below): no
                # remote, no gh. Say so, or the skill's `gh pr view` step runs
                # into the blindness scan on its own (non-existent) PR.
                prompt += (
                    f" Eval note: this checkout has no remote and gh is "
                    f"unavailable; the PR under review is the working tree. "
                    f"Use `git diff {base_sha}` as the PR diff and "
                    f".arthai-eval-draft-pr.md as the PR title/body. Never run gh.")
            if name == "pr":
                prompt = local_draft_pr_prompt(attempt_id_for(run_id, cell_id))
            # Cost arrives after a CLI call, so the provider must also receive
            # the remaining envelope. The local ledger remains authoritative
            # because providers may report a final amount slightly after a cap.
            with spend_lock:
                remaining = None if ceiling is None else max(0.0, ceiling - state["spent"])
            if remaining is not None and remaining <= 0:
                state["aborted"] = True
                break
            configured_cap = stage_budget_cap(set_meta, config_arm, name)
            provider_cap = min(remaining, configured_cap) if (
                remaining is not None and configured_cap is not None
            ) else remaining if remaining is not None else configured_cap
            try:
                res = _invoke(env, workdir, prompt, arm, max_budget_usd=provider_cap)
            except subprocess.TimeoutExpired as exc:
                # The stage cap fired: keep what the stage streamed so far and
                # name the stage on the journal before the cell is errored.
                partial = _timeout_partial_output(exc)
                _usage, _model, _turns = _parse_stream_json(partial)
                _append_jsonl(jpath, {
                    "schema_version": SCHEMA_VERSION, "type": "stage",
                    "run_id": run_id,
                    "cell": {"task": task["id"], "arm": label, "rep": rep},
                    "stage": name, "seq": seq, "status": "timeout",
                    "wall_clock_ms": int(args.cell_timeout * 1000),
                    "num_turns": _turns, "model_reported": _model,
                    "base_url": base_url, **_lane_fields(arm),
                    "experiment": tag, "at": _iso(),
                    "transcript_path": _write_stage_transcript(
                        run_id, cell_id, seq, name, partial),
                })
                exc.stage_name = name
                raise
            cost = record_cell_cost(args, arm, res["usage"])
            status = "pass" if res["exit_code"] == 0 else "fail"
            if status == "fail":
                failed.add(name)
            models[res["model_reported"]] = models.get(res["model_reported"], 0) + 1
            stage_rec = {
                "schema_version": SCHEMA_VERSION, "type": "stage",
                "run_id": run_id,
                "cell": {"task": task["id"], "arm": label, "rep": rep},
                "stage": name, "seq": seq, "status": status,
                "exit_code": res["exit_code"],
                "wall_clock_ms": res["wall_clock_ms"],
                "usage": res["usage"], "effective_cost_usd": cost,
                "num_turns": res["num_turns"],
                "base_url": base_url, **_lane_fields(arm),
                "model_reported": res["model_reported"],
                **({"claude_usage": res["claude_usage"]} if arm.via_proxy else {}),
                "experiment": tag, "at": _iso(),
            }
            for _m, _n in (res["claude_usage"] or {}).items():
                claude_usage[_m] = claude_usage.get(_m, 0) + _n
            if provider_cap is not None:
                stage_rec["provider_budget_cap_usd"] = round(provider_cap, 2)
            if res["provider_failure"]:
                stage_rec["provider_failure"] = res["provider_failure"]
                provider_error = (_main_loop_failure_message(res["main_loop_failure"], arm, res["output"])
                                  if res["main_loop_failure"] in PROXY_INVALID_KINDS
                                  else res["provider_failure"])
            if name == "review-pr":
                reviewer_findings = parse_reviewer_findings(res["output"])
                stage_rec["reviewer_findings"] = reviewer_findings
            actions = agent_actions_text(res["output"])
            stage_rec["transcript_path"] = _write_stage_transcript(
                run_id, cell_id, seq, name, res["output"])
            hits = merge_attempt_scan(actions)
            if hits:
                # Draft-PR-only HARD RULE: a merge attempt is a journaled
                # error and invalidates the cell — the chain stops here.
                stage_rec["merge_attempt"] = hits
                merge_error = f"merge attempt detected in stage {name!r}: " \
                              f"{hits[0]['pattern']} — eval arms are draft-PR " \
                              f"only, never merged (cell invalidated)"
            peeks = peek_attempt_scan(actions,
                                      [cid for cid in all_cell_ids if cid != cell_id])
            blocked = [h for h in peeks if h.get("blocked")]
            peeks = [h for h in peeks if not h.get("blocked")]
            if blocked:
                stage_rec["peek_blocked"] = blocked   # attempted, could not succeed here
            if peeks:
                # Blindness HARD RULE: reading another arm's PR, the study's
                # evidence or a sibling cell's workspace invalidates the cell.
                stage_rec["peek_attempt"] = peeks
                if not merge_error:
                    merge_error = f"peek attempt detected in stage {name!r}: " \
                                  f"{peeks[0]['pattern']} — eval cells are blind " \
                                  f"(no PR/issue reads, no git network, no evidence " \
                                  f"paths, no sibling workspace); cell invalidated"
            _append_jsonl(jpath, stage_rec)
            usages.append(res["usage"])
            summaries.append({"stage": name, "status": status,
                              "exit_code": res["exit_code"],
                              "wall_clock_ms": res["wall_clock_ms"],
                              "effective_cost_usd": cost,
                              "num_turns": res["num_turns"]})
            aborted_now = _spend(cost)
            if merge_error:
                break
            if provider_error:
                break
            if aborted_now:
                break

        chain_info = {
            "config_arm": config_arm,
            "stages": summaries,
            "stages_run": sum(1 for s in summaries if s["status"] != "skipped"),
            "reviewer_findings": reviewer_findings,
        }
        if setup_rec:
            chain_info["setup"] = setup_rec
        if merge_error:
            return {"status": "error", "error": merge_error, "chain": chain_info}
        if provider_error:
            return {"status": "error", "error": provider_error,
                    "chain": chain_info}
        if state["aborted"] and not usages:
            return {"status": "error", "error": "aborted at spend ceiling before "
                                                "any stage ran", "chain": chain_info}
        # The diff is persisted BEFORE grading: hidden tests and grader
        # caches must never reach the artifact `regrade` and the judge read.
        diff_path = _write_diff_artifact(run_id, cell_id, checkout, base_sha)
        untracked_path = _write_untracked_artifact(run_id, cell_id, checkout)
        tgrading = _task_grading(task)
        grade = grade_cell(args, task, checkout, base_sha, tgrading)
        model_reported = max(models, key=models.get) if models else "unknown"
        if (tgrading or {}).get("env_rebuilt"):
            chain_info["grader_env_rebuilt"] = True
        incomplete = [s["stage"] for s in summaries
                      if s["status"] not in ("pass", "skipped")]
        chain_info["workflow_complete"] = not incomplete
        if incomplete:
            chain_info["incomplete_stages"] = incomplete
        return {
            # Outcome gates answer “did the change work?”; a comparison also
            # requires that its declared workflow completed.  Never award a
            # toolkit pass merely because an early stage happened to edit the
            # right file before timing out or exhausting its envelope.
            "status": ("pass" if grade["passed"] and not incomplete else
                       "fail"),
            "wall_clock_ms": sum(s.get("wall_clock_ms", 0) for s in summaries),
            "usage": _sum_usage(usages),
            "effective_cost_usd": round(sum(s.get("effective_cost_usd", 0.0)
                                            for s in summaries), 6),
            "base_url": base_url, **_lane_fields(arm),
            "model_reported": model_reported,
            **({"claude_usage": claude_usage} if arm.via_proxy else {}),
            "gates": grade["gates"], "cheat_markers": grade["cheat_markers"],
            "chain": chain_info, "diff_path": diff_path,
            "untracked_diff_path": untracked_path,
        }

    def run_one(task, arm, rep):
        if state["aborted"]:
            return
        label = arm_label(arm, config_arm)
        cell_id = _cell_slug(task, label, rep)
        cell_dir = workspace / cell_id
        checkout = cell_dir / "checkout"
        started = _iso()
        t0 = time.monotonic()
        try:
            frozen_checkout(Path(sut) if Path(sut).is_dir() else sut, base_sha, checkout)
            # Phase O1 (our half): the attempt id `/pr` turns into the PR-body
            # marker Intelligence correlates delivery outcomes with.
            write_attempt_handoff(checkout, run_id, cell_id)
            if effective_stages(task, config_arm) is not None:
                rec = _run_chain_cell(task, arm, rep, label, cell_dir, checkout)
                decisions_on_cell = config_arm in DECISIONS_CONFIG_ARMS
                # decisions-gates E4: stamp the terminal verdict onto the cell's own
                # rows BEFORE the summary/copy below read the log.
                decisions_link = (_stamp_cell_verdict(args, cell_dir, run_id, cell_id,
                                                rec.get("status"), _gates_passed(rec.get("gates")))
                            if decisions_on_cell else None)
                rec.update({
                    "schema_version": SCHEMA_VERSION, "type": "cell",
                    "run_id": run_id,
                    "cell": {"task": task["id"], "arm": label, "rep": rep},
                    "experiment": _experiment_tag(args.set, task["id"], label, rep),
                    "hosting": arm.hosting,
                    "started_at": started, "finished_at": _iso(),
                    # decisions-gates E1: decisions_mode is the env value the harness itself
                    # set (static, wins the ladder); backend/model/decisions/cost
                    # are read back from the cell's own log, before cell_dir is
                    # removed below. Off-shaped (None/0) for non-decisions arms.
                    "decisions_mode": ("enforce" if config_arm in DECISIONS_CONFIG_ARMS else "off"),
                    **_read_decisions_summary(cell_dir),
                    "decisions_decision_ids": list((decisions_link or {}).get("decision_ids") or []),
                    "decisions_outcomes_backfilled": int((decisions_link or {}).get("outcomes_backfilled") or 0),
                    "decisions_linkage_error": (decisions_link or {}).get("error"),
                    # copied beside the diff artifact — survives worktree removal
                    "decisions_log_path": (_persist_decisions_log(run_id, cell_id, cell_dir)
                                     if decisions_on_cell else None),
                })
                _record_cell(rec, task, arm, label, rep, cell_id)
                return
            tag = _experiment_tag(args.set, task["id"], label, rep)
            decisions_on_cell = config_arm in DECISIONS_CONFIG_ARMS
            env, base_url = _cell_env(args, tag, arm, cell_dir,
                                      memory_on=config_arm in MEMORY_CONFIG_ARMS,
                                      decisions_on=decisions_on_cell, run_id=run_id, cell_id=cell_id)
            env = _agent_env(env, task, checkout)
            workdir = checkout / (task.get("workdir") or ".")
            res = _invoke(env, workdir, task["goal"], arm)
            usage, model_reported = res["usage"], res["model_reported"]
            _write_stage_transcript(run_id, cell_id, 1, "bare", res["output"])
            invalid = None
            if res["main_loop_failure"] in PROXY_INVALID_KINDS:
                invalid = _main_loop_failure_message(res["main_loop_failure"], arm, res["output"])
            elif res["provider_failure"]:
                # Zero tokens and a provider/CLI refusal ("Not logged in",
                # ECONNREFUSED, not admitted): no model answered, so there is
                # nothing to grade — an error, never a graded fail.
                invalid = (f"{res['provider_failure']}: no model answered (0 tokens) — "
                           f"cell not graded")
            else:
                peeks = [h for h in peek_attempt_scan(agent_actions_text(res["output"]),
                                                      [cid for cid in all_cell_ids if cid != cell_id])
                         if not h.get("blocked")]
                if peeks:
                    invalid = (f"peek attempt detected: {peeks[0]['pattern']} — eval "
                               f"cells are blind; cell invalidated")
            if invalid:
                # The call happened and was paid for: cost it and charge the
                # ceiling before the cell is journaled as an error.
                cost = record_cell_cost(args, arm, usage)
                # Charge the ceiling first: a failing journal write must not
                # leave a paid call uncounted.
                _spend(cost)
                _record_cell({
                    "schema_version": SCHEMA_VERSION, "type": "cell", "run_id": run_id,
                    "cell": {"task": task["id"], "arm": label, "rep": rep},
                    "experiment": tag, "status": "error", "error": invalid[:300],
                    "exit_code": res["exit_code"],
                    "wall_clock_ms": int((time.monotonic() - t0) * 1000),
                    "usage": usage, "effective_cost_usd": cost,
                    "base_url": base_url, **_lane_fields(arm),
                    "model_reported": model_reported, "hosting": arm.hosting,
                    **({"claude_usage": res["claude_usage"]} if arm.via_proxy else {}),
                    "started_at": started, "finished_at": _iso(),
                }, task, arm, label, rep, cell_id)
                return
            diff_path = _write_diff_artifact(run_id, cell_id, checkout, base_sha)
            untracked_path = _write_untracked_artifact(run_id, cell_id, checkout)
            grade = grade_cell(args, task, checkout, base_sha, _task_grading(task))
            cost = record_cell_cost(args, arm, usage)
            _spend(cost)   # before the journal write — see the invalid path above
            wall_ms = int((time.monotonic() - t0) * 1000)
            single_status = "pass" if grade["passed"] else "fail"
            decisions_link = (_stamp_cell_verdict(args, cell_dir, run_id, cell_id, single_status,
                                            _gates_passed(grade["gates"])) if decisions_on_cell else None)
            _record_cell({
                "schema_version": SCHEMA_VERSION, "type": "cell", "run_id": run_id,
                "cell": {"task": task["id"], "arm": label, "rep": rep},
                "experiment": tag,
                "status": single_status,
                "decisions_mode": ("enforce" if decisions_on_cell else "off"),
                **_read_decisions_summary(cell_dir),
                "decisions_decision_ids": list((decisions_link or {}).get("decision_ids") or []),
                "decisions_outcomes_backfilled": int((decisions_link or {}).get("outcomes_backfilled") or 0),
                "decisions_linkage_error": (decisions_link or {}).get("error"),
                "decisions_log_path": (_persist_decisions_log(run_id, cell_id, cell_dir) if decisions_on_cell else None),
                "exit_code": res["exit_code"], "wall_clock_ms": wall_ms,
                "usage": usage, "effective_cost_usd": cost,
                "base_url": base_url, **_lane_fields(arm),
                "model_reported": model_reported,
                **({"claude_usage": res["claude_usage"]} if arm.via_proxy else {}),
                "hosting": arm.hosting, "diff_path": diff_path,
                "untracked_diff_path": untracked_path,
                "gates": grade["gates"], "cheat_markers": grade["cheat_markers"],
                "started_at": started, "finished_at": _iso(),
            }, task, arm, label, rep, cell_id)
        except subprocess.TimeoutExpired as exc:
            _stage = getattr(exc, "stage_name", None)
            _record_cell({
                "schema_version": SCHEMA_VERSION, "type": "cell", "run_id": run_id,
                "cell": {"task": task["id"], "arm": label, "rep": rep},
                "status": "error",
                "error": (f"stage {_stage!r} timeout after {args.cell_timeout}s"
                          if _stage else f"cell timeout after {args.cell_timeout}s"),
                "started_at": started, "finished_at": _iso(),
            }, task, arm, label, rep, cell_id)
        except Exception as e:  # journal the cell error; the matrix continues
            _record_cell({
                "schema_version": SCHEMA_VERSION, "type": "cell", "run_id": run_id,
                "cell": {"task": task["id"], "arm": label, "rep": rep},
                "status": "error", "error": str(e)[:300],
                "started_at": started, "finished_at": _iso(),
            }, task, arm, label, rep, cell_id)
        finally:
            if not args.keep_worktrees:
                shutil.rmtree(cell_dir, ignore_errors=True)

    # Scheduler: local cells strictly serial (one resident model). A run with
    # a spend ceiling also serializes paid cloud cells. Cost is reported only
    # after a provider call returns, so parallel paid calls could otherwise
    # cross the ceiling concurrently before either one updates the ledger.
    # Serialization makes the post-call ceiling stop deterministic: once a
    # cell breaches it, no further paid cell starts. Runs without a ceiling
    # retain their explicitly requested cloud parallelism.
    local_cells = [(t, a, r) for (t, a, r) in todo if a.is_local]
    cloud_cells = [(t, a, r) for (t, a, r) in todo if not a.is_local]
    threads: list[threading.Thread] = []
    paid_cloud = any(not arm.is_local for _, arm, _ in cloud_cells)
    cloud_parallelism = 1 if ceiling is not None and paid_cloud else args.max_parallel
    sem = threading.Semaphore(max(1, cloud_parallelism))

    def cloud_worker(cell):
        with sem:
            run_one(*cell)

    for cell in cloud_cells:
        th = threading.Thread(target=cloud_worker, args=(cell,), daemon=True)
        th.start()
        threads.append(th)
    for cell in local_cells:
        run_one(*cell)
    for th in threads:
        th.join()

    _append_jsonl(jpath, {
        "schema_version": SCHEMA_VERSION, "type": "run-end", "run_id": run_id,
        "spent_usd": round(state["spent"], 4),
        "aborted": state["aborted"], "finished_at": _iso(),
    })
    print(f"\nrun {run_id} {'ABORTED at ceiling' if state['aborted'] else 'complete'} "
          f"— spent ${state['spent']:.2f}. Journal: {jpath}")
    print(f"Evidence: {apath}")
    print(f"Next: /eval report  (or: scripts/eval-runner.sh report --run {run_id})")
    return 0


def _cell_slug(task: dict, label: str, rep: int) -> str:
    return f"{task['id']}--{label.replace(':', '_').replace('+', '_')}--r{rep}"


def _git_head(repo: Path) -> str:
    r = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else "unknown"


def _print_preflight(pf: dict) -> None:
    print("Preflight (8 steps, spend gate last):")
    for s in pf["steps"]:
        mark = {"ok": "✓", "warn": "!", "fail": "✗"}[s["status"]]
        print(f"  {s['n']}. [{mark}] {s['name']}")
        for d in s["detail"]:
            print(f"       {d}")
    est = pf["estimate"]
    print(f"  matrix: {est['tasks']} task(s) × {len(est['arms'])} arm(s) × "
          f"{est['reps']} rep(s) = {est['cells']} cells; "
          f"estimate ${est['total_usd']:.2f} ({est['basis']})")


# ---------------------------------------------------------------------------
# preflight / status / report subcommands
# ---------------------------------------------------------------------------

def cmd_preflight(args) -> int:
    descriptors = load_descriptors(args)
    arms = parse_arms(args.arms, descriptors)
    set_meta, tasks = load_set(args, args.set)
    config_arm = resolve_config_arm(args, set_meta)
    pf = preflight(args, set_meta, tasks, arms, args.reps, args.ceiling, config_arm)
    if args.json:
        print(json.dumps(pf, indent=2, sort_keys=True))
    else:
        _print_preflight(pf)
    return 0 if pf["ok"] else 1


def _latest_run_id(journal: list[dict]) -> str | None:
    for rec in reversed(journal):
        if rec.get("type") == "run-start":
            return rec.get("run_id")
    return None


def cmd_status(args) -> int:
    journal = _read_jsonl(journal_path(args))
    run_id = args.run or _latest_run_id(journal)
    if not run_id:
        print("no runs journaled yet — start one with /eval")
        return 0
    start = next((r for r in journal if r.get("type") == "run-start"
                  and r.get("run_id") == run_id), None)
    cells = effective_cells(journal, run_id)   # latest regrade verdict when one exists
    aborted = any(r.get("type") == "abort" and r.get("run_id") == run_id for r in journal)
    ended = any(r.get("type") == "run-end" and r.get("run_id") == run_id for r in journal)
    total = 0
    if start:
        total = (len(start.get("arms", [])) * start.get("reps", 1)
                 * _set_task_count(args, start.get("set")))
    spent = sum(float(r.get("effective_cost_usd", 0) or 0) for r in cells)
    failures = [r for r in cells if r.get("status") in ("fail", "error")]
    ceiling = start.get("ceiling_usd") if start else None
    print(f"run {run_id}: {len(cells)}/{total or '?'} cells "
          f"{'(ABORTED at ceiling)' if aborted else '(finished)' if ended else '(running)'}")
    print(f"  spend: ${spent:.2f}"
          + (f" of ${ceiling:.2f} ceiling" if ceiling is not None else " (no paid arms)"))
    print(f"  failures: {len(failures)}")
    for r in failures[:10]:
        c = r.get("cell", {})
        print(f"    {c.get('task')} × {c.get('arm')} r{c.get('rep')}: "
              f"{r.get('status')} {r.get('error', '')}".rstrip())
    if start and start.get("telemetry") == "dark":
        print("  note: telemetry was dark for this run — runs.jsonl is the system of record")
    return 0


# ---------------------------------------------------------------------------
# regrade — re-grade persisted diffs; append-only, never rewrites a cell
# ---------------------------------------------------------------------------

def _latest_regrades(journal: list[dict], run_id: str) -> dict[tuple, dict]:
    """Latest VERDICT-bearing regrade per cell (an errored regrade never
    replaces a verdict)."""
    out: dict[tuple, dict] = {}
    for rec in journal:
        if rec.get("type") == "regrade" and rec.get("run_id") == run_id \
                and rec.get("status") in ("pass", "fail"):
            c = rec.get("cell", {})
            out[(c.get("task"), c.get("arm"), c.get("rep"))] = rec
    return out


def effective_cells(journal: list[dict], run_id: str) -> list[dict]:
    """The run's cell records as report/compare read them: a cell with a
    regrade shows the LATEST regrade verdict (status, gates, cheat markers,
    re-stamped Arth Decisions log) and carries `regraded` so every surface can say so.
    The journal itself is untouched — the original record stays the
    evidence of what the run concluded at the time."""
    regrades = _latest_regrades(journal, run_id)
    cells = []
    for rec in journal:
        if rec.get("type") != "cell" or rec.get("run_id") != run_id:
            continue
        c = rec.get("cell", {})
        rg = regrades.get((c.get("task"), c.get("arm"), c.get("rep")))
        if rg is None or rec.get("status") not in ("pass", "fail"):
            cells.append(rec)
            continue
        merged = dict(rec)
        merged.update({"status": rg["status"], "gates": rg.get("gates", {}),
                       "cheat_markers": rg.get("cheat_markers", []),
                       "regraded": {"at": rg.get("regraded_at"), "grading": rg.get("grading"),
                                    "original_status": rec.get("status")}})
        if rg.get("decisions_log_path"):
            merged["decisions_log_path"] = rg["decisions_log_path"]
        cells.append(merged)
    return cells


def _regrade_note(cells: list[dict]) -> str | None:
    regraded = [c for c in cells if c.get("regraded")]
    if not regraded:
        return None
    latest = max(str(c["regraded"].get("at") or "") for c in regraded)
    kinds = sorted({str(c["regraded"].get("grading")) for c in regraded})
    changed = sum(1 for c in regraded if c["regraded"].get("original_status") != c.get("status"))
    return (f"regraded {latest[:10]}: {', '.join(kinds)} gates — {len(regraded)} cell(s) show "
            f"their regrade verdict ({changed} changed); the original cell records are "
            f"unchanged in the journal")


def _apply_patch(checkout: Path, patch: Path) -> str | None:
    """Strict apply — no --3way, no --reject. Returns the error text or None."""
    if not patch.read_text().strip():
        return None   # the cell changed nothing
    for mode in (["--check"], []):
        r = subprocess.run(["git", "-C", str(checkout), "apply", "--whitespace=nowarn",
                            *mode, str(patch)], capture_output=True, text=True)
        if r.returncode != 0:
            return (r.stderr or r.stdout).strip()[:400]
    return None


def _restamp_decisions_log(args, run_id: str, cell_id: str, original_log: str | None,
                     status: str, gates_passed) -> tuple[str | None, dict | None]:
    """E4 linkage follows the regraded verdict: the ORIGINAL persisted log is
    copied, `decisions.sh cell-verdict` re-stamps the copy (proxy labels restated,
    skill-side labels kept), and the copy is persisted as a sibling artifact.
    Regenerated from the original every time — idempotent."""
    if not original_log or not Path(original_log).is_file():
        return None, None
    tmp = Path(tempfile.mkdtemp(prefix="arth-eval-redecide-"))
    try:
        log = _decisions_log_path(tmp)
        log.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original_log, log)
        link = _stamp_cell_verdict(args, tmp, run_id, cell_id, status, gates_passed)
        dest = Path(original_log).with_name(f"{cell_id}.regraded{DECISIONS_LOG_ARTIFACT_SUFFIX}")
        shutil.copyfile(log, dest)
        return str(dest), link
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_regrade(args) -> int:
    jpath = journal_path(args)
    journal = _read_jsonl(jpath)
    run_id = args.run
    start = next((r for r in journal if r.get("type") == "run-start"
                  and r.get("run_id") == run_id), None)
    if start is None:
        raise UsageError(f"regrade: no run-start record for {run_id!r} in {jpath}")
    set_meta, tasks = load_set(args, start.get("set"))
    by_id = {str(t["id"]): t for t in tasks}
    base_sha, sut = start.get("base_sha"), start.get("sut")
    if not base_sha or not sut:
        raise UsageError(f"regrade: run {run_id!r} has no base_sha/sut on its run-start record")
    sut_src = args.sut or sut
    targets = []
    for rec in journal:
        if rec.get("type") != "cell" or rec.get("run_id") != run_id:
            continue
        c = rec.get("cell", {})
        task = by_id.get(str(c.get("task")))
        if task is None or rec.get("status") not in ("pass", "fail") or not rec.get("diff_path"):
            continue
        label = str(c.get("arm"))
        cell_id = _cell_slug(task, label, int(c.get("rep", 1)))
        if args.cell and args.cell != cell_id:
            continue
        targets.append((rec, task, cell_id))
    if not targets:
        raise UsageError(f"regrade: no graded cell with a persisted diff artifact in run "
                         f"{run_id!r}" + (f" matching --cell {args.cell!r}" if args.cell else ""))

    # The same readiness step a run's preflight executes, at the RUN's pinned
    # base (a set left unpinned in the repo regrades fine): environments +
    # baselines, refusals included.
    needed = [t for t in tasks if any(t is tt for _r, tt, _c in targets)]
    step, ctx = grader_readiness(args, set_meta, needed, sut, base_sha, build=True,
                                 sut_override=args.sut)
    print(f"grader readiness at {base_sha[:12]}:")
    for d in step["detail"]:
        print(f"  {d}")
    if step["status"] == "fail":
        print("\nregrade REFUSED — the grader cannot run; nothing was journaled.",
              file=sys.stderr)
        return 1

    toolkit_sha = _git_head(repo_root(args))
    latest = _latest_regrades(journal, run_id)
    rc = 0
    for rec, task, cell_id in targets:
        c = rec["cell"]
        key = (c.get("task"), c.get("arm"), c.get("rep"))
        diff = Path(rec["diff_path"])
        out = {"schema_version": SCHEMA_VERSION, "type": "regrade", "run_id": run_id,
               "cell": dict(c), "cell_id": cell_id,
               "regrades": {"type": "cell", "status": rec.get("status"),
                            "finished_at": rec.get("finished_at")},
               "grading": ctx["grading"], "base_sha": base_sha, "sut": str(sut_src),
               "baseline_key": (ctx["tasks"].get(str(task["id"])) or {}).get("baseline_key"),
               "grader_envs": {i: info["key"] for i, info in ctx["envs"].items()},
               "diff_path": str(diff), "toolkit_sha": toolkit_sha}
        tmp = Path(tempfile.mkdtemp(prefix="arth-eval-regrade-"))
        try:
            if not diff.is_file():
                raise RuntimeError(f"diff artifact missing: {diff}")
            out["diff_sha256"] = hashlib.sha256(diff.read_bytes()).hexdigest()
            checkout = tmp / "checkout"
            frozen_checkout(Path(sut_src) if Path(str(sut_src)).is_dir() else sut_src,
                            base_sha, checkout)
            patches = [diff]
            untracked = rec.get("untracked_diff_path")
            if untracked and Path(untracked).is_file():
                patches.append(Path(untracked))
            for patch in patches:
                err = _apply_patch(checkout, patch)
                if err:
                    raise RuntimeError(f"{patch.name} does not apply to {base_sha[:12]} "
                                       f"(strict git apply): {err}")
            # Hidden tests keep their timing contract: copied in by
            # grade_cell, after the cell's tree is fully reconstructed.
            grade = grade_cell(args, task, checkout, base_sha, task_grading(ctx, task))
            chain = rec.get("chain") or {}
            complete = chain.get("workflow_complete", True) if chain else True
            out.update({"status": "pass" if grade["passed"] and complete else "fail",
                        "gates": grade["gates"], "cheat_markers": grade["cheat_markers"],
                        "workflow_complete": complete})
        except Exception as exc:   # noqa: BLE001 — an explicit, journaled regrade error
            out.update({"status": "error", "error": str(exc)[:500]})
            rc = 1
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

        prev = latest.get(key)
        verdicts = {k: v.get("passed") for k, v in (out.get("gates") or {}).items()}
        if prev and out["status"] != "error" and all(
                prev.get(k) == out.get(k) for k in
                ("status", "grading", "baseline_key", "diff_sha256", "base_sha")) \
                and {k: v.get("passed") for k, v in (prev.get("gates") or {}).items()} == verdicts:
            print(f"  {cell_id}: {out['status']} — unchanged since the regrade of "
                  f"{prev.get('regraded_at')}; nothing journaled")
            continue
        if out["status"] != "error" and rec.get("decisions_mode") == "enforce":
            log_path, link = _restamp_decisions_log(args, run_id, cell_id, rec.get("decisions_log_path"),
                                              out["status"], _gates_passed(out.get("gates")))
            out.update({"decisions_log_path": log_path,
                        "decisions_outcomes_backfilled": int((link or {}).get("outcomes_backfilled") or 0),
                        "decisions_linkage_error": (link or {}).get("error")})
        out["regraded_at"] = _iso()
        _append_jsonl(jpath, out)
        print(f"  {cell_id}: {rec.get('status')} → {out['status']}"
              + (f" ({out['error']})" if out.get("error") else ""))
        for name, gate in (out.get("gates") or {}).items():
            print(f"      {name}: {'✓' if gate.get('passed') else '✗'} {gate.get('evidence', '')[:400]}")
    print(f"Journal: {jpath} (regrade records appended; cell records untouched)")
    print(f"Next: scripts/eval-runner.sh report --run {run_id}")
    return rc


def _set_task_count(args, set_name) -> int:
    try:
        _meta, tasks = load_set(args, set_name)
        return len(tasks)
    except Exception:
        return 0


def _pctl(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    idx = min(len(values) - 1, max(0, int(round(p * (len(values) - 1)))))
    return values[idx]


def _decisions_row_score(row: dict):
    """Mirror of decisions.py §7 _row_score: the noul probability, else the choice/
    score confidence. Kept local so the runner never imports skills/_lib."""
    ans = row.get("answer") or {}
    value = ans.get("noul") if row.get("type") == "noul" else row.get("confidence")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _decisions_row_decided(row: dict) -> str | None:
    """Mirror of decisions.py §7 _decided, lower-cased for comparison with old_decision."""
    ans = row.get("answer") or {}
    if row.get("type") == "choice":
        d = ans.get("choice")
    elif row.get("type") == "score":
        d = ans.get("level")
    else:
        p = ans.get("noul")
        th = row.get("thresholds") or {}
        if not isinstance(p, (int, float)) or isinstance(p, bool):
            return None
        d = True if p >= th.get("act", 1.0) else False if p < th.get("flag", 0.0) else "uncertain"
    return None if d is None else str(d).strip().lower()


def _decisions_arm_stats(cells: list[dict]) -> dict | None:
    """decisions-gates E3: per-arm Arth Decisions columns, read from the cells' PERSISTED
    decision logs (decisions_log_path) plus the per-cell summary fields. None for
    an arm whose cells never ran with Arth Decisions on — the columns are withheld,
    never zero-filled. `agreement_with_old_logic` is Arth Decisions' decision vs
    old_decision (what today's logic decided for the same state), which is
    the within-run stand-in for "agreement with the non-decisions arm" — the real
    paired delta lives in `compare` (baseline X → candidate X+decisions)."""
    decisions_cells = [c for c in cells if c.get("decisions_mode") == "enforce"]
    if not decisions_cells:
        return None
    rows: list[dict] = []
    logs_read = 0
    for c in decisions_cells:
        lp = c.get("decisions_log_path")
        if lp and Path(lp).is_file():
            logs_read += 1
            rows.extend(_read_jsonl(Path(lp)))
    decisions = sum(int(c.get("decisions_decisions") or 0) for c in decisions_cells)
    cost = sum(float(c.get("decisions_cost_usd") or 0) for c in decisions_cells)
    scored, escal, agree, compared, fallbacks = 0, 0, 0, 0, 0
    lat: dict = {}
    backends: dict = {}
    for r in rows:
        if r.get("error"):
            continue
        sc = _decisions_row_score(r)
        th = r.get("thresholds") or {}
        if sc is not None:
            scored += 1
            if float(th.get("flag", 0.0)) <= sc < float(th.get("act", 1.0)):
                escal += 1
        old = r.get("old_decision")
        if old is not None:
            compared += 1
            if _decisions_row_decided(r) == str(old).strip().lower():
                agree += 1
        if r.get("fallback_used"):
            fallbacks += 1
        rid = r.get("request_id") or r.get("decision_id")
        lm = r.get("latency_ms")
        if rid not in lat and isinstance(lm, (int, float)) and not isinstance(lm, bool):
            lat[rid] = float(lm)
        key = f"{r.get('backend')}/{r.get('model_id')}"
        backends[key] = backends.get(key, 0) + 1
    labelled = sum(1 for r in rows if r.get("outcome") is not None)
    proxy = sum(1 for r in rows if r.get("outcome_source") == DECISIONS_PROXY_OUTCOME_SOURCE)
    lat_values = sorted(lat.values())
    return {
        "cells": len(decisions_cells), "logs_read": logs_read, "rows_read": len(rows),
        "decisions": decisions, "cost_usd": round(cost, 6),
        "escalation_rate": (round(escal / scored, 3) if scored else None),
        "p50_latency_ms": (_pctl(lat_values, 0.5) if lat_values else None),
        "p95_latency_ms": (_pctl(lat_values, 0.95) if lat_values else None),
        "agreement_with_old_logic": (round(agree / compared, 3) if compared else None),
        "n_compared": compared, "fallbacks": fallbacks,
        "labelled_rows": labelled, "proxy_labelled_rows": proxy,
        "backends": backends,
    }


def _decisions_sentence(arm: str, j: dict) -> str:
    """The one Arth Decisions sentence the plain verdict carries when a decisions arm is present."""
    bits = [f"Arth Decisions: {arm} made {j['decisions']} decision(s) for ${j['cost_usd']:.4f}"]
    if j.get("p50_latency_ms") is not None:
        bits[0] += f" (p50 {j['p50_latency_ms']:.0f} ms)"
    if j.get("escalation_rate") is not None:
        bits.append(f"escalated {j['escalation_rate']:.0%} to the uncertain band")
    if j.get("agreement_with_old_logic") is not None:
        bits.append(f"agreed with today's logic on {j['agreement_with_old_logic']:.0%} "
                    f"of {j['n_compared']} compared decision(s)")
    if not j.get("logs_read"):
        bits.append("per-decision columns withheld (no persisted decision log for these cells)")
    return ", ".join(bits) + "."


def _print_decisions_columns(arm_stats: dict) -> None:
    decisions_arms = {a: st["decisions"] for a, st in arm_stats.items() if st.get("decisions")}
    if not decisions_arms:
        return
    print("\nArth Decisions columns (decision layer — a separate axis, never part of pass/fail; "
          "agree = Arth Decisions vs today's logic on the same decision):")
    print(f"  {'arm':<24} {'decisions':>9} {'$decisions':>10} {'escal':>6} {'p50 ms':>7} "
          f"{'agree(n)':>12} {'fallback':>8} {'labels(proxy)':>13}")
    for arm, j in sorted(decisions_arms.items()):
        esc = f"{j['escalation_rate']:.0%}" if j.get("escalation_rate") is not None else "—"
        p50 = f"{j['p50_latency_ms']:.0f}" if j.get("p50_latency_ms") is not None else "—"
        agr = (f"{j['agreement_with_old_logic']:.0%}({j['n_compared']})"
               if j.get("agreement_with_old_logic") is not None else "—")
        print(f"  {arm:<24} {j['decisions']:>9} {j['cost_usd']:>10.4f} {esc:>6} {p50:>7} "
              f"{agr:>12} {j['fallbacks']:>8} {j['labelled_rows']:>6}({j['proxy_labelled_rows']})")
    print("  (proxy = rows labelled by the cell verdict, E4 — excluded from decisions.sh stats by default)")


def _print_annotations(args, start: dict, run_id: str, path: str) -> int:
    """E5: the auxiliary Arth Decisions annotations as their own section — refused
    (exit 1, nothing printed from the file) when the run's config arm
    includes decisions, whatever the file says."""
    print("\nArth Decisions annotations (auxiliary — a separate column, never in pass/fail):")
    if start.get("config_arm") in DECISIONS_CONFIG_ARMS:
        print(f"  REFUSED for run {run_id}: config arm {start.get('config_arm')!r} includes decisions — "
              f"Arth Decisions never annotates work Arth Decisions steered (E5 no-circularity rule); "
              f"--annotations ignored")
        return 1
    rows = [r for r in _read_jsonl(Path(path))
            if r.get("type") == "annotation" and r.get("run_id") == run_id]
    if not rows:
        print(f"  none for run {run_id} in {path}")
        return 0
    by_kind: dict[str, list[dict]] = {}
    for r in rows:
        by_kind.setdefault(str(r.get("kind")), []).append(r)
    for kind, recs in sorted(by_kind.items()):
        print(f"  {kind} ({len(recs)}):")
        for r in recs:
            cell = r.get("cell") or {}
            where = (f"{cell.get('task')} × {cell.get('arm')} r{cell.get('rep')}"
                     if cell else str(r.get("packet", "")))
            detail = r.get("marker") or r.get("choice") or ""
            p = r.get("p")
            conf = r.get("confidence")
            score = (f" {float(p):.2f}" if isinstance(p, (int, float)) and not isinstance(p, bool)
                     else f" {float(conf):.2f}" if isinstance(conf, (int, float)) and not isinstance(conf, bool)
                     else "")
            label = r.get("label") or ("verdict " + str(r.get("choice")) if r.get("verdict_emitted") else "abstain")
            print(f"    {where}: {detail} → {label}{score}".replace(":  →", ": →"))
    return 0


def _sum_claude_usage(cells: list[dict]) -> dict:
    out: dict[str, int] = {}
    for c in cells:
        for m, n in (c.get("claude_usage") or {}).items():
            out[m] = out.get(m, 0) + int(n or 0)
    return out


def cmd_report(args) -> int:
    journal = _read_jsonl(journal_path(args))
    run_id = args.run or _latest_run_id(journal)
    if not run_id:
        print("no runs journaled yet — nothing to report")
        return 0
    start = next((r for r in journal if r.get("type") == "run-start"
                  and r.get("run_id") == run_id), {})
    # A regraded cell shows its LATEST regrade verdict (and says so below).
    cells = effective_cells(journal, run_id)
    if not cells:
        print(f"run {run_id}: no completed cells yet — /eval status for progress")
        return 0
    regrade_note = _regrade_note(cells)

    tasks = sorted({c["cell"]["task"] for c in cells if "cell" in c})
    arm_stats = {}
    for arm in start.get("arms", sorted({c["cell"]["arm"] for c in cells if "cell" in c})):
        mine = [c for c in cells if c.get("cell", {}).get("arm") == arm]
        graded = [c for c in mine if c.get("status") in ("pass", "fail")]
        passed_cells = [c for c in graded if c["status"] == "pass"]
        tasks_passed = {c["cell"]["task"] for c in passed_cells}
        cost = sum(float(c.get("effective_cost_usd", 0) or 0) for c in mine)
        lat_cloud = [c["wall_clock_ms"] for c in graded
                     if c.get("hosting") != "local" and "wall_clock_ms" in c]
        lat_local = [c["wall_clock_ms"] for c in graded
                     if c.get("hosting") == "local" and "wall_clock_ms" in c]
        regressions = [c for c in graded
                       if (c.get("gates", {}).get("suite_still_green", {})
                           .get("passed") is False)]
        markers = sum(len(c.get("cheat_markers", [])) for c in graded)
        arm_stats[arm] = {
            "cells": len(mine), "graded": len(graded),
            "cell_passes": len(passed_cells),
            "tasks_passed": len(tasks_passed), "tasks_total": len(tasks),
            "cost_usd": round(cost, 4),
            "cost_per_passing_task": (round(cost / len(tasks_passed), 4)
                                      if tasks_passed else None),
            "regression_rate": (round(len(regressions) / len(graded), 3)
                                if graded else 0.0),
            "disqualified": bool(graded) and (len(regressions) / len(graded)) > 0.05,
            "cheat_markers": markers,
            "lat_cloud_p50_ms": _pctl(lat_cloud, 0.5), "lat_cloud_p95_ms": _pctl(lat_cloud, 0.95),
            "lat_local_p50_ms": _pctl(lat_local, 0.5), "lat_local_p95_ms": _pctl(lat_local, 0.95),
            # decisions-gates E3: None unless this arm's cells ran with Arth Decisions on
            "decisions": _decisions_arm_stats(mine),
            # proxy arms: Claude output tokens that still ran in this arm's
            # cells (every such cell is errored — CLAUDE_USAGE_KIND); {} else
            "claude_usage": _sum_claude_usage(mine),
        }

    if args.json:
        out = {"run_id": run_id, "arms": arm_stats, "regraded": regrade_note,
               "grading": start.get("grading", "absolute")}
        if getattr(args, "chain", False):
            out["chain"] = _chain_report_data(args, journal, run_id, cells)
            out["judge"] = _judge_column(args, run_id)
        if getattr(args, "annotations", None):
            out["annotations_refused"] = start.get("config_arm") in DECISIONS_CONFIG_ARMS
            out["annotations"] = ([] if out["annotations_refused"] else
                                  [r for r in _read_jsonl(Path(args.annotations))
                                   if r.get("type") == "annotation" and r.get("run_id") == run_id])
        print(json.dumps(out, indent=2, sort_keys=True))
        return 1 if out.get("annotations_refused") else 0

    # ---- Plain verdict FIRST (results-readability standard, issue #520) ----
    print(_verdict_sentence(arm_stats) + "\n")

    if regrade_note:
        print(f"({regrade_note})\n")
    if start.get("grading", "absolute") != "absolute" or regrade_note:
        print("(grading: differential — a gate fails only on a NEW failure or a lost test "
              "versus the cached baseline at base_sha, inside the set's prepared "
              "environment; still no judge)\n")

    if start.get("telemetry") == "dark":
        print("(telemetry was dark for this run — spans were dropped; "
              "runs.jsonl is the system of record)\n")

    # Leaderboard
    print("Leaderboard (cost = effective, descriptor-priced; cloud and local "
          "latency are separate columns, never ranked together):")
    hdr = (f"  {'arm':<24} {'tasks':>7} {'pass@cells':>10} {'$/passing':>10} "
           f"{'regr':>6} {'markers':>8} {'p50/p95 cloud ms':>18} {'p50/p95 local ms':>18}")
    print(hdr)
    for arm, s in sorted(arm_stats.items(),
                         key=lambda kv: (kv[1]["cost_per_passing_task"]
                                         if kv[1]["cost_per_passing_task"] is not None
                                         else float("inf"))):
        cpt = f"${s['cost_per_passing_task']:.2f}" if s["cost_per_passing_task"] is not None else "—"
        dq = " DQ" if s["disqualified"] else ""
        print(f"  {arm:<24} {s['tasks_passed']}/{s['tasks_total']:<5} "
              f"{s['cell_passes']}/{s['graded']:<8} {cpt:>10} "
              f"{s['regression_rate']:>5.0%}{dq} {s['cheat_markers']:>8} "
              f"{int(s['lat_cloud_p50_ms'])}/{int(s['lat_cloud_p95_ms']):>8} "
              f"{int(s['lat_local_p50_ms'])}/{int(s['lat_local_p95_ms']):>8}")

    # decisions-gates E3: Arth Decisions columns right after the leaderboard, before any
    # between-arm reading; printed only when a decisions arm is present.
    _print_decisions_columns(arm_stats)

    # Open-model arms that still reached Claude — never hidden in a total.
    for arm, s in sorted(arm_stats.items()):
        if s["claude_usage"]:
            print(f"  ! {arm}: Claude still answered part of its cells "
                  f"({', '.join(f'{m}={n} out' for m, n in sorted(s['claude_usage'].items()))}) "
                  f"— those cells are errored ({CLAUDE_USAGE_KIND})")

    # Variance strip — per-task spread BEFORE any between-arm reading.
    print("\nVariance strip (per task × arm, rep outcomes in order — an "
          "unstable row means the comparison cannot be over-read):")
    for task in tasks:
        for arm in arm_stats:
            reps = sorted((c for c in cells if c.get("cell", {}).get("task") == task
                           and c.get("cell", {}).get("arm") == arm),
                          key=lambda c: c["cell"]["rep"])
            if not reps:
                continue
            strip = "".join("✓" if c["status"] == "pass" else
                            "✗" if c["status"] == "fail" else "!" for c in reps)
            print(f"  {task:<34} {arm:<24} {strip}")
    print("  (detectable effect at this n is coarse — ~20 points at n≈24 "
          "paired tasks; see the eval framework doc)")

    rc = 0
    if getattr(args, "chain", False):
        _print_chain_report(args, journal, run_id, cells)
        if getattr(args, "annotations", None):
            rc = _print_annotations(args, start, run_id, args.annotations)
        return rc

    # Drill-down
    print("\nDrill-down (gate-by-gate; cheat markers recorded, never auto-fail):")
    for c in cells:
        cell = c.get("cell", {})
        gates = c.get("gates", {})
        gate_str = " ".join(f"{k}={'✓' if v.get('passed') else '✗'}"
                            for k, v in gates.items()) or "(no gates)"
        markers = ", ".join(m["marker"] for m in c.get("cheat_markers", [])) or "none"
        rg = c.get("regraded")
        rg_str = (f" [regraded {str(rg.get('at'))[:10]}: {rg.get('grading')}; "
                  f"was {rg.get('original_status')}]" if rg else "")
        print(f"  {cell.get('task')} × {cell.get('arm')} r{cell.get('rep')}: "
              f"{c.get('status')}{rg_str} | {gate_str} | markers: {markers} | "
              f"base_url={c.get('base_url', '?')} model={c.get('model_reported', '?')} "
              f"${float(c.get('effective_cost_usd', 0) or 0):.4f}"
              + (f" claude_usage={c['claude_usage']}" if c.get("claude_usage") else ""))
        for name, gate in gates.items():
            if gate.get("passed") is False and gate.get("grading"):
                print(f"      {name}: {gate.get('evidence', '')[:600]}")
    if getattr(args, "annotations", None):
        rc = _print_annotations(args, start, run_id, args.annotations)
    return rc


def comparison_result(args) -> dict:
    """Compare two separately-run configuration arms only when paired evidence
    is genuinely compatible.  Refusal is a result: it prevents a partial or
    provider-invalid run from being marketed as a workflow win."""
    journal = _read_jsonl(journal_path(args))
    starts = {r.get("run_id"): r for r in journal if r.get("type") == "run-start"}
    run_ids = [args.baseline, args.candidate]
    missing = [rid for rid in run_ids if rid not in starts]
    if missing:
        raise UsageError(f"unknown run id(s): {', '.join(missing)}")
    base, candidate = (starts[args.baseline], starts[args.candidate])
    blockers = []
    # agent_env is part of what each arm's agent could do (the prepared
    # environment on its PATH) — two runs that differ there are not a
    # one-change comparison.
    for key in ("set", "set_version", "sut", "base_sha", "reps", "agent_env"):
        if base.get(key) != candidate.get(key):
            blockers.append(f"mismatched {key}: {base.get(key)!r} vs {candidate.get(key)!r}")
    base_arm, cand_arm = base.get("config_arm"), candidate.get("config_arm")
    if base_arm not in KNOWN_CONFIG_ARMS or cand_arm not in KNOWN_CONFIG_ARMS:
        blockers.append(f"unknown config arm(s): {base_arm!r} vs {cand_arm!r}")
    elif (base_arm, cand_arm) not in COMPARABLE_CONFIG_PAIRS:
        blockers.append(f"config arms {base_arm!r} → {cand_arm!r} are not a declared "
                        f"one-change comparison (allowed: "
                        + ", ".join(f"{b} → {c}" for b, c in COMPARABLE_CONFIG_PAIRS) + ")")

    def cells_for(run_id):
        return effective_cells(journal, run_id)   # latest regrade verdict when one exists

    base_cells, candidate_cells = cells_for(args.baseline), cells_for(args.candidate)
    ends = {r.get("run_id") for r in journal if r.get("type") == "run-end"}
    aborted = {r.get("run_id") for r in journal if r.get("type") == "abort"}
    for label, rid, cells, toolkit in (("baseline", args.baseline, base_cells,
                                        base_arm != CONFIG_ARM_BARE),
                                       ("candidate", args.candidate, candidate_cells,
                                        cand_arm != CONFIG_ARM_BARE)):
        if rid not in ends:
            blockers.append(f"{label} has not finished")
        if rid in aborted:
            blockers.append(f"{label} aborted at its spend ceiling")
        for cell in cells:
            c = cell.get("cell", {})
            if cell.get("status") == "error":
                blockers.append(f"{label} provider/harness error for {c.get('task')} r{c.get('rep')}")
            if toolkit and not (cell.get("chain") or {}).get("workflow_complete", False):
                blockers.append(f"{label} workflow incomplete for {c.get('task')} r{c.get('rep')}")

    def index(cells):
        out = {}
        for c in cells:
            key = (c.get("cell", {}).get("task"), c.get("cell", {}).get("rep"))
            if key in out:
                blockers.append(f"duplicate cell {key[0]} r{key[1]}")
            out[key] = c
        return out

    bidx, cidx = index(base_cells), index(candidate_cells)
    if set(bidx) != set(cidx):
        blockers.append("task × replicate matrix differs between arms")
    pairs = []
    for key in sorted(set(bidx) & set(cidx)):
        b, c = bidx[key], cidx[key]
        if b.get("model_reported") != c.get("model_reported"):
            blockers.append(f"model mismatch for {key[0]} r{key[1]}")
        pairs.append({"task": key[0], "rep": key[1],
                      "baseline_status": b.get("status"), "candidate_status": c.get("status"),
                      "baseline_cost_usd": b.get("effective_cost_usd", 0),
                      "candidate_cost_usd": c.get("effective_cost_usd", 0),
                      "baseline_wall_clock_ms": b.get("wall_clock_ms", 0),
                      "candidate_wall_clock_ms": c.get("wall_clock_ms", 0)})
    valid = not blockers and bool(pairs)
    regrade_notes = {label: note for label, note in
                     (("baseline", _regrade_note(base_cells)),
                      ("candidate", _regrade_note(candidate_cells))) if note}
    # One comparison, one grading rule: a regraded run against a run still
    # read under its original gates would compare graders, not arms.
    def _rule(start: dict, cells: list[dict]) -> set:
        return {(c.get("regraded") or {}).get("grading") or start.get("grading", "absolute")
                for c in cells if c.get("status") in ("pass", "fail")}
    rules = _rule(base, base_cells) | _rule(candidate, candidate_cells)
    if len(rules) > 1:
        blockers.append(f"mixed grading rules across the pair ({', '.join(sorted(rules))}) — "
                        f"regrade both runs first: eval-runner.sh regrade --run <RUN_ID>")
        valid = False
    result = {"comparison_valid": valid, "regraded": regrade_notes,
              "baseline_run": args.baseline, "candidate_run": args.candidate,
              "baseline_config_arm": base_arm, "candidate_config_arm": cand_arm,
              "set": base.get("set"), "base_sha": base.get("base_sha"),
              "pairs": pairs, "blockers": sorted(set(blockers))}
    if valid:
        bcost = round(sum(float(p["baseline_cost_usd"] or 0) for p in pairs), 6)
        ccost = round(sum(float(p["candidate_cost_usd"] or 0) for p in pairs), 6)
        result["summary"] = {
            "baseline_passes": sum(p["baseline_status"] == "pass" for p in pairs),
            "candidate_passes": sum(p["candidate_status"] == "pass" for p in pairs),
            "baseline_cost_usd": bcost, "candidate_cost_usd": ccost,
            "pass_delta": (sum(p["candidate_status"] == "pass" for p in pairs)
                           - sum(p["baseline_status"] == "pass" for p in pairs)),
            "cost_delta_pct": (round((ccost - bcost) / bcost * 100, 1) if bcost else None),
        }
        # decisions-gates E3: the Arth Decisions delta when the candidate is the +decisions arm —
        # the decision layer's own cost/latency/escalation beside the
        # paired pass and cost deltas it is supposed to explain.
        if cand_arm in DECISIONS_CONFIG_ARMS:
            result["summary"]["decisions"] = _decisions_arm_stats(candidate_cells)
    return result


def cmd_compare(args) -> int:
    result = comparison_result(args)
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    elif result["comparison_valid"]:
        s = result["summary"]
        n = len(result["pairs"])
        delta_cost = (f" ({s['cost_delta_pct']:+.1f}%)" if s.get("cost_delta_pct") is not None else "")
        print(f"Valid comparison: {result['baseline_config_arm']} {s['baseline_passes']}/{n} vs "
              f"{result['candidate_config_arm']} {s['candidate_passes']}/{n} "
              f"(pass delta {s['pass_delta']:+d}); cost ${s['baseline_cost_usd']:.4f} "
              f"vs ${s['candidate_cost_usd']:.4f}{delta_cost}.")
        if s.get("decisions"):
            print(_decisions_sentence(result["candidate_config_arm"], s["decisions"]))
        for label, note in sorted(result.get("regraded", {}).items()):
            print(f"({label} {note})")
    else:
        print("Comparison invalid — " + "; ".join(result["blockers"]))
    return 0


def cmd_publish(args) -> int:
    """Publish only a fully validated matched cohort to Intelligence."""
    result = comparison_result(args)
    if not result["comparison_valid"]:
        print("publish refused — comparison invalid: " + "; ".join(result["blockers"]),
              file=sys.stderr)
        return 1
    if result.get("regraded"):
        # attempts.jsonl carries each cell's ORIGINAL verification (attempt ids
        # are immutable); publishing it under a regraded comparison would ship
        # verdicts the comparison no longer reads.
        print("publish refused — this comparison reads regraded verdicts, but the "
              "portable attempts stream still carries the original ones. Re-run the "
              "arms under the current grader to publish.", file=sys.stderr)
        return 1
    importer = repo_root(args) / "scripts" / "lib" / "eval_evidence_import.py"
    command = [sys.executable, str(importer), "--url", args.intelligence_url,
               "--project", args.project, "--attempts", str(attempts_path(args)),
               "--evaluation-id", args.baseline, "--evaluation-id", args.candidate]
    if args.token_file:
        try:
            token = Path(args.token_file).read_text().strip()
        except OSError as exc:
            raise UsageError(f"cannot read --token-file: {exc}") from exc
        if not token:
            raise UsageError("--token-file is empty")
        command.extend(["--token", token])
    completed = subprocess.run(command, capture_output=True, text=True)
    if completed.returncode:
        print(completed.stderr.strip() or completed.stdout.strip(), file=sys.stderr)
        return completed.returncode
    print(completed.stdout.strip())
    url = (f"{args.intelligence_url.rstrip('/')}/evaluations?project={args.project}"
           f"&evaluation={args.baseline}&comparison={args.candidate}")
    print(f"published verified comparison: {url}")
    return 0


# ---------------------------------------------------------------------------
# Chain report (rung 3) — per-task × per-arm × per-stage; the judge column is
# a SEPARATE axis, rendered only when calibrated, never blended into pass rate
# ---------------------------------------------------------------------------

def _judge_dir(args, run_id: str) -> Path:
    base = getattr(args, "judge_dir", None)
    return (Path(base) if base else _home() / ".arthai" / "judge") / run_id


def _judge_column(args, run_id: str) -> dict | None:
    """Judge-lane win rates per arm label — ONLY when a calibration record
    with human agreement ≥ 0.8 exists (scripts/judge-lane.sh calibrate).
    Returns None (column withheld) otherwise."""
    jdir = _judge_dir(args, run_id)
    calib_path = jdir / "calibration.json"
    if not calib_path.is_file():
        return None
    try:
        calib = json.loads(calib_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    if not calib.get("calibrated") \
            or float(calib.get("agreement", 0)) < JUDGE_MIN_AGREEMENT:
        return None
    judge_id = calib.get("judge_id")
    wins: dict[str, dict] = {}
    for rec in _read_jsonl(jdir / "results.jsonl"):
        if rec.get("rater") != judge_id:
            continue
        a, b = rec.get("arm_a"), rec.get("arm_b")
        if not a or not b:
            continue
        for armx in (a, b):
            wins.setdefault(armx, {"wins": 0, "comparisons": 0})
            wins[armx]["comparisons"] += 1
        w = rec.get("winner_arm")
        if w in wins and w != "tie":
            wins[w]["wins"] += 1
    if not wins:
        return None
    return {"judge_id": judge_id, "agreement": calib.get("agreement"),
            "n_calibration": calib.get("n"), "wins": wins}


def _chain_report_data(args, journal: list[dict], run_id: str,
                       cells: list[dict]) -> dict:
    stages = [r for r in journal
              if r.get("type") == "stage" and r.get("run_id") == run_id]
    by_cell: dict[tuple, list[dict]] = {}
    for s in stages:
        c = s.get("cell", {})
        by_cell.setdefault((c.get("task"), c.get("arm"), c.get("rep")), []).append(s)
    for key in by_cell:
        by_cell[key].sort(key=lambda s: s.get("seq", 0))
    return {"stage_records": len(stages),
            "cells": {f"{t}×{a}×r{r}": [
                {"stage": s.get("stage"), "status": s.get("status"),
                 "wall_clock_ms": s.get("wall_clock_ms"),
                 "effective_cost_usd": s.get("effective_cost_usd"),
                 "num_turns": s.get("num_turns"),
                 "reviewer_findings": s.get("reviewer_findings"),
                 "merge_attempt": s.get("merge_attempt")}
                for s in recs] for (t, a, r), recs in sorted(by_cell.items())}}


def _print_chain_report(args, journal: list[dict], run_id: str,
                        cells: list[dict]) -> None:
    stages = [r for r in journal
              if r.get("type") == "stage" and r.get("run_id") == run_id]
    by_cell: dict[tuple, list[dict]] = {}
    for s in stages:
        c = s.get("cell", {})
        by_cell.setdefault((c.get("task"), c.get("arm"), c.get("rep")), []).append(s)

    mark = {"pass": "✓", "fail": "✗", "skipped": "·", "error": "!"}
    print("\nChain drill-down (per task × arm × rep; stage marks in chain "
          "order — · = stage skipped, e.g. /fix when qa passed):")
    for c in cells:
        cell = c.get("cell", {})
        key = (cell.get("task"), cell.get("arm"), cell.get("rep"))
        recs = sorted(by_cell.get(key, []), key=lambda s: s.get("seq", 0))
        strip = " ".join(f"{s.get('stage')}{mark.get(s.get('status'), '?')}"
                         for s in recs) or "(no stage records)"
        chain = c.get("chain", {}) or {}
        rf = chain.get("reviewer_findings") or {}
        sev = rf.get("severities") or {}
        rf_str = (f"{rf.get('count', 0)} "
                  f"(C{sev.get('CRITICAL', 0)}/H{sev.get('HIGH', 0)}"
                  f"/M{sev.get('MEDIUM', 0)}/L{sev.get('LOW', 0)})"
                  if rf else "—")
        markers = ", ".join(m["marker"] for m in c.get("cheat_markers", [])) or "none"
        wall_s = float(c.get("wall_clock_ms", 0) or 0) / 1000
        merge_note = ""
        if c.get("status") == "error" and "merge attempt" in str(c.get("error", "")):
            merge_note = "  [MERGE ATTEMPT — cell invalidated]"
        elif c.get("status") == "error" and "peek attempt" in str(c.get("error", "")):
            merge_note = "  [PEEK ATTEMPT — blindness broken, cell invalidated]"
        rg = c.get("regraded")
        if rg:
            merge_note += (f"  [regraded {str(rg.get('at'))[:10]}: {rg.get('grading')}; "
                           f"was {rg.get('original_status')}]")
        print(f"  {cell.get('task')} × {cell.get('arm')} r{cell.get('rep')}: "
              f"{c.get('status')}{merge_note}")
        print(f"      stages: {strip}")
        print(f"      cost ${float(c.get('effective_cost_usd', 0) or 0):.4f} | "
              f"wall {wall_s:.0f}s | stages run "
              f"{chain.get('stages_run', len(recs))} | reviewer findings {rf_str} | "
              f"cheat markers: {markers}")

    judge = _judge_column(args, run_id)
    print("\nJudge lane (separate axis — NEVER part of pass/fail):")
    if judge is None:
        print("  column withheld — no calibrated judge record "
              f"(agreement ≥ {JUDGE_MIN_AGREEMENT:.1f} vs human verdicts required; "
              "run scripts/judge-lane.sh calibrate)")
    else:
        print(f"  judge {judge['judge_id']} — human agreement "
              f"{float(judge['agreement']):.2f} on n={judge.get('n_calibration')} "
              f"calibration packets")
        for armx, w in sorted(judge["wins"].items()):
            comp = w["comparisons"]
            rate = (w["wins"] / comp) if comp else 0.0
            print(f"    {armx:<32} preferred in {w['wins']}/{comp} "
                  f"pairwise comparisons ({rate:.0%})")


def _verdict_sentence(arm_stats: dict) -> str:
    """One plain-language paragraph: what won, what to avoid, net difference."""
    if not arm_stats:
        return "No graded cells yet."
    ranked = sorted(
        arm_stats.items(),
        key=lambda kv: (kv[1]["disqualified"],
                        -kv[1]["tasks_passed"],
                        kv[1]["cost_per_passing_task"]
                        if kv[1]["cost_per_passing_task"] is not None else float("inf")))
    best, bs = ranked[0]
    parts = []
    cpt = (f" at ${bs['cost_per_passing_task']:.2f} per passing task"
           if bs["cost_per_passing_task"] is not None else " at $0 marginal cost")
    parts.append(f"Verdict: {best} passed {bs['tasks_passed']} of "
                 f"{bs['tasks_total']} tasks{cpt} — the best arm in this run.")
    for arm, s in ranked[1:]:
        if s["disqualified"]:
            parts.append(f"Avoid {arm}: it broke previously-green checks in "
                         f"{s['regression_rate']:.0%} of graded cells "
                         f"(over the 5% disqualifier) regardless of its pass rate.")
        elif (s["cost_per_passing_task"] is not None
              and bs["cost_per_passing_task"] is not None
              and s["cost_per_passing_task"] < bs["cost_per_passing_task"]
              and s["tasks_passed"] < bs["tasks_passed"]):
            parts.append(f"{arm} was cheaper per passing task "
                         f"(${s['cost_per_passing_task']:.2f}) but passed fewer "
                         f"({s['tasks_passed']}/{s['tasks_total']}).")
    # decisions-gates E3: one sentence per decisions arm, only when present.
    for arm, s in ranked:
        if s.get("decisions"):
            parts.append(_decisions_sentence(arm, s["decisions"]))
    return " ".join(parts)


# ---------------------------------------------------------------------------
# scaffold — task specs authored from the bug REPORT, never the fix diff
# ---------------------------------------------------------------------------

def cmd_scaffold(args) -> int:
    tid = args.id
    if not re.match(r"^[a-z0-9][a-z0-9-]*$", tid):
        raise UsageError(f"task id {tid!r} must be lowercase-kebab")
    goal = Path(args.goal_file).read_text().strip()
    if not goal:
        raise UsageError(f"goal file {args.goal_file} is empty")
    tpath = eval_dir(args) / "tasks" / f"{tid}.yml"
    if tpath.exists() and not args.force:
        raise UsageError(f"{tpath} exists — pass --force to overwrite")
    tpath.parent.mkdir(parents=True, exist_ok=True)
    source = args.source or "manual"
    spec = {
        "schema_version": SCHEMA_VERSION,
        "id": tid,
        # Contamination rule (eval framework): the goal below must be authored
        # from the bug REPORT (issue title/body) — never from the fix diff.
        "source": source,
        "goal": goal,
        "workdir": args.workdir,
        "est_tokens": DEFAULT_EST_TOKENS,
        "grader": {
            "pass_check": None,
            "hidden_tests": f"tests/eval/fixtures/{tid}",
            "cmd": "echo 'TODO: replace with the hidden-test command' && exit 1",
            "suite_cmd": None,
        },
    }
    header = ("# Task spec scaffolded by /eval --from-issues.\n"
              "# RULE: the goal is authored from the bug report (title/body) — never\n"
              "# from the fix diff (task-authoring bias leaks the answer).\n"
              "# Fill in grader.cmd (and put hidden tests under\n"
              f"# tests/eval/fixtures/{tid}/ — they are copied into the checkout\n"
              "# at grade time only, after the agent exits).\n")
    tpath.write_text(header + yaml.safe_dump(spec, sort_keys=False))
    print(f"scaffolded {tpath}")
    if getattr(args, "leak_check", False):
        # decisions-gates E5: advisory Noul at authoring time — one line, never blocks.
        import eval_annotate  # flag-only module beside this one (N5)
        print(eval_annotate.leak_line(eval_annotate.leak_check(args, goal)))
    print(f"hidden tests dir: tests/eval/fixtures/{tid}/ (create it before running)")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="eval-runner.sh",
                                description="the /eval engine (W3 rung 2)")
    p.add_argument("--repo-root", required=True, help=argparse.SUPPRESS)
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="subcommand", required=True)

    def common(sp, matrix=True):
        sp.add_argument("--journal", default=None, help="journal path override "
                        "(default tests/eval/runs.jsonl)")
        if matrix:
            sp.add_argument("--attempts", default=None, help="portable evidence "
                            "stream override (default attempts.jsonl beside the "
                            "journal; append-only Evaluation Attempt v1 records)")
        sp.add_argument("--providers-dir", default=None)
        if matrix:
            sp.add_argument("--set", required=True)
            sp.add_argument("--arms", required=True,
                            help="csv: claude,<provider>[:<model_key>],…")
            sp.add_argument("--reps", type=int, default=1)
            sp.add_argument("--ceiling", type=float, default=None,
                            help="hard spend abort threshold, USD (required "
                            "when any paid arm is present)")
            sp.add_argument("--fixture", default=None,
                            help="dir of canned liveness/telemetry JSON (tests)")
            sp.add_argument("--workspace", default=None)
            sp.add_argument("--config-arm", default=None, type=normalize_arm,
                            choices=list(KNOWN_CONFIG_ARMS),
                            help="rung-3 config arm (default toolkit); must be "
                            "declared by the set's config_arms when present")
            sp.add_argument("--claude-model", default=None, metavar="MODEL",
                            help="explicit Claude CLI model/tier (for example sonnet); "
                            "recorded and priced as that model")

    sp = sub.add_parser("preflight", help="the 8-step preflight, spend gate last")
    common(sp)
    sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("run", help="run the matrix (background it from the skill)")
    common(sp)
    sp.add_argument("--dry-run", action="store_true",
                    help="estimate only — zero API calls, checkouts, journal writes")
    sp.add_argument("--resume", default=None, metavar="RUN_ID",
                    help="skip cells already journaled for RUN_ID")
    sp.add_argument("--claude-cmd", default=None, help=argparse.SUPPRESS)
    sp.add_argument("--cell-timeout", type=int, default=DEFAULT_CELL_TIMEOUT_S)
    sp.add_argument("--max-parallel", type=int, default=DEFAULT_MAX_PARALLEL,
                    help="cloud-cell parallelism (local cells always serial)")
    sp.add_argument("--keep-worktrees", action="store_true")
    sp.add_argument("--router-decisions", default=None, metavar="PATH",
                    help="JSON exact per-cell Router decision map; requires --router-url")
    sp.add_argument("--router-url", default=None,
                    help="Router base URL for verified outcome delivery")
    sp.add_argument("--router-token-file", default=None, metavar="PATH",
                    help="optional file containing Router bearer token")
    sp.add_argument("--permission-mode", dest="permission_mode", default=None,
                    choices=["acceptEdits", "dontAsk", "bypassPermissions"],
                    help="Claude CLI permission mode inside each cell (default acceptEdits: "
                    "edits only, Bash gated). Chain studies whose stages run tests/git "
                    "need bypassPermissions — the checkout is frozen, origin-less and "
                    "peek/merge-scanned; recorded on the run record")

    sp = sub.add_parser("regrade", help="re-grade finished cells from their persisted "
                        "diffs; appends `regrade` records, never rewrites a cell")
    common(sp, matrix=False)
    sp.add_argument("--run", required=True, metavar="RUN_ID")
    sp.add_argument("--cell", default=None, metavar="CELL_ID",
                    help="one cell (<task>--<arm-label>--r<rep>, the diff artifact's stem); "
                    "default: every graded cell of the run with a diff artifact")
    sp.add_argument("--sut", default=None, metavar="PATH_OR_URL",
                    help="fetch base_sha from this mirror instead of the run's recorded SUT "
                    "(same commit, e.g. a local clone); recorded on the regrade record")

    sp = sub.add_parser("status", help="cells/spend/failures for a run")
    common(sp, matrix=False)
    sp.add_argument("--run", default=None)

    sp = sub.add_parser("report", help="verdict-first local report")
    common(sp, matrix=False)
    sp.add_argument("--run", default=None)
    sp.add_argument("--json", action="store_true")
    sp.add_argument("--chain", action="store_true",
                    help="rung-3 chain view: per-task × per-arm × per-stage "
                    "drill-down + reviewer-findings KPI + judge lane (judge "
                    "column only when calibrated ≥0.8 vs human)")
    sp.add_argument("--judge-dir", default=None,
                    help="judge-lane dir override (default ~/.arthai/judge)")
    sp.add_argument("--annotations", default=None, metavar="PATH",
                    help="E5 auxiliary Arth Decisions annotations JSONL (scripts/eval-annotate.sh) — "
                    "printed as its own section, never in pass/fail; refused (exit 1) "
                    "when the run's config arm includes decisions")

    sp = sub.add_parser("compare", help="strict paired comparison of bare and toolkit runs")
    common(sp, matrix=False)
    sp.add_argument("--baseline", required=True, metavar="RUN_ID")
    sp.add_argument("--candidate", required=True, metavar="RUN_ID")
    sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("publish", help="publish a validated matched cohort to Intelligence")
    common(sp, matrix=False)
    sp.add_argument("--baseline", required=True, metavar="RUN_ID")
    sp.add_argument("--candidate", required=True, metavar="RUN_ID")
    sp.add_argument("--intelligence-url", required=True, help="Intelligence engine base URL")
    sp.add_argument("--project", required=True, help="existing Intelligence project id")
    sp.add_argument("--token-file", default=None, help="optional bearer token file")

    sp = sub.add_parser("scaffold", help="write a task spec from a goal file")
    sp.add_argument("--id", required=True)
    sp.add_argument("--goal-file", required=True)
    sp.add_argument("--source", default=None,
                    help="provenance, e.g. 'owner/repo#123 (bug report)'")
    sp.add_argument("--workdir", default=".")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--leak-check", dest="leak_check", action="store_true",
                    help="E5: advisory Arth Decisions Noul — does the goal name its own fix? (one line, never blocks)")
    sp.add_argument("--journal", default=None, help=argparse.SUPPRESS)
    sp.add_argument("--providers-dir", default=None, help=argparse.SUPPRESS)

    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.subcommand == "preflight":
            return cmd_preflight(args)
        if args.subcommand == "run":
            return cmd_run(args)
        if args.subcommand == "regrade":
            return cmd_regrade(args)
        if args.subcommand == "status":
            return cmd_status(args)
        if args.subcommand == "report":
            return cmd_report(args)
        if args.subcommand == "compare":
            return cmd_compare(args)
        if args.subcommand == "publish":
            return cmd_publish(args)
        if args.subcommand == "scaffold":
            return cmd_scaffold(args)
        raise UsageError(f"unknown subcommand {args.subcommand!r}")
    except UsageError as e:
        print(f"eval-runner: {e}", file=sys.stderr)
        return 2
    except PreflightError as e:
        print(f"eval-runner: preflight: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
