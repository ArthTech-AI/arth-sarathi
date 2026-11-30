"""Read-only inventory and prune-candidate discovery for shared QA knowledge."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path


def _frontmatter(text: str) -> dict[str, str]:
    match = re.match(r"\A---\s*\n(.*?)\n---(?:\s|$)", text, re.S)
    if not match:
        return {}
    return {key: value.strip().strip("\"'") for key, value in
            re.findall(r"(?m)^([A-Za-z_][\w-]*):\s*(.*?)\s*$", match.group(1))}


def _markdown_files(path: Path) -> list[Path]:
    if not path.is_dir():
        return []
    return sorted(p for p in path.glob("*.md") if p.is_file() and not p.is_symlink())


def inventory(project: Path, as_of: dt.date | None = None) -> dict:
    """Return project-local metrics and safe candidates; never mutate files."""
    project = project.resolve()
    store = project / ".claude" / "qa-knowledge"
    if not store.is_dir():
        return {"initialized": False, "store": ".claude/qa-knowledge"}
    as_of = as_of or dt.date.today()

    incidents = []
    incident_counts = {"covered": 0, "uncovered": 0, "unknown": 0}
    stale_incidents = []
    for path in _markdown_files(store / "incidents"):
        meta = _frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        status = meta.get("status", "").lower()
        status = status if status in ("covered", "uncovered") else "unknown"
        incident_counts[status] += 1
        date = None
        try:
            date = dt.date.fromisoformat(meta.get("date", ""))
        except ValueError:
            pass
        entry = {"path": path.relative_to(project).as_posix(), "status": status,
                 "date": date.isoformat() if date else None}
        incidents.append(entry)
        if status == "covered" and date and (as_of - date).days > 30:
            stale_incidents.append(entry["path"])

    promoted = []
    missing_test_provenance = []
    for path in _markdown_files(store / "promoted-tests"):
        meta = _frontmatter(path.read_text(encoding="utf-8", errors="replace"))
        test_file = meta.get("test_file", "")
        entry = {"path": path.relative_to(project).as_posix(), "test_file": test_file or None}
        promoted.append(entry)
        if test_file:
            test_path = (project / test_file).resolve()
            try:
                test_path.relative_to(project)
            except ValueError:
                continue
            if not test_path.is_file():
                missing_test_provenance.append(entry["path"])

    bug_text = (store / "bug-patterns.md").read_text(encoding="utf-8", errors="replace") \
        if (store / "bug-patterns.md").is_file() else ""
    gap_text = (store / "coverage-gaps.md").read_text(encoding="utf-8", errors="replace") \
        if (store / "coverage-gaps.md").is_file() else ""
    challenger = (store / "challenger-log.md").read_text(encoding="utf-8", errors="replace") \
        if (store / "challenger-log.md").is_file() else ""
    headings = lambda value: [line.lstrip("#").strip() for line in value.splitlines()
                              if re.match(r"^#{2,6}\s+\S", line)]
    attacks = [line.strip() for line in challenger.splitlines()
               if line.strip() and not line.lstrip().startswith("#")]
    hit_labels = [re.search(r"(?i)\b(hit|miss|found|none)\b", line) for line in attacks]
    hit_rate = None
    if attacks and all(hit_labels):
        hits = sum(bool(re.search(r"(?i)\b(hit|found)\b", line)) for line in attacks)
        hit_rate = {"hits": hits, "total": len(attacks)}

    return {
        "initialized": True,
        "store": ".claude/qa-knowledge",
        "incidents": {"counts": incident_counts, "entries": incidents},
        "promoted_tests": promoted,
        "bug_patterns": {"count": len(headings(bug_text)), "titles": headings(bug_text)},
        "coverage_gaps": {"count": len(headings(gap_text)), "titles": headings(gap_text)},
        "challenger": {"total": len(attacks), "hit_rate": hit_rate},
        "prune_candidates": {"covered_incidents_older_than_30_days": stale_incidents,
                             "promoted_tests_with_missing_source": missing_test_provenance},
        "decisions_decisions_prunable": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", default=".")
    parser.add_argument("--as-of", help="ISO date for deterministic aging calculations")
    args = parser.parse_args()
    try:
        as_of = dt.date.fromisoformat(args.as_of) if args.as_of else None
    except ValueError:
        parser.error("--as-of must be YYYY-MM-DD")
    print(json.dumps(inventory(Path(args.project), as_of), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
