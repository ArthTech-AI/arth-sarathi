#!/usr/bin/env python3
"""Validate and compare measured performance outputs under matching conditions."""

from __future__ import annotations

import argparse
from datetime import date
import json
import math
import os
from pathlib import Path
import re
import sys


REQUIRED = frozenset({
    "metric", "unit", "value", "direction", "command", "environment",
    "workload", "sample_count", "exit_code", "raw_output",
})
COMPARABLE = ("metric", "unit", "direction", "command", "environment", "workload")


def validate_measurement(record: dict) -> dict:
    """Validate one metric plus the command's raw output and run conditions.

    This checks completeness and comparability only; the caller must copy values and
    raw output from an actual command result rather than estimating them.
    """
    if not isinstance(record, dict) or not REQUIRED <= set(record):
        raise ValueError("measurement requires metric, unit, value, direction, command, environment, workload, sample_count, exit_code, and raw_output")
    for key in ("metric", "unit", "command", "environment", "workload", "raw_output"):
        if not isinstance(record[key], str) or not record[key].strip():
            raise ValueError(f"measurement field must be non-empty text: {key}")
    value = record["value"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError("measurement value must be a finite non-negative number")
    count = record["sample_count"]
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("sample_count must be a positive integer")
    exit_code = record["exit_code"]
    if isinstance(exit_code, bool) or not isinstance(exit_code, int) or exit_code != 0:
        raise ValueError("measurement command must have a successful zero exit code")
    if not isinstance(record["direction"], str) or record["direction"] not in {"lower", "higher"}:
        raise ValueError("direction must state whether lower or higher values are better")
    return record


def compare_measurements(before: dict, after: dict) -> dict:
    """Calculate a direction-aware delta only when measurement conditions match."""
    before = validate_measurement(before)
    after = validate_measurement(after)
    mismatches = [key for key in COMPARABLE if before[key] != after[key]]
    if mismatches:
        raise ValueError("measurements are not comparable; mismatched: " + ", ".join(mismatches))

    baseline = float(before["value"])
    result = float(after["value"])
    delta = result - baseline
    percent_change = (delta / baseline * 100.0) if baseline else None
    if delta == 0:
        outcome = "unchanged"
    elif (delta < 0) == (before["direction"] == "lower"):
        outcome = "improved"
    else:
        outcome = "regressed"
    improvement_percent = None if percent_change is None else (
        -percent_change if before["direction"] == "lower" else percent_change)
    return {
        "metric": before["metric"],
        "unit": before["unit"],
        "before": baseline,
        "after": result,
        "absolute_delta": delta,
        "percent_change": percent_change,
        "improvement_percent": improvement_percent,
        "outcome": outcome,
        "command": before["command"],
        "environment": before["environment"],
        "workload": before["workload"],
        "sample_count": {"before": before["sample_count"], "after": after["sample_count"]},
        "raw_output": {"before": before["raw_output"], "after": after["raw_output"]},
    }


def compare_if_available(before: dict | None, after: dict | None) -> dict | None:
    """Return no result when either measurement is absent; never synthesize a delta."""
    if before is None or after is None:
        return None
    return compare_measurements(before, after)


def _scope_slug(scope: str) -> str:
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("report scope must be non-empty text")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", scope.strip()).strip("-").lower()
    if not slug or len(slug) > 80:
        raise ValueError("report scope must produce a slug of 1 to 80 characters")
    return slug


def save_report(project_root: Path | str, scope: str, report_date: str, content: str) -> Path:
    """Create a unique, contained QA report without overwriting an earlier report."""
    try:
        parsed_date = date.fromisoformat(report_date)
    except (TypeError, ValueError) as exc:
        raise ValueError("report date must use YYYY-MM-DD") from exc
    if parsed_date.isoformat() != report_date:
        raise ValueError("report date must use YYYY-MM-DD")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("report content must be non-empty text")

    root = Path(project_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a directory")
    base = root / ".claude" / "qa-knowledge"
    for part in (root / ".claude", base):
        if part.is_symlink():
            raise ValueError(f"refusing symlinked report directory: {part}")
    base.mkdir(parents=True, exist_ok=True)
    if base.is_symlink() or not base.resolve().is_relative_to(root):
        raise ValueError("report path leaves the project")

    stem = f"perf-report-{report_date}-{_scope_slug(scope)}"
    for suffix in range(1, 10000):
        name = f"{stem}.md" if suffix == 1 else f"{stem}-{suffix}.md"
        target = base / name
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(target, flags, 0o644)
        except FileExistsError:
            continue
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(content.rstrip() + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target
    raise FileExistsError("could not find an unused performance report name")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    compare = subparsers.add_parser("compare")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    report = subparsers.add_parser("save-report")
    report.add_argument("--project-root", required=True, type=Path)
    report.add_argument("--scope", required=True)
    report.add_argument("--date", required=True)
    args = parser.parse_args()
    try:
        if args.action == "compare":
            result = compare_measurements(json.loads(args.before.read_text()),
                                          json.loads(args.after.read_text()))
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            path = save_report(args.project_root, args.scope, args.date, sys.stdin.read())
            print(path.relative_to(Path(args.project_root).resolve()))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"performance evidence refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
