#!/usr/bin/env python3
"""
decisions.py — Arth Decisions (implementation behind skills/_lib/decisions.sh).

Invoked ONLY via skills/_lib/decisions.sh, which is the single caller of the Arth Decisions
API in this toolkit. Contract: skills/_lib/decisions-guard.md (§0 decisions, §2
CLI, §3 mode ladder, §4 request pipeline, §5 question schema, §6 log row,
§7 stats/compare/auto-revert, §8 offline harness). Evidence for the wire
formats: the provenance notes (kept privately).

Posture: fail open. `ask` prints validated answers JSON on stdout and exits
0, or prints ONE `Arth Decisions: <reason>` line on stderr, nothing on stdout, and
exits 1. Every other subcommand exits 0 (validate-question exits 1 on a
non-conforming file, since callers gate on it). Nothing here ever raises
to the caller, retries beyond §0, or writes a partial log row.

Backends (adapters normalise every response to the direct shape before
validation and logging):
  direct      POST {base}/v1/systemone  {state, model, questions}      VERIFIED
  local       loopback /v1/chat/completions, one first-token logprobs call
              per question, no auth; normalised to the direct shape      probe-verified (LM Studio)
  cloudflare  POST .../ai/run {model:"typesafe/jev", input:{...}} with
              the v4 envelope {success, result:{state, result:{...}}}   envelope UNVERIFIED live
  vercel      POST .../v4/ai/evaluation-model, noul→boolean, model in
              the ai-model-id header, camelCase usage, confidence in
              providerMetadata.typesafe.confidence                      metadata layout UNVERIFIED live

Deadlines (§0): ARTH_DECISIONS_CONTEXT=hook → one attempt, 3,000 ms hard deadline,
no fallback. Skill context (default) → ARTH_DECISIONS_TIMEOUT_MS (3,000) per attempt,
at most one fallback attempt on the outage backend (ARTH_DECISIONS_OUTAGE_FALLBACK,
default cloudflare), total ≤ 10,000 ms.

Test/override hooks (never set by callers): DECISIONS_<BACKEND>_BASE_URL points
one non-primary backend at a mock; ARTH_DECISIONS_DEBUG_STATE_OUT writes the
redacted+trimmed state to a file; ARTH_DECISIONS_MAX_STATE_TOKENS overrides the budget.

Dependencies: python3 stdlib only.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import math
import os
import platform
import re
import socket
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

VERSION = "1.0.0"

MODES = ("off", "shadow", "enforce")
BACKENDS = ("direct", "cloudflare", "vercel", "local")
QUESTION_TYPES = ("choice", "score", "noul")

DEFAULT_MODEL = "jev-latest"
DEFAULT_DIRECT_BASE = "https://api.typesafe.ai"
DEFAULT_VERCEL_URL = "https://ai-gateway.vercel.sh/v4/ai/evaluation-model"
CLOUDFLARE_SLUG = "typesafe/jev"
VERCEL_SLUG = "typesafe-ai/jev"

DEFAULT_TIMEOUT_MS = 3000
HOOK_DEADLINE_MS = 3000
SKILL_TOTAL_BUDGET_MS = 10000
MIN_ATTEMPT_MS = 250          # a fallback hop with less budget than this is not attempted
# Circuit breaker (latency guard): after CIRCUIT_FAILURES consecutive outages
# on the PRIMARY backend (timeout, transport error, 408/429/5xx) the wrapper
# stops asking it for CIRCUIT_OPEN_MS — every ask in that window is refused
# in ~0 ms (`Arth Decisions: circuit open`) so callers take today's path without paying
# the deadline again; a skill-context ask with an outage-backend key goes
# straight to that backend instead. One success closes the circuit.
# ARTH_DECISIONS_CIRCUIT_FAILURES / ARTH_DECISIONS_CIRCUIT_OPEN_MS override; ARTH_DECISIONS_CIRCUIT_OPEN_MS=0 disables.
CIRCUIT_FAILURES = 3
CIRCUIT_OPEN_MS = 300000
MAX_RESPONSE_BYTES = 4 << 20  # the reference Go client's cap

DEFAULT_MAX_STATE_TOKENS = 30000
# Local runs trim far tighter than the hosted default (a small model has a small
# window and a 3 s budget).
DEFAULT_LOCAL_MAX_STATE_TOKENS = 4000   # skills/_lib/decisions/local-floor.json: measured 2026-11-29, apple-silicon-48gb, 7B at 8192 ctx (6000 and 8000 overflow it)
# Local chat-logprobs adapter: the answer codes must hold at least this much of
# the first-token probability mass, else the answer is invalid (EC-6). Probe-set.
LOCAL_MIN_COVERAGE = 0.9
LOCAL_TOP_LOGPROBS = 20
# System message for every local call. Tuned live: without it (and with a trailing
# "Code:") the token "Code" took up to 12 % of the mass and coverage failed.
LOCAL_SYSTEM_PROMPT = "You are a classifier. Reply with exactly one code from the list and nothing else."
CHARS_PER_TOKEN = 4
TRIM_MIN_KEEP = 200
TRIM_MARKER = "…[trimmed {n} chars]…"

USD_PER_INPUT_TOKEN = 0.042 / 1e6  # output tokens are free (§6)

# §7 calibration constants
MIN_SUPPORT = 30
AUROC_FLOOR = 0.55
HOLDOUT_SLACK = 0.02
READY_ROWS = 100
# Outcome sources that are PROXY labels (E4): a cell-level verdict written by
# the eval runner onto rows the skill never labelled itself. They join rows to
# a graded cell and satisfy "every row carries an outcome", but they are NOT
# per-question ground truth, so stats / --check-locks ignore them unless
# --include-proxy is passed.
PROXY_OUTCOME_SOURCES = ("cell-verdict",)
DEFAULT_TARGET = 0.8
WILSON_Z = 1.96              # two-sided 95 % — the conservative reading of "95 %"
FLAG_TARGET_DROP = 0.2       # the flag band is fitted at max(0.5, target - 0.2)
REVERT_WINDOW_DAYS = 7
REVERT_MIN_ROWS = 10         # trailing-window precision needs this many labelled rows
                             # before it can revert a lock (small samples flap)

MAX_INSTRUCTION_WORDS = 60
MAX_CHOICE_OPTIONS = 255
MAX_SCORE_LEVELS = 10

ROW_KEYS = (
    "ts", "decision_id", "skill", "step", "question_id", "question_hash", "type",
    "state_sha256", "state_tokens", "backend", "model_id", "mode", "context",
    "answer", "probabilities", "confidence", "thresholds", "old_decision",
    "latency_ms", "input_tokens", "output_tokens", "cost_usd", "outcome",
    "run_id", "cell_id", "fallback_used", "error",
)


# Keys `annotate` may add to an existing row (decisions-guard §6). A gate records what it DID with an
# answer — never a prompt, a diff or a credential — and can never touch a ROW_KEYS field.
ANNOTATE_KEYS = (
    "lane_rung", "lane_model", "lane_effort", "lane_agent", "effort_status",
    "router_decision_id", "router_model", "router_effort", "router_status", "router_request",
    "router_outcome_sent", "failure_cause",
)


class DecisionsError(Exception):
    """Any failure the wrapper turns into one stderr line + exit 1."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _iso_after_ms(ms: int) -> str:
    return (_now() + datetime.timedelta(milliseconds=ms)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _now_iso() -> str:
    return _now().isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse_ts(value):
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Arth Decisions rename (plan arth-decisions-rename, M1): every public variable
# has a new ARTH_DECISIONS_* name and keeps its old name as an alias until
# 1.2.0. Enumerated pairs, no prefix map. Lookup is new name first, then the
# old one; when both are set to different values the new one wins and ONE
# stderr warning names both (every context, CI included; never blocks).
ENV_ALIASES = (
    ("ARTH_DECISIONS_MODE", "JEV_MODE"),                                  # legacy alias
    ("ARTH_DECISIONS_BACKEND", "JEV_BACKEND"),                            # legacy alias
    ("ARTH_DECISIONS_BASE_URL", "JEV_BASE_URL"),                          # legacy alias
    ("ARTH_DECISIONS_MODEL", "JEV_MODEL"),                                # legacy alias
    ("ARTH_DECISIONS_OUTAGE_FALLBACK", "JEV_OUTAGE_FALLBACK"),            # legacy alias
    ("ARTH_DECISIONS_TIMEOUT_MS", "JEV_TIMEOUT_MS"),                      # legacy alias
    ("ARTH_DECISIONS_CONTEXT", "JEV_CONTEXT"),                            # legacy alias
    ("ARTH_DECISIONS_STATE_DIR", "JEV_STATE_DIR"),                        # legacy alias
    ("ARTH_DECISIONS_FAKE_RESPONSES", "JEV_FAKE_RESPONSES"),              # legacy alias
    ("ARTH_DECISIONS_CIRCUIT_FAILURES", "JEV_CIRCUIT_FAILURES"),          # legacy alias
    ("ARTH_DECISIONS_CIRCUIT_OPEN_MS", "JEV_CIRCUIT_OPEN_MS"),            # legacy alias
    ("ARTH_DECISIONS_MAX_STATE_TOKENS", "JEV_MAX_STATE_TOKENS"),          # legacy alias
    ("ARTH_DECISIONS_LOCAL_MAX_STATE_TOKENS", "JEV_LOCAL_MAX_STATE_TOKENS"),  # legacy alias
    ("ARTH_DECISIONS_DEBUG_STATE_OUT", "JEV_DEBUG_STATE_OUT"),            # legacy alias
    ("ARTH_DECISIONS_STATE_DEBUG_OUT", "JEV_STATE_DEBUG_OUT"),            # legacy alias
    ("ARTH_DECISIONS_HEALTH", "JEV_HEALTH"),                              # legacy alias
    ("ARTH_DECISIONS_TRIAGE", "JEV_TRIAGE"),                              # legacy alias
    ("ARTH_DECISIONS_ROUTE", "TRIAGE_USE_TYPESAFE"),                      # legacy alias
)
_ALIAS_OF = {}
for _new_name, _old_name in ENV_ALIASES:
    _ALIAS_OF[_new_name] = (_new_name, _old_name)
    _ALIAS_OF[_old_name] = (_new_name, _old_name)
_WARNED = set()
# Fail-secure (coordinator ruling on review N3): for the mode and the two kill
# switches an explicit OFF under EITHER name wins over the other name; the
# conflict warning still prints. Every other value: new name first.
_OFF_WINS = {"ARTH_DECISIONS_MODE": ("off",),
             "ARTH_DECISIONS_ROUTE": ("0", "off", "false", "no"),
             "ARTH_DECISIONS_TRIAGE": ("0", "off", "false", "no")}


def _pick(new_name: str, new_value, old_value):
    """The winning value of a (new, legacy) pair; None when neither is set."""
    offs = _OFF_WINS.get(new_name, ())
    for value in (new_value, old_value):
        if value is not None and value.strip().lower() in offs:
            return value
    return new_value if new_value is not None else old_value


def _warn_conflict(new_label: str, new_value: str, old_label: str, old_value: str) -> None:
    """One stderr line per pair: `<winner>=<v> overrides <loser>=<v>`."""
    key = tuple(sorted((new_label, old_label)))
    if key in _WARNED:
        return
    _WARNED.add(key)
    print(f"Arth Decisions: {new_label}={new_value} overrides {old_label}={old_value}", file=sys.stderr)


def _raw_env(name: str):
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _env(name: str, default: str = "") -> str:
    pair = _ALIAS_OF.get(name)
    if pair is None:
        value = _raw_env(name)
        return value if value is not None else default
    new_name, old_name = pair
    new_value, old_value = _raw_env(new_name), _raw_env(old_name)
    value = _pick(new_name, new_value, old_value)
    if new_value is not None and old_value is not None and new_value != old_value:
        if value == new_value:
            _warn_conflict(new_name, new_value, old_name, old_value)
        else:
            _warn_conflict(old_name, old_value, new_name, new_value)   # an explicit off wins
    return value if value is not None else default


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _load_json(path: Path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _env_file_get_one(path: Path, key: str):
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.startswith(key + "="):
                    return line[len(key) + 1:].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


def _env_file_get(path: Path, key: str) -> str:
    """Line-oriented KEY=value read. The file is untrusted; never sourced.
    A renamed key is looked up new name first, then its legacy alias, inside
    the ONE file env_file_path() chose (values never merge across files)."""
    new_name, old_name = _ALIAS_OF.get(key, (key, None))
    new_value = _env_file_get_one(path, new_name)
    old_value = _env_file_get_one(path, old_name) if old_name else None
    value = _pick(new_name, new_value, old_value)
    if new_value is not None and old_value is not None and new_value != old_value:
        a, b = (new_name, old_name) if value == new_value else (old_name, new_name)
        va, vb = (new_value, old_value) if value == new_value else (old_value, new_value)
        _warn_conflict(f"{path.name}:{a}", va, f"{path.name}:{b}", vb)
    return value if value is not None else ""


def _is_num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _num01(value) -> bool:
    return _is_num(value) and 0.0 <= value <= 1.0


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def project_dir() -> Path:
    return Path(_env("CLAUDE_PROJECT_DIR") or os.getcwd())


def state_dir() -> Path:
    return project_dir() / (_env("ARTH_DECISIONS_STATE_DIR") or ".claude")


def log_path() -> Path:
    return state_dir() / "qa-knowledge" / "decisions.jsonl"


def locks_path() -> Path:
    return state_dir() / "qa-knowledge" / "decisions-locks.json"


# M3 (plan arth-decisions-rename): each renamed state file is listed with its
# legacy name. Whichever name the path helper above does NOT return is the
# legacy file: it is read (merged) but never written, so its checksum never
# changes (SC-14). The circuit file is read once, not merged (ephemeral).
LOG_NAMES = ("decisions.jsonl", "jev-decisions.jsonl")                    # legacy alias
LOCK_NAMES = ("decisions-locks.json", "jev-locks.json")                   # legacy alias
CIRCUIT_NAMES = {False: ("decisions-circuit.json", "jev-circuit.json"),   # legacy alias
                 True: ("decisions-circuit-local.json", "jev-circuit-local.json")}  # legacy alias


def _legacy_paths(canonical: Path, names) -> list:
    return [canonical.with_name(n) for n in names if n != canonical.name]


def circuit_path(local: bool = False) -> Path:
    # Local keeps its own circuit file so a cold local model can never open the
    # circuit for an Online backend (and the Online file stays byte-identical).
    return state_dir() / "qa-knowledge" / ("decisions-circuit-local.json" if local else "decisions-circuit.json")


def _circuit_cfg() -> tuple:
    return (max(1, _env_int("ARTH_DECISIONS_CIRCUIT_FAILURES", CIRCUIT_FAILURES)),
            max(0, _env_int("ARTH_DECISIONS_CIRCUIT_OPEN_MS", CIRCUIT_OPEN_MS)))


def circuit_load(local: bool = False) -> dict:
    path = circuit_path(local)
    if not path.is_file():
        path = next((p for p in _legacy_paths(path, CIRCUIT_NAMES[local]) if p.is_file()), path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"failures": int(data.get("failures") or 0) if isinstance(data.get("failures"), (int, float)) else 0,
            "open_until": data.get("open_until") if isinstance(data.get("open_until"), str) else None,
            "last_error": data.get("last_error") if isinstance(data.get("last_error"), str) else None,
            "opened_at": data.get("opened_at") if isinstance(data.get("opened_at"), str) else None}


def circuit_open_seconds(local: bool = False) -> int:
    """Seconds the circuit stays open, 0 when closed or disabled."""
    _threshold, open_ms = _circuit_cfg()
    if open_ms <= 0:
        return 0
    state = circuit_load(local)
    until = _parse_ts(state.get("open_until")) if state.get("open_until") else None
    if until is None:
        return 0
    remaining = (until - _now()).total_seconds()
    return int(remaining) + 1 if remaining > 0 else 0


def circuit_note_failure(reason: str, local: bool = False) -> None:
    threshold, open_ms = _circuit_cfg()
    if open_ms <= 0:
        return
    state = circuit_load(local)
    state["failures"] = state["failures"] + 1
    state["last_error"] = reason[:120]
    if state["failures"] >= threshold:
        state["open_until"] = _iso_after_ms(open_ms)
        state["opened_at"] = _now_iso()
    try:
        _write_atomic(circuit_path(local), json.dumps(state, sort_keys=True) + "\n")
    except OSError:
        pass


def circuit_note_success(local: bool = False) -> None:
    path = circuit_path(local)
    if not path.is_file():
        return
    state = circuit_load(local)
    if state["failures"] == 0 and not state["open_until"]:
        return
    try:
        _write_atomic(path, json.dumps({"failures": 0, "open_until": None, "last_error": None,
                                        "opened_at": None, "closed_at": _now_iso()}, sort_keys=True) + "\n")
    except OSError:
        pass


def qa_config_path() -> Path:
    return state_dir() / "qa-config.json"


ENV_FILE = ".arth-decisions.env"
LEGACY_ENV_FILE = ".arth-jev.env"                                         # legacy alias


def env_file_path() -> Path:
    """EC-2: when the new env file exists it wins as a WHOLE file and the
    legacy one is ignored (one notice names both). Values never merge."""
    new, old = state_dir() / ENV_FILE, state_dir() / LEGACY_ENV_FILE
    if new.is_file():
        if old.is_file() and "env-file" not in _WARNED:
            _WARNED.add("env-file")
            print(f"Arth Decisions: using {new.name}; {old.name} is ignored while both exist", file=sys.stderr)
        return new
    return old if old.is_file() else new


def global_config_path() -> Path:
    return Path.home() / ".arthai" / "config.json"


# ---------------------------------------------------------------------------
# §3 Mode ladder
# ---------------------------------------------------------------------------

def _norm_mode(value):
    if value is None:
        return None
    value = str(value).strip().lower()
    return value if value in MODES else None


CONFIG_KEY = "decisions"
LEGACY_CONFIG_KEY = "jev"                                                 # legacy alias


def _config_sections(cfg) -> list:
    """The new section, then the legacy one (each only when it is an object).
    A half-migrated config with both keeps the new one first."""
    if not isinstance(cfg, dict):
        return []
    return [cfg[k] for k in (CONFIG_KEY, LEGACY_CONFIG_KEY) if isinstance(cfg.get(k), dict)]


def _mode_candidates(flag, gate):
    yield flag
    yield _env("ARTH_DECISIONS_MODE")
    sections = _config_sections(_load_json(qa_config_path()))
    for section in sections:
        gates = section.get("gates")
        if gate and isinstance(gates, dict) and isinstance(gates.get(gate), dict):
            yield gates[gate].get("mode")
    for section in sections:
        yield section.get("mode")
    # decisions.sh passes the env-file value as ARTH_DECISIONS_ENVFILE_MODE (grep+cut, never
    # sourced); when invoked directly we read the file the same safe way.
    if "ARTH_DECISIONS_ENVFILE_MODE" in os.environ:
        yield _env("ARTH_DECISIONS_ENVFILE_MODE")
    else:
        yield _env_file_get(env_file_path(), "ARTH_DECISIONS_MODE")
    for section in _config_sections(_load_json(global_config_path())):
        yield section.get("mode")


def load_locks() -> dict:
    merged = {}
    for path in _legacy_paths(locks_path(), LOCK_NAMES) + [locks_path()]:
        locks = _load_json(path)
        if isinstance(locks, dict):
            merged.update(locks)
    return merged


def resolve_mode(flag=None, gate=None) -> str:
    mode = "off"
    for candidate in _mode_candidates(flag, gate):
        normalised = _norm_mode(candidate)
        if normalised:
            mode = normalised
            break
    # A lock that was auto-reverted (§7) wins over a stale `enforce` in
    # config: the revert must take effect without a config edit.
    if mode == "enforce" and gate:
        lock = load_locks().get(gate)
        if isinstance(lock, dict) and lock.get("mode") == "shadow":
            mode = "shadow"
    # The local System One adapter is an uncalibrated emulation: shadow-only,
    # whatever the ladder says (decisions-setup Step 3).
    if mode == "enforce" and _env("ARTH_DECISIONS_BACKEND").lower() == "local":
        mode = "shadow"
    return mode


# ---------------------------------------------------------------------------
# §5 Question files
# ---------------------------------------------------------------------------

def question_hash(question: dict) -> str:
    public = {k: v for k, v in question.items() if not k.startswith("_")}
    return _sha256(_canon(public))


def validate_question(q) -> list:
    """Return a list of problems (empty when the file conforms to §5)."""
    errs = []
    if not isinstance(q, dict):
        return ["question is not an object"]
    qid = q.get("question_id")
    if not isinstance(qid, str) or not qid.strip() or re.search(r"\s", qid):
        errs.append("question_id must be a non-empty string without whitespace")
    version = q.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        errs.append("version must be an integer >= 1")
    qtype = q.get("type")
    if qtype not in QUESTION_TYPES:
        errs.append("type must be one of choice|score|noul")
    instructions = q.get("instructions")
    if not isinstance(instructions, str) or not instructions.strip():
        errs.append("instructions must be a non-empty string")
    elif len(instructions.split()) > MAX_INSTRUCTION_WORDS:
        errs.append(f"instructions exceed {MAX_INSTRUCTION_WORDS} words")
    criteria = q.get("criteria")
    if not isinstance(criteria, dict):
        errs.append("criteria must be an object")
        criteria = {}
    for key, desc in criteria.items():
        if not isinstance(key, str) or not key.strip():
            errs.append("criteria keys must be non-empty strings")
        if desc is not None and (not isinstance(desc, str) or "\n" in desc):
            errs.append(f"criteria[{key!r}] must be a one-line description")
    escape = q.get("escape_option")
    if qtype in ("choice", "score"):
        if len(criteria) < 2:
            errs.append(f"{qtype} needs >= 2 criteria")
        if qtype == "choice" and len(criteria) > MAX_CHOICE_OPTIONS:
            errs.append(f"choice allows at most {MAX_CHOICE_OPTIONS} options")
        if qtype == "score" and len(criteria) > MAX_SCORE_LEVELS:
            errs.append(f"score allows at most {MAX_SCORE_LEVELS} levels")
        if not isinstance(escape, str) or escape not in criteria:
            errs.append("escape_option must name one of the criteria")
    elif qtype == "noul":
        if criteria:
            errs.append("noul criteria must be {}")
        if escape not in (None, ""):
            errs.append("noul has no escape_option")
        examples = q.get("examples")
        if examples is not None:
            if not isinstance(examples, dict) or not set(examples) <= {"true", "false"}:
                errs.append("examples must be an object with only true/false keys")
            elif any(not isinstance(v, str) for v in examples.values()):
                errs.append("examples values must be strings")
    keys = q.get("state_keys")
    if not isinstance(keys, list) or not keys or any(not isinstance(k, str) or not k.strip() for k in keys):
        errs.append("state_keys must be a non-empty list of strings")
    thresholds = q.get("thresholds")
    if not isinstance(thresholds, dict) or not _num01(thresholds.get("act")) or not _num01(thresholds.get("flag")):
        errs.append("thresholds must carry act and flag in [0,1]")
    else:
        if thresholds["flag"] >= thresholds["act"]:
            errs.append("thresholds.flag must be below thresholds.act")
        if thresholds["act"] == 0.5:
            errs.append("thresholds.act must not be 0.5 (three bands, never a coin flip)")
    target = q.get("target")
    if target is not None and not (_is_num(target) and 0 < target <= 1):
        errs.append("target must be a number in (0,1]")
    notes = q.get("notes")
    if notes is not None and not isinstance(notes, str):
        errs.append("notes must be a string")
    return errs


def _load_question_object(item, base: Path) -> dict:
    if isinstance(item, dict):
        q = dict(item)
        q["_source"] = "inline"
    elif isinstance(item, str):
        path = Path(item)
        if not path.is_absolute():
            candidate = base / path
            path = candidate if candidate.exists() else project_dir() / path
        data = _load_json(path)
        if not isinstance(data, dict):
            raise DecisionsError(f"question file unreadable: {item}")
        q = dict(data)
        q["_source"] = str(path)
    else:
        raise DecisionsError("questions entries must be file paths or objects")
    problems = validate_question(q)
    if problems:
        raise DecisionsError(f"question {q.get('question_id', '?')}: {problems[0]}")
    q["_hash"] = question_hash(q)
    return q


def load_questions(path_str: str) -> list:
    path = Path(path_str)
    data = _load_json(path)
    if data is None:
        raise DecisionsError(f"questions file unreadable: {path_str}")
    base = path.parent if path.parent != Path("") else Path(".")
    if isinstance(data, dict) and "questions" in data and "question_id" not in data:
        items = data.get("questions")
        if not isinstance(items, list) or not items:
            raise DecisionsError("questions bundle is empty")
        questions = [_load_question_object(item, base) for item in items]
    else:
        questions = [_load_question_object(data, base)]
    seen = set()
    for q in questions:
        if q["question_id"] in seen:
            raise DecisionsError(f"duplicate question_id {q['question_id']}")
        seen.add(q["question_id"])
    return questions


# ---------------------------------------------------------------------------
# §4.2 Redaction — values → [REDACTED], credential-named keys dropped
# ---------------------------------------------------------------------------

# hooks/pre-bash-guard.sh carries no secret regexes (it guards dangerous
# commands), so the key shapes named in decisions-guard §4 live here.
CREDENTIAL_KEY = re.compile(
    r"(?i)(api[_-]?key|apikey|secret|passw(or)?d|authorization|bearer|cookie|"
    r"credential|private[_-]?key|access[_-]?key|(^|_)token$)"
)

SECRET_PATTERNS = [
    # Bearer first so `Authorization: Bearer <tok>` never leaves the token behind.
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9\-._~+/]{8,}=*"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization|bearer)\b[\"']?(\s*[:=]\s*)[\"']?(\S+)"),
     r"\1\2[REDACTED]"),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), "[REDACTED]"),
    (re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED]"),                       # AWS
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"), "[REDACTED]"),                     # GitHub
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED]"),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), "[REDACTED]"),                     # Slack
    (re.compile(r"\bsk-(ant-|proj-|or-)?[A-Za-z0-9_-]{20,}"), "[REDACTED]"),          # OpenAI / Anthropic / OpenRouter
    (re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), "[REDACTED]"),                          # Google
    (re.compile(r"\b[sr]k_(live|test)_[A-Za-z0-9]{16,}\b"), "[REDACTED]"),            # Stripe
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"), "[REDACTED]"),  # JWT
    (re.compile(r"://[^/\s:@]+:[^/\s@]+@"), "://[REDACTED]@"),                        # URL credentials
]


