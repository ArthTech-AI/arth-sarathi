#!/usr/bin/env python3
"""
decisions-state.py — gate state builder + decision tokens (skills/_lib/decisions-guard.md §10).

Invoked ONLY via skills/_lib/decisions-state.sh. This is the only caller of
decisions.sh for the Phase 1 gates: every gate's SKILL.md (or hook) runs ONE
command, and this script builds the state JSON from argv-named FILES
(never stdin, never a secret on argv), resolves the per-gate mode with
`decisions.sh mode --gate <gate>`, asks with `decisions.sh ask … --gate <gate>
--old-decision '<json>'`, compares the answers with the question file's
thresholds and prints exactly two lines:

    decision=<token>
    ids=<json question_id → decision_id>     (ids={} when no ask ran)

Exit 0 always. `--mode off` → `decision=off` and no work at all. Any
wrapper failure, validation error or exception → `decision=fallback`
(today's path). Shadow mode → `decision=shadow` (today's path; the row is
logged with `old_decision`, which is what today's logic decides, computed
here in code from the same inputs).

Gates (Phase 1, §10): verifier_qa verifier_pr pbt review_depth triage
strategy a2 kb_dedupe. Phase 2 selectors (§11): implement_mode
autopilot_classify fix_depth fix_review fix_pregate pr_triage pr_bugfix
pr_feature pr_findings ext_rules incident_classify incident_consistency
comment_size spawn_lane register_visibility.
`outcome <gate> --ids '<json>' …` normalises a downstream result to the
tokens `decisions.sh outcome` understands (`true|false` for nouls, the option
name for choices) and back-fills every question id in `--ids`.
`pr_triage --pr N` also appends its ids to
`$CLAUDE_PROJECT_DIR/.claude/.decisions-pending-outcomes.jsonl`; `outcome pr_triage
--pr N` without `--ids` reads and removes that line.

Effective mode: `--mode` is the skill's DECISIONS_MODE_RESOLVED (flag → env →
project → … ladder, no gate). The wrapper's `mode --gate <gate>` result
(per-gate override, lock demotion, local cap) wins when it is not `off`;
when it resolves `off` the only rung it cannot see is the skill's `--decisions`
flag, so decisions-state re-resolves with `mode --gate <gate> --decisions <--mode>` and
the wrapper's caps still apply (local ≤ shadow); `off` there ⇒ no ask,
decision=off. decisions-state acts only when `ask` itself reports mode=enforce.

Test hooks (never set by callers): ARTH_DECISIONS_STATE_DEBUG_OUT=<file> writes the
state JSON this script built (pre-redaction — redaction is decisions.py's job at
ask time; decisions.py's own ARTH_DECISIONS_DEBUG_STATE_OUT shows what would leave the
machine).

Dependencies: python3 stdlib only. Deterministic: same inputs → byte-
identical state JSON.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GATES = ("verifier_qa", "verifier_pr", "pbt", "review_depth", "triage", "strategy", "a2", "kb_dedupe",
         # Phase 2 selectors (decisions-guard.md §11)
         "implement_mode", "implement_delegation", "autopilot_classify", "fix_depth", "fix_review", "fix_pregate",
         "pr_triage", "pr_bugfix", "pr_feature", "pr_findings", "ext_rules",
         "incident_classify", "incident_consistency", "comment_size", "spawn_lane",
         "register_visibility")

# Question file per gate, relative to skills/ (this file lives in skills/_lib/).
QUESTION_FILES = {
    "verifier_qa": "_lib/decisions/verifier.json",
    "verifier_pr": "_lib/decisions/verifier.json",
    "triage": "_lib/decisions/triage.json",
    "pbt": "_lib/decisions/qa/pbt.json",
    "review_depth": "_lib/decisions/qa/review-depth.json",
    "strategy": "_lib/decisions/qa/strategy.json",
    "a2": "_lib/decisions/qa/a2.json",
    "kb_dedupe": "_lib/decisions/qa/kb-dedupe.json",
    # Phase 2 (§11). implement/mode.json and autopilot/classify.json are thin
    # bundles listing the SAME five shared/*.json question files by relative
    # path (one physical file each → one question_hash → pooled calibration).
    "implement_mode": "_lib/decisions/implement/mode.json",
    "implement_delegation": "_lib/decisions/implement/delegation.json",
    "autopilot_classify": "_lib/decisions/autopilot/classify.json",
    "fix_depth": "_lib/decisions/fix/depth.json",
    "fix_review": "_lib/decisions/fix/review.json",
    "fix_pregate": "_lib/decisions/fix/pregate.json",
    "pr_triage": "_lib/decisions/review-pr/triage.json",
    "pr_bugfix": "_lib/decisions/review-pr/bugfix.json",
    "pr_feature": "_lib/decisions/review-pr/feature.json",
    "pr_findings": "_lib/decisions/review-pr/findings.json",
    "ext_rules": "_lib/decisions/review-pr/ext-rules.json",
    "incident_classify": "_lib/decisions/incident/classify.json",
    "incident_consistency": "_lib/decisions/incident/consistency.json",
    "comment_size": "_lib/decisions/review-pr/comment-size.json",
    # Shared: /implement and /fix both spawn through it (one file → pooled calibration).
    "spawn_lane": "_lib/decisions/shared/spawn-lane.json",
    "register_visibility": "_lib/decisions/register/visibility.json",
}

# Default `--skill` per gate when the call site omits it.
DEFAULT_SKILL = {
    "verifier_pr": "pr", "implement_mode": "implement", "implement_delegation": "implement",
    "autopilot_classify": "autopilot",
    "fix_depth": "fix", "fix_review": "fix", "fix_pregate": "fix",
    "pr_triage": "review-pr", "pr_bugfix": "review-pr", "pr_feature": "review-pr",
    "pr_findings": "review-pr", "ext_rules": "review-pr", "comment_size": "pr",
    "incident_classify": "incident", "incident_consistency": "incident",
    "spawn_lane": "implement",
    "register_visibility": "register",
}

PBT_MAX_FUNCTIONS = 15
PBT_BODY_LINES = 80
SUMMARY_CHARS = 500
TRIAGE_TAIL_LINES = 150
TRIAGE_ERROR_HEAD = 20
TRIAGE_MAX_FAILING = 10
TRIAGE_MAX_KNOWN = 100
STRATEGY_HUNK_LINES = 200
REVIEW_DIFF_CHARS = 25000 * 4     # ≈25k tokens at 4 chars/token (decisions.py CHARS_PER_TOKEN)
KB_MAX_EXISTING = 50
WORKERS_MAX = 25

# Phase 2 caps and trims (§11)
FINDINGS_MAX = 20
EXT_RULES_MAX = 30
TRACEBACK_LINES = 200
PLAN_TASKS_MAX = 200
EDGE_CASES_MAX = 50
BODY_CHARS = 2000
TEXT_CHARS = 4000
COMMITS_MAX = 30
INCIDENTS_MAX = 20
FEATURE_HUNKS_PER_TASK = 3
FEATURE_HUNK_LINES = 40
FILE_HEAD_LINES = 60
FINDING_CONTEXT_LINES = 25
EXT_HUNKS_MAX = 10
EXT_HUNK_LINES = 60
GOAL_CHARS = 300
LANE_FILES_MAX = 50
PENDING_OUTCOMES = ".decisions-pending-outcomes.jsonl"


def _env_alias(new: str, old: str, default: str = "") -> str:
    """Arth Decisions rename: the new variable name first, then its legacy
    alias (until 1.2.0). The conflict warning is printed by the wrapper."""
    for name in (new, old):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return default

SUBPROCESS_TIMEOUT_SKILL = 15.0   # decisions.sh's own budget is ≤10 s (decisions-guard §0)
SUBPROCESS_TIMEOUT_HOOK = 3.3     # belt over decisions.sh's own 3 s hook deadline: hook wall time must stay < 3.5 s (EC-2)

FLAKY_SHAPED = ("flaky_timing", "env_or_infra", "dependency_or_install", "runner_gone")

# Today's A2 keyword list (skills/qa/SKILL.md "Detection (parse verifier output)").
A2_KEYWORDS = ("state machine", "domain", "business rule", "enum", "status", "invariant", "constraint")

# Today's Step 4b prose heuristic: "pure functions, serializers, validators, sorters, idempotent operations".
PBT_NAME_KEYWORDS = re.compile(
    r"(?i)(serial|deserial|encod|decod|pars|format|valid|normali[sz]|sanitis|sanitiz|slug|sort|rank|order|"
    r"convert|transform|to_|from_|dedup|hash|stringify|round|clamp|merge|compare|canonical|tokeni[sz]|pure)"
)
PBT_BODY_KEYWORDS = re.compile(
    r"(sorted\(|\.sort\(|json\.dumps|json\.loads|JSON\.stringify|JSON\.parse|re\.sub\(|\.lower\(\)|"
    r"\.strip\(\)|base64\.|urlencode|\.encode\(|\.decode\(|\.toSorted\(|Array\.from\()"
)
PBT_IO_KEYWORDS = re.compile(
    r"(?i)(\bopen\(|requests\.|urllib|fetch\(|db\.|session\.|cursor|\.commit\(|\.execute\(|print\(|"
    r"console\.log|random\.|Math\.random|datetime\.now|time\.time|Date\.now|os\.environ|subprocess)"
)

LOCKFILE_NAMES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "pipfile.lock", "cargo.lock",
    "go.sum", "composer.lock", "gemfile.lock", "uv.lock", "bun.lockb", "bun.lock",
}
MIGRATION_RE = re.compile(r"(?i)(^|/)(migrations?|alembic/versions|db/migrate)(/|$)|\.sql$")
TEST_RE = re.compile(r"(?i)(^|/)(tests?|__tests__|spec|e2e|cypress|playwright)(/|$)|(^|/)test_[^/]+$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$")
DOCS_RE = re.compile(r"(?i)\.(md|rst|txt|adoc)$|(^|/)docs?(/|$)|(^|/)(readme|changelog|license)[^/]*$")
CONFIG_RE = re.compile(
    r"(?i)\.(json|ya?ml|toml|ini|cfg|conf|env|properties|lock)$|(^|/)(dockerfile|makefile|procfile|\.github|\.circleci|"
    r"\.gitlab-ci\.yml|\.editorconfig|\.gitignore|\.prettierrc|\.eslintrc|tsconfig|setup\.cfg|pyproject\.toml)"
)
FRONTEND_RE = re.compile(r"(?i)(^|/)(frontend|client|web|ui|app/components|components|pages|views|hooks|styles|public|src/app)(/|$)|\.(tsx|jsx|vue|svelte|css|scss)$")
BACKEND_RE = re.compile(r"(?i)(^|/)(backend|server|api|services?|handlers?|controllers?|routes?|repositories|workers?|jobs?|cmd|internal|pkg)(/|$)")
E2E_RE = re.compile(r"(?i)(^|/)(e2e|cypress|playwright)(/|$)|\.e2e\.|(^|/)(pages|routes|app)/.*\.(tsx|jsx|vue|svelte)$")
SCHEMA_RE = re.compile(r"(?i)(^|/)(schemas?|types?|contracts?|proto|graphql|openapi|dto)(/|$)|\.(proto|graphql|gql|d\.ts)$|(^|/)(schema|types|openapi|swagger)[^/]*\.(py|ts|json|ya?ml)$")
DOMAIN_RE = re.compile(r"(?i)(^|/)(domain|models?|entities|rules|policies|pricing|billing|permissions|state_machine|workflow)(/|$)")
PURE_RE = re.compile(r"(?i)(^|/)(utils?|helpers?|lib|serializers?|validators?|parsers?|formatters?|encoders?|converters?)(/|$)|(^|/)(utils?|helpers?|serializers?|validators?)[^/]*\.(py|ts|js|go|rb|rs)$")

DEF_PATTERNS = [
    re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_]\w*)\s*\("),                                   # python
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*[(<]"),  # js/ts
    re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::\s*[^=]+)?=>"),  # arrow
    re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\("),                                   # go
    re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)\s*[(<]"),          # rust
    re.compile(r"^\s*def\s+(?:self\.)?([A-Za-z_]\w*[?!]?)\b"),                                      # ruby
    re.compile(r"^\s+(?:(?:public|private|protected|static|async|override)\s+)*([A-Za-z_$][\w$]*)\s*\([^)]*\)\s*(?::\s*[^{]+)?\{\s*$"),  # ts/js class method
]
METHOD_NAME_SKIP = {"if", "for", "while", "switch", "catch", "function", "return", "constructor", "else", "with"}

CREDENTIAL_ARG = re.compile(r"(?i)(api[_-]?key|token|secret|password|authorization|bearer)\s*[:=]\s*\S+")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _canon(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _read_text(path) -> str:
    if path is None:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _read_lines(path) -> list:
    return [ln.strip() for ln in _read_text(path).splitlines() if ln.strip()]


def _load_json_file(path):
    text = _read_text(path)
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _json_arg(value):
    """A path to a JSON file, or (small, non-secret) inline JSON."""
    if value is None:
        return None
    if os.path.isfile(value):
        return _load_json_file(value)
    try:
        return json.loads(value)
    except ValueError:
        return None


def _head_lines(text: str, n: int) -> str:
    lines = text.splitlines()
    return "\n".join(lines[:n])


def _tail_lines(text: str, n: int) -> str:
    lines = text.splitlines()
    return "\n".join(lines[-n:])


def _int(value, default=0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _lib_dir() -> Path:
    here = Path(__file__).parent
    return here if here != Path("") else Path(".")


def _decisions_sh() -> Path:
    return _lib_dir() / "decisions.sh"


def _question_file(gate: str) -> Path:
    rel = QUESTION_FILES[gate]
    lib = _lib_dir()
    candidate = lib.parent / rel
    if candidate.is_file():
        return candidate
    resolved = lib.resolve().parent / rel
    return resolved if resolved.is_file() else candidate


def _load_thresholds(gate: str) -> dict:
    """question_id → {type, act, flag, criteria[]} from the question file (bundle or single)."""
    path = _question_file(gate)
    data = _load_json_file(path)
    if not isinstance(data, dict):
        raise RuntimeError(f"question file unreadable: {path}")
    if "questions" in data and "question_id" not in data:
        items = data.get("questions") or []
    else:
        items = [data]
    out = {}
    for item in items:
        if isinstance(item, str):
            item = _load_json_file(path.parent / item)
        if not isinstance(item, dict):
            raise RuntimeError("question bundle entry unreadable")
        th = item.get("thresholds") or {}
        out[item["question_id"]] = {
            "type": item.get("type"),
            "act": float(th.get("act")),
            "flag": float(th.get("flag")),
            "criteria": list((item.get("criteria") or {}).keys()),
        }
    if not out:
        raise RuntimeError("question file has no questions")
    return out


def _classify_kind(path: str) -> str:
    name = path.rsplit("/", 1)[-1].lower()
    if name in LOCKFILE_NAMES:
        return "lockfile"
    if MIGRATION_RE.search(path):
        return "migration"
    if TEST_RE.search(path):
        return "test"
    if DOCS_RE.search(path):
        return "docs"
    if CONFIG_RE.search(path):
        return "config"
    return "source"


def _table_surface(path: str, kind: str) -> str:
    """Today's Step 3 directory-table row for a file, as a `surface` label."""
    if kind == "migration":
        return "migration"
    if kind in ("config", "docs", "lockfile"):
        return "config_docs"
    if E2E_RE.search(path):
        return "e2e_route"
    if SCHEMA_RE.search(path):
        return "schema_contract"
    if DOMAIN_RE.search(path):
        return "domain"
    if PURE_RE.search(path):
        return "pure_function"
    if FRONTEND_RE.search(path):
        return "frontend"
    if BACKEND_RE.search(path):
        return "backend"
    return "uncertain"


# ---------------------------------------------------------------------------
# diff parsing (shared by pbt, review_depth, strategy)
# ---------------------------------------------------------------------------

def _split_diff(diff_text: str) -> list:
    """[{path, header_lines[], hunks[[lines…]]}] in diff order."""
    files, current, hunk = [], None, None
    for line in diff_text.splitlines():
        if line.startswith("diff --git ") or line.startswith("Index: "):
            current = {"path": "", "header": [line], "hunks": []}
            files.append(current)
            hunk = None
            m = re.match(r"diff --git a/(.*?) b/(.*)$", line)
            if m:
                current["path"] = m.group(2)
            continue
        if line.startswith("+++ "):
            if current is None:
                current = {"path": "", "header": [], "hunks": []}
                files.append(current)
            name = line[4:].strip()
            if name.startswith("b/"):
                name = name[2:]
            if name != "/dev/null":
                current["path"] = name
            current["header"].append(line)
            continue
        if line.startswith("--- ") and (current is None or not current["hunks"]):
            if current is None:
                current = {"path": "", "header": [], "hunks": []}
                files.append(current)
            current["header"].append(line)
            continue
        if line.startswith("@@"):
            if current is None:
                current = {"path": "", "header": [], "hunks": []}
                files.append(current)
            hunk = [line]
            current["hunks"].append(hunk)
            continue
        if hunk is not None:
            hunk.append(line)
        elif current is not None:
            current["header"].append(line)
    return [f for f in files if f["path"] or f["hunks"]]


def _def_name(line: str):
    for pat in DEF_PATTERNS:
        m = pat.match(line)
        if m:
            name = m.group(1)
            if name in METHOD_NAME_SKIP:
                return None
            return name
    return None


def _docstring_after(lines: list, start: int) -> str:
    """Python triple-quoted docstring following a def line (≤10 lines)."""
    i = start + 1
    if i >= len(lines):
        return ""
    stripped = lines[i].strip()
    for q in ('"""', "'''"):
        if stripped.startswith(q):
            body = stripped[len(q):]
            if body.endswith(q) and len(body) >= len(q):
                return body[:-len(q)].strip()
            out = [body]
            for j in range(i + 1, min(i + 10, len(lines))):
                s = lines[j].strip()
                if s.endswith(q):
                    out.append(s[:-len(q)])
                    break
                out.append(s)
            return " ".join(x for x in out if x).strip()
    return ""


