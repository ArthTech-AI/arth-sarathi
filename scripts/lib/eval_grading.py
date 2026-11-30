#!/usr/bin/env python3
"""eval_grading.py — the /eval grader's prepared environment, baseline-at-base
and differential gates.

Posture (N5): a SEPARATE module beside eval_runner.py, imported only by it.
Never referenced by hooks/, install.sh, compiler.sh or skills/_lib. stdlib
only; reads no environment variable of its own (N1).

Why this exists (observed live 2026-09-19, rung-3 study): a cell whose chain
passed every stage was graded `fail` because (1) the grader ran with the
machine-wide python, which has none of the SUT's dependencies, and (2) the
SUT's own lint/type checks are red at the pinned base commit — "green stays
green" was unsatisfiable for every arm. The framework already says what the
rule should be (multi-model-eval-framework.md, rung 2): "Establish a baseline
at each BASE_SHA once, cached. Tests already red at base are excluded, not
counted against every arm." This module is that rule.

Three pieces, all deterministic — NO model anywhere:

  1. grader_setup — set-declared setup steps, run ONCE against a pristine
     checkout at base_sha into ~/.arthai/eval/envs/<step>-<key>/ (outside
     every cell checkout), cached by (sut, base_sha, step definition,
     platform). A failing step is a preflight REFUSAL with its evidence.
  2. baseline — every differential-capable grader command of every task is
     run in the pristine base checkout inside that environment; the
     structured result is cached under ~/.arthai/eval/baselines/.
  3. differential gates — a command passes iff the change introduced NO NEW
     failure relative to the baseline and (test runners) did not lose a test
     that passed at base. Failure identity is line-number-insensitive:
       ruff   → file + rule code + message          (--output-format json)
       mypy   → file + error code + message         (line stripped)
       tsc    → file + TS code + message            (--pretty false)
       pytest → test id (classname::name)           (--junitxml, out of tree)
       jest   → file + full test name               (--json --outputFile)
     The runner injects the structured-output flags itself; task authors keep
     writing plain commands. `a && b` is split and each part graded on its
     own. Identical failures are counted (a multiset), so a second copy of an
     already-present failure is still NEW.

A command part the module cannot parse keeps the absolute rule (must exit 0)
and is only legal when it exits 0 at base — otherwise preflight refuses the
task by name. The one exception is an acceptance check: a task's all-opaque
`cmd` (red at base BY DESIGN — "hidden test goes red→green") and any part
that names a hidden-test file (it cannot exist at base) are never baselined.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

DIFFERENTIAL_VERSION = 1
GRADING_LABEL = f"differential-v{DIFFERENTIAL_VERSION}"
SUPPORTED_TOOLS = ("ruff", "mypy", "pytest", "tsc", "jest")
GATE_KEYS = (("cmd", "cmd", 1200), ("suite_cmd", "suite_still_green", 1800))
SETUP_TIMEOUT_S = 3600
NEW_FAILURES_CAP = 25
_ENV_MARKER = "env.json"
_FINGERPRINT_SKIP_DIRS = {"__pycache__", ".cache"}


class GradingError(Exception):
    """A malformed grader_setup / agent_env declaration (a usage error)."""


def _home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def envs_root() -> Path:
    return _home() / ".arthai" / "eval" / "envs"


def baselines_root() -> Path:
    return _home() / ".arthai" / "eval" / "baselines"


def _sha256(value: object) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _tail(text: str, n: int = 500) -> str:
    return (text or "").strip()[-n:]


# ---------------------------------------------------------------------------
# Command splitting + tool detection
# ---------------------------------------------------------------------------

def split_command(command: str) -> list[str]:
    """Split on top-level `&&` only. Anything the splitter cannot reason about
    safely (`;`, `|`, `||`, `&`, subshells, substitutions, newlines, a part
    that mutates shell state) keeps the WHOLE command as one opaque part —
    today's behaviour, never a guess."""
    parts: list[str] = []
    buf: list[str] = []
    quote = ""
    i, n = 0, len(command)
    while i < n:
        ch = command[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                buf.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == "\\" and i + 1 < n:
            buf.append(ch)
            buf.append(command[i + 1])
            i += 1
        elif command.startswith("&&", i):
            parts.append("".join(buf).strip())
            buf = []
            i += 1
        elif ch in ";|&()`\n" or command.startswith("$(", i):
            return [command.strip()]
        else:
            buf.append(ch)
        i += 1
    if quote:
        return [command.strip()]
    parts.append("".join(buf).strip())
    if any(not p for p in parts):
        return [command.strip()]
    for p in parts:
        first = p.split(None, 1)[0]
        if first in ("export", "source", ".", "set", "unset", "alias", "eval", "exec"):
            return [command.strip()]
    return parts


_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def classify_part(part: str, cwd: Path | None = None) -> dict:
    """{'kind': 'cd'|'tool'|'opaque', …}. `cwd` (when known) lets `npm test`
    be recognised as jest only when package.json really runs jest."""
    try:
        tokens = shlex.split(part)
    except ValueError:
        return {"kind": "opaque"}
    if any(ch in part for ch in "<>"):
        return {"kind": "opaque"}   # a redirect would swallow the structured output
    while tokens and _ASSIGN_RE.match(tokens[0]):
        tokens = tokens[1:]
    if not tokens:
        return {"kind": "opaque"}
    exe = os.path.basename(tokens[0])
    rest = tokens[1:]
    if exe == "cd":
        return ({"kind": "cd", "dir": rest[0]} if len(rest) == 1 else {"kind": "opaque"})
    if re.fullmatch(r"python[0-9.]*", exe) and len(rest) >= 2 and rest[0] == "-m":
        exe, rest = rest[1], rest[2:]
    if exe == "npx":
        rest = [t for t in rest if t not in ("--no-install", "--yes", "-y", "--no")]
        if not rest:
            return {"kind": "opaque"}
        exe, rest = rest[0], rest[1:]
    tool = None
    if exe == "ruff":
        positional = [t for t in rest if not t.startswith("-")]
        if positional and positional[0] == "check" and "--output-format" not in part:
            tool = "ruff"
    elif exe == "mypy":
        tool = "mypy"
    elif exe in ("pytest", "py.test"):
        if "--junitxml" not in part and "--junit-xml" not in part:
            tool = "pytest"
    elif exe == "tsc":
        tool = "tsc"
    elif exe == "jest":
        if "--outputFile" not in part:
            tool = "jest"
    elif exe == "npm" and rest and (rest[0] in ("test", "t") or rest[:2] == ["run", "test"]):
        if "--outputFile" not in part and _npm_test_is_jest(cwd):
            tool = "jest"
    return {"kind": "tool", "tool": tool} if tool else {"kind": "opaque"}


def _npm_test_is_jest(cwd: Path | None) -> bool:
    if cwd is None:
        return True   # static classification (no checkout yet): resolved at run time
    try:
        pkg = json.loads((cwd / "package.json").read_text())
    except (OSError, ValueError):
        return False
    script = str((pkg.get("scripts") or {}).get("test", ""))
    return bool(re.search(r"(^|[\s/])jest(\s|$)", script))


def gate_needs_baseline(gate_key: str, command: str | None) -> bool:
    """A gate is baselined when any part is differential-capable, or when it
    is the regression gate (`suite_cmd` — "suite still green"). An all-opaque
    `cmd` is an acceptance check: red at base by design, never baselined."""
    if not command:
        return False
    if gate_key == "suite_cmd":
        return True
    return any(classify_part(p)["kind"] == "tool" for p in split_command(str(command)))


def task_needs_baseline(task: dict) -> bool:
    grader = task.get("grader") or {}
    return any(gate_needs_baseline(k, grader.get(k)) for k, _n, _t in GATE_KEYS)


def hidden_file_names(repo_root: Path, task: dict) -> list[str]:
    hidden = (task.get("grader") or {}).get("hidden_tests")
    if not hidden:
        return []
    src = repo_root / hidden
    if not src.is_dir():
        return []
    return sorted({p.name for p in src.rglob("*") if p.is_file()})


def _names_hidden_file(part: str, hidden_names: list[str]) -> bool:
    return any(name and name in part for name in hidden_names)


# ---------------------------------------------------------------------------
# Structured tool runs
# ---------------------------------------------------------------------------

def _rel(path: str, root: Path, cwd: Path) -> str:
    """Repo-relative, symlink-stable path (macOS /tmp → /private/tmp)."""
    p = Path(path)
    if not p.is_absolute():
        p = cwd / p
    try:
        return os.path.relpath(os.path.realpath(p), os.path.realpath(root))
    except ValueError:
        return str(path)


_MYPY_RE = re.compile(r"^(?P<file>[^:\n]+):(?P<line>\d+)(?::\d+)*: error: "
                      r"(?P<msg>.*?)(?:\s+\[(?P<code>[\w-]+)\])?\s*$")
_TSC_RE = re.compile(r"^(?P<file>.+?)\(\d+,\d+\): error (?P<code>TS\d+): (?P<msg>.*)$")
_TSC_GLOBAL_RE = re.compile(r"^error (?P<code>TS\d+): (?P<msg>.*)$")
_LINE_REF_RE = re.compile(r"\b(line|lines|at) \d+(:\d+)?\b")


def _norm_msg(msg: str) -> str:
    return _LINE_REF_RE.sub(lambda m: f"{m.group(1)} N", (msg or "").strip())[:300]


def _bump(counter: dict, key: str) -> None:
    counter[key] = counter.get(key, 0) + 1


def _inject(part: str, tool: str, out_dir: Path) -> str:
    if tool == "ruff":
        return part + " --output-format json"
    if tool == "mypy":
        return part + " --show-error-codes --no-pretty --no-color-output --no-error-summary"
    if tool == "tsc":
        return part + " --pretty false"
    if tool == "pytest":
        return part + f" --junitxml={shlex.quote(str(out_dir / 'junit.xml'))}"
    # jest — straight, via npx, or behind `npm test` (flags go after `--`).
    flags = f"--json --outputFile={shlex.quote(str(out_dir / 'jest.json'))}"
    tokens = shlex.split(part)
    while tokens and _ASSIGN_RE.match(tokens[0]):
        tokens = tokens[1:]
    if tokens and os.path.basename(tokens[0]) == "npm" and "--" not in tokens:
        return part + " -- " + flags
    return part + " " + flags


def run_tool_part(part: str, tool: str, cwd: Path, root: Path, env: dict | None,
                  timeout: int) -> dict:
    """Run one differential-capable part with structured output injected.
    Returns failures as a multiset {key: count}, test ids by outcome for
    runners, and `tool_error` when the tool exited non-zero WITHOUT a
    parseable failure (a broken grader — never a silent pass)."""
    out_dir = Path(tempfile.mkdtemp(prefix="arth-eval-grade-"))
    res = {"tool": tool, "failures": {}, "details": {}, "tool_error": None}
    started = time.monotonic()
    try:
        try:
            r = subprocess.run(["bash", "-c", _inject(part, tool, out_dir)], cwd=str(cwd),
                               env=env, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            res.update({"exit_code": None, "tool_error": f"timeout after {timeout}s",
                        "output_tail": ""})
            return res
        res["exit_code"] = r.returncode
        res["output_tail"] = _tail((r.stdout or "") + "\n" + (r.stderr or ""), 400)
        parsed_ok = True
        if tool == "ruff":
            parsed_ok = _parse_ruff(r.stdout, root, cwd, res)
        elif tool == "mypy":
            _parse_mypy(r.stdout, root, cwd, res)
        elif tool == "tsc":
            _parse_tsc(r.stdout, root, cwd, res)
        elif tool == "pytest":
            parsed_ok = _parse_junit(out_dir / "junit.xml", res)
        elif tool == "jest":
            parsed_ok = _parse_jest(out_dir / "jest.json", root, res)
        if not parsed_ok:
            res["tool_error"] = (f"{tool} produced no parseable result "
                                 f"(exit {r.returncode})")
        elif r.returncode != 0 and not res["failures"]:
            res["tool_error"] = (f"{tool} exited {r.returncode} with no parseable "
                                 f"failure")
        return res
    finally:
        res["duration_s"] = round(time.monotonic() - started, 2)
        shutil.rmtree(out_dir, ignore_errors=True)


def _parse_ruff(stdout: str, root: Path, cwd: Path, res: dict) -> bool:
    try:
        items = json.loads(stdout or "")
    except ValueError:
        return False
    if not isinstance(items, list):
        return False
    for it in items:
        if not isinstance(it, dict):
            continue
        key = "::".join([_rel(str(it.get("filename", "")), root, cwd),
                         str(it.get("code") or "syntax-error"),
                         _norm_msg(str(it.get("message", "")))])
        _bump(res["failures"], key)
    return True


def _parse_mypy(stdout: str, root: Path, cwd: Path, res: dict) -> None:
    for line in (stdout or "").splitlines():
        m = _MYPY_RE.match(line)
        if not m:
            continue
        key = "::".join([_rel(m.group("file"), root, cwd), m.group("code") or "error",
                         _norm_msg(m.group("msg"))])
        _bump(res["failures"], key)


def _parse_tsc(stdout: str, root: Path, cwd: Path, res: dict) -> None:
    for line in (stdout or "").splitlines():
        m = _TSC_RE.match(line)
        if m:
            key = "::".join([_rel(m.group("file"), root, cwd), m.group("code"),
                             _norm_msg(m.group("msg"))])
            _bump(res["failures"], key)
            continue
        g = _TSC_GLOBAL_RE.match(line)
        if g:
            _bump(res["failures"], "::".join(["<project>", g.group("code"),
                                              _norm_msg(g.group("msg"))]))


_RANK = {"passed": 0, "skipped": 1, "xfailed": 1, "failed": 2, "error": 3}


def _record_tests(outcomes: dict, res: dict) -> None:
    res["passed"] = sorted(t for t, o in outcomes.items() if o == "passed")
    res["skipped"] = sorted(t for t, o in outcomes.items() if o == "skipped")
    res["xfailed"] = sorted(t for t, o in outcomes.items() if o == "xfailed")
    for t, o in outcomes.items():
        if o in ("failed", "error"):
            _bump(res["failures"], t)


def _parse_junit(path: Path, res: dict) -> bool:
    try:
        tree = ET.parse(path)
    except (OSError, ET.ParseError):
        return False
    outcomes: dict[str, str] = {}
    for tc in tree.getroot().iter("testcase"):
        cls, name = tc.attrib.get("classname", ""), tc.attrib.get("name", "")
        tid = f"{cls}::{name}" if cls else name
        outcome, detail = "passed", ""
        for ch in tc:
            if ch.tag == "failure":
                outcome, detail = "failed", ch.attrib.get("message", "")
            elif ch.tag == "error":
                outcome, detail = "error", ch.attrib.get("message", "")
            elif ch.tag == "skipped":
                outcome = "xfailed" if "xfail" in ch.attrib.get("type", "") else "skipped"
            else:
                continue
            break
        # One id can appear twice (call + teardown); the worst outcome wins.
        if _RANK[outcome] >= _RANK.get(outcomes.get(tid, "passed"), 0):
            outcomes[tid] = outcome
            if detail:
                res["details"][tid] = detail.strip().splitlines()[0][:200] if detail.strip() else ""
    _record_tests(outcomes, res)
    return True


def _parse_jest(path: Path, root: Path, res: dict) -> bool:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(doc, dict):
        return False
    outcomes: dict[str, str] = {}
    for tr in doc.get("testResults") or []:
        rel = _rel(str(tr.get("name", "")), root, root)
        assertions = tr.get("assertionResults") or []
        for a in assertions:
            tid = f"{rel}::{a.get('fullName') or a.get('title') or ''}"
            status = str(a.get("status", ""))
            outcome = ("passed" if status == "passed" else
                       "failed" if status == "failed" else "skipped")
            if _RANK[outcome] >= _RANK.get(outcomes.get(tid, "passed"), 0):
                outcomes[tid] = outcome
            msgs = a.get("failureMessages") or []
            if outcome == "failed" and msgs:
                res["details"][tid] = str(msgs[0]).strip().splitlines()[0][:200]
        if tr.get("status") == "failed" and not any(a.get("status") == "failed" for a in assertions):
            tid = f"{rel}::<suite failed to run>"
            outcomes[tid] = "error"
            res["details"][tid] = str(tr.get("message", "")).strip().splitlines()[0][:200] \
                if str(tr.get("message", "")).strip() else ""
    _record_tests(outcomes, res)
    return True


# ---------------------------------------------------------------------------
# Running a gate: at base (baseline) and in a cell (differential verdict)
# ---------------------------------------------------------------------------

def _run_parts(command: str, workdir: Path, root: Path, env: dict | None,
               timeout: int, hidden_names: list[str], at_base: bool,
               memo: dict | None = None) -> list[dict]:
    """Run every part in order. `cd` moves the cwd for the parts after it; a
    failing OPAQUE part stops the chain (shell `&&` semantics); a failing
    differential part does not (a red-at-base tool always exits non-zero).
    `memo` (baseline only) reuses a tool part's result across tasks that
    share it — thirteen tasks need one whole-tree mypy run, not thirteen."""
    parts = split_command(command)
    cwd = workdir
    out: list[dict] = []
    stopped = None
    for part in parts:
        if stopped:
            out.append({"cmd": part, "kind": "not-run", "reason": stopped})
            continue
        info = classify_part(part, cwd)
        rel_cwd = _rel(str(cwd), root, cwd)
        if info["kind"] == "cd":
            target = (cwd / os.path.expanduser(info["dir"]))
            rec = {"cmd": part, "kind": "cd", "cwd": rel_cwd, "exit_code": 0}
            if not target.is_dir():
                rec["exit_code"] = 1
                stopped = f"`{part}` failed — no such directory"
            else:
                cwd = target
            out.append(rec)
            continue
        if at_base and _names_hidden_file(part, hidden_names):
            # A hidden test cannot exist at base: an acceptance part, never
            # baselined. In the cell it is graded on its own merits.
            out.append({"cmd": part, "kind": info["kind"], "tool": info.get("tool"),
                        "cwd": rel_cwd, "acceptance": True, "failures": {},
                        "passed": [], "exit_code": None})
            continue
        if info["kind"] == "tool":
            memo_key = (rel_cwd, part, (env or {}).get("PATH", ""))
            if memo is not None and memo_key in memo:
                rec = json.loads(json.dumps(memo[memo_key]))
            else:
                rec = run_tool_part(part, info["tool"], cwd, root, env, timeout)
                rec.update({"cmd": part, "kind": "tool", "cwd": rel_cwd})
                if memo is not None:
                    memo[memo_key] = rec
            out.append(rec)
            continue
        started = time.monotonic()
        try:
            r = subprocess.run(["bash", "-c", part], cwd=str(cwd), env=env,
                               capture_output=True, text=True, timeout=timeout)
            code, tail = r.returncode, _tail(r.stdout + r.stderr, 400)
        except subprocess.TimeoutExpired:
            code, tail = None, f"timeout after {timeout}s"
        out.append({"cmd": part, "kind": "opaque", "cwd": rel_cwd, "exit_code": code,
                    "output_tail": tail,
                    "duration_s": round(time.monotonic() - started, 2)})
        if code != 0:
            stopped = f"`{part}` exited {code}"
    return out


def baseline_gate(task_id: str, gate_key: str, command: str, workdir: Path, root: Path,
                  env: dict | None, timeout: int, hidden_names: list[str],
                  memo: dict | None = None) -> tuple[dict, list[str]]:
    """Run one gate at base. Returns (record, refusals)."""
    parts = _run_parts(command, workdir, root, env, timeout, hidden_names, at_base=True,
                       memo=memo)
    problems: list[str] = []
    for p in parts:
        if p.get("acceptance"):
            continue
        if p["kind"] == "cd" and p.get("exit_code"):
            problems.append(f"{task_id}: grader.{gate_key} part `{p['cmd']}` fails at base "
                            f"(no such directory) — fix the command")
        elif p["kind"] == "tool" and p.get("tool_error"):
            problems.append(
                f"{task_id}: grader.{gate_key} part `{p['cmd']}` is broken at base — "
                f"{p['tool_error']}. The grading environment cannot run it; fix "
                f"grader_setup (or the command). Evidence: {p.get('output_tail', '')[-300:]}")
        elif p["kind"] == "opaque" and p.get("exit_code") != 0:
            problems.append(
                f"base is red for {task_id} and `{p['cmd']}` is not differential-capable "
                f"(exit {p.get('exit_code')}) — narrow the command to one of "
                f"{', '.join(SUPPORTED_TOOLS)} or fix it at base. "
                f"Evidence: {p.get('output_tail', '')[-300:]}")
        elif p["kind"] == "not-run":
            pass   # the part that stopped the chain already produced the refusal
    return {"command": command, "parts": parts}, problems


def _lost_tests(base: dict, cell: dict) -> list[dict]:
    """Tests that PASSED at base and are no longer passing without being a
    (new) failure: deleted, deselected, skipped or xfailed — the ways a
    change can make a red test disappear instead of fixing it."""
    if "passed" not in base:
        return []
    cell_passed = set(cell.get("passed") or [])
    cell_failed = set(cell.get("failures") or {})
    skipped, xfailed = set(cell.get("skipped") or []), set(cell.get("xfailed") or [])
    lost = []
    for tid in base.get("passed") or []:
        if tid in cell_passed or tid in cell_failed:
            continue
        lost.append({"test": tid, "now": ("skipped" if tid in skipped else
                                          "xfailed" if tid in xfailed else "missing")})
    return lost


def compare_part(base: dict, cell: dict) -> dict:
    """The differential verdict for one tool part."""
    bf, cf = base.get("failures") or {}, cell.get("failures") or {}
    new = []
    for key in sorted(cf):
        extra = cf[key] - bf.get(key, 0)
        if extra > 0:
            item = {"failure": key, "count": extra}
            if (cell.get("details") or {}).get(key):
                item["detail"] = cell["details"][key]
            new.append(item)
    fixed = sum(max(0, n - cf.get(key, 0)) for key, n in bf.items())
    lost = _lost_tests(base, cell)
    verdict = "pass"
    if cell.get("tool_error") or new or lost:
        verdict = "fail"
    out = {
        "cmd": cell.get("cmd"), "tool": cell.get("tool"), "cwd": cell.get("cwd"),
        "exit_code": cell.get("exit_code"), "duration_s": cell.get("duration_s"),
        "base_failures": sum(bf.values()), "cell_failures": sum(cf.values()),
        "new_failures": new[:NEW_FAILURES_CAP], "new_failures_total": sum(i["count"] for i in new),
        "fixed_failures": fixed, "verdict": verdict,
    }
    if "passed" in cell or "passed" in base:
        out.update({"base_passed": len(base.get("passed") or []),
                    "cell_passed": len(cell.get("passed") or []),
                    "lost_tests": lost[:NEW_FAILURES_CAP], "lost_tests_total": len(lost)})
    if cell.get("tool_error"):
        out["tool_error"] = cell["tool_error"]
        out["output_tail"] = cell.get("output_tail", "")
    return out


def grade_gate(gate_key: str, command: str, workdir: Path, root: Path, env: dict | None,
               timeout: int, base_gate: dict | None, base_sha: str) -> dict:
    """The differential gate: passed iff no part introduced a new failure,
    lost a base-passing test, broke its tool, or (opaque parts) exited
    non-zero. Missing/mismatched baseline is a FAIL with the reason — never
    a silent pass."""
    if not base_gate or base_gate.get("command") != command:
        return {"passed": False, "grading": GRADING_LABEL,
                "evidence": f"no baseline for grader.{gate_key} at {base_sha[:12]} — "
                            f"re-run preflight (the gate cannot be graded differentially "
                            f"without one)"}
    cell_parts = _run_parts(command, workdir, root, env, timeout, [], at_base=False)
    base_parts = base_gate.get("parts") or []
    graded, summary, ok = [], [], True
    for idx, cp in enumerate(cell_parts):
        bp = base_parts[idx] if idx < len(base_parts) else {}
        if cp["kind"] == "tool":
            if bp.get("kind") != "tool" and not bp.get("acceptance"):
                part = {"cmd": cp["cmd"], "verdict": "fail",
                        "tool_error": "baseline has no matching part — re-run preflight"}
            else:
                part = compare_part(bp, cp)
                if bp.get("acceptance"):
                    part["acceptance"] = True
            bits = (f"{part.get('tool')}: base={part.get('base_failures', 0)} "
                    f"cell={part.get('cell_failures', 0)} new={part.get('new_failures_total', 0)} "
                    f"fixed={part.get('fixed_failures', 0)}")
            if part.get("lost_tests_total"):
                bits += f" lost-tests={part['lost_tests_total']}"
            if part.get("tool_error"):
                bits += f" TOOL-ERROR({part['tool_error']})"
            summary.append(bits + (" ✓" if part["verdict"] == "pass" else " ✗"))
        elif cp["kind"] == "not-run":
            part = {"cmd": cp["cmd"], "verdict": "fail", "reason": cp.get("reason")}
            summary.append(f"`{cp['cmd']}` not run ({cp.get('reason')}) ✗")
        else:
            passed = cp.get("exit_code") == 0
            part = {"cmd": cp["cmd"], "kind": cp["kind"], "cwd": cp.get("cwd"),
                    "exit_code": cp.get("exit_code"),
                    "verdict": "pass" if passed else "fail"}
            if not passed:
                part["output_tail"] = cp.get("output_tail", "")
            if cp["kind"] == "opaque" or not passed:
                summary.append(f"`{cp['cmd']}` exit={cp.get('exit_code')} "
                               f"{'✓' if passed else '✗'}")
        ok = ok and part["verdict"] == "pass"
        graded.append(part)
    named = []
    for part in graded:
        for nf in part.get("new_failures") or []:
            named.append(f"NEW {nf['failure']}")
        for lt in part.get("lost_tests") or []:
            named.append(f"LOST {lt['test']} ({lt['now']})")
    evidence = (f"{GRADING_LABEL} vs base {base_sha[:12]} — " + "; ".join(summary)
                + ((" — " + " | ".join(named[:5])) if named else ""))
    return {"passed": ok, "grading": GRADING_LABEL, "evidence": evidence[:1200],
            "differential": {"base_sha": base_sha, "parts": graded}}


# ---------------------------------------------------------------------------
# grader_setup — the prepared grading environment
# ---------------------------------------------------------------------------

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def load_setup(set_meta: dict) -> list[dict]:
    """Validate the set's `grader_setup:` list. Each step:
         id        lowercase-kebab, unique
         run       shell, cwd = a pristine checkout at base_sha; `{env_dir}`
                   is replaced with the step's environment directory
         path      dirs (relative to {env_dir}) prepended to PATH, in order
         env       extra variables for grader commands ({env_dir} templated)
         link      checkout-relative paths the step creates INSIDE the
                   checkout (e.g. frontend/node_modules): moved into the
                   environment and symlinked back into every graded checkout
         manifests checkout-relative dependency manifests, content-hashed
                   into env.json for provenance"""
    raw = set_meta.get("grader_setup")
    if raw is None:
        return []
    if not isinstance(raw, list) or not raw:
        raise GradingError("grader_setup must be a non-empty list of steps")
    steps, seen = [], set()
    for i, st in enumerate(raw):
        if not isinstance(st, dict) or not st.get("id") or not st.get("run"):
            raise GradingError(f"grader_setup[{i}] needs 'id' and 'run'")
        sid = str(st["id"])
        if not _ID_RE.match(sid) or sid in seen:
            raise GradingError(f"grader_setup[{i}]: id {sid!r} must be unique lowercase-kebab")
        seen.add(sid)
        step = {"id": sid, "run": str(st["run"]).strip()}
        for key in ("path", "link", "manifests"):
            val = st.get(key) or []
            if not isinstance(val, list) or any(not isinstance(v, str) or not v for v in val):
                raise GradingError(f"grader_setup[{sid}].{key} must be a list of strings")
            if any(os.path.isabs(v) or ".." in Path(v).parts for v in val):
                raise GradingError(f"grader_setup[{sid}].{key} entries must be relative, "
                                   f"without '..'")
            step[key] = list(val)
        env = st.get("env") or {}
        if not isinstance(env, dict):
            raise GradingError(f"grader_setup[{sid}].env must be a mapping")
        step["env"] = {str(k): str(v) for k, v in env.items()}
        steps.append(step)
    return steps


def agent_env_enabled(set_meta: dict, steps: list[dict]) -> bool:
    """Equal-information switch. Default TRUE whenever a grader_setup is
    declared: the SAME prepared environment is put on PATH for the cell's
    agent in EVERY arm, so the chain's own /qa can run the project's tests
    instead of failing on missing dependencies."""
    if not steps:
        return False
    val = set_meta.get("agent_env", True)
    if not isinstance(val, bool):
        raise GradingError("agent_env must be true or false")
    return val


def task_setup_ids(task: dict, steps: list[dict]) -> list[str]:
    """Steps a task grades with: `grader.setup: [ids]`, default all, in the
    set's declared order (PATH order)."""
    ids = [s["id"] for s in steps]
    chosen = (task.get("grader") or {}).get("setup")
    if chosen is None:
        return ids
    if not isinstance(chosen, list) or any(c not in ids for c in chosen):
        raise GradingError(f"task {task.get('id')!r}: grader.setup {chosen!r} names a grading "
                           f"environment this set does not declare (grader_setup ids: "
                           f"{ids or 'none'}) — the task cannot be graded without it")
    return [c for c in chosen]


def step_key(sut: str, base_sha: str, step: dict) -> str:
    """base_sha fixes the manifests' content, so the key needs no checkout —
    a cache hit is instant. Manifest content hashes are still recorded in
    env.json as provenance."""
    return _sha256({"v": DIFFERENTIAL_VERSION, "sut": str(sut), "base_sha": base_sha,
                    "step": step, "platform": [platform.system(), platform.machine()]})


def env_dir_for(step: dict, key: str) -> Path:
    return envs_root() / f"{step['id']}-{key[:16]}"


def tree_fingerprint(root: Path) -> str:
    """Cheap integrity stamp of an environment: relpath + size + mtime of
    every file, bytecode/tool caches excluded."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _FINGERPRINT_SKIP_DIRS)
        for name in sorted(filenames):
            if name == _ENV_MARKER or name.endswith(".pyc"):
                continue
            full = os.path.join(dirpath, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            h.update(f"{os.path.relpath(full, root)}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def _set_writable(root: Path, writable: bool) -> None:
    """Environments are kept read-only between builds: a cell's agent that
    has the env on PATH cannot pip/npm-install into it by accident, and
    tools cannot dirty the fingerprint."""
    for dirpath, dirnames, filenames in os.walk(root):
        for name in ([os.curdir] if dirpath == str(root) else []) + dirnames + filenames:
            full = os.path.normpath(os.path.join(dirpath, name))
            try:
                if os.path.islink(full):
                    continue
                mode = stat.S_IMODE(os.lstat(full).st_mode)
                os.chmod(full, (mode | stat.S_IWUSR) if writable
                         else (mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)))
            except OSError:
                continue


def remove_env(env_dir: Path) -> None:
    if env_dir.exists():
        _set_writable(env_dir, True)
        shutil.rmtree(env_dir, ignore_errors=True)


def read_env_marker(env_dir: Path) -> dict | None:
    try:
        data = json.loads((env_dir / _ENV_MARKER).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def env_intact(env_dir: Path) -> bool:
    marker = read_env_marker(env_dir)
    return bool(marker) and marker.get("fingerprint") == tree_fingerprint(env_dir)


@contextlib.contextmanager
def _locked(path: Path):
    """Two preflights started together (both arms of a study) must not build
    the same environment twice or read a half-built one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def build_env(step: dict, key: str, sut: str, base_sha: str, checkout: Path,
              log=None) -> tuple[dict | None, str | None]:
    """Build one step into its environment directory. Returns (marker, None)
    or (None, refusal-with-evidence)."""
    env_dir = env_dir_for(step, key)
    remove_env(env_dir)
    env_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    if log:
        log(f"grader_setup[{step['id']}]: building {env_dir} …")
    cmd = step["run"].replace("{env_dir}", str(env_dir))
    try:
        r = subprocess.run(["bash", "-c", cmd], cwd=str(checkout), capture_output=True,
                           text=True, timeout=SETUP_TIMEOUT_S, env=hermetic_env(os.environ))
        code, tail = r.returncode, _tail(r.stdout + "\n" + r.stderr, 600)
    except subprocess.TimeoutExpired:
        code, tail = None, f"timeout after {SETUP_TIMEOUT_S}s"
    if code != 0:
        remove_env(env_dir)
        return None, (f"grader_setup[{step['id']}] failed (exit {code}) — the grading "
                      f"environment cannot be prepared, so no cell could be graded. "
                      f"Command: {step['run'][:200]} | Evidence: {tail}")
    for rel in step["link"]:
        src = checkout / rel
        if not src.exists():
            remove_env(env_dir)
            return None, (f"grader_setup[{step['id']}]: link path {rel!r} was not created "
                          f"by the step — nothing to carry into the environment")
        dest = env_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
    for rel in step["path"]:
        if not (env_dir / rel).is_dir():
            remove_env(env_dir)
            return None, (f"grader_setup[{step['id']}]: path entry {rel!r} does not exist "
                          f"under the built environment")
    manifests = {}
    for rel in step["manifests"]:
        f = checkout / rel
        manifests[rel] = (hashlib.sha256(f.read_bytes()).hexdigest() if f.is_file() else None)
    _set_writable(env_dir, False)
    marker = {"schema_version": 1, "id": step["id"], "key": key, "sut": str(sut),
              "base_sha": base_sha, "step": step, "manifests": manifests,
              "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "build_seconds": round(time.monotonic() - started, 1),
              "fingerprint": tree_fingerprint(env_dir)}
    os.chmod(env_dir, stat.S_IMODE(os.lstat(env_dir).st_mode) | stat.S_IWUSR)
    (env_dir / _ENV_MARKER).write_text(json.dumps(marker, indent=2, sort_keys=True))
    os.chmod(env_dir, stat.S_IMODE(os.lstat(env_dir).st_mode) & ~stat.S_IWUSR)
    return marker, None


def env_info(step: dict, key: str, marker: dict | None, state: str) -> dict:
    env_dir = env_dir_for(step, key)
    return {"id": step["id"], "key": key, "dir": str(env_dir), "state": state,
            "path": [str(env_dir / p) for p in step["path"]],
            "env": {k: v.replace("{env_dir}", str(env_dir)) for k, v in step["env"].items()},
            "links": [{"rel": rel, "target": str(env_dir / rel)} for rel in step["link"]],
            "build_seconds": (marker or {}).get("build_seconds")}


def ensure_envs(sut: str, base_sha: str, steps: list[dict], get_checkout, build: bool,
                log=None, not_built: str = "not-built (dry run)") -> tuple[dict, list[str]]:
    """{step id → env info}, refusals. `build=False` (dry run) never touches
    the disk beyond reading markers."""
    infos: dict[str, dict] = {}
    problems: list[str] = []
    for step in steps:
        key = step_key(sut, base_sha, step)
        env_dir = env_dir_for(step, key)
        if not build:
            marker = read_env_marker(env_dir)
            infos[step["id"]] = env_info(step, key, marker, "cached" if marker else not_built)
            continue
        with _locked(envs_root() / f".lock-{step['id']}-{key[:16]}"):
            if env_intact(env_dir):
                infos[step["id"]] = env_info(step, key, read_env_marker(env_dir), "cached")
                continue
            state = "rebuilt (modified since build)" if read_env_marker(env_dir) else "built"
            try:
                checkout = get_checkout()
            except Exception as exc:   # noqa: BLE001 — surfaced as a refusal
                problems.append(f"grader_setup[{step['id']}]: cannot check out the SUT at "
                                f"{base_sha[:12]} to build the environment — {exc}")
                continue
            marker, problem = build_env(step, key, sut, base_sha, checkout, log)
            if problem:
                problems.append(problem)
                continue
            infos[step["id"]] = env_info(step, key, marker, state)
    return infos, problems


def hermetic_env(base_env: dict) -> dict:
    """The operator's own interpreter overrides must not reach a prepared
    environment — neither when it is BUILT nor when it is USED.

    A PYTHONPATH pointing at another Python's site-packages both shadows the
    venv's packages at grade time and, worse, makes `pip install` report
    "Requirement already satisfied" and install NOTHING into the venv: the
    cached environment silently lacks the SUT's dependencies, which is the
    exact failure this module exists to eliminate."""
    env = dict(base_env)
    for leaked in ("PYTHONPATH", "PYTHONHOME"):
        env.pop(leaked, None)
    return env


def compose_env(base_env: dict, infos: list[dict]) -> dict:
    """Child env with the selected environments first on PATH, in order."""
    env = hermetic_env(base_env)
    paths = [p for info in infos for p in info["path"]]
    if paths:
        env["PATH"] = os.pathsep.join(paths + [env.get("PATH", "")])
    for info in infos:
        env.update(info["env"])
    return env


def link_into_checkout(checkout: Path, infos: list[dict]) -> list[str]:
    """Symlink the environments' `link` paths into a checkout (excluded from
    git so they never reach a diff). A real directory the cell created at the
    same path is left alone and reported."""
    notes = []
    for info in infos:
        for ln in info["links"]:
            dest = checkout / ln["rel"]
            if dest.is_symlink():
                dest.unlink()
            elif dest.exists():
                notes.append(f"{ln['rel']}: occupied by the cell's own files — graded with them")
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.symlink(ln["target"], dest)
            _git_exclude(checkout, ln["rel"])
    return notes


def _git_exclude(checkout: Path, rel: str) -> None:
    if not (checkout / ".git").is_dir():
        return
    info = checkout / ".git" / "info"
    info.mkdir(parents=True, exist_ok=True)
    exclude = info / "exclude"
    existing = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
    entry = "/" + rel.strip("/")
    if entry not in existing.splitlines():
        with open(exclude, "a", encoding="utf-8") as fh:
            fh.write(("" if existing.endswith("\n") or not existing else "\n") + entry + "\n")


# ---------------------------------------------------------------------------
# Baseline at base — cached per (sut, base_sha, grader definition, env keys)
# ---------------------------------------------------------------------------

def baseline_key(sut: str, base_sha: str, task: dict, env_keys: dict,
                 hidden_names: list[str]) -> str:
    grader = task.get("grader") or {}
    return _sha256({"v": DIFFERENTIAL_VERSION, "sut": str(sut), "base_sha": base_sha,
                    "task": task.get("id"), "workdir": task.get("workdir") or ".",
                    "cmd": grader.get("cmd"), "suite_cmd": grader.get("suite_cmd"),
                    "envs": env_keys, "hidden": hidden_names})


def baseline_path(task_id: str, key: str) -> Path:
    return baselines_root() / f"{task_id}-{key[:16]}.json"


def load_baseline(task_id: str, key: str) -> dict | None:
    try:
        data = json.loads(baseline_path(task_id, key).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("key") == key else None


def compute_baseline(task: dict, key: str, sut: str, base_sha: str, checkout: Path,
                     env: dict | None, env_keys: dict, hidden_names: list[str],
                     links: list[dict], memo: dict | None = None) -> tuple[dict | None, list[str]]:
    """Run the task's baselined gates in the pristine base checkout. A
    refusal writes NO baseline (the next preflight re-examines it)."""
    grader = task.get("grader") or {}
    workdir = checkout / (task.get("workdir") or ".")
    link_into_checkout(checkout, links)
    gates, problems = {}, []
    started = time.monotonic()
    # The baseline must see the SAME variables the cell will (grade_cell's
    # `genv`), or a self-differencing grader script is judged on an
    # environment it never runs in. tests/benchmark/lint-no-new-errors.sh
    # reads EVAL_BASE_SHA and, unset, prints "EVAL_BASE_SHA is not set" and
    # exits 1 — at BASE. It is an opaque part, and an opaque part that is red
    # at base is a preflight REFUSAL, so every task using that mechanism was
    # rejected with "not differential-capable" — blaming the command for the
    # one thing it actually does. A correct mechanism refused for a
    # misleading reason; the same "looks rigorous, punishes the right answer"
    # shape the gates themselves are written to avoid.
    #
    # EVAL_CHECKOUT points at the BASE checkout here, which is what makes the
    # semantics right rather than merely quiet: at base the script diffs
    # base-against-base, finds no changed files, reports the gate vacuous and
    # exits 0 — a true statement about the base, not a suppressed error.
    benv = {**(env if env is not None else os.environ),
            "EVAL_BASE_SHA": base_sha, "EVAL_CHECKOUT": str(checkout)}
    for gate_key, _name, timeout in GATE_KEYS:
        command = grader.get(gate_key)
        if not gate_needs_baseline(gate_key, command):
            continue
        rec, probs = baseline_gate(str(task["id"]), gate_key, str(command), workdir, checkout,
                                   benv, timeout, hidden_names, memo)
        gates[gate_key] = rec
        problems.extend(probs)
    if problems:
        return None, problems
    data = {"schema_version": 1, "grading": GRADING_LABEL, "key": key,
            "task": task["id"], "sut": str(sut), "base_sha": base_sha, "envs": env_keys,
            "computed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_s": round(time.monotonic() - started, 1), "gates": gates}
    path = baseline_path(str(task["id"]), key)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    os.replace(tmp, path)
    return data, []


def baseline_summary(baseline: dict) -> str:
    """'green at base' / 'red at base: ruff 36, mypy 605, pytest 157 failing
    (184 passing)' — one line per task for the preflight report."""
    bits, red = [], False
    for gate_key, _name, _t in GATE_KEYS:
        for p in (baseline.get("gates", {}).get(gate_key) or {}).get("parts", []):
            if p.get("acceptance"):
                bits.append(f"`{p['cmd'][:40]}` acceptance (hidden test — not baselined)")
            elif p.get("kind") == "tool":
                n = sum((p.get("failures") or {}).values())
                red = red or n > 0
                extra = f" ({len(p['passed'])} passing)" if "passed" in p else ""
                if "passed" in p and not p["passed"] and not n:
                    # e.g. jest --passWithNoTests with a -t pattern that matches
                    # nothing: exit 0, zero tests — the gate would grade nothing.
                    extra += " — WARNING: selects 0 tests at base, this part grades nothing"
                bits.append(f"{p['tool']} {n}{extra}")
            elif p.get("kind") == "opaque":
                bits.append(f"`{p['cmd'][:40]}` exit 0")
    head = "RED at base — graded differentially (no NEW failures)" if red else "green at base"
    return f"{head}: " + ", ".join(bits) if bits else head