def redact_text(text: str) -> str:
    for pattern, replacement in SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def redact(obj):
    if isinstance(obj, dict):
        out = {}
        for key, value in obj.items():
            if isinstance(key, str) and CREDENTIAL_KEY.search(key):
                continue
            out[key] = redact(value)
        return out
    if isinstance(obj, list):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


# ---------------------------------------------------------------------------
# §4.3 Trimming — ≈4 chars/token, tail for logs, head for diffs
# ---------------------------------------------------------------------------

TAIL_KEYS = re.compile(r"(?i)(log|tail|output)")
HEAD_KEYS = re.compile(r"(?i)(diff|hunk|body)")


def estimate_tokens(obj) -> int:
    return math.ceil(len(_canon(obj)) / CHARS_PER_TOKEN)


def _walk_strings(obj, path=(), key=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk_strings(v, path + (k,), k if isinstance(k, str) else key)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk_strings(v, path + (i,), key)
    elif isinstance(obj, str):
        yield path, key, obj


def _set_path(root, path, value):
    if not path:
        return value
    node = root
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = value
    return root


def trim_state(state, max_tokens: int):
    budget = max_tokens * CHARS_PER_TOKEN
    for _ in range(256):
        size = len(_canon(state))
        if size <= budget:
            break
        candidates = [(len(s), path, key, s) for path, key, s in _walk_strings(state)
                      if len(s) > TRIM_MIN_KEEP + 64]
        if not candidates:
            break
        candidates.sort(key=lambda c: c[0], reverse=True)
        length, path, key, text = candidates[0]
        keep = max(TRIM_MIN_KEEP, length - (size - budget) - 64)
        if keep >= length:
            break
        marker = TRIM_MARKER.format(n=length - keep)
        if TAIL_KEYS.search(key) and not HEAD_KEYS.search(key):
            new = marker + text[-keep:]
        else:
            new = text[:keep] + marker
        state = _set_path(state, path, new)
    return state


# ---------------------------------------------------------------------------
# Backends and wire format
# ---------------------------------------------------------------------------

def _level_text(name: str, desc) -> str:
    return f"{name}: {desc}" if isinstance(desc, str) and desc.strip() else name


def wire_questions(questions: list, backend: str) -> dict:
    out = {}
    for q in questions:
        qtype = q["type"]
        wire = {"type": qtype, "instructions": q["instructions"]}
        if qtype == "choice":
            wire["criteria"] = {k: (v if v else None) for k, v in q["criteria"].items()}
        elif qtype == "score":
            wire["criteria"] = [_level_text(k, v) for k, v in q["criteria"].items()]
        else:
            examples = q.get("examples")
            if isinstance(examples, dict) and examples:
                wire["criteria"] = {k: examples[k] for k in ("true", "false") if k in examples}
            if backend == "vercel":
                wire["type"] = "boolean"
        out[q["question_id"]] = wire
    return out


# The only paths a local base may carry: bare host, an OpenAI-style /v1 base, or a known endpoint.
_LOCAL_BASE_PATHS = ("", "/", "/v1", "/v1/", "/v1/systemone", "/v1/systemone/",
                     "/v1/chat/completions", "/v1/chat/completions/")


def local_url_ok(url: str) -> bool:
    """Local means THIS machine: http, a literal 127.0.0.1 or [::1], an explicit
    non-zero port, no userinfo, no query or fragment, and a path that is bare,
    /v1, /v1/systemone or /v1/chat/completions. `localhost` (resolver-dependent), LAN addresses, other
    hostnames and 0.0.0.0 are all refused."""
    url = url.strip()
    if "?" in url or "#" in url:
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
        host = parts.hostname
    except ValueError:
        return False
    return (parts.scheme == "http" and host in ("127.0.0.1", "::1") and port is not None and port != 0
            and parts.username is None and parts.password is None and parts.path in _LOCAL_BASE_PATHS)


def backend_config(backend: str, primary: str) -> dict:
    """URL + headers + key presence for one backend. Never mixes keys across hosts."""
    override = _env("ARTH_DECISIONS_BASE_URL") if backend == primary else ""
    per_backend = _env(f"DECISIONS_{backend.upper()}_BASE_URL")
    model = _env("ARTH_DECISIONS_MODEL") or DEFAULT_MODEL
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": f"claude-agents-decisions/{VERSION}",
        "X-TypeSafe-SDK": f"claude-agents-decisions/{VERSION}",
    }
    if backend == "local":
        # Private by construction: no default URL, never TYPESAFE_BASE_URL, no
        # Authorization header, loopback literal only. A bad URL is "not configured".
        base = (override or per_backend).rstrip("/")
        for suffix in ("/v1/chat/completions", "/v1/systemone", "/v1"):
            if base.endswith(suffix):
                base = base[:-len(suffix)].rstrip("/")   # any known endpoint form: the path is appended once below
                break
        url = base + "/v1/chat/completions"
        missing = "loopback ARTH_DECISIONS_BASE_URL (http://127.0.0.1:<port>)"
        if "localhost" in base.lower():
            missing += "; localhost is no longer accepted, re-run setup to rewrite it"
        return {"url": url, "headers": headers, "key_ok": bool(base) and local_url_ok(base),
                "model": model, "missing": missing}
    if backend == "direct":
        key = _env("TYPESAFE_API_KEY")
        base = override or per_backend or _env("TYPESAFE_BASE_URL") or DEFAULT_DIRECT_BASE
        if key:
            headers["Authorization"] = f"Bearer {key}"
        # decisions-setup writes the descriptor endpoint (…/v1/systemone) verbatim as
        # ARTH_DECISIONS_BASE_URL; a bare host is also accepted. Never double the path.
        base = base.rstrip("/")
        url = base if base.endswith("/v1/systemone") else base + "/v1/systemone"
        return {"url": url, "headers": headers,
                "key_ok": bool(key), "model": model, "missing": "TYPESAFE_API_KEY"}
    if backend == "cloudflare":
        token = _env("CLOUDFLARE_API_TOKEN")
        account = _env("CLOUDFLARE_ACCOUNT_ID")
        url = override or per_backend or f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run"
        # decisions-setup keeps the literal $CLOUDFLARE_ACCOUNT_ID in the project env
        # file so the account id never sits in a project file; expand it here
        # from the key file (only this one name, never generic expandvars).
        url = url.replace("${CLOUDFLARE_ACCOUNT_ID}", account).replace("$CLOUDFLARE_ACCOUNT_ID", account)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return {"url": url, "headers": headers, "key_ok": bool(token and (account or override or per_backend)),
                "model": CLOUDFLARE_SLUG, "missing": "CLOUDFLARE_API_TOKEN/CLOUDFLARE_ACCOUNT_ID"}
    if backend == "vercel":
        key = _env("AI_GATEWAY_API_KEY")
        slug = model if "/" in model else VERCEL_SLUG
        headers.update({
            "ai-evaluation-model-specification-version": "4",
            "ai-model-id": slug,
            "ai-gateway-protocol-version": "0.0.1",   # sent by the reference Go client; UNVERIFIED whether required
            "ai-gateway-auth-method": "api-key",
        })
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return {"url": override or per_backend or DEFAULT_VERCEL_URL, "headers": headers,
                "key_ok": bool(key), "model": slug, "missing": "AI_GATEWAY_API_KEY"}
    raise DecisionsError(f"unknown backend {backend}")