def _jsdoc_before(lines: list, start: int) -> str:
    out = []
    j = start - 1
    while j >= 0 and j >= start - 12:
        s = lines[j].strip()
        if s.startswith("/**") or s.startswith("*") or s.startswith("*/") or s.startswith("//") or s.startswith("#"):
            out.append(s.lstrip("/*# ").rstrip("*/ "))
            if s.startswith("/**"):
                break
            j -= 1
            continue
        break
    out = [x for x in reversed(out) if x]
    return " ".join(out).strip()


def _diff_functions(diff_text: str) -> list:
    """[{name, file, signature, docstring, body}] — added/modified functions, diff order."""
    out, seen = [], set()
    for f in _split_diff(diff_text):
        path = f["path"]
        for hunk in f["hunks"]:
            header = hunk[0]
            # post-image of the hunk: context + added lines, without the +/space prefix
            post = [ln[1:] for ln in hunk[1:] if ln[:1] in ("+", " ")]
            added_flags = [ln[:1] == "+" for ln in hunk[1:] if ln[:1] in ("+", " ")]
            defs = [(i, _def_name(ln)) for i, ln in enumerate(post)]
            defs = [(i, n) for i, n in defs if n]
            for idx, (i, name) in enumerate(defs):
                end = defs[idx + 1][0] if idx + 1 < len(defs) else len(post)
                # a function qualifies when its definition or any line of its body was added
                if not any(added_flags[i:end]):
                    continue
                key = (path, name)
                if key in seen:
                    continue
                seen.add(key)
                body_lines = post[i:end]
                while body_lines and not body_lines[-1].strip():
                    body_lines.pop()
                doc = _docstring_after(post, i) or _jsdoc_before(post, i)
                out.append({
                    "name": name, "file": path, "signature": post[i].strip(),
                    "docstring": doc, "body": "\n".join(body_lines[:PBT_BODY_LINES]),
                })
            # a hunk with changes but no def line inside: use the @@ trailer's function
            if not defs and any(added_flags):
                trailer = header.split("@@", 2)[-1].strip() if header.count("@@") >= 2 else ""
                name = _def_name(trailer) if trailer else None
                if name and (path, name) not in seen:
                    seen.add((path, name))
                    out.append({
                        "name": name, "file": path, "signature": trailer.strip(),
                        "docstring": "", "body": "\n".join(post[:PBT_BODY_LINES]),
                    })
    return out


def _file_hunk_text(diff_text: str, path: str) -> str:
    for f in _split_diff(diff_text):
        if f["path"] == path or f["path"].endswith("/" + path) or path.endswith("/" + f["path"]):
            lines = []
            for hunk in f["hunks"]:
                lines.extend(hunk)
            return "\n".join(lines)
    return ""


def _diff_counts(diff_text: str) -> dict:
    counts = {}
    for f in _split_diff(diff_text):
        add = sum(1 for h in f["hunks"] for ln in h[1:] if ln.startswith("+"))
        dele = sum(1 for h in f["hunks"] for ln in h[1:] if ln.startswith("-"))
        counts[f["path"]] = (add, dele)
    return counts


# ---------------------------------------------------------------------------
# state builders — one per gate
# ---------------------------------------------------------------------------

_SECTION_RE = re.compile(r"^\s*(?:#{1,4}\s+(.+?)\s*$|===+\s*(.+?)\s*===+\s*$|agent:\s*(.+?)\s*$)", re.I)
_CMD_LINE_RE = re.compile(r"^\s*(?:\$\s+|(?:ran|command|cmd):\s+)(.+?)\s*$", re.I)
_RESULT_RE = re.compile(r"^\s*(RESULT:.*?)\s*$")
_VERDICT_RE = re.compile(r"(?im)^\s*(?:\*\*)?(?:overall|verdict|final verdict|result|status)(?:\*\*)?\s*[:=]\s*(?:\*\*)?\s*(GAPS FOUND|INCONCLUSIVE|PASSED|FAILED|PASS|FAIL)\b")
# A lint command aimed at a directory / the repo root (not a single file): `ruff check .`,
# `ruff check backend/`, `npm run lint`, `eslint src`. A path ending in a source-file
# extension is single-file → partial. Evidence for the verifier's `lint_ran_on_full_dir`.
_LINT_FILE_TARGET_RE = re.compile(r"\S+\.(py|ts|tsx|js|jsx|go|rs|rb|java|ex|exs|vue)\b")
_LINT_RE = re.compile(r"(?i)\b(ruff\s+check|ruff\s+format\s+--check|eslint|npm\s+run\s+lint|pnpm\s+lint|yarn\s+lint|flake8|pylint|golangci-lint|cargo\s+clippy|rubocop|biome\s+(check|lint))\b")
_TYPECHECK_RE = re.compile(r"(?i)\b(tsc\s+--noEmit|tsc\b|mypy|pyright|npm\s+run\s+type-?check|vue-tsc)\b")
_FAIL_LINE_RE = re.compile(r"(?m)^\s*(?:FAILED|ERROR|FAIL|✕|✘|×)\s+(.+?)\s*$")


_AGENT_LINE_RE = re.compile(r"^\s*agent=(\S+)[ \t]*(.*?)[ \t]*$", re.M)


def _parse_workers_agent_lines(results_text: str, commands_text: str) -> list:
    """`agent=<name> RESULT: …` (or `RESULT: missing`) per results line and
    `agent=<name> <command>` per commands line — the format /qa and /pr write."""
    workers, by_name = [], {}

    def worker(name):
        w = by_name.get(name)
        if w is None:
            w = {"agent": name, "result_line": "", "commands_run": [], "summary": ""}
            by_name[name] = w
            workers.append(w)
        return w

    summaries = {}
    for ln in results_text.splitlines():
        m = _AGENT_LINE_RE.match(ln)
        if not m:
            continue
        w = worker(m.group(1))
        rest = m.group(2)
        r = _RESULT_RE.match(rest)
        if r:
            line = r.group(1)
            if re.match(r"^RESULT:\s*(missing|none|n/?a)?\s*$", line, re.I):
                line = ""
            if not w["result_line"]:
                w["result_line"] = line
        elif rest:
            summaries.setdefault(m.group(1), []).append(rest)
    for ln in commands_text.splitlines():
        m = _AGENT_LINE_RE.match(ln)
        if m and m.group(2):
            worker(m.group(1))["commands_run"].append(m.group(2))
    for name, parts in summaries.items():
        by_name[name]["summary"] = "\n".join(parts)[:SUMMARY_CHARS]
    return workers[:WORKERS_MAX]


def _parse_workers(results_text: str, commands_text: str) -> list:
    if _AGENT_LINE_RE.search(results_text) or _AGENT_LINE_RE.search(commands_text):
        return _parse_workers_agent_lines(results_text, commands_text)
    lines = results_text.splitlines()
    sections = []
    current = None
    for ln in lines:
        m = _SECTION_RE.match(ln)
        if m:
            name = (m.group(1) or m.group(2) or m.group(3) or "").strip().strip("*`")
            current = {"agent": name, "lines": []}
            sections.append(current)
            continue
        if current is None:
            current = {"agent": "", "lines": []}
            sections.append(current)
        current["lines"].append(ln)
    workers = []
    if any(s["agent"] for s in sections):
        for s in sections:
            if not s["agent"] and not any(x.strip() for x in s["lines"]):
                continue
            workers.append(_worker_from(s["agent"] or f"worker-{len(workers) + 1}", s["lines"]))
    else:
        # no headers: every RESULT: line closes one worker
        buf = []
        for ln in lines:
            buf.append(ln)
            if _RESULT_RE.match(ln):
                workers.append(_worker_from(f"worker-{len(workers) + 1}", buf))
                buf = []
        if buf and any(x.strip() for x in buf):
            workers.append(_worker_from(f"worker-{len(workers) + 1}", buf))
    workers = workers[:WORKERS_MAX]
    # separate commands file: `<agent>: <cmd>` or `<agent>\t<cmd>`; unattributed → the only worker
    unattributed = []
    for ln in commands_text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        target, cmd = None, ln
        if "\t" in ln:
            agent, cmd = ln.split("\t", 1)
            target = _match_worker(workers, agent)
        else:
            m = re.match(r"^([A-Za-z0-9_.\-]+)\s*:\s+(.+)$", ln)
            if m and _match_worker(workers, m.group(1)) is not None:
                target, cmd = _match_worker(workers, m.group(1)), m.group(2)
        if target is None:
            unattributed.append(cmd.strip())
        else:
            target["commands_run"].append(cmd.strip())
    if unattributed:
        if len(workers) == 1:
            workers[0]["commands_run"].extend(unattributed)
        elif workers:
            print(f"decisions-state: {len(unattributed)} unattributed command(s) dropped (prefix with `<agent>: `)", file=sys.stderr)
    return workers


def _match_worker(workers: list, agent: str):
    key = agent.strip().lower()
    for w in workers:
        if w["agent"].lower() == key:
            return w
    for w in workers:
        if key and (w["agent"].lower().startswith(key) or key.startswith(w["agent"].lower())):
            return w
    return None


def _worker_from(agent: str, lines: list) -> dict:
    result_line, commands, summary = "", [], []
    for ln in lines:
        m = _RESULT_RE.match(ln)
        if m and not result_line:
            result_line = m.group(1)
            continue
        c = _CMD_LINE_RE.match(ln)
        if c:
            commands.append(c.group(1))
            continue
        summary.append(ln.rstrip())
    text = "\n".join(summary).strip()
    return {"agent": agent, "result_line": result_line, "commands_run": commands, "summary": text[:SUMMARY_CHARS]}


def _parse_counts(text: str) -> dict:
    counts = {}
    for key, pat in (("passed", r"(\d+)\s+passed"), ("failed", r"(\d+)\s+failed"),
                     ("errors", r"(\d+)\s+errors?\b"), ("skipped", r"(\d+)\s+skipped")):
        found = re.findall(pat, text)
        if found:
            counts[key] = int(found[-1])
    return counts


def _parse_report(text: str, commands: list) -> dict:
    verdict = "unknown"
    m = _VERDICT_RE.search(text)
    if m:
        verdict = {"PASSED": "PASS", "FAILED": "FAIL"}.get(m.group(1).upper(), m.group(1).upper())
    elif re.search(r"RESULT:\s*verdict=FAIL", text):
        verdict = "FAIL"
    elif re.search(r"RESULT:\s*verdict=PASS", text):
        verdict = "PASS"
    failures = []
    for m in _FAIL_LINE_RE.finditer(text):
        item = m.group(1).strip()
        if item and item not in failures:
            failures.append(item)
        if len(failures) >= 20:
            break
    joined = text + "\n" + "\n".join(commands)
    lint_cmds = [c for c in commands if _LINT_RE.search(c)]
    if not lint_cmds and not _LINT_RE.search(text):
        lint_scope = "none"
    elif lint_cmds and all(_LINT_FILE_TARGET_RE.search(c) for c in lint_cmds):
        lint_scope = "partial"                              # every lint call named single files
    else:
        lint_scope = "full"
    return {
        "verdict": verdict,
        "failures": failures,
        "test_counts": _parse_counts(text),
        "lint_ran": bool(_LINT_RE.search(joined)),
        "lint_scope": lint_scope,
        "typecheck_ran": bool(_TYPECHECK_RE.search(joined)),
    }


def build_verifier(args, gate: str):
    workers = _parse_workers(_read_text(args.results), _read_text(args.commands))
    all_cmds = [c for w in workers for c in w["commands_run"]]
    state = {
        "mode": args.qa_mode or ("pr" if gate == "verifier_pr" else "commit"),
        "changed_files": _read_lines(args.changed),
        "workers": workers,
        "report": _parse_report(_read_text(args.report), all_cmds),
        "required_commands": _read_lines(args.required),
    }
    old = {qid: "spawn" for qid in _load_thresholds(gate)}
    return state, old


def _pbt_old_decision(fn: dict) -> str:
    text = fn.get("body", "")
    looks = bool(PBT_NAME_KEYWORDS.search(fn.get("name", ""))) or bool(PBT_BODY_KEYWORDS.search(text))
    if looks and not PBT_IO_KEYWORDS.search(text):
        return "spawn"
    return "skip"


def build_pbt(args, gate: str):
    functions = _diff_functions(_read_text(args.diff))
    if len(functions) > PBT_MAX_FUNCTIONS:
        raise RuntimeError(f"pbt: {len(functions)} functions exceed the cap of {PBT_MAX_FUNCTIONS}")
    index = _int(args.index, -1)
    if index < 0 or index >= len(functions):
        raise RuntimeError(f"pbt: --index {args.index} out of range (0..{len(functions) - 1})")
    fn = functions[index]
    state = {"name": fn["name"], "file": fn["file"], "signature": fn["signature"],
             "docstring": fn["docstring"], "body": fn["body"]}
    label = _pbt_old_decision(fn)
    old = {qid: label for qid in _load_thresholds(gate)}
    return state, old


KIND_RANK = {"source": 0, "migration": 0, "test": 1, "config": 2, "docs": 2, "lockfile": 3}


def build_review_depth(args, gate: str):
    diff_text = _read_text(args.diff)
    parsed = _split_diff(diff_text)
    counts = _diff_counts(diff_text)
    given = _json_arg(args.files) if args.files else None
    files = []
    if isinstance(given, list) and given:
        for item in given:
            if isinstance(item, str):
                item = {"path": item}
            if not isinstance(item, dict) or not item.get("path"):
                continue
            path = str(item["path"])
            add, dele = counts.get(path, (0, 0))
            files.append({
                "path": path,
                "additions": _int(item.get("additions"), add),
                "deletions": _int(item.get("deletions"), dele),
                "kind": item.get("kind") if item.get("kind") in KIND_RANK else _classify_kind(path),
            })
    else:
        for f in parsed:
            add, dele = counts.get(f["path"], (0, 0))
            files.append({"path": f["path"], "additions": add, "deletions": dele, "kind": _classify_kind(f["path"])})
    kind_of = {f["path"]: f["kind"] for f in files}
    chunks = []
    for order, f in enumerate(parsed):
        kind = kind_of.get(f["path"], _classify_kind(f["path"]))
        text = "\n".join(f["header"] + [ln for h in f["hunks"] for ln in h])
        chunks.append((KIND_RANK.get(kind, 0), order, f["path"], text))
    chunks.sort(key=lambda c: (c[0], c[1]))
    out, used, omitted = [], 0, []
    for _rank, _order, path, text in chunks:
        if used + len(text) + 1 > REVIEW_DIFF_CHARS:
            if not out:
                text = text[:REVIEW_DIFF_CHARS] + "\n…[trimmed]…"
                out.append(text)
                used += len(text)
            else:
                omitted.append(path)
            continue
        out.append(text)
        used += len(text) + 1
    if omitted:
        out.append(f"…[{len(omitted)} file(s) omitted: {', '.join(omitted)}]…")
    state = {"diff": "\n".join(out), "files": files, "commit_message": _read_text(args.message).strip()}
    old = {qid: "sonnet" for qid in _load_thresholds(gate)}
    return state, old


_DURATION_RES = [
    re.compile(r"in\s+(\d+(?:\.\d+)?)s\b"),                 # pytest: "in 12.34s"
    re.compile(r"Time:\s+(\d+(?:\.\d+)?)\s*s\b"),           # jest: "Time: 3.2 s"
    re.compile(r"\((\d+(?:\.\d+)?)\s*s\)"),                 # playwright: "(12.3s)"
    re.compile(r"Duration\s+(\d+(?:\.\d+)?)s\b"),           # vitest: "Duration 1.23s"
    re.compile(r"in\s+(\d+(?:\.\d+)?)\s*ms\b"),
]


def _duration(text: str):
    for i, pat in enumerate(_DURATION_RES):
        found = pat.findall(text)
        if found:
            value = float(found[-1])
            return round(value / 1000.0, 3) if i == len(_DURATION_RES) - 1 else value
    return None


def _failing_tests(runner: str, text: str) -> list:
    lines = text.splitlines()
    tests = []

    def add(name, start):
        name = name.strip()
        if not name or any(t["name"] == name for t in tests):
            return
        head = "\n".join(lines[start:start + TRIAGE_ERROR_HEAD])
        tests.append({"name": name, "error_head": head})

    if runner == "pytest":
        for i, ln in enumerate(lines):
            m = re.match(r"^(?:FAILED|ERROR)\s+(\S+)", ln)
            if m:
                name = m.group(1).split(" - ")[0]
                # prefer the `____ test_name ____` section for the error head
                short = name.split("::")[-1]
                start = i
                for j, other in enumerate(lines):
                    if re.match(r"^_{3,}\s+.*" + re.escape(short) + r".*\s+_{3,}$", other):
                        start = j
                        break
                add(name, start)
    elif runner in ("jest", "vitest"):
        for i, ln in enumerate(lines):
            m = re.match(r"^\s*(?:●|×|✕|✗|FAIL)\s+(.+?)\s*$", ln)
            if m and not m.group(1).startswith("Test suite failed"):
                add(m.group(1), i)
    elif runner == "playwright":
        for i, ln in enumerate(lines):
            m = re.match(r"^\s*(?:✘|✗|×|\d+\))\s+(?:\d+\s+)?(.+?)\s*(?:─+)?\s*$", ln)
            if m:
                add(m.group(1), i)
    if not tests:
        for i, ln in enumerate(lines):
            m = re.match(r"^\s*(?:FAILED|FAIL|ERROR|✘|✕|×)\s+(.+?)\s*$", ln)
            if m:
                add(m.group(1), i)
    return tests[:TRIAGE_MAX_FAILING]


