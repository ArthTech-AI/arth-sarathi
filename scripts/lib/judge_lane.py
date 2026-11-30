#!/usr/bin/env python3
"""
judge_lane.py — the rung-3 judge lane: pairwise blind packets, human verdict
collection, and the judge calibration gate.

Invoked ONLY via scripts/judge-lane.sh. Never imported or invoked from
hooks/, install.sh, compiler.sh, or skills/_lib (N5) — enforced by
tests/suites/mechanical/67.

Design (build-plan.md §3-W3 "Judge lane", tracker #520 step 8):

  * The judge lane is a SEPARATE report axis — deterministic gates remain
    the headline pass/fail and judge scores are never blended into them.
  * Pairwise-preferred over absolute scores; blind (arm identifiers
    stripped, A/B order randomized by a seeded RNG recorded in the packet).
  * Cross-family only: a judge model never rates its own family's output
    (family map derived from providers/*.yml descriptors; claude → anthropic).
  * Calibration gate in the pilot-study transcript_eval mold: the judge's
    verdicts are compared with the HUMAN's on a calibration subset, and
    below 0.8 agreement this tool REFUSES to emit judge-lane columns
    (`/eval report --chain` withholds the column without a calibrated
    record).
  * Judge model pinned by DATED id per study (`<model>@YYYY-MM-DD`).
  * No autonomous LLM judging lives here — verdicts (human and judge alike)
    are ingested via `collect`; this module never calls any model.

Subcommands:

  packets   — build blind pairwise packets from a run's journaled cells +
              diff artifacts. Writes <judge-dir>/<run>/packets/*.json
              (blind), keys/*.json (identity map, NOT for the rater), and
              manifest.json (seed, calibration subset).
  collect   — ingest verdicts (JSONL: {"packet","rater","verdict":"A|B|tie"})
              and rebuild results.jsonl with arm identities restored.
  calibrate — compute judge-vs-human agreement on the calibration subset for
              one dated judge id; refuses below the agreement floor and
              refuses same-family judging. Writes calibration.json.

No new environment variables (N1) — everything is a flag; the module reads
only HOME. Dependencies: python3 stdlib + PyYAML only.
"""

from __future__ import annotations

import argparse
import datetime
import itertools
import json
import random
import re
import sys
from pathlib import Path

import yaml

VERSION = "1.0.0"
SCHEMA_VERSION = 1

MIN_AGREEMENT = 0.8
DEFAULT_CALIBRATION_N = 10
DEFAULT_SEED = 8
VERDICTS = ("A", "B", "tie")

JUDGE_ID_RE = re.compile(r"^(?P<model>[A-Za-z0-9][A-Za-z0-9._:/-]*)@(?P<date>\d{4}-\d{2}-\d{2})$")


class UsageError(Exception):
    """Exit 2 — bad flags / malformed inputs."""