def build_body(backend: str, cfg: dict, state, questions: list) -> bytes:
    wire = wire_questions(questions, backend)
    if backend in ("direct", "local"):
        body = {"state": state, "model": cfg["model"], "questions": wire}
    elif backend == "cloudflare":
        # ASSUMPTION (research 01 §6.1): `/ai/run` takes {model, input}. A
        # ARTH_DECISIONS_BASE_URL that already names the model in its path (Workers AI's
        # `/ai/run/<model>` form, decisions-guard §0) gets the bare input instead.
        if cfg["url"].rstrip("/").endswith("/ai/run"):
            body = {"model": cfg["model"], "input": {"state": state, "questions": wire}}
        else:
            body = {"state": state, "questions": wire}
    else:
        body = {"state": state, "questions": wire,
                "providerOptions": {"gateway": {"zeroDataRetention": True, "disallowPromptTraining": True,
                                                "only": ["typesafe-ai"]}}}
    return json.dumps(body, ensure_ascii=False).encode("utf-8")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # Never follow a redirect carrying the bearer token (research 01 §8.15).
    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)
# Loopback (decisions-local, test mocks) never goes through an HTTP(S)_PROXY.
_OPENER_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1", "[::1]")


def _opener_for(url: str):
    host = urllib.parse.urlsplit(url).hostname or ""
    return _OPENER_LOOPBACK if host in _LOOPBACK_HOSTS else _OPENER