def _known_flaky(project_dir: Path) -> list:
    path = project_dir / ".claude" / "qa-knowledge" / "flaky-tests.md"
    text = _read_text(path)
    if not text.strip():
        return []
    names = []
    for m in re.finditer(r"`([^`\n]+)`", text):
        names.append(m.group(1).strip())
    for m in re.finditer(r"\b(test_[A-Za-z0-9_]+)\b", text):
        names.append(m.group(1))
    for ln in text.splitlines():
        m = re.match(r"^\s*[-*]\s+(?:\*\*)?([^:`|]+?)(?:\*\*)?\s*(?:[:|—-]|$)", ln)
        if m:
            names.append(m.group(1).strip())
    out = []
    for n in names:
        if n and n not in out and not any(n != o and n in o for o in names):
            out.append(n)          # skip identifiers already inside a longer entry
    return out[:TRIAGE_MAX_KNOWN]


def _summary_for(runner: str, text: str) -> dict:
    summary = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    if runner in ("jest", "vitest"):
        m = re.search(r"Tests:\s+(.+)$", text, re.M)
        if m:
            for key, pat in (("passed", r"(\d+)\s+passed"), ("failed", r"(\d+)\s+failed"),
                             ("skipped", r"(\d+)\s+(?:skipped|todo)"), ("errors", r"(\d+)\s+errors?")):
                found = re.findall(pat, m.group(1))
                if found:
                    summary[key] = int(found[-1])
            return summary
    summary.update(_parse_counts(text))
    return summary


def build_triage(args, gate: str):
    text = _read_text(args.output)
    runner = (args.runner or "").strip().lower()
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    duration = _duration(text) if args.duration is None else float(args.duration)
    is_ci = bool(args.is_ci) or bool(os.environ.get("CI")) or bool(os.environ.get("GITHUB_ACTIONS"))
    runner_id = args.runner_id or os.environ.get("RUNNER_NAME") or os.environ.get("GITHUB_RUN_ID") or ""
    state = {
        "runner": runner,
        "command": args.test_command or "",
        "exit_code": _int(args.exit, 1),
        "summary": _summary_for(runner, text),
        "failing_tests": _failing_tests(runner, text),
        "log_tail": _tail_lines(text, TRIAGE_TAIL_LINES),
        "run_meta": {"duration_s": duration, "is_ci": is_ci, "runner_id": runner_id,
                     "retries_so_far": _int(args.retries, 0)},
        "known_flaky": _known_flaky(project),
    }
    old = {qid: "none" for qid in _load_thresholds(gate)}
    return state, old


def build_strategy(args, gate: str):
    path = (args.file or "").strip()
    kind = _classify_kind(path)
    hunk = _head_lines(_file_hunk_text(_read_text(args.diff), path), STRATEGY_HUNK_LINES)
    state = {"file": path, "kind": kind, "hunk": hunk}
    table = _table_surface(path, kind)
    old = {"surface": table, "touches_business_rule": "true" if table == "domain" else "false"}
    return state, old


def build_a2(args, gate: str):
    text = _read_text(args.verifier_output)
    state = {"verifier_output": text}
    lowered = text.lower()
    old = {"gap_is_domain_logic": "escalate" if any(k in lowered for k in A2_KEYWORDS) else "no"}
    return state, old


def _kb_candidate(args) -> dict:
    data = _load_json_file(args.candidate)
    if isinstance(data, dict):
        ctype = str(data.get("type") or args.type or "unknown")
        text = str(data.get("text") or "")
    else:
        # line 1 `type: bug-pattern|coverage-gap|flaky`, the rest is the text
        raw = _read_text(args.candidate)
        ctype = args.type or "unknown"
        m = re.match(r"^\s*type:\s*(\S+)\s*\n?", raw, re.I)
        if m:
            ctype = m.group(1)
            raw = raw[m.end():]
        text = re.sub(r"^\s*[-*]\s+", "", raw.strip())     # a pasted bullet is not part of the text
    return {"type": ctype, "text": text}


def _kb_existing(args) -> list:
    data = _load_json_file(args.existing)
    out = []
    if isinstance(data, list):
        for i, item in enumerate(data):
            if isinstance(item, dict):
                text = str(item.get("text") or "")
                ident = str(item.get("id") or f"e{i + 1}")
            else:
                text, ident = str(item), f"e{i + 1}"
            if text.strip():
                out.append({"id": ident, "text": text})
    else:
        # `grep -n` output: `<lineno>:<text>` per line; the lineno is the id
        for i, ln in enumerate(_read_lines(args.existing)):
            m = re.match(r"^(\d+):(.*)$", ln)
            ident, text = (m.group(1), m.group(2)) if m else (f"e{i + 1}", ln)
            text = re.sub(r"^\s*[-*]\s+", "", text).strip()
            if text:
                out.append({"id": ident, "text": text})
    return out[:KB_MAX_EXISTING]


def build_kb_dedupe(args, gate: str):
    candidate = _kb_candidate(args)
    existing = _kb_existing(args)
    state = {"candidate": candidate, "existing": existing}
    exact = any(_norm_text(e["text"]) == _norm_text(candidate["text"]) for e in existing)
    old = {"is_duplicate_of_existing": "duplicate" if exact else "append"}
    return state, old


def _closest_existing(state: dict) -> str:
    cand = _norm_text(state["candidate"]["text"])
    best, best_id = -1.0, ""
    for e in state["existing"]:
        ratio = difflib.SequenceMatcher(None, cand, _norm_text(e["text"])).ratio()
        if ratio > best:
            best, best_id = ratio, e["id"]
    return best_id


# ---------------------------------------------------------------------------
# Phase 2 selectors (decisions-guard.md §11) — shared helpers
# ---------------------------------------------------------------------------

_TASK_HEADING_RE = re.compile(r"^\s*#{2,5}\s+(?:Task|Step)\s+(\d+)\s*[:.)\-–—]?\s*(.*?)\s*$", re.I)
_TASK_CHECKBOX_RE = re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s+(.+?)\s*$")
_TASK_NUMBERED_RE = re.compile(r"^\s*(\d+)[.)]\s+(.+?)\s*$")
_PLAN_PATH_RE = re.compile(
    r"`?((?:[A-Za-z0-9_.\-]+/)+[A-Za-z0-9_.\-]+\.(?:py|ts|tsx|js|jsx|mjs|go|rs|rb|java|kt|swift|php|cs|"
    r"md|json|ya?ml|toml|sql|sh|css|scss|vue|svelte|html|proto|graphql|tf))`?"
)
_PLAN_RISK_RE = re.compile(r"(?i)\b(auth(?:entication|orization|z)?|payments?|data migration|migrations?|security|pii)\b")
AUTH_PATH_RE = re.compile(r"(?i)(auth|login|session|oauth|jwt|sso|payment|billing|stripe|checkout|webhook|permission)")
_EDGE_HEADING_RE = re.compile(r"^\s*#{1,5}\s+.*edge\s*cases?.*$", re.I)
_HEADING_RE = re.compile(r"^\s*#{1,5}\s+\S")
_FIX_RISK_RE = re.compile(r"(?i)\b(auth\w*|payments?|billing|migrations?|security|data loss|passwords?|tokens?|secrets?|permissions?)\b")
_FIX_SIMPLE_RE = re.compile(r"(?i)\b(this is simple|simple fix|trivial|one[- ]liner)\b")
_FRAME_PATH_RE = re.compile(r"(?:File \"([^\"]+)\"|\(([^()\s]+\.[a-z]{1,4}):\d+(?::\d+)?\)|\b(\S+\.(?:py|ts|tsx|js|jsx|go|rs|rb|java|kt|php|cs)):\d+\b)")
_THIRD_PARTY_RE = re.compile(r"(site-packages|dist-packages|node_modules|/usr/lib/|/lib/python|<frozen|node:internal|/vendor/|/\.cargo/|/go/pkg/mod/)")
_LABEL_BUG = {"bug", "fix", "hotfix", "regression"}
_LABEL_FEATURE = {"feature", "enhancement", "feat"}
_TITLE_BUG_RE = re.compile(r"(?i)^\s*(fix|hotfix|bugfix)\s*(\(.*?\))?\s*:")
_TITLE_FEATURE_RE = re.compile(r"(?i)^\s*(feat|feature|add)\s*(\(.*?\))?\s*:")
_STOPWORDS = {"the", "and", "with", "from", "that", "this", "into", "when", "then", "than", "for", "are",
              "add", "adds", "added", "update", "updated", "create", "created", "implement", "implemented",
              "task", "file", "files", "code", "new", "use", "uses", "using", "should", "must", "will",
              "each", "all", "any", "make", "ensure", "write", "tests", "test", "return", "returns", "also"}

# Today's /incident Phase 1 keyword tables (skills/incident/SKILL.md), in table order.
INCIDENT_SEVERITY = (
    ("critical", ("down", "outage", "crash", "500 in production", "data loss", "security breach")),
    ("high", ("slow", "timeout", "degraded", "errors increasing", "staging broken")),
    ("medium", ("failing", "broken", "error", "not working", "regression")),
    ("low", ("flaky", "intermittent", "warning", "minor", "cosmetic")),
)
INCIDENT_TYPE = (
    ("ci_failure", ("ci", "pipeline", "build failed", "lint", "test fail", "actions", "workflow")),
    ("infrastructure", ("deploy", "health", "down", "outage", "production", "staging", "500", "502", "503")),
    ("code_bug", ("bug", "fix", "issue #", "regression", "broken feature", "wrong behavior")),
    ("performance", ("slow", "performance", "timeout", "latency", "memory", "cpu")),
    ("local_ops", ("restart", "start", "stop", "hung", "frozen", "local")),
    ("data_issue", ("database", "migration", "schema", "data corruption")),
    ("auth_issue", ("auth", "login", "permission", "401", "403")),
)
SEVERITY_ALIASES = {"blocking": "critical", "blocker": "critical", "crit": "critical", "major": "high",
                    "warning": "medium", "warn": "medium", "moderate": "medium", "minor": "low",
                    "info": "none", "informational": "none", "nit": "none", "note": "none", "": ""}


def _clip(text: str, n: int) -> str:
    return (text or "")[:n]


def _keyword_hit(text: str, phrase: str) -> bool:
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(phrase) + r"(?![A-Za-z0-9])", text, re.I) is not None


def _plan_tasks(text: str) -> list:
    """Task texts in plan order, across every phase (EC-2). Headings `### Task N`
    win when present, else checkbox items, else numbered lines."""
    headings, boxes, numbered = [], [], []
    for ln in text.splitlines():
        m = _TASK_HEADING_RE.match(ln)
        if m:
            headings.append((m.group(2) or f"Task {m.group(1)}").strip())
            continue
        m = _TASK_CHECKBOX_RE.match(ln)
        if m:
            boxes.append(m.group(1).strip())
            continue
        m = _TASK_NUMBERED_RE.match(ln)
        if m:
            numbered.append(m.group(2).strip())
    tasks = headings or boxes or numbered
    out = []
    for t in tasks:
        t = re.sub(r"\s+", " ", t).strip("* ")
        if t and t not in out:
            out.append(t)
    return out[:PLAN_TASKS_MAX]


def _plan_task_blocks(text: str) -> list:
    """[{id, task_text, acceptance}] — the lines after each task (until the next
    task) are its acceptance/detail text."""
    lines = text.splitlines()
    kinds = {"heading": 0, "box": 0, "num": 0}
    for ln in lines:
        if _TASK_HEADING_RE.match(ln):
            kinds["heading"] += 1
        elif _TASK_CHECKBOX_RE.match(ln):
            kinds["box"] += 1
        elif _TASK_NUMBERED_RE.match(ln):
            kinds["num"] += 1
    use = "heading" if kinds["heading"] else ("box" if kinds["box"] else "num")
    pat = {"heading": _TASK_HEADING_RE, "box": _TASK_CHECKBOX_RE, "num": _TASK_NUMBERED_RE}[use]
    blocks, current = [], None
    for ln in lines:
        m = pat.match(ln)
        if m:
            if use == "heading":
                title = (m.group(2) or f"Task {m.group(1)}").strip()
            elif use == "box":
                title = m.group(1).strip()
            else:
                title = m.group(2).strip()
            current = {"id": f"T{len(blocks) + 1}", "task_text": re.sub(r"\s+", " ", title).strip("* "), "lines": []}
            blocks.append(current)
            continue
        if current is not None:
            if use != "heading" and _HEADING_RE.match(ln):
                current = None
                continue
            current["lines"].append(ln.strip())
    out = []
    for b in blocks[:PLAN_TASKS_MAX]:
        acceptance = " ".join(x for x in b["lines"] if x)
        out.append({"id": b["id"], "task_text": b["task_text"], "acceptance": _clip(re.sub(r"\s+", " ", acceptance), 400)})
    return out


def _spec_edge_cases(text: str) -> list:
    out, in_section = [], False
    for ln in text.splitlines():
        if _EDGE_HEADING_RE.match(ln):
            in_section = True
            continue
        if in_section and _HEADING_RE.match(ln):
            in_section = False
        m = re.match(r"^\s*\|\s*(EC-\d+)\s*\|\s*(.+?)\s*\|", ln)
        if m:
            out.append(f"{m.group(1)}: {m.group(2)}")
            continue
        if in_section:
            m = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.+?)\s*$", ln)
            if m:
                out.append(m.group(1))
    return out[:EDGE_CASES_MAX]


def _files_arg(value, fallback_text: str = "") -> list:
    """[{path, kind}] from a JSON list of strings/objects, else paths mentioned in `fallback_text`."""
    given = _json_arg(value) if value else None
    out, seen = [], set()
    if isinstance(given, list) and given:
        for item in given:
            if isinstance(item, str):
                item = {"path": item}
            if not isinstance(item, dict) or not item.get("path"):
                continue
            path = str(item["path"])
            if path in seen:
                continue
            seen.add(path)
            kind = item.get("kind") if (item.get("kind") in KIND_RANK or item.get("kind") == "other") else _classify_kind(path)
            out.append({"path": path, "kind": kind})
        return out
    for m in _PLAN_PATH_RE.finditer(fallback_text or ""):
        path = m.group(1)
        if path not in seen:
            seen.add(path)
            out.append({"path": path, "kind": _classify_kind(path)})
    return out


def _tri_flag(value):
    """--area-has-tests true|false → bool; None when absent."""
    if value is None:
        return None
    return str(value).strip().lower() in ("true", "yes", "1")


def _risk_state(args, files: list, text: str) -> dict:
    tests_flag = _tri_flag(getattr(args, "area_has_tests", None))
    return {
        "area_has_tests": tests_flag if tests_flag is not None else any(f["kind"] == "test" for f in files),
        "migration_files_present": bool(getattr(args, "migration_present", False)) or any(f["kind"] == "migration" for f in files),
        "auth_or_payment_paths_present": bool(getattr(args, "auth_paths_present", False)) or any(AUTH_PATH_RE.search(f["path"]) for f in files),
    }


def _implement_table(task_count: int, file_count: int, risk_flags: bool) -> str:
    """Today's /implement Step 1b auto-detection table."""
    if task_count >= 10 or risk_flags:
        return "strict"
    if task_count < 3:
        return "fast" if file_count < 5 else "guarded"
    return "guarded"


def build_implement_mode(args, gate: str):
    plan = _read_text(args.plan)
    spec = _read_text(args.spec)
    files = _files_arg(args.files, plan)
    tasks = _plan_tasks(plan)
    state = {"plan_tasks": tasks, "spec_edge_cases": _spec_edge_cases(spec), "touched_files": files}
    state.update(_risk_state(args, files, plan))
    risk = bool(_PLAN_RISK_RE.search(plan)) or state["migration_files_present"] or state["auth_or_payment_paths_present"]
    label = _implement_table(len(tasks), len(files), risk)
    old = {qid: label for qid in _load_thresholds(gate)}
    return state, old


def _layers_arg(value, files: list) -> list:
    """`--layers frontend,backend` when the call site knows the plan's layers; else inferred from paths."""
    if value:
        return [x.strip().lower() for x in str(value).split(",") if x.strip()]
    layers = []
    if any(re.search(r"(^|/)(frontend|web|client|ui)/", f["path"]) for f in files):
        layers.append("frontend")
    if any(re.search(r"(^|/)(backend|server|api|app)/", f["path"]) for f in files):
        layers.append("backend")
    return layers


def _delegation_table(layers: list) -> str:
    """Today's /implement Agent Selection: one worker per layer plus qa — always a team."""
    return "team"


def build_implement_delegation(args, gate: str):
    plan = _read_text(args.plan)
    files = _files_arg(args.files, plan)
    tasks = _plan_tasks(plan)
    layers = _layers_arg(getattr(args, "layers", None), files)
    state = {
        "plan_tasks": tasks,
        "touched_files": files,
        "layers": layers,
        "area_has_tests": _risk_state(args, files, plan)["area_has_tests"],
        "task_count": len(tasks),
        "file_count": len(files),
        "source_file_count": sum(1 for f in files if f.get("kind") == "source"),
    }
    old = {qid: _delegation_table(layers) for qid in _load_thresholds(gate)}
    return state, old


