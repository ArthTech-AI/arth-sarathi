#!/usr/bin/env python3
"""git_survival.py — rung-1 git-survival computation (W3, build-plan §W3).

Given the commits a session produced (a commit range or an explicit list),
compute what fraction of the lines written in those commits still survive in
HEAD, attributed via `git blame`. A line "survives" while HEAD's blame still
attributes it to one of the session's commits; a line rewritten or deleted by
later work no longer does — however green the session looked at the time
(provider-registry-and-routing-feedback.md §5: reverted/rewritten within
N days = failed).

Invariants (N1–N6):
  * READ-ONLY over git — only rev-parse / rev-list / show / blame / remote
    get-url are ever spawned. Nothing in the repo is created or mutated.
  * Local writes only, and only with --record: one JSON line appended to
    ~/.arthai/survival/git-survival.jsonl. Without --record, zero writes.
  * Never networked. Never pushed anywhere.

Maturity: survival is only meaningful once later work has had a chance to
rewrite the session's lines. With --days N (default 7), a commit set whose
newest commit is younger than N days is reported with "mature": false —
callers (the KPI composite) treat immature rows as pending, not as evidence.

Exit codes: 0 success · 1 computation error (bad repo/range) · 2 usage error.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

SCHEMA_VERSION = 1
_SLUG_ALLOWED = re.compile(r"^[A-Za-z0-9._/-]+$")
_SHA_LINE = re.compile(r"^[0-9a-f]{40} ")


class SurvivalError(Exception):
    pass


def _git(repo: str, *args: str) -> str:
    """Run a read-only git command; raise SurvivalError on failure."""
    try:
        out = subprocess.run(
            ["git", "-C", repo, *args],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SurvivalError(f"git {args[0]} failed: {e}") from e
    if out.returncode != 0:
        raise SurvivalError(f"git {' '.join(args)}: {out.stderr.strip() or 'nonzero exit'}")
    return out.stdout


def _git_ok(repo: str, *args: str) -> str | None:
    """Like _git but returns None instead of raising (probe-style)."""
    try:
        return _git(repo, *args)
    except SurvivalError:
        return None


def derive_slug(repo: str) -> str:
    """origin URL → owner/repo slug. Byte-identical rules to the OTEL hook's
    derive_git_remote / arth-memory.sh cmd_scope_key: strip trailing .git;
    git@host:o/r, ssh://host/o/r, http(s)://[userinfo@]host/o/r → o/r; anything
    outside the [A-Za-z0-9._/-] allowlist → empty. Userinfo (tokens) never
    survives: the https branch drops everything through the first '/' after
    the scheme, and the allowlist rejects ':'/'@' anywhere in a slug."""
    url = (_git_ok(repo, "remote", "get-url", "origin") or "").strip()
    if not url:
        return ""
    url = url[:-4] if url.endswith(".git") else url
    slug = ""
    if url.startswith(("https://", "http://")):
        slug = re.sub(r"^https?://[^/]+/", "", url)
    elif url.startswith("ssh://"):
        slug = re.sub(r"^ssh://[^/]+/", "", url)
    elif url.startswith("git@") and ":" in url:
        slug = url.split(":", 1)[1]
    if not slug or not _SLUG_ALLOWED.match(slug):
        return ""
    return slug


def resolve_commits(repo: str, range_spec: str | None, commits: list[str]) -> list[str]:
    """Expand --range / --commits into full, verified, non-merge SHAs."""
    shas: list[str] = []
    if range_spec:
        out = _git(repo, "rev-list", "--no-merges", range_spec)
        shas.extend(l.strip() for l in out.splitlines() if l.strip())
    for c in commits:
        full = _git(repo, "rev-parse", "--verify", f"{c}^{{commit}}").strip()
        shas.append(full)
    # de-dup preserving order
    seen: set[str] = set()
    uniq = [s for s in shas if not (s in seen or seen.add(s))]
    if not uniq:
        raise SurvivalError("no commits resolved — give --range A..B and/or --commits <sha,...>")
    return uniq


def lines_written(repo: str, shas: list[str]) -> tuple[dict[str, int], set[str], dict[str, int]]:
    """Per-commit added-line counts + the set of paths touched.

    Returns (per_commit_added, touched_paths, per_commit_ts)."""
    per_commit: dict[str, int] = {}
    per_ts: dict[str, int] = {}
    paths: set[str] = set()
    for sha in shas:
        out = _git(repo, "show", "--numstat", "--format=%ct", sha)
        lines = out.splitlines()
        ts = 0
        added = 0
        for i, line in enumerate(lines):
            line = line.rstrip("\n")
            if i == 0 and line.strip().isdigit():
                ts = int(line.strip())
                continue
            if not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            a, _b, path = parts[0], parts[1], parts[2]
            if a == "-":
                continue  # binary
            # rename syntax "old => new" / "prefix{old => new}suffix": take new
            if "=>" in path:
                m = re.match(r"^(.*)\{(.*) => (.*)\}(.*)$", path)
                if m:
                    path = (m.group(1) + m.group(3) + m.group(4)).replace("//", "/")
                else:
                    path = path.split(" => ")[-1]
            added += int(a)
            paths.add(path)
        per_commit[sha] = added
        per_ts[sha] = ts
    return per_commit, paths, per_ts


def lines_surviving(repo: str, shas: list[str], paths: set[str]) -> dict[str, int]:
    """Blame HEAD for each touched path; count lines attributed to the set.
    A path deleted from HEAD contributes zero (blame is skipped, not an
    error). Renames after the session are followed only within blame's
    same-path history — a wholesale file move shows as non-survival, which is
    the conservative direction for a quality gate."""
    want = set(shas)
    surviving: dict[str, int] = {s: 0 for s in shas}
    for path in sorted(paths):
        out = _git_ok(repo, "blame", "--line-porcelain", "HEAD", "--", path)
        if out is None:
            continue  # deleted in HEAD, or never in HEAD
        for line in out.splitlines():
            if _SHA_LINE.match(line):
                sha = line.split(" ", 1)[0]
                if sha in want:
                    surviving[sha] += 1
    return surviving


def compute(repo: str, range_spec: str | None, commits: list[str], days: int,
            session_id: str) -> dict:
    if not (Path(repo) / ".git").exists() and _git_ok(repo, "rev-parse", "--git-dir") is None:
        raise SurvivalError(f"not a git repository: {repo}")
    shas = resolve_commits(repo, range_spec, commits)
    per_written, paths, per_ts = lines_written(repo, shas)
    per_surviving = lines_surviving(repo, shas, paths)

    written = sum(per_written.values())
    surviving = sum(per_surviving.values())
    newest_ts = max((t for t in per_ts.values() if t), default=0)
    now = datetime.datetime.now(datetime.timezone.utc)
    age_days = (now.timestamp() - newest_ts) / 86400.0 if newest_ts else 0.0
    mature = age_days >= days

    result = {
        "schema_version": SCHEMA_VERSION,
        "repo_slug": derive_slug(repo),
        "session_id": session_id,
        "commits": [
            {
                "sha": s,
                "lines_written": per_written.get(s, 0),
                "lines_surviving": per_surviving.get(s, 0),
            }
            for s in shas
        ],
        "days": days,
        "age_days": round(age_days, 2),
        "mature": mature,
        "lines_written": written,
        "lines_surviving": surviving,
        "survival_rate": round(surviving / written, 4) if written else None,
    }
    if not result["repo_slug"]:
        del result["repo_slug"]  # omitted, never a placeholder (F8 posture)
    if not session_id:
        del result["session_id"]
    return result


def record(result: dict) -> None:
    result = dict(result)
    result["recorded_at"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    home = Path(os.environ.get("HOME", str(Path.home())))
    ledger = home / ".arthai" / "survival" / "git-survival.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a") as fh:
        fh.write(json.dumps(result, sort_keys=True) + "\n")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="git-survival.sh",
        description="Fraction of session-written lines surviving in HEAD (git blame).",
    )
    p.add_argument("--repo", default=".", help="repository to inspect (default: cwd)")
    p.add_argument("--range", dest="range_spec", default=None,
                   help="commit range, e.g. main..session-tip")
    p.add_argument("--commits", default="",
                   help="comma-separated commit SHAs/refs written by the session")
    p.add_argument("--days", type=int, default=7,
                   help="maturity window in days (default 7); younger sets report mature=false")
    p.add_argument("--session-id", default="", help="optional session id to stamp into the record")
    p.add_argument("--record", action="store_true",
                   help="append the result to ~/.arthai/survival/git-survival.jsonl")
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    if args.days < 0:
        print("git-survival: --days must be >= 0", file=sys.stderr)
        return 2
    commits = [c.strip() for c in args.commits.split(",") if c.strip()]
    if not args.range_spec and not commits:
        print("git-survival: give --range A..B and/or --commits <sha,...>", file=sys.stderr)
        return 2
    try:
        result = compute(args.repo, args.range_spec, commits, args.days, args.session_id)
    except SurvivalError as e:
        print(f"git-survival: {e}", file=sys.stderr)
        return 1
    if args.record:
        record(result)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