def http_post(url: str, headers: dict, body: bytes, timeout_ms: int) -> dict:
    """POST with a HARD deadline: the socket timeout bounds each read, the
    thread join bounds the whole exchange. Returns {status, body} or {error}."""
    result = {}

    def run():
        try:
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            with _opener_for(url).open(req, timeout=max(0.05, timeout_ms / 1000.0)) as resp:
                result["status"] = resp.status
                result["body"] = resp.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            result["status"] = exc.code
            try:
                result["body"] = exc.read(MAX_RESPONSE_BYTES + 1)
            except Exception:  # noqa: BLE001 — body is optional on an error
                result["body"] = b""
        except Exception as exc:  # noqa: BLE001 — every transport failure is one class here
            result["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout_ms / 1000.0 + 0.05)
    if worker.is_alive():
        return {"error": TimeoutError(f"deadline {timeout_ms} ms")}
    return result


def _is_outage(result: dict) -> bool:
    if "error" in result:
        return True
    status = result.get("status")
    return status in (408, 429) or (isinstance(status, int) and status >= 500)


# ---------------------------------------------------------------------------
# Normalisation to the direct shape
# ---------------------------------------------------------------------------

def _choice_confidence(probs: dict) -> float:
    n = len(probs)
    if n <= 1:
        return 1.0
    return max(0.0, min(1.0, (max(probs.values()) - 1.0 / n) / (1.0 - 1.0 / n)))


def _score_confidence(probs: dict) -> float:
    n = len(probs)
    if n <= 1:
        return 1.0
    ordered = [float(probs.get(str(i), 0.0)) for i in range(n)]
    mode = max(range(n), key=lambda i: ordered[i])
    uniform_mad = sum(abs(i - (n - 1) / 2.0) for i in range(n)) / n
    if uniform_mad <= 0:
        return 1.0
    return max(0.0, min(1.0, 1.0 - sum(p * abs(i - mode) for i, p in enumerate(ordered)) / uniform_mad))


def normalise(backend: str, status, raw: bytes, questions: list, cfg: dict) -> dict:
    if status is None:
        raise DecisionsError("no response")
    if not isinstance(status, int) or status // 100 != 2:
        # Error bodies echo the caller's state on 422 — never surface them.
        raise DecisionsError(f"http {status}")
    if len(raw) > MAX_RESPONSE_BYTES:
        raise DecisionsError("response too large")
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise DecisionsError("malformed response: not json") from None
    except RecursionError:
        if backend != "local":
            raise                                # hosted backends: unchanged (generic decisions: line)
        raise DecisionsError("malformed response: not json") from None
    if not isinstance(data, dict):
        raise DecisionsError("malformed response: not an object")

    if backend == "cloudflare":
        if "success" in data and data.get("success") is not True:
            raise DecisionsError("cloudflare: success=false")
        result = data.get("result", data)
        if isinstance(result, dict) and "answers" not in result and isinstance(result.get("result"), dict):
            if result.get("state") not in (None, "Completed"):
                raise DecisionsError(f"cloudflare: state {result.get('state')}")
            result = result["result"]
        if not isinstance(result, dict):
            raise DecisionsError("cloudflare: no result")
        data = result

    if backend == "vercel":
        answers = data.get("answers")
        if not isinstance(answers, dict):
            raise DecisionsError("malformed response: answers missing")
        meta = data.get("providerMetadata")
        conf = {}
        if isinstance(meta, dict) and isinstance(meta.get("typesafe"), dict):
            conf = meta["typesafe"].get("confidence") or {}
        converted = {}
        by_id = {q["question_id"]: q for q in questions}
        for qid, ans in answers.items():
            if not isinstance(ans, dict):
                converted[qid] = ans
                continue
            ans = dict(ans)
            if ans.get("type") == "boolean":
                ans = {"type": "noul", "noul": ans.get("probability")}
            elif ans.get("type") in ("choice", "score"):
                probs = ans.get("probabilities")
                if qid in conf:
                    ans["confidence"] = conf[qid]
                elif isinstance(probs, dict) and all(_is_num(v) for v in probs.values()) and probs:
                    # Gateway omitted confidence: the adapter formula, labelled derived.
                    ans["confidence"] = (_choice_confidence(probs) if ans["type"] == "choice"
                                         else _score_confidence(probs))
                    ans["confidence_derived"] = True
                if ans["type"] == "score" and "legend" not in ans and qid in by_id:
                    ans["legend"] = {str(i): _level_text(k, v)
                                     for i, (k, v) in enumerate(by_id[qid]["criteria"].items())}
            converted[qid] = ans
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        data = {
            "model": data.get("model") or cfg.get("model"),
            "answers": converted,
            "usage": {"input_tokens": usage.get("inputTokens", usage.get("input_tokens")),
                      "output_tokens": usage.get("outputTokens", usage.get("output_tokens"))},
        }
    return data


# ---------------------------------------------------------------------------
# Local chat-logprobs adapter (plan local-arth-decisions, task 6)
# ---------------------------------------------------------------------------
# The local runtime has no System One endpoint. Each question is one
# /v1/chat/completions call that asks for ONE code token; the answer comes from
# the first-token logprobs, mapped to the direct shape so normalise() and
# validate_answers() stay unchanged. tests/manual/decisions-local-probe.py imports
# local_codes / local_prompt / local_chat_payload so probe and adapter send
# identical prompts.

def local_codes(q: dict) -> dict:
    """{code: option name}: choice A.. in criteria order, score 0..n-1, noul Y/N."""
    if q["type"] == "choice":
        return {chr(ord("A") + i): name for i, name in enumerate(q["criteria"])}
    if q["type"] == "score":
        return {str(i): name for i, name in enumerate(q["criteria"])}
    return {"Y": "true", "N": "false"}


def local_prompt(state, q: dict, codes: dict) -> str:
    """State first (prefix-cache friendly), then the instructions and the codes."""
    lines = ["STATE (JSON):", json.dumps(state, ensure_ascii=False), "",
             f"QUESTION: {q['instructions']}", "Answer with exactly one code:"]
    for code, name in codes.items():
        desc = q["criteria"].get(name, "") if q["type"] != "noul" else ""
        lines.append(f"{code} = {name}" + (f": {desc}" if isinstance(desc, str) and desc else ""))
    lines.append("Answer:")
    return "\n".join(lines)


def local_chat_payload(model: str, prompt: str) -> dict:
    # No grammar / response_format: masking would distort the probabilities.
    return {"model": model,
            "messages": [{"role": "system", "content": LOCAL_SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
            "temperature": 0, "max_tokens": 1, "logprobs": True, "top_logprobs": LOCAL_TOP_LOGPROBS,
            "seed": 0, "chat_template_kwargs": {"enable_thinking": False}}


def _local_first_token(raw: bytes):
    """(model, first_token, top_logprobs, usage) from a chat completion, or None
    when the body is not the expected shape."""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
        content = data["choices"][0]["logprobs"]["content"]
        first = content[0]
        tops = first.get("top_logprobs")
    except (ValueError, RecursionError, KeyError, IndexError, TypeError, AttributeError):
        return None
    if not isinstance(data, dict) or not isinstance(tops, list):
        return None
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return data.get("model"), str(first.get("token", "")), tops, usage


def _local_answer(q: dict, codes: dict, first_token: str, tops: list):
    """(answer, None) or (None, error_detail). Never guesses (EC-6, EC-7)."""
    first = first_token.strip()
    if first.lower().startswith(("<think", "<|")):
        return None, "invalid_reasoning_model"
    if first not in codes:
        return None, "invalid_output"   # not a code and not a reasoning marker: the model did not follow the format
    mass = {c: 0.0 for c in codes}
    seen, raw_seen, total_all = set(), set(), 0.0
    for entry in tops:
        if not isinstance(entry, dict):
            continue
        raw, lp = str(entry.get("token", "")), entry.get("logprob")
        if raw in raw_seen:
            continue                        # a repeated token string counts once (first occurrence)
        raw_seen.add(raw)
        if not isinstance(lp, (int, float)) or isinstance(lp, bool):   # not _is_num: isfinite overflows on huge ints
            continue
        if not lp <= 1e-6:
            return None, "invalid_output"   # a logprob is <= 0: positive, NaN or huge values are a broken runtime
        if lp < -745:
            continue                        # exp underflows to 0: effectively absent
        p_tok = math.exp(lp)
        total_all += p_tok
        tok = raw.strip()
        if tok in mass:
            mass[tok] += p_tok
            seen.add(tok)
    if total_all > 1.01:
        return None, "invalid_coverage"     # the top-k cannot hold more than all the probability
    total = sum(mass.values())
    if len(seen) != len(codes) or total < LOCAL_MIN_COVERAGE:
        return None, "invalid_coverage"
    probs = {c: min(1.0, m / total) for c, m in mass.items()}
    names = list(codes.values())
    if q["type"] == "noul":
        return {"type": "noul", "noul": probs["Y"] / (probs["Y"] + probs["N"])}, None
    if q["type"] == "choice":
        by_name = {codes_name: probs[c] for c, codes_name in codes.items()}
        pick = max(names, key=lambda n: by_name[n])   # first max wins: ties go to criteria order
        return {"type": "choice", "choice": pick, "confidence": _choice_confidence(by_name),
                "probabilities": by_name}, None
    level = max(range(len(names)), key=lambda i: probs[str(i)])   # ARGMAX level, not the expected value
    return {"type": "score", "score": float(level), "confidence": _score_confidence(probs),
            "probabilities": probs,
            "legend": {str(i): _level_text(n, q["criteria"][n]) for i, n in enumerate(names)}}, None


def _json_error(raw: bytes) -> bool:
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except (ValueError, RecursionError):
        return False
    return isinstance(data, dict) and bool(data.get("error"))


def _usage_ok(value) -> bool:
    # A token count from an untrusted runtime: a sane non-negative number (huge ints would overflow _is_num).
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1e12


def local_chat_ask(cfg: dict, state, questions: list, deadline_ms: int) -> dict:
    """One chat call per question under ONE shared deadline, all or nothing.
    Success: {status: 200, body: <direct-shape JSON bytes>}. A transport / HTTP
    failure returns that call's raw result untouched (cmd_ask classifies it).
    A content failure returns {"invalid": <error_detail>}; no partial answer."""
    deadline = time.monotonic() + deadline_ms / 1000.0
    answers, model, tokens_in, tokens_out = {}, None, 0, 0
    for q in questions:
        codes = local_codes(q)
        if (q["type"] == "choice" and len(codes) > 26) or (q["type"] == "score" and len(codes) > 10):
            return {"invalid": "invalid_output"}   # no one-token code exists for that many options
        remaining = int((deadline - time.monotonic()) * 1000)
        if remaining < 1:
            return {"error": TimeoutError(f"deadline {deadline_ms} ms")}
        body = json.dumps(local_chat_payload(cfg["model"], local_prompt(state, q, codes)),
                          ensure_ascii=False).encode("utf-8")
        result = http_post(cfg["url"], cfg["headers"], body, remaining)
        status = result.get("status")
        if "error" in result or not isinstance(status, int) or status // 100 != 2:
            return result
        raw_body = result.get("body", b"")
        parsed = _local_first_token(raw_body) if len(raw_body) <= MAX_RESPONSE_BYTES else None
        if parsed is None:
            # A 2xx that is not a chat completion with logprobs is ALWAYS invalid and never goes
            # downstream (a body already shaped like direct answers must not bypass coverage).
            return {**result, "invalid": "error_body" if b'"error"' in raw_body[:200000] and _json_error(raw_body) else "invalid_output"}
        resp_model, first_token, tops, usage = parsed
        answer, detail = _local_answer(q, codes, first_token, tops)
        if detail:
            return {"invalid": detail}
        answers[q["question_id"]] = answer
        model = model or (resp_model if isinstance(resp_model, str) else None)
        tokens_in = tokens_in + usage["prompt_tokens"] if tokens_in is not None and _usage_ok(usage.get("prompt_tokens")) else None
        tokens_out = tokens_out + usage["completion_tokens"] if tokens_out is not None and _usage_ok(usage.get("completion_tokens")) else None
    out = {"model": model or cfg["model"], "answers": answers,
           "usage": {"input_tokens": tokens_in, "output_tokens": tokens_out}}
    return {"status": 200, "body": json.dumps(out).encode("utf-8")}


# ---------------------------------------------------------------------------
# §4.6 Validation
# ---------------------------------------------------------------------------

def _check_distribution(probs, expected_keys: list, where: str) -> dict:
    if not isinstance(probs, dict):
        raise DecisionsError(f"{where}: probabilities missing")
    if set(probs) != set(expected_keys):
        raise DecisionsError(f"{where}: probabilities do not cover every option")
    for key, value in probs.items():
        if not _num01(value):
            raise DecisionsError(f"{where}: probability {key} out of range")
    total = sum(float(v) for v in probs.values())
    if abs(total - 1.0) > max(0.01, len(probs) * 0.005):
        raise DecisionsError(f"{where}: probabilities sum to {total:.3f}")
    return {k: float(probs[k]) for k in expected_keys}


def validate_answers(response: dict, questions: list) -> dict:
    answers = response.get("answers")
    if not isinstance(answers, dict):
        raise DecisionsError("malformed response: answers missing")
    out = {}
    for q in questions:
        qid = q["question_id"]
        ans = answers.get(qid)
        if not isinstance(ans, dict):
            raise DecisionsError(f"{qid}: answer missing")
        if ans.get("type") != q["type"]:
            raise DecisionsError(f"{qid}: type mismatch")
        if q["type"] == "noul":
            value = ans.get("noul")
            if not _num01(value):
                raise DecisionsError(f"{qid}: noul out of range")
            if "confidence" in ans:
                raise DecisionsError(f"{qid}: noul carries confidence")
            out[qid] = {"type": "noul", "noul": float(value)}
            continue
        confidence = ans.get("confidence")
        if not _num01(confidence):
            raise DecisionsError(f"{qid}: confidence out of range")
        names = list(q["criteria"].keys())
        if q["type"] == "choice":
            choice = ans.get("choice")
            if not isinstance(choice, str) or choice not in names:
                raise DecisionsError(f"{qid}: choice not in criteria")
            probs = _check_distribution(ans.get("probabilities"), names, qid)
            if probs[choice] < max(probs.values()) - 1e-9:
                raise DecisionsError(f"{qid}: choice is not the argmax")
            norm = {"type": "choice", "choice": choice, "confidence": float(confidence), "probabilities": probs}
        else:
            n = len(names)
            score = ans.get("score")
            if not _is_num(score) or not 0.0 <= score <= n - 1:
                raise DecisionsError(f"{qid}: score out of range")
            legend = ans.get("legend")
            if not isinstance(legend, dict) or set(legend) != {str(i) for i in range(n)}:
                raise DecisionsError(f"{qid}: legend does not match levels")
            for i, name in enumerate(names):
                if legend[str(i)] != _level_text(name, q["criteria"][name]):
                    raise DecisionsError(f"{qid}: legend level {i} differs from the request")
            probs = _check_distribution(ans.get("probabilities"), [str(i) for i in range(n)], qid)
            level = names[max(range(n), key=lambda i: probs[str(i)])]
            norm = {"type": "score", "score": float(score), "level": level, "confidence": float(confidence),
                    "probabilities": {names[i]: probs[str(i)] for i in range(n)}}
        if ans.get("confidence_derived"):
            norm["confidence_derived"] = True
        out[qid] = norm
    return out


# ---------------------------------------------------------------------------
# §8 Offline harness
# ---------------------------------------------------------------------------

def fake_response(questions: list, default_backend: str):
    """(status, body_bytes, backend) from ARTH_DECISIONS_FAKE_RESPONSES — zero network."""
    root = Path(_env("ARTH_DECISIONS_FAKE_RESPONSES"))
    path = None
    if root.is_dir():
        for q in questions:
            candidate = root / f"{q['question_id']}.json"
            if candidate.is_file():
                path = candidate
                break
        if path is None and (root / "default.json").is_file():
            path = root / "default.json"
    elif root.is_file():
        path = root
    if path is None:
        raise DecisionsError("fake: no fixture")
    try:
        raw = path.read_bytes()
    except OSError:
        raise DecisionsError("fake: unreadable fixture") from None
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return 200, raw, default_backend
    if isinstance(data, dict) and isinstance(data.get("_fixture"), dict):
        fixture = data["_fixture"]
        if fixture.get("timeout"):
            raise DecisionsError("timeout (fixture)")
        body = fixture.get("body", "")
        body_bytes = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
        return int(fixture.get("status", 200)), body_bytes, fixture.get("backend") or default_backend
    return 200, raw, default_backend


# ---------------------------------------------------------------------------
# Log I/O
# ---------------------------------------------------------------------------

def _read_jsonl(path: Path) -> list:
    rows = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def _append_jsonl(path: Path, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(payload)


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _log_exists() -> bool:
    return any(p.is_file() for p in [log_path()] + _legacy_paths(log_path(), LOG_NAMES))


def _read_log_rows() -> list:
    """Every decision row: the legacy log first, then the canonical one. A row
    the canonical log also holds (same decision_id, e.g. after a copy-on-update)
    is read from the canonical log only, so nothing is counted twice."""
    canonical = _read_jsonl(log_path())
    seen = {r.get("decision_id") for r in canonical if r.get("decision_id")}
    rows = []
    for path in _legacy_paths(log_path(), LOG_NAMES):
        rows.extend(r for r in _read_jsonl(path) if not (r.get("decision_id") and r.get("decision_id") in seen))
    return rows + canonical


def _update_log(update) -> int:
    """Read-modify-write of decision rows. `update(row)` mutates a matching row
    and returns True. Matches in the canonical log are rewritten in place
    (atomic). A match found only in a legacy log is copied, updated, to the
    canonical log (copy-on-update; the copy keeps its ts and request_id): the
    legacy file is never written. A legacy row with a null decision_id has no
    key to deduplicate a copy by, so it is read-only: readers still count it
    (it passes through _read_log_rows), updates never touch or copy it."""
    path = log_path()
    matched, changed, lines, seen = 0, False, [], set()
    if path.is_file():
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                stripped = line.strip()
                if stripped:
                    try:
                        row = json.loads(stripped)
                    except ValueError:
                        row = None
                    if isinstance(row, dict):
                        if row.get("decision_id"):
                            seen.add(row["decision_id"])
                        if update(row):
                            matched += 1
                            changed = True
                            line = json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n"
                lines.append(line)
    copies = []
    for legacy in _legacy_paths(path, LOG_NAMES):
        for row in _read_jsonl(legacy):
            did = row.get("decision_id")
            if not did or did in seen:
                continue
            if update(row):
                matched += 1
                seen.add(did)
                copies.append(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    if changed or copies:
        text = "".join(lines)
        if text and not text.endswith("\n"):
            text += "\n"
        _write_atomic(path, text + "".join(copies))
    return matched


def save_locks(locks: dict) -> None:
    _write_atomic(locks_path(), json.dumps(locks, indent=2, sort_keys=True) + "\n")


# ---------------------------------------------------------------------------
# ask
# ---------------------------------------------------------------------------

def _effective_thresholds(q: dict, locks: dict) -> dict:
    lock = locks.get(q["question_id"])
    if isinstance(lock, dict) and isinstance(lock.get("thresholds"), dict):
        act, flag = lock["thresholds"].get("act"), lock["thresholds"].get("flag")
        if _num01(act) and _num01(flag):
            return {"act": float(act), "flag": float(flag)}
    return {"act": float(q["thresholds"]["act"]), "flag": float(q["thresholds"]["flag"])}


def _old_decision_for(raw, qid):
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(parsed, dict):
        return parsed.get(qid)
    return parsed


# ---- Local-only typed error rows (plan task 2) ------------------------------
# One row per question when a LOCAL ask fails after a request was attempted,
# so a shadow summary can say WHY (never the body text). Online never writes these.
LOCAL_ERRORS = ("timed_out", "invalid", "unavailable", "circuit_open", "context_overflow")
LOCAL_INVALID_DETAILS = ("invalid_reasoning_model", "invalid_coverage", "invalid_output", "model_mismatch", "error_body")
_LOCAL_RUNTIMES = {1234: "lmstudio", 11434: "ollama"}
_CONTEXT_OVERFLOW_RE = re.compile(
    r"context[ _-]?(length|window|size)|n_ctx|maximum context|too many tokens|"
    r"exceeds? the (available )?context|prompt is too long|token limit", re.IGNORECASE)


def _local_runtime(url: str) -> str:
    try:
        return _LOCAL_RUNTIMES.get(urllib.parse.urlsplit(url).port, "unknown")
    except ValueError:
        return "unknown"


def _body_text(raw) -> str:
    return raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else ""


def _local_classify(message: str, result: dict) -> tuple:
    """(error, error_detail) for a failed local ask. error_detail is a short
    fixed token, never a slice of the response body."""
    err = result.get("error") if result else None
    if message.startswith("circuit open"):
        return "circuit_open", "circuit_open"
    if message == "error_body" and _CONTEXT_OVERFLOW_RE.search(_body_text(result.get("body") if result else None)):
        return "context_overflow", "context_overflow"
    if message in LOCAL_INVALID_DETAILS:
        return "invalid", message
    if message.startswith("state exceeds"):
        return "context_overflow", "trim_budget"
    # socket.timeout is TimeoutError only from python 3.10; before that it is a bare OSError.
    if isinstance(err, (TimeoutError, socket.timeout)) or message == "timeout":
        return "timed_out", "deadline"
    if err is not None:
        return "unavailable", f"transport_{type(err).__name__}"[:60]
    status = result.get("status") if result else None
    body = _body_text(result.get("body")) if result else ""
    if _CONTEXT_OVERFLOW_RE.search(body) and (not isinstance(status, int) or status // 100 != 2 or '"error"' in body):
        return "context_overflow", "context_overflow"
    if isinstance(status, int) and status // 100 != 2:
        return "unavailable", f"http_{status}"
    if '"error"' in body[:200000]:
        try:
            parsed = json.loads(body)
        except (ValueError, RecursionError):
            parsed = None
        if isinstance(parsed, dict) and parsed.get("error"):
            return "invalid", "error_body"
    return "invalid", "invalid_output"


def _local_context(url: str, trim_tokens: int) -> dict:
    # engine_version and quant arrive with detect-local (plan task 7); None until then.
    return {"runtime": _local_runtime(url), "engine_version": None, "trim_tokens": trim_tokens, "quant": None}


def _local_error_rows(questions, args, state_sha, state_tokens, mode, context, kind, detail,
                      latency_ms, model, ctx, locks) -> list:
    ts, request_id = _now_iso(), str(uuid.uuid4())
    rows = []
    for q in questions:
        rows.append({
            "ts": ts, "decision_id": None, "skill": args.skill, "step": args.step,
            "question_id": q["question_id"], "question_hash": q["_hash"], "type": q["type"],
            "state_sha256": state_sha, "state_tokens": state_tokens,
            "backend": "local", "model_id": model, "mode": mode, "context": context,
            "answer": None, "probabilities": None, "confidence": None,
            "thresholds": _effective_thresholds(q, locks),
            "old_decision": _old_decision_for(args.old_decision, q["question_id"]),
            "latency_ms": latency_ms, "input_tokens": None, "output_tokens": None,
            "cost_usd": 0, "outcome": None,
            "run_id": _env("EVAL_RUN_ID") or None, "cell_id": _env("EVAL_CELL_ID") or None,
            "fallback_used": False, "error": kind, "error_detail": detail[:60],
            "gate": args.gate, **ctx, "request_id": request_id,
        })
    return rows


def cmd_ask(args) -> int:
    fake = bool(_env("ARTH_DECISIONS_FAKE_RESPONSES"))
    questions = load_questions(args.questions)
    gate = args.gate or (questions[0]["question_id"] if len(questions) == 1 else None)
    mode = resolve_mode(_flag_value(args), gate)
    if mode == "off" and not fake:
        raise DecisionsError("mode off")
    context = "hook" if _env("ARTH_DECISIONS_CONTEXT").lower() == "hook" else "skill"
    primary = (_env("ARTH_DECISIONS_BACKEND") or "direct").lower()
    if primary not in BACKENDS:
        raise DecisionsError(f"unknown backend {primary}")
    is_local = primary == "local"
    if is_local and context == "hook" and not fake:
        # Skill gates only: a hook gate never waits on a local model. Refused
        # before state is read or any socket opens; no row, circuit untouched.
        raise DecisionsError("local backend runs on skill gates only")

    state = _load_json(Path(args.state))
    if state is None:
        raise DecisionsError("state file unreadable")
    state = redact(state)
    if is_local:
        max_tokens = args.max_state_tokens or _env_int("ARTH_DECISIONS_LOCAL_MAX_STATE_TOKENS", DEFAULT_LOCAL_MAX_STATE_TOKENS)
    else:
        max_tokens = args.max_state_tokens or _env_int("ARTH_DECISIONS_MAX_STATE_TOKENS", DEFAULT_MAX_STATE_TOKENS)
    state = trim_state(state, max_tokens)
    canonical = _canon(state)
    state_sha = _sha256(canonical)
    state_tokens = math.ceil(len(canonical) / CHARS_PER_TOKEN)
    debug_out = _env("ARTH_DECISIONS_DEBUG_STATE_OUT")
    if debug_out:
        # Test hook: what would leave the machine, byte for byte. Never on by default.
        _write_atomic(Path(debug_out), canonical)

    started = time.monotonic()
    fallback_used = False
    result = {}
    log_local_errors = False
    try:
        if fake:
            backend = primary
            status, raw, backend = fake_response(questions, primary)
            cfg = {"model": _env("ARTH_DECISIONS_MODEL") or DEFAULT_MODEL}
        else:
            cfg = backend_config(primary, primary)
            if not cfg["key_ok"]:
                raise DecisionsError(f"missing {cfg['missing']}")
            log_local_errors = is_local   # a request is about to be attempted
            if is_local and state_tokens > max_tokens:
                # trim_state could not reach the local budget (no long strings left to cut):
                # never send oversize state to a small model.
                raise DecisionsError("state exceeds the local trim budget")
            attempt_ms = _env_int("ARTH_DECISIONS_TIMEOUT_MS", DEFAULT_TIMEOUT_MS)
            if context == "hook":
                attempt_ms = min(attempt_ms, HOOK_DEADLINE_MS)
            backend = primary
            open_s = circuit_open_seconds(is_local)
            if open_s and context == "hook":
                raise DecisionsError(f"circuit open ({open_s}s left after {circuit_load(is_local)['failures']} outages)")
            if open_s:
                # Skill context: skip the dead primary; the one hop goes straight to
                # the outage backend when its key exists, otherwise refuse at once.
                result = {"error": RuntimeError("circuit open")}
            else:
                result = (local_chat_ask(cfg, state, questions, attempt_ms) if is_local else
                          http_post(cfg["url"], cfg["headers"], build_body(primary, cfg, state, questions), attempt_ms))
            primary_outage = _is_outage(result)
            if primary_outage and context == "skill" and not is_local:
                # decisions-setup writes ARTH_DECISIONS_OUTAGE_FALLBACK from the keys it found;
                # absent, the outage backend is cloudflare (§0), or direct when
                # cloudflare itself is the primary. Local never falls back to a
                # hosted backend: its state must not leave the machine.
                fallback = _env("ARTH_DECISIONS_OUTAGE_FALLBACK").lower()
                # A hosted primary never hops to local (L4): the local backend needs its own
                # chat-shaped request (local_chat_ask), is shadow-locked and uncalibrated, and
                # decisions-setup never writes it as a fallback. `local` is treated like any unusable
                # value: the hosted outage default below applies.
                if fallback not in BACKENDS or fallback == primary or fallback == "local":
                    fallback = "cloudflare" if primary != "cloudflare" else "direct"
                elapsed_ms = int((time.monotonic() - started) * 1000)
                remaining = min(attempt_ms, SKILL_TOTAL_BUDGET_MS - elapsed_ms)
                fb_cfg = backend_config(fallback, primary)
                if fb_cfg["key_ok"] and remaining >= MIN_ATTEMPT_MS:
                    fb_result = http_post(fb_cfg["url"], fb_cfg["headers"],
                                          build_body(fallback, fb_cfg, state, questions), remaining)
                    if "error" not in fb_result and fb_result.get("status", 0) // 100 == 2:
                        result, cfg, backend, fallback_used = fb_result, fb_cfg, fallback, True
            if primary_outage and not open_s:
                err = result.get("error")
                # socket.timeout is TimeoutError only from python 3.10 (same as _local_classify).
                circuit_note_failure("timeout" if isinstance(err, (TimeoutError, socket.timeout))
                                     else f"transport: {type(err).__name__}" if err is not None
                                     else f"http {result.get('status')}", is_local)
            elif not primary_outage:
                circuit_note_success(is_local)
            if "error" in result:
                err = result["error"]
                if open_s:
                    raise DecisionsError(f"circuit open ({open_s}s left after {circuit_load(is_local)['failures']} outages)")
                raise DecisionsError("timeout" if isinstance(err, (TimeoutError, socket.timeout)) else f"transport: {type(err).__name__}")
            if result.get("invalid"):
                raise DecisionsError(result["invalid"])   # the runtime answered, but not completely (EC-6 / EC-7)
            status, raw = result.get("status"), result.get("body", b"")
        latency_ms = int((time.monotonic() - started) * 1000)

        response = normalise(backend, status, raw, questions, cfg)
        answers = validate_answers(response, questions)
    except DecisionsError as exc:
        if log_local_errors:
            kind, detail = _local_classify(str(exc), result)
            try:
                _append_jsonl(log_path(), _local_error_rows(
                    questions, args, state_sha, state_tokens, mode, context, kind, detail,
                    int((time.monotonic() - started) * 1000), cfg.get("model"),
                    _local_context(cfg.get("url", ""), max_tokens), locks=load_locks()))
            except OSError:
                pass   # an unwritable log must not replace the typed failure below
        raise
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}
    input_tokens = usage.get("input_tokens") if _is_num(usage.get("input_tokens")) else None
    output_tokens = usage.get("output_tokens") if _is_num(usage.get("output_tokens")) else None
    cost = round(input_tokens * USD_PER_INPUT_TOKEN, 9) if input_tokens is not None else None
    if backend == "local" and not fake:
        cost = 0   # a local model costs nothing per call
    model_id = response.get("model") if isinstance(response.get("model"), str) else cfg.get("model")

    locks = load_locks()
    request_id = str(uuid.uuid4())
    ts = _now_iso()
    rows, decision_ids = [], {}
    for q in questions:
        qid = q["question_id"]
        ans = answers[qid]
        decision_id = str(uuid.uuid4())
        decision_ids[qid] = decision_id
        rows.append({
            "ts": ts, "decision_id": decision_id, "skill": args.skill, "step": args.step,
            "question_id": qid, "question_hash": q["_hash"], "type": q["type"],
            "state_sha256": state_sha, "state_tokens": state_tokens,
            "backend": backend, "model_id": model_id, "mode": mode, "context": context,
            "answer": ans, "probabilities": ans.get("probabilities"),
            "confidence": ans.get("confidence") if q["type"] != "noul" else None,
            "thresholds": _effective_thresholds(q, locks),
            "old_decision": _old_decision_for(args.old_decision, qid),
            "latency_ms": latency_ms, "input_tokens": input_tokens, "output_tokens": output_tokens,
            "cost_usd": cost, "outcome": None,
            "run_id": _env("EVAL_RUN_ID") or None, "cell_id": _env("EVAL_CELL_ID") or None,
            "fallback_used": fallback_used, "error": None,
            "request_id": request_id,   # shared by every row of one request; stats sums cost once per id
            **({"gate": args.gate, **_local_context(cfg.get("url", ""), max_tokens)} if backend == "local" and not fake else {}),
        })
    _append_jsonl(log_path(), rows)
    print(json.dumps({
        "answers": answers, "decision_ids": decision_ids, "model_id": model_id, "backend": backend,
        "mode": mode, "context": context, "fallback_used": fallback_used, "state_sha256": state_sha,
        "state_tokens": state_tokens, "latency_ms": latency_ms,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens, "cost_usd": cost},
    }, sort_keys=True))
    return 0


# ---------------------------------------------------------------------------
# outcome
# ---------------------------------------------------------------------------

def _parse_value(text: str):
    lowered = text.strip().lower()
    if lowered in ("true", "yes"):
        return True
    if lowered in ("false", "no"):
        return False
    try:
        return json.loads(text)
    except ValueError:
        return text


def cmd_outcome(args) -> int:
    path = log_path()
    if not _log_exists():
        print(f"Arth Decisions: outcome: no log at {path}", file=sys.stderr)
        return 0
    value = _parse_value(args.value)

    def update(row):
        if row.get("decision_id") != args.decision_id:
            return False
        row["outcome"] = value
        if getattr(args, "source", None):
            row["outcome_source"] = args.source
        elif "outcome_source" in row:
            # a real (skill-side) label replaces a proxy one
            del row["outcome_source"]
        return True

    if not _update_log(update):
        print(f"Arth Decisions: outcome: decision {args.decision_id} not found", file=sys.stderr)
    return 0


# `router-link` — R1/R2: one route row links Arth Decisions' judgment to the Arth Router's pick.
_ROUTER_FACT_KEYS = ("decision_id", "model", "harness", "platform", "effort", "task_type")
# R1: type_hint, risk, complexity. R2: the four judgments the router cannot
# compute from keywords. Every value is short plain text on the row —
# protected_path stays the word "true"/"false" here, because the row records
# what the caller judged; the wire body is where it becomes a JSON bool.
_ROUTER_HINT_KEYS = ("type_hint", "risk", "complexity", "blast_radius",
                     "tool_use_reliability_needed", "latency_sensitivity",
                     "protected_path")
_ROUTER_TEXT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:/@+-]{0,119}$")


def _router_text(value):
    return value if isinstance(value, str) and _ROUTER_TEXT.match(value) else None


def cmd_router_link(args) -> int:
    """Stamp `router` on one row: what the Arth Router returned for the same
    message (decision_id, model, harness, platform, effort, task_type) and the
    hint Arth Decisions' answer produced (`hint`), with `hint_sent` / `hint_reason` so a
    shadow row records what WOULD have been sent. Only short plain-text values
    are kept. Exit 0 always; a missing log, row or router file is a no-op."""
    facts = _load_json(Path(args.router_file)) if args.router_file else None
    link = {}
    if isinstance(facts, dict):
        for key in _ROUTER_FACT_KEYS:
            value = _router_text(facts.get(key))
            if value is not None:
                link[key] = value
    hint = {}
    for key in _ROUTER_HINT_KEYS:
        value = _router_text(getattr(args, key, None))
        if value is not None:
            hint[key] = value
    try:
        confidence = float(args.confidence) if args.confidence is not None else None
    except ValueError:
        confidence = None
    if confidence is not None and 0.0 <= confidence <= 1.0:
        hint["confidence"] = confidence
    link["hint"] = hint or None
    link["hint_sent"] = _as_bool(args.hint_sent) is True
    link["hint_reason"] = _router_text(args.hint_reason)
    path = log_path()
    if not _log_exists():
        print(f"Arth Decisions: router-link: no log at {path}", file=sys.stderr)
        return 0

    def update(row):
        if row.get("decision_id") != args.decision_id:
            return False
        row["router"] = link
        return True

    if not _update_log(update):
        print(f"Arth Decisions: router-link: decision {args.decision_id} not found", file=sys.stderr)
    return 0


def cmd_row(args) -> int:
    """Print one log row as JSON (nothing when absent). Read path for callers
    that must not parse the log themselves (R3: the route-outcome helper needs
    the row's `router.decision_id`). Exit 0 always."""
    for row in _read_log_rows():
        if row.get("decision_id") == args.decision_id:
            print(json.dumps(row, sort_keys=True, ensure_ascii=False))
            break
    return 0


def cmd_router_outcome(args) -> int:
    """R3, router → Arth Decisions: the evidence reported to the Arth Router for a decision
    (`arth-router.sh outcome`) is mirrored onto the Arth Decisions row linked to it
    (`router.decision_id`), as `router.outcome`. Exit 0 always; no linked row,
    no log = no write."""
    evidence = {}
    for key in ("success", "overridden", "gates_passed"):
        value = _as_bool(getattr(args, key, None))
        if value is not None:
            evidence[key] = value
    for key in ("review_status", "evaluation_id"):
        value = _router_text(getattr(args, key, None))
        if value is not None:
            evidence[key] = value
    if not evidence or not _log_exists():
        return 0

    def update(row):
        link = row.get("router")
        if not (isinstance(link, dict) and link.get("decision_id") == args.router_decision_id):
            return False
        link["outcome"] = evidence
        return True

    _update_log(update)
    return 0


def cmd_annotate(args) -> int:
    """Add ANNOTATE_KEYS fields to the rows named by a comma-separated decision-id
    list. Unknown keys and ROW_KEYS are dropped, never written. Exit 0 always."""
    try:
        fields = json.loads(args.fields)
    except ValueError:
        fields = None
    if not isinstance(fields, dict):
        print("Arth Decisions: annotate: fields must be a JSON object", file=sys.stderr)
        return 0
    fields = {k: v for k, v in fields.items() if k in ANNOTATE_KEYS and k not in ROW_KEYS}
    ids = {x.strip() for x in str(args.decision_ids).split(",") if x.strip()}
    if not fields or not ids or not _log_exists():
        return 0

    def update(row):
        if row.get("decision_id") not in ids:
            return False
        row.update(fields)
        return True

    _update_log(update)
    return 0


def cmd_cell_verdict(args) -> int:
    """E4 decision-id linkage: stamp a graded eval cell's terminal verdict on
    every row that cell logged (matched by run_id + cell_id, the values
    decisions.py read from EVAL_RUN_ID / EVAL_CELL_ID when the row was written).

    Every matching row gains `cell_verdict` (pass|fail) and, when given,
    `cell_gates_passed`. Rows the skill never labelled get a PROXY outcome
    (pass → true, fail → false) tagged `outcome_source: cell-verdict`; a
    real skill-side outcome is never overwritten. Proxy rows are ignored by
    stats / --check-locks unless --include-proxy is passed (§7).
    Prints one JSON line: rows matched, outcomes back-filled, decision ids.
    Exit 0 always; a missing log is a no-op."""
    verdict = str(args.verdict).strip().lower()
    if verdict not in ("pass", "fail"):
        print(f"Arth Decisions: cell-verdict: verdict must be pass|fail, got {args.verdict!r}", file=sys.stderr)
        print(json.dumps({"rows": 0, "backfilled": 0, "decision_ids": [], "error": "bad verdict"}))
        return 0
    gates = None
    if getattr(args, "gates_passed", None) is not None:
        gates = _as_bool(args.gates_passed)
    if not _log_exists():
        print(json.dumps({"rows": 0, "backfilled": 0, "decision_ids": [], "error": "no log"}))
        return 0
    counts = {"backfilled": 0}
    ids = []

    def update(row):
        if not (row.get("run_id") == args.run_id and row.get("cell_id") == args.cell_id
                and not row.get("error")):
            return False
        if row.get("decision_id"):
            ids.append(row["decision_id"])
        row["cell_verdict"] = verdict
        if gates is not None:
            row["cell_gates_passed"] = gates
        # A proxy label is the cell verdict restated, so a LATER
        # verdict for the same cell (an eval regrade) must
        # restate it too — cell_verdict=pass beside a stale proxy
        # outcome=false would be a self-contradicting row. A real
        # skill-side outcome is still never overwritten.
        if row.get("outcome") is None or row.get("outcome_source") == "cell-verdict":
            row["outcome"] = verdict == "pass"
            row["outcome_source"] = "cell-verdict"
            counts["backfilled"] += 1
        return True

    matched = _update_log(update)
    backfilled = counts["backfilled"]
    print(json.dumps({"rows": matched, "backfilled": backfilled, "decision_ids": ids,
                      "error": None}, sort_keys=True))
    return 0


# ---------------------------------------------------------------------------
# §7 stats / compare / locks
# ---------------------------------------------------------------------------

def _decided(row):
    ans = row.get("answer") or {}
    if row.get("type") == "choice":
        return ans.get("choice")
    if row.get("type") == "score":
        return ans.get("level")
    p = ans.get("noul")
    th = row.get("thresholds") or {}
    if not _is_num(p):
        return None
    if p >= th.get("act", 1.0):
        return True
    if p < th.get("flag", 0.0):
        return False
    return None


def _row_score(row):
    ans = row.get("answer") or {}
    value = ans.get("noul") if row.get("type") == "noul" else row.get("confidence")
    return float(value) if _is_num(value) else None


def _as_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "pass", "passed", "ok", "correct", "1"):
            return True
        if lowered in ("false", "no", "fail", "failed", "incorrect", "wrong", "0"):
            return False
    return None


def _row_label(row, include_proxy: bool = False):
    """1 when Arth Decisions' decision was right (or the noul statement true), 0 when
    wrong, None when unlabelled. A proxy-sourced outcome (E4 cell verdict)
    counts as unlabelled unless include_proxy is set."""
    outcome = row.get("outcome")
    if outcome is None:
        return None
    if not include_proxy and row.get("outcome_source") in PROXY_OUTCOME_SOURCES:
        return None
    if row.get("type") == "noul":
        b = _as_bool(outcome)
        return None if b is None else int(b)
    b = _as_bool(outcome)
    if b is not None:
        return int(b)
    decided = _decided(row)
    return int(str(outcome).strip().lower() == str(decided).strip().lower())


def wilson_lower(k: int, n: int, z: float = WILSON_Z) -> float:
    if n <= 0:
        return 0.0
    p = k / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - half) / denom)


