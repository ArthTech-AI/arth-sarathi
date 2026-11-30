#!/usr/bin/env python3
"""Read-only detector for large changes that may undo recent default-branch work."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

IGNORED = re.compile(
    r"(?:\.lock(?:b)?$|package-lock\.json$|yarn\.lock$|pnpm-lock\.yaml$|"
    r"coverage\.xml$|trend_history\.jsonl$|\.pyc$|(?:^|/)node_modules/)"
)


class GitError(RuntimeError):
    pass


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, check=False)
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise GitError(message or f"git {' '.join(args)} failed")
    return result.stdout.decode("utf-8", "surrogateescape")


def default_ref(repo: Path) -> str | None:
    symbolic = subprocess.run(
        ["git", "-C", str(repo), "symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"],
        capture_output=True, check=False, text=True,
    )
    if symbolic.returncode == 0:
        ref = symbolic.stdout.strip().removeprefix("refs/remotes/")
        if ref.startswith("origin/") and subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
            capture_output=True, check=False,
        ).returncode == 0:
            return ref
    for branch in ("main", "master", "develop"):
        ref = f"origin/{branch}"
        if subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
            capture_output=True, check=False,
        ).returncode == 0:
            return ref
    return None


def inspect(repo: Path) -> dict:
    changed = sorted(set(filter(None, git(repo, "diff", "--name-only", "-z", "HEAD", "--").split("\0"))))
    changed = [path for path in changed if not IGNORED.search(path)]
    if not changed:
        return {"status": "clean", "message": "No changed source files to check.", "files": []}
    base = default_ref(repo)
    if base is None:
        return {"status": "skipped_no_baseline", "message": "No origin default-branch ref is available; no fetch was attempted.", "files": []}

    findings = []
    for path in changed:
        recent = git(repo, "log", base, "--since=30 days ago", "--format=%h%x09%s", "--", path).splitlines()
        if not recent:
            continue
        numstat = git(repo, "diff", "--numstat", "-z", base, "--", path).split("\t", 2)
        if len(numstat) < 2:
            continue
        try:
            added, deleted = int(numstat[0]), int(numstat[1])
        except ValueError:  # Binary or otherwise non-line-countable change.
            continue
        if deleted - added > 20 and deleted > added * 2:
            findings.append({
                "path": path, "added": added, "deleted": deleted,
                "net_deleted": deleted - added, "recent_commits": recent[:5],
                "pull_requests": sorted(set(re.findall(r"#\d+", "\n".join(recent)))),
            })
    return {
        "status": "suspected_reverts" if findings else "clean", "baseline": base,
        "message": ("Large net deletions affect files changed on the default branch in the last 30 days."
                    if findings else "No suspected reverts found by the advisory heuristic."),
        "files": findings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd(), help="Git repository to inspect")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--strict", action="store_true", help="Return 1 on suspected reverts")
    mode.add_argument("--advisory", action="store_true", help="Always return 0 on findings/errors")
    args = parser.parse_args()
    try:
        result = inspect(args.repo.expanduser().resolve(strict=True))
    except (OSError, GitError) as exc:
        result = {"status": "error", "message": str(exc), "files": []}
    print(json.dumps(result, indent=2, sort_keys=True))
    if result["status"] == "error":
        return 0 if args.advisory else 2
    return int(args.strict and result["status"] == "suspected_reverts")


if __name__ == "__main__":
    sys.exit(main())
