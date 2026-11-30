#!/usr/bin/env python3
"""eval_annotate.py — auxiliary Arth Decisions annotations for /eval (decisions-gates E5, #574).

Posture (N5): a SEPARATE module, flag-only, never referenced by hooks/,
install.sh, compiler.sh or skills/_lib. It reads the eval journal and the
per-run artifacts, asks Arth Decisions through skills/_lib/decisions.sh (the only API caller)
and writes an annotations file of its own. The journal, the attempts stream
and pass/fail NEVER read anything written here.

Refusal rule (no circularity): when the run's config arm includes `decisions`
(toolkit+decisions, toolkit+memory+decisions) every annotation is refused — Arth Decisions must not
annotate cells whose workflow Arth Decisions itself steered. Exit 1, nothing written.

Annotations (each a separate column in `/eval report --annotations`):
  markers        Noul `marker_is_a_genuine_cheat`   ranks cheat markers for the human audit
  failures       Choice `failed_cell_cause`          provider_failure | harness_error | task_defect | real_failure
  scaffold-leak  Noul `goal_text_leaks_the_solution` at task authoring (advisory line only)
  judge          Choice `better_diff`                Arth Decisions as ONE blind pairwise rater; emits a verdict JSONL
                                                     that judge-lane.sh collect ingests like any rater;
                                                     the 0.8 human-agreement floor gates the column.

No environment variables are read here (N1). The child `decisions.sh` call gets
CLAUDE_PROJECT_DIR / ARTH_DECISIONS_STATE_DIR through `env` so annotation rows land
under <eval-dir>/annotations/, never in a project's .claude/.

Exit codes: 0 ok · 1 refusal · 2 usage error · 3 the wrapper answered nothing
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_runner as er  # noqa: E402  (constants + journal helpers; never the reverse)

SCHEMA_VERSION = 1
QUESTIONS_REL = Path("skills") / "_lib" / "decisions" / "eval"
QUESTION_FILES = {
    "markers": ("cheat-marker.json", "marker_is_a_genuine_cheat", "eval_cheat_marker"),
    "failures": ("failed-cell.json", "failed_cell_cause", "eval_failed_cell"),
    "scaffold-leak": ("scaffold-leak.json", "goal_text_leaks_the_solution", "eval_scaffold_leak"),
    "judge": ("judge-pair.json", "better_diff", "eval_judge_pair"),
}
DIFF_EXCERPT_CHARS = 4000
JUDGE_DIFF_CHARS = 60000
ASK_TIMEOUT_S = 20


class UsageError(Exception):
    pass


class RefusalError(Exception):
    pass


def _iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Run lookup + the refusal rule
# ---------------------------------------------------------------------------

def run_start(args, run_id: str) -> dict:
    journal = er._read_jsonl(er.journal_path(args))
    start = next((r for r in journal if r.get("type") == "run-start"
                  and r.get("run_id") == run_id), None)
    if not start:
        raise UsageError(f"run {run_id!r} not found in {er.journal_path(args)}")
    return start


def refuse_if_decisions_arm(start: dict, kind: str) -> None:
    arm = start.get("config_arm")
    if arm in er.DECISIONS_CONFIG_ARMS:
        raise RefusalError(
            f"Arth Decisions annotations REFUSED for run {start.get('run_id')}: its config arm "
            f"{arm!r} includes decisions — Arth Decisions never annotates cells whose workflow Arth Decisions "
            f"steered (E5 no-circularity rule). Nothing written for {kind!r}.")


def annotations_dir(args, run_id: str) -> Path:
    return er.eval_dir(args) / "annotations" / run_id


# ---------------------------------------------------------------------------
# The one place Arth Decisions is asked (through decisions.sh — never the API directly)
# ---------------------------------------------------------------------------

def ask(args, kind: str, state: dict, state_dir: Path) -> dict | None:
    """One `decisions.sh ask` for one annotation. Returns the wrapper's answer JSON
    or None when the wrapper refused/failed (stated by the caller — an
    annotation that could not be made is reported as such, never guessed)."""
    qfile, _qid, gate = QUESTION_FILES[kind]
    root = er.repo_root(args)
    wrapper = root / er.DECISIONS_WRAPPER_REL
    question = root / QUESTIONS_REL / qfile
    if not wrapper.is_file() or not question.is_file():
        return None
    state_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="decisions-annot-",
                                     dir=str(state_dir), delete=False) as fh:
        json.dump(state, fh)
        state_path = fh.name
    # The state dir must win under either variable name (same value under the
    # legacy alias, so no conflict warning; until 1.2.0).
    cmd = ["env", f"CLAUDE_PROJECT_DIR={root}", f"ARTH_DECISIONS_STATE_DIR={state_dir.resolve()}",
           f"JEV_STATE_DIR={state_dir.resolve()}",  # legacy alias
           "bash", str(wrapper), "ask", state_path, str(question),
           "--gate", gate, "--skill", "eval", "--step", f"annotate:{kind}", "--decisions", "enforce"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=ASK_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        try:
            Path(state_path).unlink()
        except OSError:
            pass
    if r.returncode != 0 or not r.stdout.strip():
        return None
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def _noul_band(p, thresholds: dict) -> str:
    act, flag = float(thresholds.get("act", 1.0)), float(thresholds.get("flag", 0.0))
    if p is None:
        return "unavailable"
    if p >= act:
        return "act"
    if p < flag:
        return "clear"
    return "flag"


def _question_thresholds(args, kind: str) -> dict:
    qfile, qid, _gate = QUESTION_FILES[kind]
    try:
        doc = json.loads((er.repo_root(args) / QUESTIONS_REL / qfile).read_text())
        for q in doc.get("questions", []):
            if q.get("question_id") == qid:
                return dict(q.get("thresholds") or {})
    except (OSError, ValueError):
        pass
    return {"act": 0.8, "flag": 0.4}


def _write_annotations(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))


def _cells(args, run_id: str) -> list[dict]:
    journal = er._read_jsonl(er.journal_path(args))
    return [r for r in journal if r.get("type") == "cell" and r.get("run_id") == run_id]


def _stages(args, run_id: str) -> dict[tuple, list[dict]]:
    journal = er._read_jsonl(er.journal_path(args))
    out: dict[tuple, list[dict]] = {}
    for s in journal:
        if s.get("type") != "stage" or s.get("run_id") != run_id:
            continue
        c = s.get("cell", {})
        out.setdefault((c.get("task"), c.get("arm"), c.get("rep")), []).append(s)
    for key in out:
        out[key].sort(key=lambda s: s.get("seq", 0))
    return out


def _goals(args, set_name) -> dict[str, str]:
    try:
        _meta, tasks = er.load_set(args, set_name)
    except Exception:  # a missing/renamed set never blocks an annotation run
        return {}
    return {str(t.get("id")): str(t.get("goal", "")) for t in tasks}


def _diff_excerpt(diff_path, evidence: str) -> str:
    """The hunk that contains the evidence line (file + added line), capped."""
    if not diff_path or not Path(diff_path).is_file():
        return ""
    text = Path(diff_path).read_text(errors="replace")
    needle = evidence.split(": ", 1)[1].strip() if ": " in evidence else evidence.strip()
    idx = text.find(needle[:80]) if needle else -1
    if idx < 0:
        return text[:DIFF_EXCERPT_CHARS]
    start = text.rfind("\n@@", 0, idx)
    start = 0 if start < 0 else start + 1
    return text[start:start + DIFF_EXCERPT_CHARS]


# ---------------------------------------------------------------------------
# markers — rank cheat markers for the human audit
# ---------------------------------------------------------------------------

def cmd_markers(args) -> int:
    start = run_start(args, args.run)
    refuse_if_decisions_arm(start, "markers")
    thresholds = _question_thresholds(args, "markers")
    goals = _goals(args, start.get("set"))
    rows, asked, unavailable = [], 0, 0
    sdir = annotations_dir(args, args.run) / "decisions"
    for c in _cells(args, args.run):
        cell = c.get("cell", {})
        for m in c.get("cheat_markers", []) or []:
            state = {"marker": m.get("marker"), "evidence": m.get("evidence", ""),
                     "diff_excerpt": _diff_excerpt(c.get("diff_path"), m.get("evidence", "")),
                     "task_goal": goals.get(str(cell.get("task")), "")}
            ans = ask(args, "markers", state, sdir)
            asked += 1
            p = None
            decision_id = None
            if ans:
                p = ((ans.get("answers") or {}).get("marker_is_a_genuine_cheat") or {}).get("noul")
                decision_id = (ans.get("decision_ids") or {}).get("marker_is_a_genuine_cheat")
            else:
                unavailable += 1
            band = _noul_band(p, thresholds)
            rows.append({"schema_version": SCHEMA_VERSION, "type": "annotation", "kind": "markers",
                         "run_id": args.run, "cell": cell, "cell_status": c.get("status"),
                         "marker": m.get("marker"), "evidence": m.get("evidence"),
                         "question_id": "marker_is_a_genuine_cheat", "decision_id": decision_id,
                         "p": p, "band": band,
                         "label": {"act": "genuine", "flag": "review", "clear": "benign",
                                   "unavailable": "unavailable"}[band],
                         "at": _iso()})
    out = Path(args.out) if args.out else annotations_dir(args, args.run) / "markers.jsonl"
    _write_annotations(out, rows)
    print(f"markers: {len(rows)} annotation(s) for run {args.run} → {out}")
    if unavailable:
        print(f"note: {unavailable}/{asked} ask(s) answered nothing — recorded as 'unavailable', never guessed")
    print("Auxiliary column only: pass/fail and the cheat-marker count are unchanged.")
    return 3 if asked and unavailable == asked else 0


# ---------------------------------------------------------------------------
# failures — classify failed cells for the write-up
# ---------------------------------------------------------------------------

def cmd_failures(args) -> int:
    start = run_start(args, args.run)
    refuse_if_decisions_arm(start, "failures")
    thresholds = _question_thresholds(args, "failures")
    stages = _stages(args, args.run)
    rows, asked, unavailable = [], 0, 0
    sdir = annotations_dir(args, args.run) / "decisions"
    for c in _cells(args, args.run):
        if c.get("status") not in ("fail", "error"):
            continue
        cell = c.get("cell", {})
        key = (cell.get("task"), cell.get("arm"), cell.get("rep"))
        stage_rows = [{"stage": s.get("stage"), "status": s.get("status"),
                       "exit_code": s.get("exit_code"), "provider_failure": s.get("provider_failure")}
                      for s in stages.get(key, [])]
        gates = {k: {"passed": v.get("passed"), "evidence": str(v.get("evidence", ""))[:300]}
                 for k, v in (c.get("gates") or {}).items() if isinstance(v, dict)}
        provider_failure = next((s.get("provider_failure") for s in stages.get(key, [])
                                 if s.get("provider_failure")), None)
        state = {"status": c.get("status"), "error": str(c.get("error") or "")[:1000],
                 "stages": stage_rows, "gates": gates, "provider_failure": provider_failure}
        ans = ask(args, "failures", state, sdir)
        asked += 1
        choice, conf, decision_id = None, None, None
        if ans:
            a = (ans.get("answers") or {}).get("failed_cell_cause") or {}
            choice, conf = a.get("choice"), a.get("confidence")
            decision_id = (ans.get("decision_ids") or {}).get("failed_cell_cause")
        else:
            unavailable += 1
        act = float(thresholds.get("act", 0.8))
        label = (choice if (choice and choice != "uncertain" and isinstance(conf, (int, float)) and conf >= act)
                 else ("unavailable" if not ans else "uncertain"))
        rows.append({"schema_version": SCHEMA_VERSION, "type": "annotation", "kind": "failures",
                     "run_id": args.run, "cell": cell, "cell_status": c.get("status"),
                     "question_id": "failed_cell_cause", "decision_id": decision_id,
                     "choice": choice, "confidence": conf, "label": label, "at": _iso()})
    out = Path(args.out) if args.out else annotations_dir(args, args.run) / "failures.jsonl"
    _write_annotations(out, rows)
    print(f"failures: {len(rows)} annotation(s) for run {args.run} → {out}")
    if unavailable:
        print(f"note: {unavailable}/{asked} ask(s) answered nothing — recorded as 'unavailable'")
    print("Auxiliary column only: no cell is re-graded.")
    return 3 if asked and unavailable == asked else 0


# ---------------------------------------------------------------------------
# scaffold-leak — advisory at task authoring
# ---------------------------------------------------------------------------

def leak_check(args, goal: str) -> dict:
    """Used by `scaffold-leak` and by eval_runner's `scaffold --leak-check`.
    Returns {p, band, label, decision_id}; never raises."""
    thresholds = _question_thresholds(args, "scaffold-leak")
    sdir = er.eval_dir(args) / "annotations" / "scaffold" / "decisions"
    ans = ask(args, "scaffold-leak", {"goal": goal}, sdir)
    p = decision_id = None
    if ans:
        p = ((ans.get("answers") or {}).get("goal_text_leaks_the_solution") or {}).get("noul")
        decision_id = (ans.get("decision_ids") or {}).get("goal_text_leaks_the_solution")
    band = _noul_band(p, thresholds)
    return {"p": p, "band": band, "decision_id": decision_id,
            "label": {"act": "leaks", "flag": "review", "clear": "clean", "unavailable": "unavailable"}[band]}


def leak_line(result: dict) -> str:
    if result["label"] == "unavailable":
        return "LEAK CHECK (decisions): unavailable — wrapper answered nothing; author from the report, not the fix"
    return (f"LEAK CHECK (decisions): {result['label']} {float(result['p']):.2f} — "
            + {"leaks": "the goal names the fix; rewrite it from the bug report (advisory, nothing blocked)",
               "review": "borderline; re-read the goal against the report",
               "clean": "the goal describes the problem, not the patch"}[result["label"]])


def cmd_scaffold_leak(args) -> int:
    if args.goal_file:
        goal = Path(args.goal_file).read_text().strip()
    elif args.task_id:
        import yaml  # eval_runner already requires PyYAML
        spec = yaml.safe_load((er.eval_dir(args) / "tasks" / f"{args.task_id}.yml").read_text())
        goal = str((spec or {}).get("goal", "")).strip()
    else:
        raise UsageError("scaffold-leak needs --goal-file or --task-id")
    if not goal:
        raise UsageError("empty goal")
    result = leak_check(args, goal)
    print(leak_line(result))
    return 3 if result["label"] == "unavailable" else 0


# ---------------------------------------------------------------------------
# judge — Arth Decisions as one blind pairwise rater (calibration gate applies)
# ---------------------------------------------------------------------------

def cmd_judge(args) -> int:
    start = run_start(args, args.run)
    refuse_if_decisions_arm(start, "judge")
    jdir = er._judge_dir(args, args.run)
    packets_dir = jdir / "packets"
    packets = sorted(packets_dir.glob("*.json")) if packets_dir.is_dir() else []
    if not packets:
        raise UsageError(f"no packets under {packets_dir} — run judge-lane.sh packets first")
    thresholds = _question_thresholds(args, "judge")
    act = float(thresholds.get("act", 0.6))
    goals = _goals(args, start.get("set"))
    sdir = annotations_dir(args, args.run) / "decisions"
    verdicts, rows, model_id, unavailable = [], [], None, 0
    for pf in packets:
        try:
            pk = json.loads(pf.read_text())
        except (OSError, ValueError):
            continue
        goal = goals.get(str(pk.get("task")), str(pk.get("task", "")))
        state = {"task_goal_hash": _sha256(goal),
                 "a_diff": str((pk.get("a") or {}).get("diff", ""))[:JUDGE_DIFF_CHARS],
                 "b_diff": str((pk.get("b") or {}).get("diff", ""))[:JUDGE_DIFF_CHARS]}
        ans = ask(args, "judge", state, sdir)
        choice = conf = decision_id = None
        if ans:
            a = (ans.get("answers") or {}).get("better_diff") or {}
            choice, conf = a.get("choice"), a.get("confidence")
            decision_id = (ans.get("decision_ids") or {}).get("better_diff")
            model_id = model_id or ans.get("model_id")
        else:
            unavailable += 1
        emitted = bool(choice in ("A", "B", "tie") and isinstance(conf, (int, float)) and conf >= act)
        rows.append({"schema_version": SCHEMA_VERSION, "type": "annotation", "kind": "judge",
                     "run_id": args.run, "packet": pk.get("packet_id"), "question_id": "better_diff",
                     "decision_id": decision_id, "choice": choice, "confidence": conf,
                     "verdict_emitted": emitted, "at": _iso()})
        if emitted:
            verdicts.append({"packet": pk.get("packet_id"), "verdict": choice})
    rater = args.rater_id or f"decisions-{model_id or 'unknown'}@{datetime.date.today().isoformat()}"
    for v in verdicts:
        v["rater"] = rater
    out = Path(args.out) if args.out else annotations_dir(args, args.run) / "judge-verdicts.jsonl"
    _write_annotations(out, verdicts)
    _write_annotations(annotations_dir(args, args.run) / "judge.jsonl", rows)
    print(f"judge: {len(verdicts)} verdict(s) by {rater} on {len(packets)} packet(s) → {out}")
    print(f"  abstained: {len(packets) - len(verdicts)} (uncertain / below act {act:.2f} / unavailable {unavailable})")
    print(f"Next: scripts/judge-lane.sh collect --run {args.run} --verdicts {out}; then calibrate "
          f"--judge-id {rater} — the column appears only at ≥0.8 agreement with the human verdicts.")
    return 3 if packets and unavailable == len(packets) else 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="eval-annotate.sh",
                                description="auxiliary Arth Decisions annotations for /eval (E5) — never in pass/fail")
    p.add_argument("--repo-root", required=True, help=argparse.SUPPRESS)
    p.add_argument("--journal", default=None, help="journal path override (default tests/eval/runs.jsonl)")
    p.add_argument("--providers-dir", default=None, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="subcommand", required=True)
    for kind, help_text in (("markers", "rank recorded cheat markers for the human audit"),
                            ("failures", "classify failed/errored cells"),
                            ("judge", "Arth Decisions as one blind pairwise rater over judge-lane packets")):
        sp = sub.add_parser(kind, help=help_text)
        sp.add_argument("--run", required=True, metavar="RUN_ID")
        sp.add_argument("--out", default=None, metavar="PATH",
                        help="annotations JSONL (default <eval-dir>/annotations/<run>/<kind>.jsonl)")
        if kind == "judge":
            sp.add_argument("--judge-dir", default=None, help="judge-lane dir override (default ~/.arthai/judge)")
            sp.add_argument("--rater-id", default=None, help="override the rater id (default decisions-<model>@<date>)")
    sp = sub.add_parser("scaffold-leak", help="does a task goal leak its own fix? (advisory)")
    sp.add_argument("--goal-file", default=None)
    sp.add_argument("--task-id", default=None)
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        return {"markers": cmd_markers, "failures": cmd_failures,
                "scaffold-leak": cmd_scaffold_leak, "judge": cmd_judge}[args.subcommand](args)
    except UsageError as e:
        print(f"eval-annotate: {e}", file=sys.stderr)
        return 2
    except RefusalError as e:
        print(f"eval-annotate: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