# spawn_lane: ranks are the alias order in model-policy.yml (cheapest first).
LANE_TIERS = ("haiku", "sonnet", "opus")
LANE_EFFORTS = ("low", "medium", "high")
# Floor (a): reviewers the policy pins for independence — never asked about, never changed.
LANE_PINNED_AGENTS = ("code-reviewer", "code-reviewer-skim")
LANE_RESULTS = ("ok_first_try", "retried", "escalated", "failed")
# Why a sub-task did not succeed first time, when the skill knows. `plan` (missing requirement,
# plan gap, wrong root cause) is not the lane's fault: no lane label, nothing sent to the router.
LANE_FAILURE_CAUSES = ("plan", "implementation", "unknown")
# Tiers whose models support reasoning effort at all. code.claude.com/docs/en/model-config
# ("Adjust effort level") lists Fable 5.1/5, Opus 5, Sonnet 5, Opus 4.8/4.7/4.6 and Sonnet 4.6,
# then: "Models not listed here do not support effort." Haiku is NOT listed — a haiku lane's
# effort answer is meaningless, so it is never enforced and never calibrated.
LANE_EFFORT_TIERS = ("sonnet", "opus")
# What actually happened to the effort half of the answer. ONLY `enforced` is ever labelled.
#   enforced       — a generated variant carried it on a tier that supports effort
#   not_applicable — the chosen tier's model has no effort setting (haiku)
#   env_override   — CLAUDE_CODE_EFFORT_LEVEL is set; it outranks every frontmatter `effort:`
#   advisory       — no generated variant exists, so the choice reached nothing but the prompt
LANE_EFFORT_STATUS = ("enforced", "not_applicable", "env_override", "advisory")
# The one environment variable documented to beat a sub-agent's frontmatter effort
# (code.claude.com/docs/en/model-config "Set the effort level"). A settings.json `maxEffortLevel`
# or an organization cap can still lower it; neither is readable here — see decisions-guard §11.
EFFORT_ENV_OVERRIDE = "CLAUDE_CODE_EFFORT_LEVEL"


# Router consult (enforce-act only, fail-open). ONE table maps Arth Decisions answers to the Arth
# Router hint contract (docs/guides/triage-router-decisions.md "Arth Router hint contract"):
# (task.context key, question id, value map or None = pass the Arth Decisions value through).
# blast_radius passes the rubric's level name — the router accepts those as aliases.
ROUTER_HINTS = (
    ("complexity", "effort", None),
    ("blast_radius", "blast_radius", None),
    ("risk", "domain_sensitivity", {"docs_tests_ui": "low", "feature_logic": "medium",
                                    "auth_payment_data": "high", "secrets_prod_infra": "high"}),
    ("tool_use_reliability_needed", "tool_use_reliability_needed", None),
    ("latency_sensitivity", "latency_sensitivity", None),
)
ROUTER_HINT_SOURCE = "arth-decisions"
ROUTER_DESC_CHARS = 2000
ROUTER_TIMEOUT = 2.5              # belt over arth-router.sh's own `curl --max-time 2`; zero retries
# How long a resolved tier→name map stays usable. Short enough to follow a catalog edit within
# one work session, long enough that a multi-worker run pays one extra round trip, not one per
# spawn. A stale name costs nothing worse than a denial, which this gate already fails open on.
ROUTER_CATALOG_TTL = 600.0
# A negative result is cached far more briefly: long enough that a down router does not cost a
# failed round trip per spawn, short enough that a recovered one is picked up within a minute.
ROUTER_CATALOG_TTL_EMPTY = 60.0
ROUTER_EFFORTS = LANE_EFFORTS + ("xhigh",)
EVAL_ATTEMPT_FILE = ".arthai-eval-attempt"
# The marker install.sh --apply-model-policy --effort-variants stamps into every definition it
# generates. Only a file carrying it is a variant this gate will spawn (never a hand-written agent).
EFFORT_VARIANT_MARKER = "generated_by: model-policy"


def _lane_type_hint(skill: str, agent: str) -> str:
    """task.type_hint from the spawning skill / agent kind (deterministic, not a judgment)."""
    if agent.startswith("qa"):
        return "testing"
    return "bug_fix" if skill == "fix" else "implementation"


def _router_catalog_names(allow_fetch: bool = True) -> dict:
    """tier → the name to put in `options.llms`, read from the ROUTER's own catalog.

    Never built from model-policy.yml: `options.llms` is an allowlist the router resolves
    against its catalog (exact id or declared alias) and an entry that resolves to nothing is
    dropped silently — a list whose entries all fail yields zero candidates and DENIES rather
    than widening. The toolkit's pins drift from the router's catalog independently (today
    `claude-opus-4-7` and `claude-sonnet-4-6` are both absent), so asking the catalog is the
    only way this rung keeps working. Prefer a declared alias, fall back to the id.
    Empty dict ⇒ catalog unknown or none of our tiers present ⇒ the caller skips the rung.
    Cached briefly so a multi-worker run costs one extra round trip, not one per spawn.
    """
    cached = _router_catalog_cache_read()
    if cached is not None:
        return cached
    if not allow_fetch:
        return {}        # shadow: reading the catalog is still a call to the router, and shadow
                         # never calls the router. A warm cache is free; a cold one stays cold.
    client = _lib_dir() / "arth-router.sh"
    if not client.is_file():
        return {}
    try:
        proc = subprocess.run(["bash", str(client), "catalog"], capture_output=True, text=True,
                              timeout=ROUTER_TIMEOUT, check=False)
    except (OSError, subprocess.SubprocessError):
        return {}
    out = {}
    for line in (proc.stdout or "").splitlines():
        mid, _, alias_csv = line.partition("\t")
        mid = mid.strip()
        if not mid.startswith("claude-"):
            continue                      # this gate only ever offers the router Claude tiers
        aliases = [a.strip() for a in alias_csv.split(",") if a.strip()]
        for tier in LANE_TIERS:
            if tier in out:
                continue
            if tier in aliases:
                out[tier] = tier          # a declared alias is the version-proof name
            elif tier in mid:
                out.setdefault(tier, mid)  # no alias declared: the id it would have mapped to
    _router_catalog_cache_write(out)
    return out


def _router_catalog_cache_path() -> Path:
    return _log_path().parent / "arth-router-catalog.json"


def _router_catalog_cache_read():
    """The cached tier map when it is fresh AND was taken from this same router URL.

    A NEGATIVE result (no tiers resolved — router down, slow, or a catalog without our tiers)
    is cached too, on a much shorter TTL: without that, a down router costs a failed round trip
    on EVERY spawn, which is the exact cost this cache exists to avoid. The short TTL keeps a
    recovered router from staying shut out for long.
    """
    try:
        data = json.loads(_read_text(_router_catalog_cache_path()) or "{}")
        if not (isinstance(data, dict) and data.get("url") == os.environ.get("ARTH_ROUTER_URL")
                and isinstance(data.get("tiers"), dict)):
            return None
        tiers = {k: v for k, v in data["tiers"].items() if k in LANE_TIERS and isinstance(v, str)}
        ttl = ROUTER_CATALOG_TTL if tiers else ROUTER_CATALOG_TTL_EMPTY
        if time.time() - float(data.get("ts") or 0) < ttl:
            return tiers
    except (ValueError, TypeError, OSError):
        return None
    return None


def _router_catalog_cache_write(tiers: dict) -> None:
    """Atomic: concurrent spawns race this file, and a half-written one would be read as
    corrupt (benign — it just costs a refetch) or, worse, as a valid shorter tier list."""
    path = _router_catalog_cache_path()
    body = _canon({"url": os.environ.get("ARTH_ROUTER_URL") or "", "ts": time.time(), "tiers": tiers})
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".arth-router-catalog-", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        os.replace(tmp, str(path))
        tmp = None
    except OSError:
        pass                              # a cache that cannot be written just costs a round trip
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _claude_tier_ids() -> dict:
    """tier alias → Claude catalog id from model-policy.yml's `aliases:` block. An alias
    repointed at a non-Claude model (an override arm) is left out: this gate only ever
    offers the router Claude tiers. Used ONLY to decide which tiers this project considers
    Claude — never to NAME a model to the router (see `_router_catalog_names`)."""
    lib = _lib_dir()
    candidates = [Path(os.environ["CLAUDE_PLUGIN_ROOT"]) / "model-policy.yml"] if os.environ.get("CLAUDE_PLUGIN_ROOT") else []
    candidates += [lib.resolve().parent.parent / "model-policy.yml", Path.home() / ".claude-agents" / "model-policy.yml",
                   Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()) / ".claude" / "model-policy.yml"]
    for path in candidates:
        text = _read_text(path)
        block = re.search(r"(?m)^aliases:\s*\n((?:[ \t]+.*\n|\s*\n)+)", text + "\n")
        if not block:
            continue
        out = {}
        for m in re.finditer(r"(?m)^[ \t]+(haiku|sonnet|opus):\s*[\"']?([A-Za-z0-9._:/-]+)", block.group(1)):
            if m.group(2).startswith("claude-"):
                out[m.group(1)] = m.group(2)
        if out:
            return out
    return {}


def _redact_text(text: str):
    """decisions.py's redactor (the same patterns that guard the Arth Decisions wire). None when it cannot
    be loaded — the caller then sends nothing (fail secure)."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("_decisions_wrapper", str(_lib_dir() / "decisions.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.redact_text(text)
    except Exception:  # noqa: BLE001
        return None


def _lane_protected(answers: dict, th: dict, state: dict) -> bool:
    """Floor (b): a protected path — by noul at/above its FLAG threshold or by a
    migration/auth/payment path — is never spawned below POLICY's tier or effort."""
    nouls = [q for q in th if th[q]["type"] == "noul"]
    return bool(any(_noul(answers, q) >= th[q]["flag"] for q in nouls)
                or state.get("migration_files_present") or state.get("auth_or_payment_paths_present"))


def _lane_floor(model: str, effort: str, pol_m: str, pol_e: str, protected: bool):
    """(model, effort, floored) after floors (b) and the xhigh pin."""
    floored = False
    if pol_e == "xhigh" and effort != pol_e:
        effort = pol_e
    if protected:
        if LANE_TIERS.index(model) < LANE_TIERS.index(pol_m):
            model, floored = pol_m, True
        if _effort_rank(effort) < _effort_rank(pol_e):
            effort, floored = pol_e, True
    return model, effort, floored


def _lane_direction(model: str, effort: str, pol_m: str, pol_e: str) -> str:
    down = LANE_TIERS.index(model) < LANE_TIERS.index(pol_m) or _effort_rank(effort) < _effort_rank(pol_e)
    up = LANE_TIERS.index(model) > LANE_TIERS.index(pol_m) or _effort_rank(effort) > _effort_rank(pol_e)
    return "mixed" if down and up else "down" if down else "up" if up else "same"


def _effort_variant_agent(agent: str, effort: str, tier: str):
    """(variant name or None, status). What actually becomes of the effort half of the answer.

    Claude Code resolves a sub-agent's reasoning effort from its DEFINITION's frontmatter
    `effort:` and from nowhere else — the Agent tool's per-invocation override covers `model`
    only (code.claude.com/docs/en/sub-agents "Supported frontmatter fields" + "Choose a model",
    code.claude.com/docs/en/model-config "Set the effort level"). So naming a different
    definition is the ONLY way a per-sub-task effort choice reaches the model. Three ways that
    still comes to nothing, each recorded rather than glossed over:
      * the chosen tier has no effort setting at all (haiku) → `not_applicable`;
      * CLAUDE_CODE_EFFORT_LEVEL is set and outranks every variant file → `env_override`;
      * the policy writer has generated no variant → `advisory`.
    """
    if tier not in LANE_EFFORT_TIERS:
        return None, "not_applicable"
    if os.environ.get(EFFORT_ENV_OVERRIDE):
        return None, "env_override"
    if effort not in LANE_EFFORTS or not agent:
        return None, "advisory"
    name = f"{agent}-effort-{effort}"
    path = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()) / ".claude" / "agents" / f"{name}.md"
    if path.is_file() and EFFORT_VARIANT_MARKER in _read_text(path):
        return name, "enforced"
    return None, "advisory"


def _router_request(answers: dict, th: dict, state: dict, skill: str, protected: bool,
                    shadow: bool = False):
    """The /route inputs this gate sends (or, in shadow, WOULD send): type_hint, the Arth Decisions hints
    that cleared their own act threshold, and the tier names the floors allow.

    In shadow the catalog is read from cache only — fetching it is itself a call to the router,
    and shadow never calls the router. With a cold cache the tier keys stand in, so the row still
    shows the shape that would have gone out; `catalog_unread` marks that the names are
    provisional. In enforce, no catalog means no request at all (None).
    """
    pol_m = state["policy_lane"]["model"]
    ids = _claude_tier_ids()
    names = _router_catalog_names(allow_fetch=not shadow)
    provisional = False
    if shadow and not names:
        names = {t: t for t in LANE_TIERS}       # display only — nothing is sent in shadow
        provisional = True
    floor = LANE_TIERS.index(pol_m) if protected else 0
    # Name each allowed tier the way the ROUTER's catalog knows it — one name per tier, never
    # both an alias and its id (against a router built before the de-dup fix that builds the same
    # candidate twice, which makes the exploration canary re-route the winner and silently stop
    # producing comparative labels). `ids` still gates membership, so a tier this project has
    # repointed at a non-Claude model is never offered. No catalog ⇒ no request: a list the
    # router cannot resolve denies rather than widening, and Arth Decisions' own lane is the better answer.
    llms = [names[t] for t in LANE_TIERS[floor:] if t in ids and t in names]
    if not llms:
        return None
    context, confs = {}, []
    for key, qid, mapping in ROUTER_HINTS:
        if qid not in th:
            continue
        if th[qid]["type"] == "score":
            _s, value, conf = _score(answers, qid)
        else:
            value, conf = _choice(answers, qid)
        if mapping is not None:
            value = mapping.get(value)
        if value in (None, "uncertain") or conf < th[qid]["act"]:
            continue
        context[key] = value
        confs.append(conf)
    context["protected_path"] = protected
    if protected:
        context["risk"] = "high"                         # a floor noul / protected path outranks the rubric level
    context["hint_source"] = ROUTER_HINT_SOURCE
    if confs:
        context["hint_confidence"] = round(min(confs), 4)
    request = {"type_hint": _lane_type_hint(skill, state["agent_key"]), "context": context,
               "llms": llms, "harnesses": ["claude-code"]}
    if provisional:
        request["catalog_unread"] = True   # shadow, cold cache: the names are tier keys, not catalog names
    return request


def _router_route(request: dict, description: str):
    """ONE /route call through the toolkit's router client (arth-router.sh: 2 s, silent on
    any failure). → {model, effort, decision_id} or None."""
    client = _lib_dir() / "arth-router.sh"
    if not client.is_file():
        return None
    env = dict(os.environ, ARTH_ROUTER_HINT_CONTEXT=_canon(request["context"]), ARTH_ROUTER_LLMS=_canon(request["llms"]))
    try:
        proc = subprocess.run(["bash", str(client), "route", request["type_hint"], description],
                              capture_output=True, text=True, timeout=ROUTER_TIMEOUT, check=False, env=env)
    except (OSError, subprocess.SubprocessError):
        return None
    fields = dict(part.split("=", 1) for part in (proc.stdout or "").strip().split() if "=" in part)
    if fields.get("model") not in LANE_TIERS or not fields.get("decision_id"):
        return None
    return {"model": fields["model"], "effort": fields.get("effort", ""), "decision_id": fields["decision_id"]}


def _annotate(decision_ids: list, fields: dict) -> None:
    """Record what the gate did on its rows through the wrapper (decisions-guard §6)."""
    ids = ",".join(x for x in decision_ids if x)
    if ids and fields:
        try:
            _run_decisions(["annotate", ids, _canon(fields)], _timeout())
        except RuntimeError as exc:
            print(f"decisions-state: annotate: {exc}", file=sys.stderr)


def _lane_policy(args):
    """(model, effort) of the static POLICY[agent_key] as the call site passed it.
    effort is `default` when the entry has none (most non-Opus agents)."""
    model = str(getattr(args, "policy_model", None) or "").strip().lower()
    effort = str(getattr(args, "policy_effort", None) or "").strip().lower()
    return model, effort or "default"


def _effort_rank(effort: str) -> int:
    """`default` = no `effort:` in the agent's frontmatter = whatever the SESSION's effort level
    is, which this gate cannot read (it is set by `--effort` / `/effort` / `effortLevel` /
    `CLAUDE_CODE_EFFORT_LEVEL`, none of them visible here). A floor must never silently trade an
    unknown session level for a lower fixed one, so `default` ranks at the top of the explicit
    range. `xhigh` sits above that (and is never changed)."""
    if effort == "xhigh":
        return len(LANE_EFFORTS)
    return LANE_EFFORTS.index(effort) if effort in LANE_EFFORTS else LANE_EFFORTS.index("high")


def _lane_fast_path(args):
    """Token when no ask may run: a pinned reviewer (floor a) or a policy model
    that is not a rankable tier (`inherit`, a full model id). None → ask."""
    agent = str(getattr(args, "agent", None) or "").strip().lower()
    model, _effort = _lane_policy(args)
    if agent in LANE_PINNED_AGENTS or model.startswith("claude-"):
        return "pinned"
    if model not in LANE_TIERS:
        return "policy"
    return None


def build_spawn_lane(args, gate: str):
    text = _read_text(args.task)
    files = _files_arg(args.files, text)
    model, effort = _lane_policy(args)
    state = {
        "sub_task": _clip(text.strip(), TEXT_CHARS),
        "agent_key": str(args.agent or "").strip(),
        "touched_files": files[:LANE_FILES_MAX],
        "parent_goal": _clip(re.sub(r"\s+", " ", args.goal or "").strip(), GOAL_CHARS),
        "policy_lane": {"model": model, "effort": effort},
    }
    state.update(_risk_state(args, files, text))
    old = {
        "model_tier": model,
        "effort": LANE_EFFORTS[min(_effort_rank(effort), len(LANE_EFFORTS) - 1)],
        "requires_migration": "true" if state["migration_files_present"] else "false",
        "touches_auth_or_payment": "true" if state["auth_or_payment_paths_present"] else "false",
    }
    return state, {qid: old.get(qid, "policy") for qid in _load_thresholds(gate)}   # hint-only questions: today nothing decides them


