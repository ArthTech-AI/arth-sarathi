#!/usr/bin/env python3
"""Explicitly import Toolkit Evaluation Attempt v1 JSONL into Intelligence.

This is intentionally an operator command, not a runner side effect: evaluation
execution remains usable offline and an unreachable Intelligence service can
never lose or block local append-only evidence.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

MAX_BATCH = 1000


def load_attempts(path: Path) -> list[dict]:
    if not path.is_file():
        raise ValueError(f"attempt stream not found: {path}")
    attempts = []
    for line_no, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{line_no}: invalid JSON ({exc.msg})") from exc
        if not isinstance(value, dict) or value.get("type") != "evaluation-attempt":
            raise ValueError(f"{path}:{line_no}: expected Evaluation Attempt v1 record")
        attempts.append(value)
    if not attempts:
        raise ValueError(f"{path}: no attempts to import")
    return attempts


def post(url: str, project_id: str, attempts: list[dict], token: str | None) -> dict:
    request = urllib.request.Request(
        url.rstrip("/") + "/api/evaluations/attempts",
        data=json.dumps({"project_id": project_id, "attempts": attempts}).encode(),
        method="POST",
        headers={"Content-Type": "application/json", **(
            {"Authorization": f"Bearer {token}"} if token else {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise ValueError(f"Intelligence rejected batch ({exc.code}): {detail}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"Intelligence is unreachable: {exc.reason}") from exc


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="import Evaluation Attempt v1 evidence")
    parser.add_argument("--url", required=True, help="Arth Intelligence engine base URL")
    parser.add_argument("--project", required=True, help="existing Intelligence project id")
    parser.add_argument("--attempts", default="tests/eval/attempts.jsonl", help="attempts JSONL path")
    parser.add_argument("--evaluation-id", action="append", default=[], metavar="RUN_ID",
                        help="import only this evaluation/run id; repeat for a matched cohort")
    parser.add_argument("--token", default=None, help="optional bearer token; never read from env")
    args = parser.parse_args(argv)
    try:
        attempts = load_attempts(Path(args.attempts))
        if args.evaluation_id:
            wanted = set(args.evaluation_id)
            attempts = [a for a in attempts if a.get("evaluation_id") in wanted]
            if not attempts:
                raise ValueError("no attempts matched the requested --evaluation-id value(s)")
        total_inserted = total_duplicates = 0
        for start in range(0, len(attempts), MAX_BATCH):
            result = post(args.url, args.project, attempts[start:start + MAX_BATCH], args.token)
            total_inserted += int(result.get("inserted", 0))
            total_duplicates += int(result.get("duplicates", 0))
        print(f"evidence import complete: {total_inserted} inserted, "
              f"{total_duplicates} duplicate(s), {len(attempts)} total")
        return 0
    except ValueError as exc:
        print(f"eval-evidence-import: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