class RefusalError(Exception):
    """Exit 1 — a stated refusal (uncalibrated, same-family, thin data)."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


def _append_jsonl(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as f:
        f.write(json.dumps(record, sort_keys=True) + "\n")


def judge_run_dir(args) -> Path:
    base = Path(args.judge_dir) if args.judge_dir else \
        Path(Path.home()) / ".arthai" / "judge"
    return base / args.run


def journal_path(args) -> Path:
    if args.journal:
        return Path(args.journal)
    return Path(args.repo_root).resolve() / "tests" / "eval" / "runs.jsonl"


def load_descriptors(args) -> dict[str, dict]:
    pdir = Path(args.providers_dir) if args.providers_dir else \
        Path(args.repo_root).resolve() / "providers"
    if not pdir.is_dir():
        return {}
    out = {}
    for f in sorted(pdir.glob("*.yml")):
        try:
            data = yaml.safe_load(f.read_text())
        except yaml.YAMLError:
            continue
        if isinstance(data, dict):
            out[f.stem] = data
    return out


# ---------------------------------------------------------------------------
# Model family map — from descriptors, never hardcoded per provider
# ---------------------------------------------------------------------------

def model_family(name: str, descriptors: dict[str, dict]) -> str:
    """Family for an arm label ('claude', 'claude+bare-claude',
    'deepseek:deepseek-chat+toolkit+memory') or a judge model id
    ('glm-4.7', 'claude-opus-4-7'). A descriptor may pin `family:`
    explicitly; otherwise the provider stem's first token is the family
    (deepseek-fireworks → deepseek: same model, two hostings, one family)."""
    n = (name or "").strip().lower()
    base = n.split("+", 1)[0]            # strip config-arm suffix
    provider = base.split(":", 1)[0]     # strip model key
    if provider.startswith("claude") or "anthropic" in n:
        return "anthropic"
    doc = descriptors.get(provider)
    if isinstance(doc, dict):
        return str(doc.get("family") or provider.split("-")[0])
    for stem, doc in descriptors.items():
        fam = str(doc.get("family") or stem.split("-")[0])
        for key, model in (doc.get("models") or {}).items():
            ids = {str(key).lower(),
                   str((model or {}).get("model_id_dated", "")).lower()}
            ids.discard("")
            ids.discard("tbd-verify")
            if base in ids or any(base.startswith(i) or i.startswith(base)
                                  for i in ids):
                return fam
    return provider.split("-")[0]


# ---------------------------------------------------------------------------
# packets — blind pairwise comparison packets
# ---------------------------------------------------------------------------

def _scrub(text: str, identities: list[str]) -> str:
    """Strip arm identity from a diff before it goes into a blind packet.
    Longest identity first so 'claude+bare-claude' is scrubbed before
    'claude' would match inside it. Case-insensitive."""
    out = text
    for ident in sorted({i for i in identities if i}, key=len, reverse=True):
        out = re.sub(re.escape(ident), "[ARM]", out, flags=re.IGNORECASE)
    out = re.sub(r"eval:[A-Za-z0-9._+:-]+", "eval:[ARM]", out)
    return out


def cmd_packets(args) -> int:
    journal = _read_jsonl(journal_path(args))
    cells = [r for r in journal
             if r.get("type") == "cell" and r.get("run_id") == args.run
             and r.get("status") in ("pass", "fail")]
    if not cells:
        raise UsageError(f"run {args.run!r}: no graded cells in {journal_path(args)}")

    by_group: dict[tuple, dict[str, dict]] = {}
    missing_diffs = 0
    for c in cells:
        cell = c.get("cell", {})
        dp = c.get("diff_path")
        if not dp or not Path(dp).is_file():
            missing_diffs += 1
            continue
        by_group.setdefault((cell.get("task"), cell.get("rep")), {})[cell.get("arm")] = c

    arms_seen = sorted({a for g in by_group.values() for a in g})
    rng = random.Random(args.seed)
    out_dir = judge_run_dir(args)
    packets_dir = out_dir / "packets"
    keys_dir = out_dir / "keys"
    packets_dir.mkdir(parents=True, exist_ok=True)
    keys_dir.mkdir(parents=True, exist_ok=True)

    packet_ids = []
    for (task, rep), arms in sorted(by_group.items()):
        for arm_x, arm_y in itertools.combinations(sorted(arms), 2):
            cx, cy = arms[arm_x], arms[arm_y]
            flipped = rng.random() < 0.5
            first, second = ((arm_y, cy), (arm_x, cx)) if flipped else \
                            ((arm_x, cx), (arm_y, cy))
            pid = f"p-{task}-r{rep}-{len(packet_ids):03d}"
            diffs = []
            for _arm, c in (first, second):
                diffs.append(_scrub(Path(c["diff_path"]).read_text(), arms_seen))
            (packets_dir / f"{pid}.json").write_text(json.dumps({
                "schema_version": SCHEMA_VERSION,
                "packet_id": pid, "run_id": args.run,
                "task": task, "rep": rep,
                "seed": args.seed, "order_flipped_by_seeded_rng": True,
                "instructions": ("Blind pairwise comparison. Two candidate "
                                 "diffs for the same task. Reply with exactly "
                                 "one verdict: A, B, or tie — which diff is "
                                 "the better solution?"),
                "a": {"diff": diffs[0]}, "b": {"diff": diffs[1]},
            }, indent=2, sort_keys=True))
            (keys_dir / f"{pid}.json").write_text(json.dumps({
                "packet_id": pid,
                "a_arm": first[0], "b_arm": second[0],
                "a_status": first[1].get("status"),
                "b_status": second[1].get("status"),
            }, indent=2, sort_keys=True))
            packet_ids.append(pid)

    if not packet_ids:
        raise UsageError(f"run {args.run!r}: no comparable pairs (need ≥2 arms "
                         f"with diff artifacts per task×rep; "
                         f"{missing_diffs} cell(s) lacked a diff artifact)")

    cal_n = min(args.calibration, len(packet_ids))
    calibration = sorted(rng.sample(packet_ids, cal_n))
    (out_dir / "manifest.json").write_text(json.dumps({
        "schema_version": SCHEMA_VERSION, "run_id": args.run,
        "seed": args.seed, "packets": len(packet_ids),
        "packet_ids": packet_ids,
        "calibration_packets": calibration,
        "missing_diff_cells": missing_diffs,
        "created_at": _iso(),
        "note": ("packets/ is the rater's input (BLIND); keys/ restores arm "
                 "identity at collect time — do not show keys/ to a rater"),
    }, indent=2, sort_keys=True))
    print(f"{len(packet_ids)} blind packet(s) → {packets_dir}")
    print(f"calibration subset ({cal_n}): {', '.join(calibration)}")
    if missing_diffs:
        print(f"note: {missing_diffs} graded cell(s) had no diff artifact and "
              f"were left out — stated, never silent")
    print(f"Next: rate packets (human first), then: judge-lane.sh collect "
          f"--run {args.run} --verdicts <file>")
    return 0


# ---------------------------------------------------------------------------
# collect — ingest verdicts, restore identities
# ---------------------------------------------------------------------------

def cmd_collect(args) -> int:
    out_dir = judge_run_dir(args)
    keys_dir = out_dir / "keys"
    if not keys_dir.is_dir():
        raise UsageError(f"no keys/ under {out_dir} — run packets first")
    vpath = Path(args.verdicts)
    if not vpath.is_file():
        raise UsageError(f"verdicts file {vpath} not found")

    new = _read_jsonl(vpath)
    if not new:
        raise UsageError(f"{vpath}: no parseable verdict records "
                         f'(need JSONL: {{"packet","rater","verdict"}})')
    for rec in new:
        if rec.get("verdict") not in VERDICTS:
            raise UsageError(f"packet {rec.get('packet')!r}: verdict must be one "
                             f"of {VERDICTS}, got {rec.get('verdict')!r}")
        if not rec.get("packet") or not rec.get("rater"):
            raise UsageError(f"malformed verdict record: {rec}")
        _append_jsonl(out_dir / "verdicts.jsonl", {
            "packet": rec["packet"], "rater": rec["rater"],
            "verdict": rec["verdict"], "ingested_at": _iso()})

    # Rebuild results.jsonl from ALL ingested verdicts — last verdict per
    # (packet, rater) wins, so re-collection corrects instead of duplicating.
    latest: dict[tuple, dict] = {}
    for rec in _read_jsonl(out_dir / "verdicts.jsonl"):
        latest[(rec.get("packet"), rec.get("rater"))] = rec
    results = []
    skipped_no_key = 0
    for (pid, rater), rec in sorted(latest.items()):
        key_file = keys_dir / f"{pid}.json"
        if not key_file.is_file():
            skipped_no_key += 1
            continue
        key = json.loads(key_file.read_text())
        verdict = rec["verdict"]
        winner = key["a_arm"] if verdict == "A" else \
            key["b_arm"] if verdict == "B" else "tie"
        results.append({
            "schema_version": SCHEMA_VERSION,
            "packet": pid, "rater": rater, "verdict": verdict,
            "arm_a": key["a_arm"], "arm_b": key["b_arm"],
            "winner_arm": winner,
        })
    rpath = out_dir / "results.jsonl"
    rpath.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in results))
    print(f"ingested {len(new)} verdict(s); results.jsonl now has "
          f"{len(results)} de-anonymized record(s)")
    if skipped_no_key:
        print(f"note: {skipped_no_key} verdict(s) referenced unknown packets — skipped")
    print(f"Next: judge-lane.sh calibrate --run {args.run} --judge-id <model>@<date>")
    return 0


# ---------------------------------------------------------------------------
# calibrate — the 0.8 human-agreement gate + cross-family enforcement
# ---------------------------------------------------------------------------

def cmd_calibrate(args) -> int:
    m = JUDGE_ID_RE.match(args.judge_id or "")
    if not m:
        raise UsageError(f"--judge-id must be a DATED id '<model>@YYYY-MM-DD' "
                         f"(pinned per study), got {args.judge_id!r}")
    judge_model = m.group("model")

    out_dir = judge_run_dir(args)
    manifest_file = out_dir / "manifest.json"
    if not manifest_file.is_file():
        raise UsageError(f"no manifest.json under {out_dir} — run packets first")
    manifest = json.loads(manifest_file.read_text())
    calibration = set(manifest.get("calibration_packets", []))

    results = _read_jsonl(out_dir / "results.jsonl")
    human = {r["packet"]: r for r in results if r.get("rater") == "human"}
    judge = {r["packet"]: r for r in results if r.get("rater") == args.judge_id}
    if not judge:
        raise RefusalError(f"no verdicts by {args.judge_id!r} in results.jsonl — "
                           f"collect the judge's verdicts first")

    # Cross-family only — a judge never rates its own family's output.
    descriptors = load_descriptors(args)
    judge_family = model_family(judge_model, descriptors)
    excluded_same_family = 0
    admissible = {}
    for pid, rec in judge.items():
        fams = {model_family(rec.get("arm_a", ""), descriptors),
                model_family(rec.get("arm_b", ""), descriptors)}
        if judge_family in fams:
            excluded_same_family += 1
            continue
        admissible[pid] = rec
    if not admissible:
        _write_calibration(out_dir, args.judge_id, None, 0, False,
                           reason=f"cross-family violation: every packet rated by "
                                  f"{args.judge_id} contains {judge_family}-family "
                                  f"output (its own family)")
        print(f"REFUSED: {args.judge_id} is {judge_family}-family and every rated "
              f"packet contains {judge_family} output — a judge never rates its "
              f"own family (build-plan judge-lane rule). No judge-lane columns.",
              file=sys.stderr)
        return 1

    paired = [(pid, admissible[pid], human[pid])
              for pid in sorted(admissible)
              if pid in calibration and pid in human]
    if len(paired) < args.min_n:
        _write_calibration(out_dir, args.judge_id, None, len(paired), False,
                           reason=f"only {len(paired)} calibration packet(s) have "
                                  f"both a human and a judge verdict — need "
                                  f"≥{args.min_n}")
        print(f"REFUSED: {len(paired)} paired calibration verdict(s) < "
              f"{args.min_n} minimum — rate more calibration packets. "
              f"No judge-lane columns.", file=sys.stderr)
        return 1

    matches = sum(1 for _pid, j, h in paired if j["verdict"] == h["verdict"])
    agreement = round(matches / len(paired), 4)
    calibrated = agreement >= args.min_agreement
    _write_calibration(out_dir, args.judge_id, agreement, len(paired), calibrated,
                       excluded_same_family=excluded_same_family,
                       reason=None if calibrated else
                       f"agreement {agreement:.2f} < {args.min_agreement:.2f} floor")
    if calibrated:
        print(f"CALIBRATED: {args.judge_id} agrees with the human on "
              f"{matches}/{len(paired)} calibration packets "
              f"({agreement:.0%} ≥ {args.min_agreement:.0%}). Judge-lane column "
              f"unlocked for run {args.run} — a separate axis, never blended "
              f"into pass rate.")
        if excluded_same_family:
            print(f"note: {excluded_same_family} same-family packet(s) excluded "
                  f"from the judge's admissible set (cross-family only)")
        return 0
    print(f"REFUSED: {args.judge_id} agrees {matches}/{len(paired)} "
          f"({agreement:.0%}) — below the {args.min_agreement:.0%} calibration "
          f"floor. Judge-lane columns are withheld (scores would ship marked "
          f"uncalibrated/directional at best; this tool refuses to emit them).",
          file=sys.stderr)
    return 1


def _write_calibration(out_dir: Path, judge_id: str, agreement, n: int,
                       calibrated: bool, reason: str | None = None,
                       excluded_same_family: int = 0) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    rec = {"schema_version": SCHEMA_VERSION, "judge_id": judge_id,
           "agreement": agreement, "n": n, "calibrated": calibrated,
           "min_agreement": MIN_AGREEMENT,
           "excluded_same_family": excluded_same_family,
           "computed_at": _iso()}
    if reason:
        rec["reason"] = reason
    (out_dir / "calibration.json").write_text(json.dumps(rec, indent=2,
                                                         sort_keys=True))


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="judge-lane.sh",
                                description="rung-3 judge lane (separate axis)")
    p.add_argument("--repo-root", required=True, help=argparse.SUPPRESS)
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="subcommand", required=True)

    def common(sp):
        sp.add_argument("--run", required=True, metavar="RUN_ID")
        sp.add_argument("--judge-dir", default=None,
                        help="base dir override (default ~/.arthai/judge)")

    sp = sub.add_parser("packets", help="build blind pairwise packets")
    common(sp)
    sp.add_argument("--journal", default=None,
                    help="journal path override (default tests/eval/runs.jsonl)")
    sp.add_argument("--seed", type=int, default=DEFAULT_SEED,
                    help="RNG seed for A/B order + calibration sampling "
                    "(recorded in every packet)")
    sp.add_argument("--calibration", type=int, default=DEFAULT_CALIBRATION_N,
                    help="calibration subset size (default 10)")
    sp.add_argument("--providers-dir", default=None, help=argparse.SUPPRESS)

    sp = sub.add_parser("collect", help="ingest verdicts; restore identities")
    common(sp)
    sp.add_argument("--verdicts", required=True,
                    help='JSONL file: {"packet","rater","verdict":"A|B|tie"} '
                    '(rater: "human" or a dated judge id)')
    sp.add_argument("--providers-dir", default=None, help=argparse.SUPPRESS)

    sp = sub.add_parser("calibrate", help="judge-vs-human agreement gate")
    common(sp)
    sp.add_argument("--judge-id", required=True,
                    help="dated judge id '<model>@YYYY-MM-DD', pinned per study")
    sp.add_argument("--min-agreement", type=float, default=MIN_AGREEMENT)
    sp.add_argument("--min-n", type=int, default=DEFAULT_CALIBRATION_N)
    sp.add_argument("--providers-dir", default=None,
                    help="descriptor dir for the model family map")

    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.subcommand == "packets":
            return cmd_packets(args)
        if args.subcommand == "collect":
            return cmd_collect(args)
        if args.subcommand == "calibrate":
            return cmd_calibrate(args)
        raise UsageError(f"unknown subcommand {args.subcommand!r}")
    except UsageError as e:
        print(f"judge-lane: {e}", file=sys.stderr)
        return 2
    except RefusalError as e:
        print(f"judge-lane: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