def _parse_item(text: str) -> dict:
    data = None
    try:
        data = json.loads(text) if text.strip().startswith("{") else None
    except ValueError:
        data = None
    if isinstance(data, dict):
        acc = data.get("acceptance_criteria") or data.get("acceptance") or []
        if isinstance(acc, str):
            acc = [x.strip() for x in acc.splitlines() if x.strip()]
        return {"title": str(data.get("title") or ""), "body": _clip(str(data.get("body") or ""), TEXT_CHARS),
                "acceptance_criteria": [str(a) for a in acc][:EDGE_CASES_MAX]}
    lines = text.splitlines()
    title, body_lines, acceptance, in_acc = "", [], [], False
    for ln in lines:
        s = ln.strip()
        if not title and s:
            title = re.sub(r"^(#+\s*|title:\s*)", "", s, flags=re.I).strip()
            continue
        if re.match(r"^#{1,5}\s+.*acceptance", s, re.I) or re.match(r"^\*\*acceptance[^*]*\*\*:?$", s, re.I):
            in_acc = True
            continue
        if in_acc and _HEADING_RE.match(s):
            in_acc = False
        m = re.match(r"^(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)(.+?)\s*$", s)
        if in_acc and m:
            acceptance.append(m.group(1))
            continue
        if not in_acc and re.match(r"^(AC|Acceptance)\s*[:\-]", s, re.I):
            acceptance.append(re.sub(r"^(AC|Acceptance)\s*[:\-]\s*", "", s, flags=re.I))
            continue
        body_lines.append(ln.rstrip())
    return {"title": title, "body": _clip("\n".join(body_lines).strip(), TEXT_CHARS), "acceptance_criteria": acceptance[:EDGE_CASES_MAX]}


def build_autopilot_classify(args, gate: str):
    item = _parse_item(_read_text(args.item))
    plan_text = _read_text(args.plan_tasks)
    files = _files_arg(args.files, plan_text + "\n" + item["body"])
    state = {"item": item, "plan_tasks": _plan_tasks(plan_text), "predicted_files": files}
    state.update(_risk_state(args, files, plan_text))
    old = {qid: "manual" for qid in _load_thresholds(gate)}      # today's band comes from manual scoring
    return state, old


def _mark_traceback(text: str) -> str:
    """≤200 lines; first-party frame lines prefixed `>> `; when trimming, first-
    party frames (and the line after each) are kept preferentially (EC-5)."""
    lines = text.splitlines()
    marked, priority = [], set()
    for i, ln in enumerate(lines):
        if _FRAME_PATH_RE.search(ln) and not _THIRD_PARTY_RE.search(ln):
            marked.append(">> " + ln)
            priority.add(i)
            priority.add(i + 1)
        else:
            marked.append(ln)
    if len(marked) <= TRACEBACK_LINES:
        return "\n".join(marked)
    keep = sorted(i for i in priority if i < len(marked))[:TRACEBACK_LINES]
    room = TRACEBACK_LINES - len(keep)
    chosen = set(keep)
    for i in range(len(marked)):
        if room <= 0:
            break
        if i not in chosen:
            chosen.add(i)
            room -= 1
    out = [marked[i] for i in sorted(chosen)]
    out.append(f"…[{len(marked) - len(out)} traceback lines trimmed]…")
    return "\n".join(out)


def _fix_old_depth(description: str, traceback: str) -> str:
    """Today's Step 1.3 table: smoking gun → lite; risk keywords → full; both → ambiguous (prompt)."""
    smoking = bool(traceback.strip()) and any(ln.startswith(">> ") for ln in traceback.splitlines())
    risky = bool(_FIX_RISK_RE.search(description))
    if smoking and risky:
        return "uncertain"
    if risky:
        return "full"
    if smoking or _FIX_SIMPLE_RE.search(description):
        return "lite"
    return "verified"


def build_fix_depth(args, gate: str):
    description = _clip(_read_text(args.description).strip(), TEXT_CHARS)
    traceback = _mark_traceback(_read_text(args.traceback))
    state = {
        "bug_description": description,
        "traceback": traceback,
        "recent_commits_touching_trace_files": _read_lines(args.commits)[:COMMITS_MAX],
        "matching_incidents": _read_lines(args.incidents)[:INCIDENTS_MAX],
    }
    depth = _fix_old_depth(description, traceback)
    smoking = "true" if depth == "lite" and traceback.strip() else ("true" if depth == "uncertain" else "false")
    old = {"depth": depth, "smoking_gun_traceback_present": smoking}
    return state, old


def build_fix_review(args, gate: str):
    state = {"reviewer_1_output": _read_text(args.review_output)}
    old = {qid: "spawn" for qid in _load_thresholds(gate)}       # today: qa-attacker always spawns
    return state, old


def build_fix_pregate(args, gate: str):
    state = {"diff": _read_text(args.diff)[:REVIEW_DIFF_CHARS], "causation_chain": _clip(_read_text(args.chain).strip(), TEXT_CHARS)}
    old = {qid: "binary_gate" for qid in _load_thresholds(gate)}
    return state, old


def _labels_arg(value) -> list:
    data = _json_arg(value) if value else None
    out = []
    if isinstance(data, list):
        for item in data:
            name = item.get("name") if isinstance(item, dict) else item
            if isinstance(name, str) and name.strip():
                out.append(name.strip())
    elif isinstance(value, str) and value.strip() and not os.path.isfile(value):
        out = [x.strip() for x in value.split(",") if x.strip()]
    return out


def _ordered_hunks(diff_text: str, files: list, budget: int) -> list:
    """[{path, kind, hunk}] source/migration first, tests next, config/docs, lockfiles last; ≤budget chars."""
    kind_of = {f["path"]: f["kind"] for f in files}
    chunks = []
    for order, f in enumerate(_split_diff(diff_text)):
        kind = kind_of.get(f["path"], _classify_kind(f["path"]))
        text = "\n".join(f["header"] + [ln for h in f["hunks"] for ln in h])
        chunks.append((KIND_RANK.get(kind, 0), order, f["path"], kind, text))
    chunks.sort(key=lambda c: (c[0], c[1]))
    out, used, omitted = [], 0, []
    for _rank, _order, path, kind, text in chunks:
        if used + len(text) + 1 > budget:
            if not out:
                text = text[:budget] + "\n…[trimmed]…"
                out.append({"path": path, "kind": kind, "hunk": text})
                used += len(text)
            else:
                omitted.append(path)
            continue
        out.append({"path": path, "kind": kind, "hunk": text})
        used += len(text) + 1
    if omitted:
        out.append({"path": "", "kind": "omitted", "hunk": f"…[{len(omitted)} file(s) omitted: {', '.join(omitted)}]…"})
    return out


def _pr_files(files_value, diff_text: str) -> list:
    counts = _diff_counts(diff_text)
    given = _json_arg(files_value) if files_value else None
    files = []
    if isinstance(given, list) and given:
        for item in given:
            if isinstance(item, str):
                item = {"path": item}
            if not isinstance(item, dict) or not item.get("path"):
                continue
            path = str(item["path"])
            add, dele = counts.get(path, (0, 0))
            files.append({"path": path, "additions": _int(item.get("additions"), add), "deletions": _int(item.get("deletions"), dele),
                          "kind": item.get("kind") if item.get("kind") in KIND_RANK else _classify_kind(path)})
    else:
        for f in _split_diff(diff_text):
            add, dele = counts.get(f["path"], (0, 0))
            files.append({"path": f["path"], "additions": add, "deletions": dele, "kind": _classify_kind(f["path"])})
    return files


def _pr_type_table(title: str, labels: list, commits: list) -> str:
    """Today's /review-pr Step 1 label/title table; `ambiguous` when it fell to the prompt."""
    lowered = {l.lower() for l in labels}
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    if lowered & _LABEL_BUG or _TITLE_BUG_RE.match(title or ""):
        return "bug"
    if (project / ".claude" / ".fix-scope-lock.json").is_file() or (project / ".claude" / ".fix-behavior-contract.md").is_file():
        return "bug"
    if lowered & _LABEL_FEATURE or _TITLE_FEATURE_RE.match(title or ""):
        return "feature"
    if any(".claude/plans/" in c for c in commits):
        return "feature"
    return "ambiguous"


def build_pr_triage(args, gate: str):
    diff_text = _read_text(args.diff)
    files = _pr_files(args.files, diff_text)
    labels = _labels_arg(args.labels)
    commits = _read_lines(args.commits)[:COMMITS_MAX]
    state = {
        "title": (args.title or "").strip(),
        "body": _clip(_read_text(args.body).strip(), BODY_CHARS),
        "labels": labels,
        "commit_messages": commits,
        "files": files,
        "diff_hunks": _ordered_hunks(diff_text, files, REVIEW_DIFF_CHARS),
        "ci": {"status": (args.ci or "unknown").strip().lower()},
    }
    old = {qid: "false" for qid in _load_thresholds(gate)}
    old["pr_type"] = _pr_type_table(state["title"], labels, commits)
    old["review_depth"] = "standard"
    old["blast_radius"] = "sonnet"             # today's tier, the only "score" today's path has
    return state, old


def _test_hunks_from_diff(diff_text: str) -> str:
    parts = []
    for f in _split_diff(diff_text):
        if _classify_kind(f["path"]) == "test":
            parts.append("\n".join(f["header"] + [ln for h in f["hunks"] for ln in h]))
    return "\n\n".join(parts)


def build_pr_bugfix(args, gate: str):
    diff_text = _read_text(args.diff)
    hunks = _read_text(args.test_hunks) if args.test_hunks else _test_hunks_from_diff(diff_text)
    state = {"body": _clip(_read_text(args.body).strip(), BODY_CHARS), "test_hunks": hunks[:REVIEW_DIFF_CHARS], "diff": diff_text[:REVIEW_DIFF_CHARS]}
    old = {qid: "checklist" for qid in _load_thresholds(gate)}
    return state, old


def _keywords(text: str) -> list:
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", text or "")
    out = []
    for w in words:
        w = w.lower()
        if w not in _STOPWORDS and w not in out:
            out.append(w)
    return out


def _task_hunks(task: dict, parsed: list) -> list:
    keys = _keywords(task["task_text"] + " " + task.get("acceptance", ""))
    need = 2 if len(keys) >= 2 else 1
    matches = []
    for f in parsed:
        for hunk in f["hunks"]:
            text = (f["path"] + "\n" + "\n".join(hunk)).lower()
            hits = sum(1 for k in keys if k in text)
            if keys and hits >= need:
                matches.append((-hits, len(matches), f["path"], hunk))
    matches.sort(key=lambda m: (m[0], m[1]))
    return [f"{path}\n" + "\n".join(hunk[:FEATURE_HUNK_LINES]) for _h, _o, path, hunk in matches[:FEATURE_HUNKS_PER_TASK]]


def _new_files(diff_text: str, given) -> list:
    parsed = _split_diff(diff_text)
    paths = []
    data = _json_arg(given) if given else None
    if isinstance(data, list) and data:
        paths = [str(x.get("path") if isinstance(x, dict) else x) for x in data if x]
    else:
        for f in parsed:
            if any(ln.startswith("--- /dev/null") or ln.startswith("new file mode") for ln in f["header"]):
                paths.append(f["path"])
    test_paths = [f["path"] for f in parsed if _classify_kind(f["path"]) == "test"]
    out = []
    for path in paths:
        if _classify_kind(path) == "test":
            continue
        head = ""
        for f in parsed:
            if f["path"] == path:
                post = [ln[1:] for h in f["hunks"] for ln in h[1:] if ln[:1] in ("+", " ")]
                head = "\n".join(post[:FILE_HEAD_LINES])
                break
        stem = re.sub(r"\.[^.]+$", "", path.rsplit("/", 1)[-1]).lower()
        cands = [t for t in test_paths if stem and stem in t.rsplit("/", 1)[-1].lower()]
        out.append({"path": path, "file_head": head, "candidate_tests": cands})
    return out


def build_pr_feature(args, gate: str):
    diff_text = _read_text(args.diff)
    parsed = _split_diff(diff_text)
    tasks = []
    for t in _plan_task_blocks(_read_text(args.plan)):
        t["matching_hunks"] = _task_hunks(t, parsed)
        tasks.append(t)
    state = {"plan_tasks": tasks, "diff": diff_text[:REVIEW_DIFF_CHARS], "new_files": _new_files(diff_text, args.new_files)}
    old = {qid: "checklist" for qid in _load_thresholds(gate)}
    return state, old


def _norm_severity(label) -> str:
    s = str(label or "").strip().lower()
    return SEVERITY_ALIASES.get(s, s)


def _findings_arg(value) -> list:
    data = _json_arg(value) if value else None
    if isinstance(data, dict):
        data = data.get("findings") or data.get("other_findings") or []
    if not isinstance(data, list):
        return []
    out = []
    for i, f in enumerate(data):
        if not isinstance(f, dict):
            f = {"risk": str(f)}
        out.append({
            "id": str(f.get("id") or f"F{i + 1}"),
            "severity_claimed": _norm_severity(f.get("severity") or f.get("severity_claimed")),
            "axis": str(f.get("axis") or f.get("category") or ""),
            "file": str(f.get("file") or f.get("path") or ""),
            "line": _int(f.get("line"), 0),
            "risk": _clip(str(f.get("risk") or f.get("description") or f.get("title") or f.get("text") or ""), 1500),
            "fix": _clip(str(f.get("fix") or f.get("remediation") or f.get("suggestion") or ""), 1000),
            "ext_rule": str(f.get("ext_rule") or f.get("rule") or ""),
        })
    return out


def _hunk_context(diff_text: str, path: str, line: int) -> str:
    if not path:
        return ""
    for f in _split_diff(diff_text):
        if not (f["path"] == path or f["path"].endswith("/" + path) or path.endswith("/" + f["path"])):
            continue
        for hunk in f["hunks"]:
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", hunk[0])
            if not m or not line:
                continue
            start, count = int(m.group(1)), int(m.group(2) or 1)
            if start <= line < start + count + 1:
                post_no, idx = start, None
                for i, ln in enumerate(hunk[1:], 1):
                    if ln[:1] in ("+", " "):
                        if post_no == line:
                            idx = i
                            break
                        post_no += 1
                idx = idx or 1
                lo, hi = max(1, idx - FINDING_CONTEXT_LINES), idx + FINDING_CONTEXT_LINES
                return "\n".join([hunk[0]] + hunk[lo:hi])
        if f["hunks"]:
            return "\n".join(f["hunks"][0][:2 * FINDING_CONTEXT_LINES])
    return ""


def build_pr_findings(args, gate: str):
    findings = _findings_arg(args.findings)
    if len(findings) > FINDINGS_MAX:
        raise RuntimeError(f"pr_findings: {len(findings)} findings exceed the cap of {FINDINGS_MAX}")
    index = _int(args.index, -1)
    if index < 0 or index >= len(findings):
        raise RuntimeError(f"pr_findings: --index {args.index} out of range (0..{len(findings) - 1})")
    finding = findings[index]
    others = [{"id": f["id"], "file": f["file"], "line": f["line"], "risk": f["risk"]} for i, f in enumerate(findings) if i != index]
    state = {"finding": finding, "hunk_context": _hunk_context(_read_text(args.diff), finding["file"], finding["line"]), "other_findings": others}
    old = {"severity": finding["severity_claimed"] or "none", "is_specific_and_actionable": "true",
           "duplicate_of_finding_k": "false", "pre_existing_not_introduced_by_diff": "false"}
    return state, old


def _closest_finding(state: dict) -> str:
    cand = _norm_text(state["finding"]["risk"])
    best, best_id = -1.0, ""
    for o in state["other_findings"]:
        ratio = difflib.SequenceMatcher(None, cand, _norm_text(o["risk"])).ratio()
        if ratio > best:
            best, best_id = ratio, o["id"]
    return best_id


def _rules_arg(value) -> list:
    data = _json_arg(value) if value else None
    if isinstance(data, dict):
        data = data.get("rules") or []
    if not isinstance(data, list):
        return []
    out = []
    for i, r in enumerate(data):
        if not isinstance(r, dict):
            continue
        globs = r.get("applies_to_globs") or r.get("globs") or []
        if isinstance(globs, str):
            globs = [g.strip() for g in globs.split(",") if g.strip()]
        out.append({
            "rule_id": str(r.get("rule_id") or r.get("id") or f"RULE-{i + 1}"),
            "pack_id": str(r.get("pack_id") or ""),
            "rule_text": _clip(str(r.get("rule_text") or r.get("text") or r.get("rule") or ""), TEXT_CHARS),
            "remediation": _clip(str(r.get("remediation") or r.get("verification") or ""), BODY_CHARS),
            "applies_to_globs": [str(g) for g in globs if isinstance(g, str)],
        })
    return out


def _glob_match(path: str, globs: list) -> bool:
    import fnmatch
    if not globs:
        return True
    name = path.rsplit("/", 1)[-1]
    for g in globs:
        pat = g[3:] if g.startswith("**/") else g
        if fnmatch.fnmatch(path, g) or fnmatch.fnmatch(path, pat) or fnmatch.fnmatch(name, pat):
            return True
    return False


def build_ext_rules(args, gate: str):
    rules = _rules_arg(args.rules)
    if len(rules) > EXT_RULES_MAX:
        raise RuntimeError(f"ext_rules: {len(rules)} rules exceed the cap of {EXT_RULES_MAX}")
    index = _int(args.index, -1)
    if index < 0 or index >= len(rules):
        raise RuntimeError(f"ext_rules: --index {args.index} out of range (0..{len(rules) - 1})")
    rule = rules[index]
    hunks = []
    for f in _split_diff(_read_text(args.diff)):
        if not _glob_match(f["path"], rule["applies_to_globs"]):
            continue
        for hunk in f["hunks"]:
            hunks.append(f"{f['path']}\n" + "\n".join(hunk[:EXT_HUNK_LINES]))
            if len(hunks) >= EXT_HUNKS_MAX:
                break
        if len(hunks) >= EXT_HUNKS_MAX:
            break
    state = {"rule_id": rule["rule_id"], "rule_text": rule["rule_text"], "remediation": rule["remediation"],
             "applies_to_globs": rule["applies_to_globs"], "matching_hunks": hunks}
    old = {qid: "reviewer" for qid in _load_thresholds(gate)}     # today: code-reviewer Section 0 judges alone
    return state, old