def _pr_at(labelled: list, t: float) -> dict:
    tp = sum(1 for s, y in labelled if s >= t and y == 1)
    fp = sum(1 for s, y in labelled if s >= t and y == 0)
    fn = sum(1 for s, y in labelled if s < t and y == 1)
    support = tp + fp
    return {
        "threshold": t, "support": support,
        "precision": (tp / support) if support else None,
        "recall": (tp / (tp + fn)) if (tp + fn) else None,
        "wilson_lb": wilson_lower(tp, support) if support else None,
    }


def auroc(labelled: list):
    pos = [s for s, y in labelled if y == 1]
    neg = [s for s, y in labelled if y == 0]
    if not pos or not neg:
        return None
    ordered = sorted((s, y) for s, y in labelled)
    ranks, i = {}, 0
    rank_sum_pos = 0.0
    while i < len(ordered):
        j = i
        while j < len(ordered) and ordered[j][0] == ordered[i][0]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        rank_sum_pos += avg_rank * sum(1 for k in range(i, j) if ordered[k][1] == 1)
        i = j
    n_pos, n_neg = len(pos), len(neg)
    return (rank_sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def _fit_threshold(fit: list, target: float, min_support: int = MIN_SUPPORT):
    """Lowest threshold (most coverage) whose Wilson lower bound meets target
    with >= min_support supporting rows."""
    for t in sorted({s for s, _ in fit}):
        point = _pr_at(fit, t)
        if point["support"] >= min_support and point["wilson_lb"] is not None and point["wilson_lb"] >= target:
            return point
    return None


def _percentile(values: list, pct: float):
    if not values:
        return None
    ordered = sorted(values)
    idx = max(0, min(len(ordered) - 1, math.ceil(pct / 100.0 * len(ordered)) - 1))
    return ordered[idx]


def _group_rows(rows: list, question_id=None) -> dict:
    groups = {}
    for row in rows:
        if row.get("error"):
            continue
        qid = row.get("question_id")
        if not qid or (question_id and qid != question_id):
            continue
        groups.setdefault((qid, row.get("backend") or "?"), []).append(row)
    return groups


def _target_for(qid: str, locks: dict, override) -> float:
    if override is not None:
        return float(override)
    lock = locks.get(qid)
    if isinstance(lock, dict) and _is_num(lock.get("target")) and 0 < lock["target"] <= 1:
        return float(lock["target"])
    return DEFAULT_TARGET


def group_stats(qid: str, backend: str, rows: list, locks: dict, target_override=None,
                include_proxy: bool = False) -> dict:
    lock = locks.get(qid) if isinstance(locks.get(qid), dict) else {}
    target = _target_for(qid, locks, target_override)
    latest = rows[-1]
    current = _effective_thresholds({"question_id": qid, "thresholds": latest.get("thresholds") or
                                     {"act": 1.0, "flag": 0.0}}, locks)
    labelled = [(s, y) for s, y in ((_row_score(r), _row_label(r, include_proxy)) for r in rows)
                if s is not None and y is not None]
    n_proxy = sum(1 for r in rows if r.get("outcome") is not None
                  and r.get("outcome_source") in PROXY_OUTCOME_SOURCES)
    shadow = [r for r in rows if r.get("old_decision") is not None]
    agree = sum(1 for r in shadow
                if str(r.get("old_decision")).strip().lower() == str(_decided(r)).strip().lower())
    agreement = (agree / len(shadow)) if shadow else None

    fit = [x for i, x in enumerate(labelled) if i % 2 == 1]
    verify = [x for i, x in enumerate(labelled) if i % 2 == 0]
    fitted_act = _fit_threshold(fit, target)
    flag_target = max(0.5, target - FLAG_TARGET_DROP)
    fitted_flag = _fit_threshold(fit, flag_target)
    fitted = None
    if fitted_act:
        held = _pr_at(verify, fitted_act["threshold"]) if verify else None
        flag_t = fitted_flag["threshold"] if fitted_flag and fitted_flag["threshold"] < fitted_act["threshold"] else None
        fitted = {
            "thresholds": {"act": fitted_act["threshold"], "flag": flag_t},
            "precision": fitted_act["precision"], "recall": fitted_act["recall"],
            "support": fitted_act["support"], "wilson_lb": fitted_act["wilson_lb"],
            "holdout_precision": held["precision"] if held else None,
            "holdout_miss": bool(held and held["precision"] is not None and held["precision"] < target - HOLDOUT_SLACK),
        }
    at_current = _pr_at(labelled, current["act"])
    area = auroc(labelled)
    scores = [s for s in (_row_score(r) for r in rows) if s is not None]
    escalations = sum(1 for s in scores if current["flag"] <= s < current["act"])
    seen_requests, cost = set(), 0.0
    for r in rows:
        rid = r.get("request_id") or r.get("decision_id")
        if rid in seen_requests or not _is_num(r.get("cost_usd")):
            continue
        seen_requests.add(rid)
        cost += float(r["cost_usd"])
    latencies = [r["latency_ms"] for r in rows if _is_num(r.get("latency_ms"))]
    n_out = len(labelled)

    if lock.get("mode") == "shadow" and lock.get("reverted_at"):
        p = lock.get("revert_precision")
        recommendation = (f"reverted: precision {p:.2f} < target" if _is_num(p)
                          else f"reverted: {lock.get('revert_reason', 'drift')}")
    elif area is not None and area < AUROC_FLOOR:
        recommendation = "drop: AUROC < 0.55"
    elif n_out >= READY_ROWS and fitted and not fitted["holdout_miss"]:
        recommendation = "ready to enforce"
    else:
        recommendation = f"keep shadow: n={n_out}/{READY_ROWS}"

    return {
        "question_id": qid, "backend": backend, "n": len(rows), "n_with_outcome": n_out,
        "n_proxy": n_proxy, "proxy_included": bool(include_proxy),
        "agreement": agreement, "n_shadow_compared": len(shadow),
        "target": target,
        "current": {"thresholds": current, "precision": at_current["precision"],
                    "recall": at_current["recall"], "support": at_current["support"]},
        "fitted": fitted,
        "auroc": area,
        "escalation_rate": (escalations / len(scores)) if scores else None,
        "cost_usd": round(cost, 9),
        "latency_p50_ms": _percentile(latencies, 50), "latency_p95_ms": _percentile(latencies, 95),
        "lock_mode": lock.get("mode"),
        "recommendation": recommendation,
    }


def _fmt(value, digits=2):
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def check_locks(rows: list, locks: dict) -> list:
    """§7 auto-revert. Mutates `locks`; returns the ids reverted."""
    reverted = []
    cutoff = _now() - datetime.timedelta(days=REVERT_WINDOW_DAYS)
    for qid, lock in locks.items():
        if not isinstance(lock, dict) or lock.get("mode") != "enforce":
            continue
        backend = lock.get("backend")
        mine = [r for r in rows if r.get("question_id") == qid and not r.get("error")
                and (not backend or r.get("backend") == backend)]
        reason, precision = None, None
        qfile = lock.get("question_file")
        if qfile:
            qpath = Path(qfile) if Path(qfile).is_absolute() else project_dir() / qfile
            data = _load_json(qpath)
            if isinstance(data, dict) and question_hash(data) != lock.get("question_hash"):
                reason = "question_hash changed"
        if reason is None and mine:
            latest = mine[-1]
            if lock.get("question_hash") and latest.get("question_hash") != lock.get("question_hash"):
                reason = "question_hash changed"
            elif lock.get("backend") and latest.get("backend") != lock.get("backend"):
                reason = "backend changed"
            elif lock.get("model_id") and latest.get("model_id") != lock.get("model_id"):
                reason = "model_id changed"
        if reason is None and mine:
            target = _target_for(qid, locks, None)
            act = (lock.get("thresholds") or {}).get("act")
            if not _num01(act):
                act = 1.0
            window = []
            for r in mine:
                ts = _parse_ts(r.get("ts"))
                s, y = _row_score(r), _row_label(r)
                if ts and ts >= cutoff and s is not None and y is not None:
                    window.append((s, y))
            point = _pr_at(window, float(act))
            if point["support"] >= REVERT_MIN_ROWS and point["precision"] is not None and point["precision"] < target:
                reason, precision = "precision below target", point["precision"]
        if reason:
            lock["mode"] = "shadow"
            lock["reverted_at"] = _now_iso()
            lock["revert_reason"] = reason
            lock["revert_precision"] = precision
            reverted.append(qid)
            print(f"Arth Decisions: reverted {qid}", file=sys.stderr)
    return reverted


def cmd_stats(args) -> int:
    rows = _read_log_rows()
    locks = load_locks()
    reverted = []
    if args.check_locks:
        reverted = check_locks(rows, locks)
        if reverted:
            save_locks(locks)
    groups = _group_rows(rows, args.question_id)
    report = [group_stats(qid, backend, grp, locks, args.target,
                          include_proxy=bool(getattr(args, "include_proxy", False)))
              for (qid, backend), grp in sorted(groups.items())]
    if args.json:
        print(json.dumps({"generated_at": _now_iso(), "groups": report, "reverted": reverted,
                          "locks": locks}, sort_keys=True))
        return 0
    if not report:
        print("decisions stats: no decisions logged")
        return 0
    header = ("question_id backend n n_out agree prec@cur rec@cur act/flag prec@fit rec@fit "
              "act/flag(fit) auroc escal cost_usd p50ms p95ms recommendation")
    print(header)
    for g in report:
        cur, fit = g["current"], g["fitted"]
        print(" ".join([
            g["question_id"], g["backend"], str(g["n"]), str(g["n_with_outcome"]), _fmt(g["agreement"]),
            _fmt(cur["precision"]), _fmt(cur["recall"]),
            f"{_fmt(cur['thresholds']['act'])}/{_fmt(cur['thresholds']['flag'])}",
            _fmt(fit["precision"]) if fit else "-", _fmt(fit["recall"]) if fit else "-",
            f"{_fmt(fit['thresholds']['act'])}/{_fmt(fit['thresholds']['flag'])}" if fit else "-",
            _fmt(g["auroc"], 3), _fmt(g["escalation_rate"]), _fmt(g["cost_usd"], 6),
            _fmt(g["latency_p50_ms"]), _fmt(g["latency_p95_ms"]), g["recommendation"],
        ]))
    return 0


def cmd_compare(args) -> int:
    rows = _read_log_rows()
    groups = _group_rows(rows, args.question_id)
    report = []
    for (qid, backend), grp in sorted(groups.items()):
        compared = [r for r in grp if r.get("old_decision") is not None]
        disagreements = []
        for r in compared:
            old = str(r.get("old_decision")).strip().lower()
            new = _decided(r)
            if old != str(new).strip().lower():
                disagreements.append({
                    "decision_id": r.get("decision_id"), "ts": r.get("ts"),
                    "state_sha256": r.get("state_sha256"), "old_decision": r.get("old_decision"),
                    "decisions": new, "score": _row_score(r), "outcome": r.get("outcome"),
                })
        n = len(compared)
        report.append({"question_id": qid, "backend": backend, "n": len(grp), "n_compared": n,
                       "agreement": ((n - len(disagreements)) / n) if n else None,
                       "disagreements": disagreements})
    if args.json:
        print(json.dumps({"generated_at": _now_iso(), "groups": report}, sort_keys=True))
        return 0
    if not report:
        print("decisions compare: no decisions logged")
        return 0
    for g in report:
        print(f"{g['question_id']} {g['backend']} n={g['n']} compared={g['n_compared']} "
              f"agreement={_fmt(g['agreement'])} disagreements={len(g['disagreements'])}")
        for d in g["disagreements"]:
            print(f"  {d['decision_id']} {d['ts']} state={d['state_sha256']} "
                  f"old={d['old_decision']} decisions={d['decisions']} score={_fmt(d['score'])}")
    return 0


# ---------------------------------------------------------------------------
# validate-question
# ---------------------------------------------------------------------------

def cmd_validate_question(args) -> int:
    path = Path(args.file)
    data = _load_json(path)
    if data is None:
        raise DecisionsError(f"{args.file}: unreadable or not JSON")
    if isinstance(data, dict) and "questions" in data and "question_id" not in data:
        items = data.get("questions")
        if not isinstance(items, list) or not items:
            raise DecisionsError(f"{args.file}: questions bundle is empty")
    else:
        items = [data]
    seen = set()
    for item in items:
        q = _load_question_object(item, path.parent)
        if q["question_id"] in seen:
            raise DecisionsError(f"{args.file}: duplicate question_id {q['question_id']}")
        seen.add(q["question_id"])
        print(f"ok {q['question_id']} {q['_hash']}")
    return 0


# ---------------------------------------------------------------------------
# detect-local (plan local-arth-decisions, task 7; contract: decisions-guard.md §12)
# ---------------------------------------------------------------------------
# A deterministic loopback probe of LM Studio (:1234) and Ollama (:11434). No
# model is called unless --test-call is given. Every GET goes to a literal
# 127.0.0.1 port, never through a proxy, never following a redirect.

DETECT_SCHEMA = 2   # 2: hardware.ram_gb / floor_ram_gb are nullable (RAM unreadable)
DETECT_TIMEOUT_MS = 3000
DETECT_BODY_CAP = 4 << 20
LOCAL_RUNTIME_PORTS = (("lmstudio", 1234), ("ollama", 11434))
LOCAL_RUNTIME_LABEL = {"lmstudio": "LM Studio", "ollama": "Ollama"}
LOCAL_FLOOR_RESERVE_GB = 12            # provider-setup: the floor is installed RAM minus 12 GB
LOCAL_PROMPT_OVERHEAD_TOKENS = 1000    # system message + instructions + codes on top of the trimmed state
LOCAL_GATE_FILES = (("pr_triage", "review-pr/triage.json"), ("fix_review", "fix/review.json"))
FIX_REVIEW_SYNTH_CHARS = 6000          # a typical fix-reviewer output is far smaller than a PR diff
GIB = 1 << 30
LMS_TYPES_DECISION = ("llm", "vlm")    # embedding models are never decision candidates
LMS_STATES = ("loaded", "not-loaded")


def _test_env(name: str) -> str:
    """Test-only overrides are honoured solely together with ARTH_DECISIONS_TEST=1 (same rule as setup)."""
    return _env(name) if _env("ARTH_DECISIONS_TEST") == "1" else ""


def _num(value):
    value = round(float(value), 1)
    return int(value) if value == int(value) else value


def _decisions_dir() -> Path:
    return Path(__file__).resolve().parent / "decisions"


def _detect_ports() -> dict:
    ports = dict(LOCAL_RUNTIME_PORTS)
    for part in _test_env("DECISIONS_DETECT_PORTS").split(","):
        name, _, val = part.partition("=")
        if name.strip() in ports and val.strip().isdigit() and 0 < int(val) < 65536:
            ports[name.strip()] = int(val)
    return ports


def installed_ram_gb():
    """Installed RAM in GiB (whole numbers print as ints), or None when unreadable."""
    override = _test_env("DECISIONS_DETECT_RAM_GB")
    if override:
        try:
            return _num(float(override))
        except ValueError:
            return None
    try:
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        total = 0
    if total <= 0:
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        total = int(line.split()[1]) * 1024
                        break
        except (OSError, ValueError, IndexError):
            total = 0
    return _num(total / GIB) if total > 0 else None


_LMS_STATE_MODULE = []


def _lmstudio_state_module():
    """scripts/lib/lmstudio_state.py (or scripts/ in a compiled plugin), loaded by path.
    None when it does not ship next to this file: the engine version is then None,
    so no lock can ever match (plan task 7 hard-dependency check)."""
    if _LMS_STATE_MODULE:
        return _LMS_STATE_MODULE[0]
    mod = None
    root = Path(__file__).resolve().parent.parent.parent
    for folder in (root / "scripts" / "lib", root / "scripts"):
        candidate = folder / "lmstudio_state.py"
        if not candidate.is_file():
            continue
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("lmstudio_state", candidate)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            break
        except Exception:  # noqa: BLE001 — an unloadable helper is an absent helper
            mod = None
    _LMS_STATE_MODULE.append(mod)
    return mod


def _lms_user_home():
    override = _test_env("DECISIONS_DETECT_USER_HOME")
    if override:
        return Path(override)
    mod = _lmstudio_state_module()
    try:
        return mod.real_user_home() if mod else None
    except Exception:  # noqa: BLE001
        return None


def http_get(url: str, timeout_ms: int) -> dict:
    """Loopback GET with a HARD deadline, no proxy, no redirect. {status, body} or {error}.
    The origin must pass local_url_ok (which only admits base paths); the probe path itself
    (/v1/models, /api/tags, ...) is one of detect-local's fixed literals."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return {"error": ValueError("not a loopback URL")}
    if parts.query or parts.fragment or "?" in url or "#" in url \
            or not local_url_ok(f"{parts.scheme}://{parts.netloc}"):
        return {"error": ValueError("not a loopback URL")}
    result = {}

    def run():
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                       "User-Agent": f"claude-agents-decisions/{VERSION}"}, method="GET")
            with _OPENER_LOOPBACK.open(req, timeout=max(0.05, timeout_ms / 1000.0)) as resp:
                result["status"] = resp.status
                result["body"] = resp.read(DETECT_BODY_CAP + 1)
        except urllib.error.HTTPError as exc:
            result["status"] = exc.code
            result["body"] = b""
        except Exception as exc:  # noqa: BLE001 — every transport failure is "no answer"
            result["error"] = exc

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout_ms / 1000.0 + 0.05)
    if worker.is_alive():
        return {"error": TimeoutError(f"deadline {timeout_ms} ms")}
    return result


def _dl_get(base: str, path: str):
    """("down", None) no answer | ("bad", None) not a 2xx JSON body | ("ok", parsed)."""
    result = http_get(base + path, DETECT_TIMEOUT_MS)
    if "error" in result:
        return "down", None
    status, body = result.get("status"), result.get("body", b"")
    if not isinstance(status, int) or status // 100 != 2 or len(body) > DETECT_BODY_CAP:
        return "bad", None
    try:
        return "ok", json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return "bad", None


def _list_field(data, key):
    items = data.get(key) if isinstance(data, dict) else None
    return items if isinstance(items, list) else None


def _blank_runtime(name: str, port: int) -> dict:
    return {"name": name, "endpoint": f"http://127.0.0.1:{port}", "status": "not_responding", "cause": None,
            "engine_version": None, "wire": None, "models": []}


def _runtime_stop(rt: dict, status: str, cause: str) -> dict:
    rt.update(status=status, cause=cause, engine_version=None, wire=None, models=[])
    return rt


def _probe_outcome(name: str) -> str:
    path = Path(_test_env("ARTH_DECISIONS_LOCAL_OUTCOMES") or (_decisions_dir() / "local-probe-outcome.json"))
    data = _load_json(path)
    value = data.get(name) if isinstance(data, dict) else None
    return value if value in ("A", "B", "C") else "pending"


def _wire_for(name: str):
    """(wire, None) when this runtime's US-1 probe outcome allows Local, else (None, cause)."""
    outcome = _probe_outcome(name)
    if outcome == "A":
        return "systemone", None
    if outcome == "B":
        return "chat-logprobs", None
    if outcome == "C":
        return None, "this runtime returns no per-answer probabilities for our questions"
    return None, f"{LOCAL_RUNTIME_LABEL[name]} has not been checked for per-answer probabilities yet"


def _read_regular_json(path: Path, cap: int = 16 << 20):
    try:
        import stat as _stat
        st = os.stat(path)
        if not _stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        return _load_json(path)
    except OSError:
        return None


def _lms_size_index(user_home) -> dict:
    """{lower-cased model identifier: size in bytes} from LM Studio's own model index.
    The HTTP API reports no size; absent or unreadable means sizes are unknown (never guessed)."""
    mod = _lmstudio_state_module()
    if user_home is None or mod is None:
        return {}
    try:
        index = _read_regular_json(mod.lmstudio_home(user_home) / ".internal" / "model-index-cache.json")
    except Exception:  # noqa: BLE001
        return {}
    out = {}
    for entry in (index.get("models") if isinstance(index, dict) and isinstance(index.get("models"), list) else []):
        size = entry.get("sizeBytes") if isinstance(entry, dict) else None
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            continue
        ids = [entry.get("defaultIdentifier"), entry.get("indexedModelIdentifier"), entry.get("altIndexedModelIdentifier")]
        ids += entry.get("autoIdentifiers") if isinstance(entry.get("autoIdentifiers"), list) else []
        for ident in ids:
            if isinstance(ident, str) and ident:
                out.setdefault(ident.lower(), size)
    return out


def _pos_int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _gb(size_bytes):
    return _num(size_bytes / GIB) if _pos_int(size_bytes) else None


MAX_LOCAL_MODELS = 200


_MODEL_ID_RE = re.compile(r"[A-Za-z0-9._:/@+-]{1,128}")
_QUANT_RE = re.compile(r"[A-Za-z0-9_.-]{1,32}")
_VERSION_RE = re.compile(r"[A-Za-z0-9._+-]{1,64}")
_ENGINE_RE = re.compile(r"[A-Za-z0-9._+/@:-]{1,128}")


def _model_id_ok(value) -> bool:
    # A model id comes from an untrusted local responder: strict allowlist, never echoed otherwise.
    return (isinstance(value, str) and _MODEL_ID_RE.fullmatch(value) is not None
            and not value.startswith("-") and ".." not in value)


def _clean(value, pattern):
    """The value when it fullmatches the allowlist, else None (a hostile string is dropped, never echoed)."""
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def _plain(text) -> str:
    return "".join(c if c.isprintable() else "?" for c in str(text))


def _lms_is_entry(entry) -> bool:
    # Identity only: LM Studio's own fields. Whether the id is usable is decided per model, later.
    return (isinstance(entry, dict) and isinstance(entry.get("id"), str) and bool(entry["id"])
            and isinstance(entry.get("type"), str) and entry.get("state") in LMS_STATES)


def _probe_lmstudio(port: int) -> dict:
    base = f"http://127.0.0.1:{port}"
    rt = _blank_runtime("lmstudio", port)
    kind, v1 = _dl_get(base, "/v1/models")
    if kind == "down":
        return _runtime_stop(rt, "not_responding", f"no answer from 127.0.0.1:{port} within 3 s")
    not_lms = f"the service on 127.0.0.1:{port} does not look like LM Studio"
    if kind != "ok" or _list_field(v1, "data") is None:
        return _runtime_stop(rt, "unsupported", not_lms)
    # Identity (ATTACK-3): LM Studio-only routes with LM Studio-only fields, not just an OpenAI-shaped list.
    kind, api0 = _dl_get(base, "/api/v0/models")
    entries = _list_field(api0, "data") if kind == "ok" else None
    if entries is None or any(not _lms_is_entry(e) for e in entries):
        return _runtime_stop(rt, "unsupported", not_lms)
    if not entries:
        kind, greeting = _dl_get(base, "/lmstudio-greeting")
        if kind != "ok" or not (isinstance(greeting, dict) and greeting.get("lmstudio") is True):
            return _runtime_stop(rt, "unsupported", not_lms)
    wire, cause = _wire_for("lmstudio")
    if wire is None:
        return _runtime_stop(rt, "unsupported", cause)
    chat = [e for e in entries if e["type"] in LMS_TYPES_DECISION]
    usable = [e for e in chat if _model_id_ok(e["id"])][:MAX_LOCAL_MODELS]
    if chat and not usable:
        return _runtime_stop(rt, "no_model", "LM Studio answers but no model has a usable id")
    chat = usable
    if not chat:
        return _runtime_stop(rt, "no_model", "LM Studio answers but no chat model is downloaded"
                             if not entries else "LM Studio answers but only embedding models are downloaded")
    sizes = _lms_size_index(_lms_user_home())
    models = []
    for e in sorted(chat, key=lambda x: (x["state"] != "loaded", x["id"])):
        loaded = e["state"] == "loaded"
        quant = e.get("quantization")
        models.append({
            "id": e["id"], "quant": _clean(quant, _QUANT_RE), "loaded": loaded,
            "loaded_context": _pos_int(e.get("loaded_context_length")) if loaded else None,
            "ram_gb": _gb(sizes.get(e["id"].lower())), "_max_context": _pos_int(e.get("max_context_length"))})
    fmt = next((e.get("compatibility_type") for e in chat if e["state"] == "loaded" and isinstance(e.get("compatibility_type"), str)),
               next((e.get("compatibility_type") for e in chat if isinstance(e.get("compatibility_type"), str)), None))
    engine = None
    mod = _lmstudio_state_module()
    if mod is not None and fmt:
        try:
            key, _detail = mod.lmstudio_version(port, fmt, user_home=_lms_user_home()) if _lms_user_home() else mod.lmstudio_version(port, fmt)
            engine = _clean(key, _ENGINE_RE)
        except Exception:  # noqa: BLE001
            engine = None
    rt.update(status="ready", cause=None, engine_version=engine, wire=wire, models=models)
    return rt


def _ollama_is_embedding(entry: dict) -> bool:
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    family = str(details.get("family") or "").lower()
    return "embed" in str(entry.get("name", "")).lower() or family in ("bert", "nomic-bert")


def _probe_ollama(port: int) -> dict:
    base = f"http://127.0.0.1:{port}"
    rt = _blank_runtime("ollama", port)
    kind, v1 = _dl_get(base, "/v1/models")
    if kind == "down":
        return _runtime_stop(rt, "not_responding", f"no answer from 127.0.0.1:{port} within 3 s")
    not_ollama = f"the service on 127.0.0.1:{port} does not look like Ollama"
    if kind != "ok" or _list_field(v1, "data") is None:
        return _runtime_stop(rt, "unsupported", not_ollama)
    kind, ver = _dl_get(base, "/api/version")
    version = ver.get("version") if kind == "ok" and isinstance(ver, dict) else None
    kind, tags = _dl_get(base, "/api/tags")
    entries = _list_field(tags, "models") if kind == "ok" else None
    if not isinstance(version, str) or not version or entries is None \
            or any(not (isinstance(e, dict) and isinstance(e.get("name"), str) and e["name"]) for e in entries):
        return _runtime_stop(rt, "unsupported", not_ollama)
    wire, cause = _wire_for("ollama")
    if wire is None:
        return _runtime_stop(rt, "unsupported", cause)
    chat = [e for e in entries if not _ollama_is_embedding(e)]
    usable = [e for e in chat if _model_id_ok(e["name"])][:MAX_LOCAL_MODELS]
    if chat and not usable:
        return _runtime_stop(rt, "no_model", "Ollama answers but no model has a usable id")
    chat = usable
    if not chat:
        return _runtime_stop(rt, "no_model", "Ollama answers but no chat model is pulled")
    kind, ps = _dl_get(base, "/api/ps")
    running = {e["name"]: e for e in (_list_field(ps, "models") or []) if isinstance(e, dict) and isinstance(e.get("name"), str)} \
        if kind == "ok" else {}
    models = []
    for e in sorted(chat, key=lambda x: (x["name"] not in running, x["name"])):
        details = e.get("details") if isinstance(e.get("details"), dict) else {}
        quant = details.get("quantization_level")
        live = running.get(e["name"])
        models.append({
            "id": e["name"], "quant": _clean(quant, _QUANT_RE), "loaded": live is not None,
            "loaded_context": _pos_int(live.get("context_length")) if live else None,
            "ram_gb": _gb(e.get("size")), "_max_context": None})
    rt.update(status="ready", cause=None, engine_version=_clean(version, _VERSION_RE), wire=wire, models=models)
    return rt


# -- measurements and the floor ---------------------------------------------------

def user_state_dir():
    """The user's OWN state dir ($HOME/.arthai/decisions; the pwd home only when $HOME is unset), never the
    project: a committed project file must not be able to forge measurements or the engine cache.
    $HOME is honoured so a test (or a sandboxed run) with a scratch HOME never touches the real home."""
    override = _test_env("DECISIONS_DETECT_USER_HOME")
    if override:
        home = Path(override)
    elif os.environ.get("HOME", "").startswith("/"):
        home = Path(os.environ["HOME"])
    else:
        try:
            import pwd
            home = Path(pwd.getpwuid(os.getuid()).pw_dir)
        except Exception:  # noqa: BLE001
            return None
    return home / ".arthai" / "decisions"


def measurements_path():
    d = user_state_dir()
    return d / "decisions-local-measurements.json" if d else None


def runtime_cache_path():
    d = user_state_dir()
    return d / "decisions-local-runtime.json" if d else None


def floor_file_path() -> Path:
    return Path(_test_env("DECISIONS_LOCAL_FLOOR_FILE") or (_decisions_dir() / "local-floor.json"))


def _machine_id() -> str:
    return f"{sys.platform}-{platform.machine()}"


def _ms_ok(v) -> bool:
    return v is None or (isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 600000)


def _record_ok(r) -> bool:
    """A measurement is evidence only when every field has the right type and range (a forged or stale file is ignored)."""
    return (isinstance(r, dict) and r.get("runtime") in dict(LOCAL_RUNTIME_PORTS) and _model_id_ok(r.get("model_id"))
            and r.get("gate") in dict(LOCAL_GATE_FILES)
            and all(_ms_ok(r.get(k)) for k in ("warm_ms", "cold_ms", "under_load_ms", "prompt_tokens_per_call"))
            and (r.get("trim_tokens") is None or _pos_int(r.get("trim_tokens")))
            and (r.get("quant") is None or _clean(r.get("quant"), _QUANT_RE))
            and (r.get("engine_version") is None or _clean(r.get("engine_version"), _ENGINE_RE))
            and _is_num(r.get("ram_gb")) and isinstance(r.get("machine"), str)
            and isinstance(r.get("reasoning_model", False), bool) and isinstance(r.get("at", ""), str))


# The user state dir and its files had the legacy names before the rename; a
# measurement file there is read (never written) while the new one is absent.
LEGACY_MEASUREMENTS = Path(".arthai") / "jev" / "jev-local-measurements.json"  # legacy alias


def _measurements_read_path():
    path = measurements_path()
    if path is None or path.is_file():
        return path
    legacy = path.parent.parent.parent / LEGACY_MEASUREMENTS
    return legacy if legacy.is_file() else path


def load_measurements() -> list:
    path = _measurements_read_path()
    data = _load_json(path) if path else None
    records = data.get("records") if isinstance(data, dict) else None
    return [r for r in records if _record_ok(r)] if isinstance(records, list) else []


_MEASURE_KEY = ("runtime", "model_id", "quant", "engine_version", "trim_tokens", "gate")


def save_measurement(record: dict) -> None:
    record = {"ram_gb": installed_ram_gb(), "machine": _machine_id(), **record}
    path = measurements_path()
    if path is None:
        return
    records = load_measurements()
    for old in records:
        if all(old.get(k) == record.get(k) for k in _MEASURE_KEY):
            old.update({k: v for k, v in record.items() if v is not None or k in _MEASURE_KEY})
            break
    else:
        records.append(record)
    _write_atomic(path, json.dumps({"schema": 1, "records": records}, indent=2, sort_keys=True) + "\n")


FLOOR_ENTRY_KEYS = ("machine", "machine_class", "ram_gb", "runtime", "runtime_version", "engine_version", "model_id", "quant",
                    "trim_tokens", "gate", "warm_ms", "cold_ms", "under_load_ms", "verdict", "reason", "status")


def validate_floor_file(data) -> list:
    """Problems with local-floor.json (empty list = valid)."""
    bad = []
    if not isinstance(data, dict) or data.get("schema") != 1 or data.get("status") not in ("unmeasured", "measured"):
        return ["top level must be {schema: 1, status: unmeasured|measured, entries: [...]}"]
    if not isinstance(data.get("entries"), list):
        return ["entries must be a list"]
    for i, e in enumerate(data["entries"]):
        where = f"entries[{i}]"
        if not isinstance(e, dict) or set(e) != set(FLOOR_ENTRY_KEYS):
            bad.append(f"{where}: keys must be exactly {', '.join(FLOOR_ENTRY_KEYS)}")
            continue
        strs = [k for k in ("status", "gate", "runtime", "machine") if not isinstance(e[k], str)]
        if strs:   # type first: an unhashable value must be a validation error, never a crash
            bad.append(f"{where}: {', '.join(strs)} must be a string")
            continue
        if e["status"] not in ("unmeasured", "measured"):
            bad.append(f"{where}: status")
        if e["gate"] not in dict(LOCAL_GATE_FILES):
            bad.append(f"{where}: gate")
        if e["runtime"] not in dict(LOCAL_RUNTIME_PORTS):
            bad.append(f"{where}: runtime")
        if not e["machine"]:
            bad.append(f"{where}: machine")
        if not (e["verdict"] is None or (isinstance(e["verdict"], str) and e["verdict"] in ("meets", "below"))):
            bad.append(f"{where}: verdict")
        ms = [e[k] for k in ("warm_ms", "cold_ms", "under_load_ms")]
        if any(v is not None and not (isinstance(v, int) and not isinstance(v, bool) and v >= 0) for v in ms):
            bad.append(f"{where}: ms fields are non-negative ints or null")
        if e["status"] == "measured":
            if e["verdict"] is None or not e["engine_version"] or not e["quant"] or (e["verdict"] == "meets" and e["warm_ms"] is None) \
                    or (e["gate"] == "pr_triage" and not _pos_int(e["trim_tokens"])):
                bad.append(f"{where}: a measured entry needs verdict, engine_version, quant, trim_tokens (pr_triage) and, for meets, warm_ms")
            if not isinstance(e["reason"], str) or not e["reason"]:
                bad.append(f"{where}: reason")
            if e["verdict"] == "meets" and e["warm_ms"] is not None and e["warm_ms"] > DEFAULT_TIMEOUT_MS:
                bad.append(f"{where}: meets with warm_ms over the {DEFAULT_TIMEOUT_MS} ms budget")
        elif e["verdict"] is not None or e["warm_ms"] is not None:
            bad.append(f"{where}: an unmeasured entry carries no verdict or timing")
    return bad


def _floor_entries() -> list:
    data = _load_json(floor_file_path())
    if validate_floor_file(data):
        return []
    return [e for e in data["entries"] if e["status"] == "measured"]


def _same_model(rec: dict, runtime: str, model: dict, engine) -> bool:
    return (rec.get("runtime") == runtime and rec.get("model_id") == model["id"] and rec.get("quant") == model["quant"]
            and rec.get("engine_version") == engine)


def _model_floor(runtime: str, engine, model: dict, hw: dict, trim: int, records: list, shipped: list) -> dict:
    """Deterministic floor verdict for one model, fail secure: `meets` needs a known RAM and model size
    within RAM minus 12 GB, a KNOWN loaded context that holds the trim plus the prompt, a known engine
    version, and BOTH gates measured at this trim within the 3000 ms budget on this machine."""
    def out(floor, reason, warm=None, cold=None, reasoning=False):
        return dict(floor=floor, floor_reason=reason, warm_ms=warm, cold_ms=cold, reasoning_model=reasoning)

    mine = [r for r in records if _same_model(r, runtime, model, engine)
            and r.get("ram_gb") == hw["ram_gb"] and r.get("machine") == _machine_id()]
    flagged = sorted((r for r in mine if "reasoning_model" in r), key=lambda r: r.get("at", ""))
    if flagged and flagged[-1]["reasoning_model"] is True:   # the newest record on this exact model + quant + engine decides
        return out("below", "reasoning model: its first token is not an answer code", reasoning=True)
    ram, floor_ram = model["ram_gb"], hw["floor_ram_gb"]
    if hw["ram_gb"] is not None and ram is not None and ram > floor_ram:
        return out("below", f"needs {ram} GB; the floor is RAM minus {LOCAL_FLOOR_RESERVE_GB} GB = {floor_ram} GB")
    ptc = max([r["prompt_tokens_per_call"] for r in mine if r.get("gate") == "pr_triage" and r.get("trim_tokens") == trim
               and isinstance(r.get("prompt_tokens_per_call"), int)] or [0])
    need = max(trim + LOCAL_PROMPT_OVERHEAD_TOKENS, ptc)   # real runtime token count when a test call measured it
    if model.get("_max_context") is not None and model["_max_context"] < need:   # the maximum can only ever say "below"
        return out("below", f"maximum context is {model['_max_context']} tokens; the trim budget {trim} plus the prompt needs {need}")
    if model["loaded"] and model["loaded_context"] is not None and model["loaded_context"] < need:
        return out("below", f"loaded context is {model['loaded_context']} tokens; the trim budget {trim} plus the prompt needs {need}")
    # A shipped figure is evidence only for the machine it was measured on: same platform-arch AND same RAM.
    shipped_hit = [e for e in shipped if _same_model(e, runtime, model, engine) and e.get("ram_gb") == hw["ram_gb"]
                   and e.get("machine") == _machine_id() and (e["gate"] != "pr_triage" or e.get("trim_tokens") == trim)]

    def pick(gate):
        hit = [r for r in mine if r.get("gate") == gate and (gate != "pr_triage" or r.get("trim_tokens") == trim)
               and isinstance(r.get("warm_ms"), int)]
        if hit:
            return hit[-1]
        hit = [r for r in shipped_hit if r.get("gate") == gate and r.get("verdict") == "meets" and isinstance(r.get("warm_ms"), int)]
        return hit[-1] if hit else None

    pr, fix = pick("pr_triage"), pick("fix_review")
    for gate, rec in (("pr_triage", pr), ("fix_review", fix)):   # a shipped "below" (failure, reasoning) stands unless this machine measured the gate itself
        own = any(r.get("gate") == gate and isinstance(r.get("warm_ms"), int) for r in mine)
        sb = next((e for e in shipped_hit if e["gate"] == gate and e["verdict"] == "below"), None)
        if sb is not None and not own:
            return out("below", sb["reason"])
    if pr is None:
        return out("unmeasured", "no test call run yet")
    for gate, rec in (("pr_triage", pr), ("fix_review", fix)):
        if rec is not None and rec["warm_ms"] > DEFAULT_TIMEOUT_MS:
            return out("below", f"measured warm {rec['warm_ms']} ms on {gate} exceeds the {DEFAULT_TIMEOUT_MS} ms budget",
                       pr["warm_ms"], pr.get("cold_ms"))
    warm, cold = pr["warm_ms"], pr.get("cold_ms") if isinstance(pr.get("cold_ms"), int) else None
    gaps = []
    if hw["ram_gb"] is None:
        gaps.append("installed RAM could not be read")
    if ram is None:
        gaps.append("model size not reported")
    if fix is None:
        gaps.append("fix_review not measured yet")
    if engine is None:
        gaps.append("engine version unknown")
    if model["loaded_context"] is None or not model["loaded"]:
        gaps.append("loaded context unknown")
    if gaps:
        return out("unmeasured", "; ".join(gaps) + f"; measured warm {warm} ms on pr_triage", warm, cold)
    return out("meets", f"fits in RAM minus 12 GB; loaded context {model['loaded_context']} tokens holds trim plus prompt; measured warm {warm} ms",
               warm, cold)


def _local_trim() -> int:
    return _env_int("ARTH_DECISIONS_LOCAL_MAX_STATE_TOKENS", DEFAULT_LOCAL_MAX_STATE_TOKENS)


def _gate_questions() -> list:
    """[(gate, question_id, target)] from the shipped question files; unreadable files are skipped."""
    out = []
    for gate, rel in LOCAL_GATE_FILES:
        data = _load_json(_decisions_dir() / rel)
        if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
            continue
        target = data.get("target") if _is_num(data.get("target")) else DEFAULT_TARGET
        out += [(gate, q.get("question_id") if isinstance(q, dict) else None, target) for q in data["questions"]]
    return [t for t in out if isinstance(t[1], str)]


def detect_local() -> dict:
    ports = _detect_ports()
    probes = {"lmstudio": _probe_lmstudio, "ollama": _probe_ollama}
    found = {}

    def run(name):
        try:
            found[name] = probes[name](ports[name])
        except Exception:  # noqa: BLE001 — a probe never crashes setup
            found[name] = _runtime_stop(_blank_runtime(name, ports[name]), "unsupported",
                                        f"the service on 127.0.0.1:{ports[name]} could not be read")

    workers = [threading.Thread(target=run, args=(n,), daemon=True) for n, _ in LOCAL_RUNTIME_PORTS]
    for w in workers:
        w.start()
    for w in workers:
        w.join(DETECT_TIMEOUT_MS * 3 / 1000.0)
    ram = installed_ram_gb()
    hw = {"ram_gb": ram, "floor_ram_gb": _num(ram - LOCAL_FLOOR_RESERVE_GB) if ram is not None else None,
          "budget_ms": DEFAULT_TIMEOUT_MS, "skill_budget_ms": DEFAULT_TIMEOUT_MS, "skill_total_ms": SKILL_TOTAL_BUDGET_MS}
    trim, records, shipped = _local_trim(), load_measurements(), _floor_entries()
    runtimes, locks = [], []
    for name, _port in LOCAL_RUNTIME_PORTS:
        rt = found.get(name) or _runtime_stop(_blank_runtime(name, ports[name]), "not_responding",
                                              f"no answer from 127.0.0.1:{ports[name]} within 3 s")
        for m in rt["models"]:
            m.update(_model_floor(name, rt["engine_version"], m, hw, trim, records, shipped))
            m["recommended"] = False
        cands = [m for m in rt["models"] if m["floor"] == "meets" and not m["reasoning_model"]]
        if cands:
            best = min(cands, key=lambda m: (not m["loaded"], m["warm_ms"], m["id"]))
            best["recommended"] = True
        for m in rt["models"]:
            m.pop("_max_context", None)
        why = ("no lock ships yet; runs in shadow" if rt["engine_version"] and any(m["quant"] for m in rt["models"])
               else "no engine version or quant reported, so no lock can match; runs in shadow")
        lock_for = [m for m in rt["models"] if m["recommended"]] or \
                   [m for m in rt["models"] if m["loaded"] and m["floor"] != "below"]
        for m in lock_for[:1]:
            locks += [{"gate": g, "question_id": q, "backend": "local", "model_id": m["id"], "status": "shadow_only",
                       "labelled": 0, "target": t, "reason": why} for g, q, t in _gate_questions()]
        runtimes.append(rt)
    return {"schema": DETECT_SCHEMA, "runtimes": runtimes, "hardware": hw, "locks": locks,
            "ship_bar": "shadow_only", "switch_resets_locks": True}


# -- --test-call ---------------------------------------------------------------------

def _synthetic_pr_state(trim: int) -> dict:
    """Public, synthetic PR state shaped like triage.json's state_contract. A deterministic fake
    diff fills the state to the trim budget exactly (the worst case the floor has to survive), so
    trim_state leaves it untouched and `state_tokens` is the real size of what the model reads."""
    state = {"title": "Fix off-by-one in pagination helper",
             "body": "The last page dropped its final item when total was an exact multiple of page size.",
             "labels": ["bug"], "commit_messages": ["fix: include the last item on exact-multiple pages"],
             "files": [{"path": "src/pagination.py", "additions": 4, "deletions": 2, "kind": "source"}],
             "diff_hunks": [{"path": "src/pagination.py", "kind": "source",
                             "hunk": "@@ -10,7 +10,9 @@ def page_count(total, size):\n-    return total // size\n"
                                     "+    return math.ceil(total / size)\n"}],
             "ci": {"status": "passing"}}
    room = trim * CHARS_PER_TOKEN - len(_canon(state))
    lines, i = [], 0
    while True:
        line = f"+    total_{i} = compute_total(items_{i}, rate={i % 7}, tax={i % 5})\n"
        if room < len(line) + 1:     # +1: the newline is two characters in canonical JSON
            break
        lines.append(line)
        room -= len(line) + 1
        i += 1
    state["diff_hunks"][0]["hunk"] += "".join(lines)
    return trim_state(state, trim)


def _synthetic_fix_state() -> dict:
    text = "BLOCKING: the retry loop never terminates when the queue is empty.\n"
    text += "".join(f"NOTE {i}: helper_{i} could use a clearer name.\n" for i in range(FIX_REVIEW_SYNTH_CHARS // 40))
    return {"reviewer_1_output": text[:FIX_REVIEW_SYNTH_CHARS]}


def _timed_ask(cfg: dict, state, questions: list, timeout_ms: int):
    started = time.monotonic()
    result = local_chat_ask(cfg, state, questions, timeout_ms)
    return int((time.monotonic() - started) * 1000), result


def local_test_call(result: dict, model_id: str, runtime=None, trim=None, runs=5, cold=False,
                    under_load=False, timeout_ms=120000, gates=None) -> dict:
    """One real ask per gate on shipped synthetic state: call 1, then `runs` warm calls.
    Records warm_ms (median), cold_ms (only when the caller asserts the model was unloaded) or
    under_load_ms (only when the caller asserts concurrent load). Task 9 uses this."""
    if not _model_id_ok(model_id):
        return {"ok": False, "error": "model id is not a plain model id"}
    rt = next((r for r in result["runtimes"] if r["status"] == "ready" and (runtime in (None, r["name"]))
               and any(m["id"] == model_id for m in r["models"])), None)
    if rt is None:
        return {"ok": False, "error": f"model {model_id!r} is not listed by a ready local runtime"}
    if not local_url_ok(rt["endpoint"]):
        return {"ok": False, "error": "endpoint is not loopback"}
    model = next(m for m in rt["models"] if m["id"] == model_id)
    trim = trim or _local_trim()
    cfg = {"url": rt["endpoint"] + "/v1/chat/completions", "model": model_id,
           "headers": {"Content-Type": "application/json", "Accept": "application/json",
                       "User-Agent": f"claude-agents-decisions/{VERSION}"}}
    out = {"ok": True, "runtime": rt["name"], "model_id": model_id, "quant": model["quant"],
           "engine_version": rt["engine_version"], "trim_tokens": trim, "runs": runs, "gates": {}}
    files = dict(LOCAL_GATE_FILES)
    for gate in (gates or [g for g, _ in LOCAL_GATE_FILES]):
        questions = load_questions(str(_decisions_dir() / files[gate]))
        state = _synthetic_pr_state(trim) if gate == "pr_triage" else _synthetic_fix_state()
        timings, failure, ptc = [], None, None
        for _ in range(runs + 1):
            ms, res = _timed_ask(cfg, state, questions, timeout_ms)
            if res.get("status") == 200:
                timings.append(ms)
                if len(timings) == 1:
                    try:
                        used = json.loads(res["body"])["usage"]["input_tokens"]
                    except (ValueError, KeyError, TypeError):
                        used = None
                    ptc = used // len(questions) if _usage_ok(used) and used else None   # the runtime's own token count, per call
                continue
            detail = res.get("invalid")
            error, detail = _local_classify(detail or "", res)
            failure = {"error": error, "error_detail": detail, "ms": ms}
            break
        entry = {"state_tokens": math.ceil(len(_canon(state)) / CHARS_PER_TOKEN), "questions": len(questions)}
        record = {"runtime": rt["name"], "model_id": model_id, "quant": model["quant"], "engine_version": rt["engine_version"],
                  "trim_tokens": trim if gate == "pr_triage" else None, "gate": gate, "at": _now_iso()}
        if failure:
            entry.update(ok=False, **failure)
            out["ok"] = False
            if failure["error_detail"] == "invalid_reasoning_model":
                record.update(reasoning_model=True)
                save_measurement(record)
        else:
            first, warm = timings[0], timings[1:]
            entry.update(ok=True, first_ms=first, warm_runs_ms=warm, warm_ms=int(statistics.median(warm)) if warm else None,
                         prompt_tokens_per_call=ptc)
            record.update(reasoning_model=False, prompt_tokens_per_call=ptc)
            if under_load:
                record["under_load_ms"] = entry["warm_ms"]
            else:
                record["warm_ms"] = entry["warm_ms"]
                if cold:
                    record["cold_ms"] = first
            save_measurement(record)
        out["gates"][gate] = entry
    return out


def _human_detect(result: dict) -> str:
    hw = result["hardware"]
    lines = [f"This machine: {hw['ram_gb']} GB RAM; a model must fit in {hw['floor_ram_gb']} GB (RAM minus {LOCAL_FLOOR_RESERVE_GB} GB)."
             if hw["ram_gb"] is not None else "This machine: installed RAM could not be read, so no model can meet the floor."]
    for rt in result["runtimes"]:
        label = LOCAL_RUNTIME_LABEL[rt["name"]]
        head = f"{label} ({rt['endpoint'][7:]}): {rt['status'].replace('_', ' ')}"
        lines.append(_plain(head + (f" - {rt['cause']}" if rt["cause"] else "")))
        for m in rt["models"]:
            mark = "*" if m["recommended"] else " "
            lines.append(_plain(f"  {mark} {m['id']} [{m['quant'] or 'quant unknown'}]"
                                f"{' loaded' if m['loaded'] else ''} - {m['floor']}: {m['floor_reason']}"))
    return "\n".join(lines)


def cmd_detect_local(args) -> int:
    result = detect_local()
    if args.test_call:
        gates = [args.gate] if args.gate else None
        outcome = local_test_call(result, args.test_call, runtime=args.runtime, trim=args.trim, runs=max(1, args.runs),
                                  cold=args.cold, under_load=args.under_load, timeout_ms=args.timeout_ms, gates=gates)
        print(json.dumps(outcome, indent=2, sort_keys=True))
        result = detect_local()   # the new measurement changes the floor
    elif args.json:
        print(json.dumps(result, indent=2))
    else:
        print(_human_detect(result))
    # The runtime cache is written only when Local is being set up (--save from decisions-setup once Local is chosen,
    # or an explicit --test-call). A plain probe -- the silent check a hosted stack runs -- writes nothing.
    if args.save or args.test_call:
        try:
            if runtime_cache_path() is not None:
                _write_atomic(runtime_cache_path(), json.dumps({**result, "checked_at": _now_iso()}, indent=2) + "\n")
        except OSError:
            pass   # the cache is an optimisation; detection never fails because it could not be written
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

LEGACY_MARKER = ".arth-decisions-legacy"


def _flag_value(args):
    """--decisions wins; the legacy flag is still honoured (until 1.2.0). Using
    the legacy flag touches .claude/.arth-decisions-legacy so the next session
    start names the new flag (EC-6). Never fails the call."""
    new, old = getattr(args, "decisions", None), getattr(args, "legacy_flag", None)
    if old is not None and old.strip():
        try:
            state_dir().mkdir(parents=True, exist_ok=True)
            (state_dir() / LEGACY_MARKER).touch()
        except OSError:
            pass
        if new is not None and new.strip() and new.strip() != old.strip():
            _warn_conflict("--decisions", new.strip(), "--jev", old.strip())  # legacy alias
    if new is not None and new.strip():
        return new
    return old


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="decisions.sh", add_help=True)
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status")
    p_mode = sub.add_parser("mode")
    p_mode.add_argument("--decisions", default=None)
    p_mode.add_argument("--jev", dest="legacy_flag", default=None)       # legacy alias
    p_mode.add_argument("--gate", default=None)
    p_ask = sub.add_parser("ask")
    p_ask.add_argument("state")
    p_ask.add_argument("questions")
    p_ask.add_argument("--gate", default=None)
    p_ask.add_argument("--skill", default=None)
    p_ask.add_argument("--step", default=None)
    p_ask.add_argument("--old-decision", dest="old_decision", default=None)
    p_ask.add_argument("--decisions", default=None)
    p_ask.add_argument("--jev", dest="legacy_flag", default=None)        # legacy alias
    p_ask.add_argument("--max-state-tokens", dest="max_state_tokens", type=int, default=None)
    p_out = sub.add_parser("outcome")
    p_out.add_argument("decision_id")
    p_out.add_argument("value")
    p_out.add_argument("--source", default=None,
                       help="label provenance; 'cell-verdict' marks a proxy label (E4)")
    p_rl = sub.add_parser("router-link")
    p_rl.add_argument("decision_id")
    p_rl.add_argument("--router-file", dest="router_file", default=None,
                      help="JSON file: decision_id, model, harness, platform, effort, task_type")
    p_rl.add_argument("--hint-sent", dest="hint_sent", default="false")
    p_rl.add_argument("--hint-reason", dest="hint_reason", default=None)
    p_rl.add_argument("--type-hint", dest="type_hint", default=None)
    p_rl.add_argument("--risk", default=None)
    p_rl.add_argument("--complexity", default=None)
    p_rl.add_argument("--blast-radius", dest="blast_radius", default=None)
    p_rl.add_argument("--tool-use-reliability-needed",
                      dest="tool_use_reliability_needed", default=None)
    p_rl.add_argument("--latency-sensitivity", dest="latency_sensitivity", default=None)
    p_rl.add_argument("--protected-path", dest="protected_path", default=None)
    p_rl.add_argument("--confidence", default=None)
    p_row = sub.add_parser("row")
    p_row.add_argument("decision_id")
    p_ro = sub.add_parser("router-outcome")
    p_ro.add_argument("router_decision_id")
    p_ro.add_argument("--success", default=None)
    p_ro.add_argument("--overridden", default=None)
    p_ro.add_argument("--gates-passed", dest="gates_passed", default=None)
    p_ro.add_argument("--review-status", dest="review_status", default=None)
    p_ro.add_argument("--evaluation-id", dest="evaluation_id", default=None)
    p_ann = sub.add_parser("annotate")
    p_ann.add_argument("decision_ids", help="comma-separated decision ids")
    p_ann.add_argument("fields", help="JSON object; only ANNOTATE_KEYS are written")
    p_cv = sub.add_parser("cell-verdict")
    p_cv.add_argument("run_id")
    p_cv.add_argument("cell_id")
    p_cv.add_argument("verdict", help="pass|fail")
    p_cv.add_argument("--gates-passed", dest="gates_passed", default=None)
    p_stats = sub.add_parser("stats")
    p_stats.add_argument("question_id", nargs="?", default=None)
    p_stats.add_argument("--json", action="store_true")
    p_stats.add_argument("--check-locks", dest="check_locks", action="store_true")
    p_stats.add_argument("--target", type=float, default=None)
    p_stats.add_argument("--include-proxy", dest="include_proxy", action="store_true",
                         help="count cell-verdict proxy outcomes as labels (E4; off by default)")
    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("question_id", nargs="?", default=None)
    p_cmp.add_argument("--json", action="store_true")
    p_val = sub.add_parser("validate-question")
    p_val.add_argument("file")
    p_dl = sub.add_parser("detect-local")
    p_dl.add_argument("--json", action="store_true")
    p_dl.add_argument("--save", action="store_true",
                      help="write ~/.arthai/decisions/decisions-local-runtime.json (only once Local is chosen; a plain probe writes nothing)")
    p_dl.add_argument("--test-call", dest="test_call", default=None, metavar="MODEL",
                      help="one real ask per gate on shipped synthetic state; records warm_ms / cold_ms")
    p_dl.add_argument("--runtime", choices=[n for n, _ in LOCAL_RUNTIME_PORTS], default=None)
    p_dl.add_argument("--gate", choices=[g for g, _ in LOCAL_GATE_FILES], default=None)
    p_dl.add_argument("--trim", type=int, default=None, help="trim budget in tokens (default ARTH_DECISIONS_LOCAL_MAX_STATE_TOKENS)")
    p_dl.add_argument("--runs", type=int, default=5, help="warm runs after the first call (default 5)")
    p_dl.add_argument("--cold", action="store_true", help="assert the model was unloaded before call 1; records cold_ms")
    p_dl.add_argument("--under-load", dest="under_load", action="store_true",
                      help="assert concurrent GPU load; records under_load_ms instead of warm_ms")
    p_dl.add_argument("--timeout-ms", dest="timeout_ms", type=int, default=120000)
    return parser


def main(argv: list) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # argparse already printed usage; ask must never leak a partial stdout.
        return 1 if (argv and argv[0] == "ask") else int(exc.code or 0)
    command = args.command
    try:
        if command == "status":
            print(resolve_mode())
            return 0
        if command == "mode":
            print(resolve_mode(_flag_value(args), args.gate))
            return 0
        if command == "ask":
            return cmd_ask(args)
        if command == "outcome":
            return cmd_outcome(args)
        if command == "router-link":
            return cmd_router_link(args)
        if command == "row":
            return cmd_row(args)
        if command == "router-outcome":
            return cmd_router_outcome(args)
        if command == "annotate":
            return cmd_annotate(args)
        if command == "cell-verdict":
            return cmd_cell_verdict(args)
        if command == "stats":
            return cmd_stats(args)
        if command == "compare":
            return cmd_compare(args)
        if command == "validate-question":
            return cmd_validate_question(args)
        if command == "detect-local":
            return cmd_detect_local(args)
        parser.print_usage(sys.stderr)
        return 0
    except DecisionsError as exc:
        print(f"Arth Decisions: {exc}", file=sys.stderr)
        return 1 if command in ("ask", "validate-question") else 0
    except Exception as exc:  # noqa: BLE001 — never raise to the caller
        print(f"Arth Decisions: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1 if command in ("ask", "validate-question") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