def _incident_table(text: str):
    severity = next((label for label, words in INCIDENT_SEVERITY if any(_keyword_hit(text, w) for w in words)), "uncertain")
    itype = next((label for label, words in INCIDENT_TYPE if any(_keyword_hit(text, w) for w in words)), "uncertain")
    return severity, itype


def build_incident_classify(args, gate: str):
    description = _clip(_read_text(args.description).strip(), TEXT_CHARS)
    state = {"description": description, "error_output": _tail_lines(_read_text(args.error), TRIAGE_TAIL_LINES),
             "environment": (args.env or "").strip()}
    severity, itype = _incident_table(description)
    old = {"severity": severity, "type": itype}
    return state, old


def build_incident_consistency(args, gate: str):
    state = {"evidence": _clip(_read_text(args.evidence).strip(), 3 * TEXT_CHARS),
             "routed": {"severity": (args.severity or "").strip().lower(), "type": (args.type or "").strip().lower()}}
    old = {qid: "challenge" for qid in _load_thresholds(gate)}    # today: Phase 3b always runs per its table
    return state, old


def build_comment_size(args, gate: str):
    role = (args.author or "").strip().lower()
    if role not in ("human", "bot", "self"):
        raise RuntimeError("comment_size: --author must be human|bot|self")
    state = {"comment": _clip(_read_text(args.comment).strip(), TEXT_CHARS), "anchored_hunk": _read_text(args.hunk)[:REVIEW_DIFF_CHARS],
             "author_role": role}
    old = {qid: "steward_rules" for qid in _load_thresholds(gate)}   # today's harness has no sizing step
    return state, old


REGISTER_OPTIONS = ("open", "pro", "internal")
REGISTER_DESC_CHARS = 500
REGISTER_EXCERPT_CHARS = 2000
REGISTER_WHY_CHARS = 90


def _register_item_text(item: str) -> str:
    """The SKILL.md (skill dir) or the agent .md that /register is classifying."""
    path = Path(item or "")
    if path.is_dir():
        path = path / "SKILL.md"
    return _read_text(str(path)) if path.is_file() else ""


def _register_description(text: str) -> str:
    m = re.search(r"^description:\s*(.+)$", text, re.M)
    return m.group(1).strip().strip("\"'") if m else ""


REGISTER_FENCE_OPEN = "<<<ITEM_CONTENT"
REGISTER_FENCE_CLOSE = "ITEM_CONTENT>>>"
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")      # everything but \t and \n


def _register_untrusted(text: str) -> str:
    """Item text is untrusted DATA for the model: strip control characters, neutralise the fence markers
    so the content cannot close its own fence, and wrap it in the fence."""
    text = _CONTROL_CHARS.sub("", text or "")
    text = text.replace(REGISTER_FENCE_OPEN, "[fence marker removed]").replace(REGISTER_FENCE_CLOSE, "[fence marker removed]")
    return f"{REGISTER_FENCE_OPEN}\n{text}\n{REGISTER_FENCE_CLOSE}"


def build_register_visibility(args, gate: str):
    text = _register_item_text(args.item)
    refs = [x.strip() for x in str(args.references_pro or "").split(",") if x.strip()]
    item_type = (args.item_type or ("agent" if str(args.item or "").startswith("agents/") else "skill")).strip().lower()
    state = {
        "item_path": str(args.item or ""),
        "item_type": item_type,
        "item_description": _register_untrusted(_register_description(text)[:REGISTER_DESC_CHARS]),
        "item_excerpt": _register_untrusted(text[:REGISTER_EXCERPT_CHARS]),
        "references_pro": refs,
        "candidate_bundle": args.candidate_bundle or None,
    }
    old = {qid: "open" for qid in _load_thresholds(gate)}        # today's /register default is [1] Open
    return state, old


def _register_recommend(answers: dict, th: dict, state: dict) -> dict:
    """{recommend, why} for the display whenever the pick is a real option (any p); {} for uncertain.
    Whether the Default marker moves is the decision token's job (enforce, p >= act), not this line's."""
    choice, conf = _choice(answers, "register_visibility")
    if choice not in REGISTER_OPTIONS:
        return {}
    refs = state.get("references_pro") or []
    why = "pro references: " + (", ".join(refs) if refs else "none")      # neutral: states a fact, not a verdict
    return {"recommend": f"{choice} {_fmt_conf(conf)}", "why": why[:REGISTER_WHY_CHARS]}


BUILDERS = {
    "verifier_qa": build_verifier, "verifier_pr": build_verifier, "pbt": build_pbt,
    "review_depth": build_review_depth, "triage": build_triage, "strategy": build_strategy,
    "a2": build_a2, "kb_dedupe": build_kb_dedupe,
    "implement_mode": build_implement_mode, "implement_delegation": build_implement_delegation,
    "autopilot_classify": build_autopilot_classify,
    "fix_depth": build_fix_depth, "fix_review": build_fix_review, "fix_pregate": build_fix_pregate,
    "pr_triage": build_pr_triage, "pr_bugfix": build_pr_bugfix, "pr_feature": build_pr_feature,
    "pr_findings": build_pr_findings, "ext_rules": build_ext_rules,
    "incident_classify": build_incident_classify, "incident_consistency": build_incident_consistency,
    "comment_size": build_comment_size, "spawn_lane": build_spawn_lane,
    "register_visibility": build_register_visibility,
}


# ---------------------------------------------------------------------------
# band logic — thresholds come only from the question file
# ---------------------------------------------------------------------------

def _noul(answers: dict, qid: str) -> float:
    value = (answers.get(qid) or {}).get("noul")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise RuntimeError(f"{qid}: noul missing")
    return float(value)


def _choice(answers: dict, qid: str):
    ans = answers.get(qid) or {}
    choice, conf = ans.get("choice"), ans.get("confidence")
    if not isinstance(choice, str) or not isinstance(conf, (int, float)) or isinstance(conf, bool):
        raise RuntimeError(f"{qid}: choice or confidence missing")
    return choice, float(conf)


def decide(gate: str, answers: dict, th: dict, state: dict, extra: dict = None) -> str:
    if gate not in PHASE1_GATES:
        return decide_phase2(gate, answers, th, state, extra if extra is not None else {})
    if gate in ("verifier_qa", "verifier_pr"):
        gaps = [qid for qid in th if _noul(answers, qid) <= th[qid]["flag"]]
        if gaps:
            return "gaps:" + ",".join(gaps)
        if all(_noul(answers, qid) >= th[qid]["act"] for qid in th):
            return "pass"
        return "spawn"
    if gate == "pbt":
        hints = [qid for qid in th if _noul(answers, qid) >= th[qid]["act"]]
        if hints:
            return "spawn:" + ",".join(hints)
        if all(_noul(answers, qid) <= th[qid]["flag"] for qid in th):
            return "skip"
        return "spawn"
    if gate == "review_depth":
        choice, conf = _choice(answers, "review_depth")
        blocker = _noul(answers, "merge_blocker_likely")
        if choice == "skim" and conf >= th["review_depth"]["act"] and blocker <= th["merge_blocker_likely"]["flag"]:
            return "haiku"
        return "sonnet"
    if gate == "triage":
        choice, conf = _choice(answers, "cause")
        if choice != "uncertain" and conf >= th["cause"]["act"]:
            return f"{choice} {conf:.2f}"
        return "uncertain"
    if gate == "strategy":
        choice, conf = _choice(answers, "surface")
        rule = _noul(answers, "touches_business_rule")
        if choice == "uncertain" or conf < th["surface"]["flag"]:
            token = "table"
        elif conf >= th["surface"]["act"]:
            token = f"{choice} {conf:.2f}"
        else:
            token = f"{choice} {conf:.2f} advisory"
        if rule >= th["touches_business_rule"]["act"]:
            token += " domain"
        return token
    if gate == "a2":
        return "escalate" if _noul(answers, "gap_is_domain_logic") >= th["gap_is_domain_logic"]["act"] else "no"
    if gate == "kb_dedupe":
        if _noul(answers, "is_duplicate_of_existing") >= th["is_duplicate_of_existing"]["act"] and state.get("existing"):
            return "duplicate:" + _closest_existing(state)
        return "append"
    raise RuntimeError(f"unknown gate {gate}")


PHASE1_GATES = ("verifier_qa", "verifier_pr", "pbt", "review_depth", "triage", "strategy", "a2", "kb_dedupe")


def _score(answers: dict, qid: str):
    """(score, level, confidence) for a Score answer. A Score question's
    `thresholds.act` is a CONFIDENCE floor (decisions-guard §11); the band sums use
    the level's index (0–3), never the raw score."""
    ans = answers.get(qid) or {}
    score, level, conf = ans.get("score"), ans.get("level"), ans.get("confidence")
    if not isinstance(score, (int, float)) or isinstance(score, bool) or not isinstance(level, str) \
            or not isinstance(conf, (int, float)) or isinstance(conf, bool):
        raise RuntimeError(f"{qid}: score, level or confidence missing")
    return float(score), level, float(conf)


def _level_index(th: dict, qid: str, level: str) -> int:
    levels = th[qid]["criteria"]
    if level not in levels:
        raise RuntimeError(f"{qid}: level {level!r} not in criteria")
    return levels.index(level)


RISK_SCORES = ("blast_radius", "reversibility", "confidence", "domain_sensitivity")


def _risk_sum(answers: dict, th: dict):
    """Sum of the four shared Score levels (0–12), or None when any dimension's
    confidence is below its act floor (Decision b: never band on low confidence)."""
    total = 0
    for qid in RISK_SCORES:
        _s, level, conf = _score(answers, qid)
        if conf < th[qid]["act"]:
            return None
        total += _level_index(th, qid, level)
    return total


def _fmt_conf(value: float) -> str:
    return f"{value:.2f}"


def _pending_path() -> Path:
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    return project / ".claude" / PENDING_OUTCOMES


def _pending_append(pr: int, gate: str, ids: dict) -> None:
    import datetime
    path = _pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {"pr": pr, "gate": gate, "ids": ids, "ts": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


PENDING_NAMES = (".decisions-pending-outcomes.jsonl", ".jev-pending-outcomes.jsonl")  # legacy alias


def _pending_lines(path: Path) -> list:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def _pending_row(line: str):
    if not line.strip():
        return None
    try:
        row = json.loads(line)
    except ValueError:
        return None
    return row if isinstance(row, dict) else None


def _pending_match(row, pr: int, gate: str) -> bool:
    return isinstance(row, dict) and _int(row.get("pr"), -1) == pr and row.get("gate") == gate \
        and isinstance(row.get("ids"), dict) and bool(row["ids"])


def _pending_take(pr: int, gate: str):
    """Read and remove the pending line for (pr, gate); returns its ids or None.
    The canonical ledger is searched first and rewritten in place. A line found
    only in the legacy ledger (the name _pending_path() does not return) is
    never rewritten there: a {"resolved": <sha256 of the row>} record in the
    canonical ledger retires it, the rule hooks/lib/decisions-routing.py uses."""
    import hashlib
    path = _pending_path()
    lines = _pending_lines(path)
    found, keep = None, []
    for line in lines:
        row = _pending_row(line)
        if found is None and _pending_match(row, pr, gate):
            found = row["ids"]
            continue
        keep.append(line)
    if found is not None:
        path.write_text("".join(x + "\n" for x in keep), encoding="utf-8")
        return found
    done = {r.get("resolved") for r in (_pending_row(l) for l in lines) if isinstance(r, dict) and "resolved" in r}
    for legacy in (path.with_name(n) for n in PENDING_NAMES if n != path.name):
        for line in _pending_lines(legacy):
            row = _pending_row(line)
            if not _pending_match(row, pr, gate):
                continue
            key = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            if key in done:
                continue
            import datetime
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"resolved": key, "ts": datetime.datetime.now(datetime.timezone.utc)
                                     .strftime("%Y-%m-%dT%H:%M:%SZ")}, sort_keys=True) + "\n")
            return row["ids"]
    return None


def _decide_spawn_lane(answers: dict, th: dict, state: dict, extra: dict, shadow: bool) -> str:
    """Three-rung ladder: router → decisions → policy. `extra` carries `rung`, the caller's
    `_skill` / `_ids`, and receives the row annotation in `_annotation`."""
    pol_m, pol_e = state["policy_lane"]["model"], state["policy_lane"]["effort"]
    tier, tier_conf = _choice(answers, "model_tier")
    effort, effort_conf = _choice(answers, "effort")
    decisions_m = tier if tier in LANE_TIERS and tier_conf >= th["model_tier"]["act"] else pol_m
    decisions_e = effort if effort in LANE_EFFORTS and effort_conf >= th["effort"]["act"] else pol_e
    protected = _lane_protected(answers, th, state)
    # Rung 2 (decisions): Arth Decisions' own judgment, already floored — the fallback when the router is silent.
    new_m, new_e, floored = _lane_floor(decisions_m, decisions_e, pol_m, pol_e, protected)
    note = {"lane_rung": "decisions" if _lane_direction(new_m, new_e, pol_m, pol_e) != "same" else "policy"}
    routed = None
    # Rung 1 (router): consulted on EVERY enforce spawn, not only when Arth Decisions moved the lane. Arth Decisions
    # JUDGES the sub-task; the router DECIDES from that judgment plus pace, credits, governance
    # and the org's past outcome labels — so it may move a lane Arth Decisions was content to leave alone.
    if os.environ.get("ARTH_ROUTER_URL"):
        request = _router_request(answers, th, state, extra.get("_skill", ""), protected, shadow)
        description = _redact_text(state["sub_task"]) if request else None
        if request is None or description is None:
            note["router_status"] = "skipped:no_catalog_tiers" if request is None else "skipped:redactor_unavailable"
        else:
            note["router_request"] = request            # hints + ids only — never the sub-task text
            if shadow:
                note["router_status"] = "shadow:not_sent"
            else:
                routed = _router_route(request, _clip(description, ROUTER_DESC_CHARS))
                note["router_status"] = "answered" if routed else "no_answer"
    if routed:
        r_e = routed["effort"] if routed["effort"] in ROUTER_EFFORTS else new_e
        note.update({"router_decision_id": routed["decision_id"], "router_model": routed["model"], "router_effort": routed["effort"]})
        new_m, new_e, floored = _lane_floor(routed["model"], r_e, pol_m, pol_e, protected)
        note["lane_rung"] = "router"                      # the router may raise, never lower past a floor
        extra["router"] = routed["decision_id"]
    acted = _lane_direction(new_m, new_e, pol_m, pol_e) != "same"
    if shadow:
        note["lane_rung"] = "policy"                     # shadow spawns on POLICY whatever the ladder said
        extra["_annotation"] = note
        return "policy" + (" floor" if floored else "")
    note.update({"lane_model": new_m if acted else pol_m, "lane_effort": new_e if acted else pol_e})
    extra["rung"] = note["lane_rung"]
    if acted:
        # Floor (d): a chosen effort is only REAL when a generated `<agent>-effort-<level>`
        # definition carries it on a tier whose model HAS an effort setting. Every other case is
        # recorded as what it is and excluded from effort calibration (§11).
        variant, status = _effort_variant_agent(state["agent_key"], new_e, new_m)
        if variant:
            note["lane_agent"] = variant
            extra["agent"] = variant     # the definition to spawn; absent ⇒ spawn the plain agent
        note["effort_status"] = status
    extra["_annotation"] = note
    if not acted:
        return "policy" + (" floor" if floored else "")
    return f"{new_m} {new_e} {_lane_direction(new_m, new_e, pol_m, pol_e)}" + (" floor" if floored else "")


def decide_phase2(gate: str, answers: dict, th: dict, state: dict, extra: dict) -> str:
    if gate == "implement_mode":
        total = _risk_sum(answers, th)
        if total is None:
            return "auto"                                   # today's TASK_COUNT/FILE_COUNT/RISK_FLAGS table
        nouls = [q for q in th if th[q]["type"] == "noul"]
        if total <= 5 and all(_noul(answers, q) < th[q]["act"] for q in nouls):
            return f"guarded {total}"
        return f"strict {total}"
    if gate == "implement_delegation":
        choice, conf = _choice(answers, "delegation")
        if choice in ("inline", "single", "team") and conf >= th["delegation"]["act"]:
            return f"{choice} {_fmt_conf(conf)}"
        return "auto"                                       # today's Agent Selection table
    if gate == "spawn_lane":
        return _decide_spawn_lane(answers, th, state, extra, shadow=False)
    if gate == "autopilot_classify":
        total = _risk_sum(answers, th)
        if total is None:
            return "manual"                                 # today's manual 0–3 scoring
        band = "proceed" if total <= 5 else "notice" if total <= 8 else "ask" if total <= 10 else "refuse"
        return f"{band} {total}"
    if gate == "fix_depth":
        choice, conf = _choice(answers, "depth")
        smoking = _noul(answers, "smoking_gun_traceback_present")
        if choice == "lite":
            if conf >= th["depth"]["act"] and smoking >= th["smoking_gun_traceback_present"]["act"]:
                return f"lite {_fmt_conf(conf)}"
            return "auto"
        if choice in ("hotfix", "verified", "full") and conf >= th["depth"]["act"]:
            return f"{choice} {_fmt_conf(conf)}"
        return "auto"
    if gate == "register_visibility":
        choice, conf = _choice(answers, "register_visibility")      # the marker moves only on `<option> <p>` (p >= act)
        return f"{choice} {_fmt_conf(conf)}" if choice in REGISTER_OPTIONS and conf >= th["register_visibility"]["act"] else "default"
    if gate == "fix_review":
        return "spawn_attacker" if _noul(answers, "first_review_found_blocking_issue") >= th["first_review_found_blocking_issue"]["act"] else "skip_attacker"
    if gate == "fix_pregate":
        p = _noul(answers, "diff_modifies_code_upstream_of_symptom")
        t = th["diff_modifies_code_upstream_of_symptom"]
        if p >= t["act"]:
            return f"upstream {_fmt_conf(p)}"
        if p <= t["flag"]:
            return f"symptom_only {_fmt_conf(p)}"
        return "uncertain"
    if gate == "pr_triage":
        pr_type, tconf = _choice(answers, "pr_type")
        depth, dconf = _choice(answers, "review_depth")
        if pr_type == "uncertain" or tconf <= th["pr_type"]["flag"]:
            return "ask"                                    # today's AskUserQuestion fallback
        if depth == "uncertain" or dconf < th["review_depth"]["act"]:
            depth = "standard"                              # never downgrade on low confidence (US-6)
        head = pr_type if tconf >= th["pr_type"]["act"] else "table"
        token = f"{head} {depth} {_fmt_conf(tconf)}"
        for qid, word in (("touches_domain_logic", "domain"), ("touches_auth_or_security", "auth"),
                          ("requires_migration", "migration"), ("merge_blocker_likely", "blocker")):
            if _noul(answers, qid) >= th[qid]["act"]:
                token += " " + word
        return token
    if gate == "pr_bugfix":
        missing = [q for q in th if q != "changes_response_shape" and _noul(answers, q) <= th[q]["flag"]]
        token = "missing:" + ",".join(missing) if missing else "ok"
        if _noul(answers, "changes_response_shape") >= th["changes_response_shape"]["act"]:
            token += " response_shape"
        return token
    if gate == "pr_feature":
        token = "ok"
        if _noul(answers, "task_implemented_in_diff") <= th["task_implemented_in_diff"]["flag"]:
            gaps = [t["id"] for t in state["plan_tasks"] if not t["matching_hunks"]] or [t["id"] for t in state["plan_tasks"]]
            token = "gaps:" + ",".join(gaps) if gaps else "ok"
        if state["new_files"] and _noul(answers, "has_corresponding_test") <= th["has_corresponding_test"]["flag"]:
            token += " untested"
        _s, level, conf = _score(answers, "unnecessary_complexity")
        if conf >= th["unnecessary_complexity"]["act"] and _level_index(th, "unnecessary_complexity", level) > 0:
            token += f" complexity {level}"
        return token
    if gate == "pr_findings":
        _s, level, conf = _score(answers, "severity")
        claimed = state["finding"]["severity_claimed"]
        token = "agree"
        if conf >= th["severity"]["act"] and claimed in th["severity"]["criteria"] and level != claimed:
            token = f"disagree:{level}"
        if _noul(answers, "duplicate_of_finding_k") >= th["duplicate_of_finding_k"]["act"] and state["other_findings"]:
            token += " duplicate:" + _closest_finding(state)
        if _noul(answers, "pre_existing_not_introduced_by_diff") >= th["pre_existing_not_introduced_by_diff"]["act"]:
            token += " pre_existing"
        if _noul(answers, "is_specific_and_actionable") <= th["is_specific_and_actionable"]["flag"]:
            token += " vague"
        return token
    if gate == "ext_rules":
        applies = _noul(answers, "rule_applicable_to_this_diff")
        violates = _noul(answers, "diff_violates_rule")
        if applies <= th["rule_applicable_to_this_diff"]["flag"]:
            return "na"
        if violates >= th["diff_violates_rule"]["act"]:
            return f"applies violates {_fmt_conf(violates)}"
        return "applies ok"
    if gate == "incident_classify":
        severity, sconf = _choice(answers, "severity")
        itype, tconf = _choice(answers, "type")
        if severity == "uncertain" or itype == "uncertain" or sconf < th["severity"]["act"] or tconf < th["type"]["act"]:
            return "table"                                  # today's keyword tables
        return f"{severity} {itype} {_fmt_conf(min(sconf, tconf))}"
    if gate == "incident_consistency":
        p = _noul(answers, "routing_consistent_with_evidence")
        return f"consistent {_fmt_conf(p)}" if p >= th["routing_consistent_with_evidence"]["act"] else "challenge"
    if gate == "comment_size":
        choice, conf = _choice(answers, "ask")
        if state.get("author_role") == "self" or (choice == "echo_of_own_comment" and conf >= th["ask"]["flag"]):
            return "echo"                                   # never escalated, whatever the confidence (EC-19)
        if choice == "uncertain" or conf < th["ask"]["act"]:
            return "uncertain"
        return "echo" if choice == "echo_of_own_comment" else choice
    raise RuntimeError(f"unknown gate {gate}")


# ---------------------------------------------------------------------------
# wrapper calls
# ---------------------------------------------------------------------------

def _run_decisions(argv: list, timeout: float):
    decisions = _decisions_sh()
    if not decisions.is_file():
        raise RuntimeError("decisions.sh missing")
    try:
        proc = subprocess.run(["bash", str(decisions)] + argv, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"decisions.sh: {type(exc).__name__}") from None
    err = (proc.stderr or "").strip().splitlines()
    if err:
        print(err[-1], file=sys.stderr)
    return proc.returncode, proc.stdout or ""


def _timeout() -> float:
    context = _env_alias("ARTH_DECISIONS_CONTEXT", "JEV_CONTEXT")  # legacy alias
    return SUBPROCESS_TIMEOUT_HOOK if context.lower() == "hook" else SUBPROCESS_TIMEOUT_SKILL


def _wrapper_mode(argv: list) -> str:
    rc, out = _run_decisions(argv, _timeout())
    wrapper = out.strip().splitlines()[-1].strip().lower() if out.strip() else ""
    if rc != 0 or wrapper not in ("off", "shadow", "enforce"):
        raise RuntimeError("mode resolution failed")
    return wrapper


def _effective_mode(gate: str, skill_mode: str) -> str:
    wrapper = _wrapper_mode(["mode", "--gate", gate])
    if wrapper != "off" or skill_mode == "auto":
        return wrapper
    # The ladder below the flag resolved off: re-resolve WITH the skill's flag so
    # the wrapper's own caps (lock demotion, local ≤ shadow) apply to it. `off`
    # here means no ask at all.
    return _wrapper_mode(["mode", "--gate", gate, "--decisions", skill_mode])


def _ask(gate: str, state: dict, old: dict, mode: str, skill: str, step: str) -> dict:
    qfile = _question_file(gate)
    if not qfile.is_file():
        raise RuntimeError(f"question file missing: {qfile}")
    fd, tmp = tempfile.mkstemp(prefix="decisions-state-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_canon(state))
        argv = ["ask", tmp, str(qfile), "--gate", gate, "--skill", skill, "--step", step,
                "--old-decision", _canon(old), "--decisions", mode]
        rc, out = _run_decisions(argv, _timeout())
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    if rc != 0 or not out.strip():
        raise RuntimeError("ask failed")
    try:
        data = json.loads(out)
    except ValueError:
        raise RuntimeError("ask returned malformed JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict) or not isinstance(data.get("decision_ids"), dict):
        raise RuntimeError("ask returned an unexpected shape")
    return data


def _emit(decision: str, ids: dict, extra: dict = None) -> int:
    sys.stdout.write(f"decision={decision}\n")
    sys.stdout.write(f"ids={_canon(ids)}\n")
    for key, value in (extra or {}).items():
        if not key.startswith("_"):              # `_…` keys are internal to a gate, never printed
            sys.stdout.write(f"{key}={value}\n")     # pbt --index adds `function=<name>`
    sys.stdout.flush()
    return 0


# ---------------------------------------------------------------------------
# gate command
# ---------------------------------------------------------------------------

def run_gate(args) -> int:
    gate = args.gate
    skill_mode = (args.mode or "off").strip().lower()
    # `auto` (hooks with no explicit mode): the wrapper's ladder alone decides,
    # with no skill flag that could upgrade a ladder resolved off.
    if skill_mode not in ("shadow", "enforce", "auto"):
        return _emit("off", {})
    if gate == "pbt" and args.count:
        # --count is a pure local computation: no wrapper call, no row.
        n = len(_diff_functions(_read_text(args.diff)))
        sys.stdout.write(f"{n}\n")
        return 0
    if gate == "pr_findings" and args.count:
        sys.stdout.write(f"{len(_findings_arg(args.findings))}\n")
        return 0
    if gate == "ext_rules" and args.count:
        sys.stdout.write(f"{len(_rules_arg(args.rules))}\n")
        return 0
    for name in ("test_command", "title", "env", "goal"):
        value = getattr(args, name, None)
        if isinstance(value, str) and CREDENTIAL_ARG.search(value):
            setattr(args, name, CREDENTIAL_ARG.sub(r"\1=[REDACTED]", value))
    extra = {"rung": "policy"} if gate == "spawn_lane" else {}
    try:
        th = _load_thresholds(gate)
        state, old = BUILDERS[gate](args, gate)
        if gate == "pbt":
            extra["function"] = state["name"]
        elif gate == "pr_findings":
            extra["finding"] = state["finding"]["id"]
        elif gate == "ext_rules":
            extra["rule"] = state["rule_id"]
        debug = _env_alias("ARTH_DECISIONS_STATE_DEBUG_OUT", "JEV_STATE_DEBUG_OUT") or None  # legacy alias
        if debug:
            Path(debug).write_text(_canon(state), encoding="utf-8")
        if gate == "kb_dedupe" and not state["existing"]:
            return _emit("append", {})          # local fast path: nothing to be a duplicate of
        fast = _lane_fast_path(args) if gate == "spawn_lane" else None
        if fast:
            return _emit(fast, {}, extra)       # pinned reviewer / unrankable policy model: no ask
        mode = _effective_mode(gate, skill_mode)
        if mode == "off":
            return _emit("off", {}, extra)
        skill = args.skill or DEFAULT_SKILL.get(gate, "qa")
        step = args.step or ""
        data = _ask(gate, state, old, mode, skill, step)
        if data.get("mode") != "enforce":
            mode = "shadow"                     # the row says shadow (e.g. local cap): never act on it
        ids = {qid: str(did) for qid, did in data["decision_ids"].items()}
        if gate == "pr_triage" and getattr(args, "pr", None) is not None and ids:
            try:
                _pending_append(_int(args.pr, 0), gate, ids)          # consumed by `outcome pr_triage --pr N`
            except OSError as exc:
                print(f"decisions-state: pending-outcomes write failed: {exc}", file=sys.stderr)
        if gate == "autopilot_classify":
            overrides = {q: bool(_noul(data["answers"], q) >= th[q]["act"]) for q in th if th[q]["type"] == "noul"}
            extra["overrides"] = _canon(overrides)
        if gate == "spawn_lane":
            extra["_skill"] = skill
            token = _decide_spawn_lane(data["answers"], th, state, extra, shadow=(mode == "shadow"))
            _annotate([ids.get("model_tier"), ids.get("effort")], extra.pop("_annotation", {}))
            extra.pop("_skill", None)
            return _emit("shadow" if mode == "shadow" else token, ids, extra)
        if gate == "register_visibility":
            extra.update(_register_recommend(data["answers"], th, state))
        if mode == "shadow":
            return _emit("shadow", ids, extra)
        return _emit(decide(gate, data["answers"], th, state, extra), ids, extra)
    except Exception as exc:  # noqa: BLE001 — never raise to the caller
        print(f"decisions-state: {exc}", file=sys.stderr)
        return _emit("fallback", {}, extra)


# ---------------------------------------------------------------------------
# outcome command
# ---------------------------------------------------------------------------

VERIFIER_GAP_ALIASES = {
    "unit_tests_executed": ("unit_tests_executed", "unit tests executed", "unit test", "tests were not run",
                            "no tests ran", "tests not executed", "test suite was not run", "did not run tests"),
    "lint_ran_on_full_dir": ("lint_ran_on_full_dir", "lint ran on full dir", "lint"),
    "every_worker_emitted_result_line": ("every_worker_emitted_result_line", "every worker emitted result line",
                                         "result line", "result: line", "no result line"),
    "verdict_matches_result_lines": ("verdict_matches_result_lines", "verdict matches result lines",
                                     "verdict", "contradict"),
    "report_mentions_failures_verbatim": ("report_mentions_failures_verbatim", "report mentions failures verbatim",
                                          "verbatim", "failure not named", "failures not named", "does not name"),
}


LOG_NAMES = ("decisions.jsonl", "jev-decisions.jsonl")  # legacy alias


def _log_path() -> Path:
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    state = _env_alias("ARTH_DECISIONS_STATE_DIR", "JEV_STATE_DIR", ".claude")  # legacy alias
    return project / state / "qa-knowledge" / "decisions.jsonl"


def _log_row(decision_id: str):
    """The row from the canonical log, else from the legacy log (read-only)."""
    canonical = _log_path()
    for path in [canonical] + [canonical.with_name(n) for n in LOG_NAMES if n != canonical.name]:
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
                    if isinstance(row, dict) and row.get("decision_id") == decision_id:
                        return row
        except OSError:
            continue
    return None


def _bool_arg(value) -> bool:
    return str(value).strip().lower() in ("true", "yes", "1", "passed", "pass")


def outcome_values(gate: str, ids: dict, args) -> dict:
    """question_id → outcome token to write (only ids present in `ids`)."""
    out = {}
    if gate in ("verifier_qa", "verifier_pr"):
        verdict = (args.verdict or "").strip().upper()
        if verdict == "PASS":
            return {qid: "true" for qid in ids}
        if verdict == "GAPS FOUND":
            gaps = _read_text(args.gaps).lower() if args.gaps else ""
            named = [qid for qid in ids if any(a in gaps for a in VERIFIER_GAP_ALIASES.get(qid, (qid,)))]
            if not named:
                print("decisions-state: outcome: GAPS FOUND names no noul — nothing written", file=sys.stderr)
                return {}
            return {qid: ("false" if qid in named else "true") for qid in ids}
        return {}                                   # INCONCLUSIVE or unknown → no write
    if gate == "pbt":
        found = _json_arg(args.found) if args.found else None
        if not isinstance(found, dict):
            return {}
        for qid in ids:
            if qid in found:
                out[qid] = "true" if _bool_arg(found[qid]) else "false"
        return out
    if gate == "review_depth":
        severity = (args.severity or "").strip().upper()
        depth = (args.depth or "").strip().lower()
        if "review_depth" in ids and depth in ("skim", "standard", "deep"):
            out["review_depth"] = depth
        if "merge_blocker_likely" in ids and severity in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "NONE"):
            out["merge_blocker_likely"] = "true" if severity in ("CRITICAL", "HIGH") else "false"
        return out
    if gate == "triage":
        rerun = (args.rerun or "").strip().lower()
        if rerun not in ("passed", "failed"):
            return {}
        flaky = rerun == "passed"
        if "cause" in ids:
            row = _log_row(ids["cause"])
            choice = ((row or {}).get("answer") or {}).get("choice") if row else None
            if isinstance(choice, str):
                right = (choice in FLAKY_SHAPED) if flaky else (choice == "real_regression")
                out["cause"] = "true" if right else "false"
            else:
                out["cause"] = "flaky_timing" if flaky else "real_regression"
        if "matches_known_flaky" in ids:
            out["matches_known_flaky"] = "true" if flaky else "false"
        return out
    if gate == "a2":
        if args.confirmed is None:
            return {}
        return {qid: ("true" if _bool_arg(args.confirmed) else "false") for qid in ids}
    if gate == "kb_dedupe":
        if args.contradicted is None:
            return {}
        return {qid: ("false" if _bool_arg(args.contradicted) else "true") for qid in ids}
    if gate == "strategy":
        if args.agreed is None:
            return {}
        return {qid: ("true" if _bool_arg(args.agreed) else "false") for qid in ids}
    return outcome_values_phase2(gate, ids, args)


def _logged_risk_band(ids: dict, gate: str):
    """Recompute the sum band the logged Score rows produced (None when any row
    or level is missing or a confidence was below its act floor)."""
    total = 0
    levels = _load_thresholds(gate)          # level ORDER comes from the question file: log rows are written sort_keys
    for qid in RISK_SCORES:
        row = _log_row(ids.get(qid, "")) if qid in ids else None
        ans = (row or {}).get("answer") or {}
        th = (row or {}).get("thresholds") or {}
        level, conf = ans.get("level"), row.get("confidence") if row else None
        if not isinstance(level, str) or level not in levels[qid]["criteria"] or not isinstance(conf, (int, float)):
            return None
        if conf < float(th.get("act", levels[qid]["act"])):
            return None
        total += levels[qid]["criteria"].index(level)
    if gate == "implement_mode":
        return "guarded" if total <= 5 else "strict"
    return "proceed" if total <= 5 else "notice" if total <= 8 else "ask" if total <= 10 else "refuse"


def _logged_choice(ids: dict, qid: str):
    row = _log_row(ids[qid]) if qid in ids else None
    choice = ((row or {}).get("answer") or {}).get("choice") if row else None
    return choice if isinstance(choice, str) else None


def outcome_values_phase2(gate: str, ids: dict, args) -> dict:
    out = {}
    tf = lambda b: "true" if b else "false"  # noqa: E731
    if gate == "implement_mode":
        if args.redteam_found is None:
            return {}
        found = _bool_arg(args.redteam_found)
        band = _logged_risk_band(ids, gate)
        if band is None:
            return {}
        right = (band == "strict") == found          # strict was warranted iff the red team found CRITICAL/HIGH
        return {qid: tf(right) for qid in ids if qid in RISK_SCORES}
    if gate == "implement_delegation":
        completion = (args.completion or "").strip().upper()
        if completion not in ("PASS", "GAPS", "GAPS FOUND"):
            return {}                                       # INCONCLUSIVE or absent: no label
        return {qid: tf(completion == "PASS") for qid in ids}
    if gate == "spawn_lane":
        result = (args.result or "").strip().lower()
        if result not in LANE_RESULTS:
            return {}
        ok = result == "ok_first_try"
        if not ok and _lane_failure_cause(args) == "plan":
            return {}                                       # plan-caused: excluded from the lane's label
        for qid, ranks, used_arg in (("model_tier", LANE_TIERS, args.model), ("effort", LANE_EFFORTS, args.lane_effort)):
            row = _log_row(ids[qid]) if qid in ids else None
            decisions = ((row or {}).get("answer") or {}).get("choice")
            used = str(used_arg or (row or {}).get("old_decision") or "").strip().lower()
            if qid == "effort":
                status = (row or {}).get("effort_status")
                if status is not None and status != "enforced":
                    continue     # not_applicable (haiku has no effort setting) / env_override /
                                 # advisory: the spawn never ran at the chosen effort, so labelling
                                 # it would calibrate a lever that did nothing
                if used == "default":
                    continue     # `default` tracks the session's level, which this gate cannot
                                 # read: we do not know what the spawn ran at, so we do not label it
            if used == "xhigh":
                used = LANE_EFFORTS[-1]
            if decisions not in ranks or used not in ranks:
                continue                                    # uncertain, or the lane that ran is unknown
            j, u = ranks.index(decisions), ranks.index(used)
            if ok and j < u:
                continue                                    # a cheaper lane was never tried: no label
            out[qid] = tf(j == u if ok else j > u)
        return out
    if gate == "autopilot_classify":
        if args.shipped_unassisted is None:
            return {}
        shipped = _bool_arg(args.shipped_unassisted)
        band = _logged_risk_band(ids, gate)
        if band is not None:
            right = (band in ("proceed", "notice")) == shipped
            out.update({qid: tf(right) for qid in ids if qid in RISK_SCORES})
        if shipped and "requirements_vague" in ids:
            out["requirements_vague"] = "false"
        return out
    if gate == "register_visibility":
        picked = (args.picked or "").strip().lower()
        picked = "open" if picked == "external" else picked
        if picked not in REGISTER_OPTIONS:
            return {}
        row = _log_row(ids["register_visibility"]) if "register_visibility" in ids else None
        if not row or row.get("question_id") != "register_visibility":
            return {}                                             # a foreign decision id is never labelled here
        decisions = ((row or {}).get("answer") or {}).get("choice")
        if not isinstance(decisions, str) or decisions == "uncertain":
            return {}      # an `uncertain` pick can never equal a pick; decisions.py stats does not exclude it, so leave it unlabelled
        return {"register_visibility": tf(decisions == picked)}     # true when Arth Decisions' pick matched the human's
    if gate == "fix_depth":
        if args.escalated is None:
            return {}
        too_shallow = _bool_arg(args.escalated) or bool(args.reverted)
        if "depth" in ids:
            out["depth"] = tf(not too_shallow)
        if "smoking_gun_traceback_present" in ids:
            out["smoking_gun_traceback_present"] = tf(not _bool_arg(args.escalated))
        return out
    if gate == "fix_review":
        if args.attacker_found_blocking is None:
            return {}
        return {qid: tf(_bool_arg(args.attacker_found_blocking)) for qid in ids}
    if gate == "pr_triage":
        decision = (args.review_decision or "").strip().lower().replace("-", "_")
        if decision not in ("approved", "changes_requested", "merged_without_review"):
            return {}
        if "merge_blocker_likely" in ids:
            out["merge_blocker_likely"] = tf(decision == "changes_requested")
        if "review_depth" in ids:
            out["review_depth"] = tf(decision != "changes_requested")
        return out
    if gate == "pr_findings":
        if args.human_kept is None:
            return {}
        kept = _bool_arg(args.human_kept)
        if "is_specific_and_actionable" in ids:
            out["is_specific_and_actionable"] = tf(kept)
        if kept and "duplicate_of_finding_k" in ids:
            out["duplicate_of_finding_k"] = "false"
        return out
    if gate == "incident_classify":
        severity = (args.final_severity or "").strip().lower()
        itype = (args.final_type or "").strip().lower().replace(" ", "_").replace("-", "_")
        if "severity" in ids and severity in ("critical", "high", "medium", "low", "uncertain"):
            out["severity"] = severity
        if "type" in ids and itype in ("ci_failure", "infrastructure", "code_bug", "performance", "local_ops", "data_issue", "auth_issue", "uncertain"):
            out["type"] = itype
        return out
    if gate == "incident_consistency":
        if args.routing_held is None:
            return {}
        return {qid: tf(_bool_arg(args.routing_held)) for qid in ids}
    if gate == "comment_size":
        acted = (args.acted or "").strip().lower()
        if acted not in ("pushed", "replied", "skipped") or "ask" not in ids:
            return {}
        choice = _logged_choice(ids, "ask")
        if choice is None:
            return {}
        right = {"pushed": choice in ("small_local", "large_design"),
                 "replied": choice in ("question", "large_design"),
                 "skipped": choice in ("nit", "optional_bot_finding", "echo_of_own_comment")}[acted]
        return {"ask": tf(right)}
    return {}


def _lane_failure_cause(args) -> str:
    cause = str(getattr(args, "failure_cause", None) or "").strip().lower()
    return cause if cause in LANE_FAILURE_CAUSES else ""


def _router_outcome(ids: dict, args) -> None:
    """One label set: forward the spawn_lane result to the router decision recorded on the
    model_tier row. Once per decision (local `router_outcome_sent` mark + the router's own
    idempotency key). Fail-open, silent."""
    result = (args.result or "").strip().lower()
    decisions_id = ids.get("model_tier")
    row = _log_row(decisions_id) if decisions_id else None
    did = (row or {}).get("router_decision_id")
    cause = _lane_failure_cause(args)
    if result in LANE_RESULTS and result != "ok_first_try" and cause and decisions_id:
        _annotate([decisions_id, ids.get("effort")], {"failure_cause": cause})
    if result != "ok_first_try" and cause == "plan":
        return                                              # excluded, like an overridden router decision
    if result not in LANE_RESULTS or not did or (row or {}).get("router_outcome_sent") or not os.environ.get("ARTH_ROUTER_URL"):
        return
    client = _lib_dir() / "arth-router.sh"
    if not client.is_file():
        return
    ran_m = str(args.model or row.get("lane_model") or "").strip().lower()
    ran_e = str(args.lane_effort or row.get("lane_effort") or "").strip().lower()
    picked_e = str(row.get("router_effort") or "").strip().lower()
    # `overridden` voids the label ENTIRELY at the router, so it must mean "we did not run what
    # the router picked" — not "the effort lever does not exist here". When no generated variant
    # carried the effort the spawn ran at the agent's own frontmatter level by design, and that
    # expected mismatch must not throw away the model-tier signal, which WAS honoured.
    overridden = ran_m != str(row.get("router_model") or "").lower()
    if row.get("effort_status") == "enforced" and picked_e in ROUTER_EFFORTS and ran_e != picked_e:
        overridden = True
    success = result in ("ok_first_try", "retried")
    gates = ""
    if result == "ok_first_try" and args.gates_passed is not None:
        gates = "true" if _bool_arg(args.gates_passed) else "false"
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    evaluation_id = _clip(_read_text(project / EVAL_ATTEMPT_FILE).strip(), 128)
    env = dict(os.environ, ARTH_ROUTER_IDEMPOTENCY_KEY=f"spawn-lane:{decisions_id}"[:128])
    if result == "retried":
        env["ARTH_ROUTER_REWORK_CYCLES"] = str(max(1, _int(args.rework_cycles, 1)))
    try:
        subprocess.run(["bash", str(client), "outcome", did, "true" if success else "false",
                        "true" if overridden else "false", gates, "", evaluation_id],
                       capture_output=True, text=True, timeout=ROUTER_TIMEOUT, check=False, env=env)
    except (OSError, subprocess.SubprocessError):
        return
    _annotate([decisions_id, ids.get("effort")], {"router_outcome_sent": True})


def run_outcome(args) -> int:
    written = {}
    try:
        ids = _json_arg(args.ids) if args.ids else None
        if ids is None and args.gate == "pr_triage" and getattr(args, "pr", None) is not None:
            ids = _pending_take(_int(args.pr, -1), "pr_triage")
            if ids is None:
                print(f"decisions-state: outcome: no pending pr_triage ids for PR {args.pr}", file=sys.stderr)
                sys.stdout.write("outcome={}\n")
                return 0
        if not isinstance(ids, dict) or not ids:
            raise RuntimeError("--ids must be a JSON object of question_id → decision_id")
        values = outcome_values(args.gate, ids, args)
        for qid, value in values.items():
            rc, _out = _run_decisions(["outcome", str(ids[qid]), value], _timeout())
            if rc == 0:
                written[qid] = value
        if args.gate == "spawn_lane":
            _router_outcome(ids, args)
    except Exception as exc:  # noqa: BLE001
        print(f"decisions-state: outcome: {exc}", file=sys.stderr)
    sys.stdout.write(f"outcome={_canon(written)}\n")
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="decisions-state.sh", add_help=True)
    sub = parser.add_subparsers(dest="subcommand")

    def common(p):
        p.add_argument("--mode", default="off")
        p.add_argument("--skill", default=None)
        p.add_argument("--step", default=None)

    for gate in ("verifier_qa", "verifier_pr"):
        p = sub.add_parser(gate)
        common(p)
        p.add_argument("--report", default=None)
        p.add_argument("--results", default=None)
        p.add_argument("--commands", default=None)
        p.add_argument("--changed", default=None)
        p.add_argument("--required", default=None)
        p.add_argument("--qa-mode", dest="qa_mode", default=None)
    p = sub.add_parser("pbt")
    common(p)
    p.add_argument("--diff", default=None)
    p.add_argument("--index", default=None)
    p.add_argument("--count", action="store_true")
    p = sub.add_parser("review_depth")
    common(p)
    p.add_argument("--diff", default=None)
    p.add_argument("--files", default=None)
    p.add_argument("--message", default=None)
    p = sub.add_parser("triage")
    common(p)
    p.add_argument("--runner", default="")
    p.add_argument("--command", dest="test_command", default="")
    p.add_argument("--exit", default="1")
    p.add_argument("--output", default=None)
    p.add_argument("--is-ci", dest="is_ci", action="store_true")
    p.add_argument("--duration", default=None)
    p.add_argument("--runner-id", dest="runner_id", default=None)
    p.add_argument("--retries", default="0")
    p = sub.add_parser("strategy")
    common(p)
    p.add_argument("--diff", default=None)
    p.add_argument("--file", default="")
    p = sub.add_parser("a2")
    common(p)
    p.add_argument("--verifier-output", dest="verifier_output", default=None)
    p = sub.add_parser("kb_dedupe")
    common(p)
    p.add_argument("--candidate", default=None)
    p.add_argument("--existing", default=None)
    p.add_argument("--type", default=None)

    # Phase 2 selectors (decisions-guard.md §11)
    def risk_flags(p):
        p.add_argument("--files", default=None)
        p.add_argument("--area-has-tests", dest="area_has_tests", default=None)
        p.add_argument("--migration-present", dest="migration_present", action="store_true")
        p.add_argument("--auth-paths-present", dest="auth_paths_present", action="store_true")
    p = sub.add_parser("implement_mode")
    common(p)
    p.add_argument("--plan", default=None)
    p.add_argument("--spec", default=None)
    risk_flags(p)
    p = sub.add_parser("implement_delegation")
    common(p)
    p.add_argument("--plan", default=None)
    p.add_argument("--spec", default=None)
    p.add_argument("--layers", default=None)
    risk_flags(p)
    p = sub.add_parser("register_visibility")
    common(p)
    p.add_argument("--item", default=None)
    p.add_argument("--item-type", dest="item_type", default=None)
    p.add_argument("--references-pro", dest="references_pro", default=None)
    p.add_argument("--candidate-bundle", dest="candidate_bundle", default=None)
    p = sub.add_parser("spawn_lane")
    common(p)
    p.add_argument("--agent", default=None)
    p.add_argument("--task", default=None)
    p.add_argument("--goal", default="")
    p.add_argument("--policy-model", dest="policy_model", default=None)
    p.add_argument("--policy-effort", dest="policy_effort", default=None)
    risk_flags(p)
    p = sub.add_parser("autopilot_classify")
    common(p)
    p.add_argument("--item", default=None)
    p.add_argument("--plan-tasks", dest="plan_tasks", default=None)
    risk_flags(p)
    p = sub.add_parser("fix_depth")
    common(p)
    p.add_argument("--description", default=None)
    p.add_argument("--traceback", default=None)
    p.add_argument("--commits", default=None)
    p.add_argument("--incidents", default=None)
    p = sub.add_parser("fix_review")
    common(p)
    p.add_argument("--review-output", dest="review_output", default=None)
    p = sub.add_parser("fix_pregate")
    common(p)
    p.add_argument("--diff", default=None)
    p.add_argument("--chain", default=None)
    p = sub.add_parser("pr_triage")
    common(p)
    p.add_argument("--title", default="")
    p.add_argument("--body", default=None)
    p.add_argument("--labels", default=None)
    p.add_argument("--commits", default=None)
    p.add_argument("--files", default=None)
    p.add_argument("--diff", default=None)
    p.add_argument("--ci", default=None)
    p.add_argument("--pr", default=None)
    p = sub.add_parser("pr_bugfix")
    common(p)
    p.add_argument("--body", default=None)
    p.add_argument("--test-hunks", dest="test_hunks", default=None)
    p.add_argument("--diff", default=None)
    p = sub.add_parser("pr_feature")
    common(p)
    p.add_argument("--plan", default=None)
    p.add_argument("--diff", default=None)
    p.add_argument("--new-files", dest="new_files", default=None)
    p = sub.add_parser("pr_findings")
    common(p)
    p.add_argument("--findings", default=None)
    p.add_argument("--index", default=None)
    p.add_argument("--count", action="store_true")
    p.add_argument("--diff", default=None)
    p = sub.add_parser("ext_rules")
    common(p)
    p.add_argument("--rules", default=None)
    p.add_argument("--diff", default=None)
    p.add_argument("--index", default=None)
    p.add_argument("--count", action="store_true")
    p = sub.add_parser("incident_classify")
    common(p)
    p.add_argument("--description", default=None)
    p.add_argument("--error", default=None)
    p.add_argument("--env", default=None)
    p = sub.add_parser("incident_consistency")
    common(p)
    p.add_argument("--evidence", default=None)
    p.add_argument("--severity", default=None)
    p.add_argument("--type", default=None)
    p = sub.add_parser("comment_size")
    common(p)
    p.add_argument("--comment", default=None)
    p.add_argument("--hunk", default=None)
    p.add_argument("--author", default=None)

    o = sub.add_parser("outcome")
    o.add_argument("gate")
    o.add_argument("--ids", default=None)
    # Phase 2 outcome inputs (§11)
    o.add_argument("--redteam-found", dest="redteam_found", default=None)
    o.add_argument("--shipped-unassisted", dest="shipped_unassisted", default=None)
    o.add_argument("--completion", default=None)   # implement_delegation: PASS | GAPS | INCONCLUSIVE
    # spawn_lane: ok_first_try | retried | escalated | failed, plus the lane the spawn actually ran with
    o.add_argument("--result", default=None)
    o.add_argument("--model", default=None)
    o.add_argument("--effort", dest="lane_effort", default=None)
    o.add_argument("--gates-passed", dest="gates_passed", default=None)   # ok_first_try: the skill's own verification passed
    o.add_argument("--rework-cycles", dest="rework_cycles", default=None)  # retried: how many re-runs (default 1)
    o.add_argument("--failure-cause", dest="failure_cause", default=None)  # plan | implementation | unknown
    o.add_argument("--escalated", default=None)
    o.add_argument("--reverted", action="store_true")
    o.add_argument("--attacker-found-blocking", dest="attacker_found_blocking", default=None)
    o.add_argument("--pr", default=None)
    o.add_argument("--review-decision", dest="review_decision", default=None)
    o.add_argument("--human-kept", dest="human_kept", default=None)
    o.add_argument("--final-severity", dest="final_severity", default=None)
    o.add_argument("--final-type", dest="final_type", default=None)
    o.add_argument("--routing-held", dest="routing_held", default=None)
    o.add_argument("--acted", default=None)
    o.add_argument("--verdict", default=None)
    o.add_argument("--gaps", default=None)
    o.add_argument("--found", default=None)
    o.add_argument("--severity", default=None)
    o.add_argument("--depth", default=None)
    o.add_argument("--rerun", default=None)
    o.add_argument("--confirmed", default=None)
    o.add_argument("--contradicted", default=None)
    o.add_argument("--agreed", default=None)
    o.add_argument("--picked", default=None)         # register_visibility: open | pro | internal (external = open)
    return parser


def main(argv: list) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        # argparse printed usage/help already; gates fail open, never non-zero.
        if argv and argv[0] in ("-h", "--help"):
            return 0
        return _emit("fallback", {})
    try:
        if args.subcommand in GATES:
            args.gate = args.subcommand
            return run_gate(args)
        if args.subcommand == "outcome":
            if args.gate not in GATES:
                print(f"decisions-state: outcome: unknown gate {args.gate}", file=sys.stderr)
                sys.stdout.write("outcome={}\n")
                return 0
            return run_outcome(args)
        parser.print_usage(sys.stderr)
        return _emit("fallback", {})
    except Exception as exc:  # noqa: BLE001 — never raise to the caller
        print(f"decisions-state: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _emit("fallback", {})


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
