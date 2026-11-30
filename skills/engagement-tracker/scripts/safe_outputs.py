#!/usr/bin/env python3
"""Snapshot and safely save client-scoped engagement tracker artifacts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import date


REPLACE_FILES = frozenset({"engagement.json", "tracking/status.md"})
APPEND_FILES = frozenset({"tracking/updates.md", "tracking/milestones.md"})
ALLOWED_FILES = REPLACE_FILES | APPEND_FILES
REQUIRED_ENGAGEMENT_FIELDS = frozenset({
    "client_name", "engagement_id", "start_date", "target_end_date", "status",
    "current_phase", "phases", "overall_rag", "blockers", "next_actions", "updates",
})
REQUIRED_PHASES = frozenset({"discovery", "analysis", "design", "delivery"})


def client_slug(client_name: str) -> str:
    name = client_name.strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise ValueError("client name must be a non-empty name, not a path")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    if not slug or len(slug) > 64:
        raise ValueError("client name must produce a slug of 1 to 64 ASCII letters, digits, or hyphens")
    return slug


def _sha256(path: Path) -> str | None:
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"refusing non-regular tracker file: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _client_root(project_root: Path | str, client_name: str) -> tuple[Path, Path]:
    root = Path(project_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a directory")
    client = root / "clients" / client_slug(client_name)
    for path in (root / "clients", client):
        if path.is_symlink():
            raise ValueError(f"refusing symlinked client path: {path}")
    if not client.is_dir():
        raise FileNotFoundError(f"client directory does not exist: {client}")
    profile = client / "profile.json"
    if profile.is_symlink() or not profile.is_file():
        raise FileNotFoundError(f"required client profile is missing or unsafe: {profile}")
    return root, client


def _target(client: Path, relative: str) -> Path:
    if relative not in ALLOWED_FILES:
        raise ValueError(f"unsupported tracker output path: {relative}")
    path = client / relative
    if path.parent.is_symlink():
        raise ValueError(f"refusing symlinked output directory: {path.parent}")
    if path.is_symlink():
        raise ValueError(f"refusing symlinked output file: {path}")
    if path.exists() and not path.is_file():
        raise ValueError(f"tracker output is not a regular file: {path}")
    return path


def snapshot(project_root: Path | str, client_name: str) -> dict[str, str | None]:
    """Return current hashes for every writable tracker file (None means absent)."""
    _, client = _client_root(project_root, client_name)
    return {relative: _sha256(_target(client, relative))
            for relative in sorted(ALLOWED_FILES)}


def validate_engagement(document: dict) -> None:
    """Reject JSON that does not preserve the shared engagement tracker schema."""
    if not isinstance(document, dict) or not REQUIRED_ENGAGEMENT_FIELDS <= set(document):
        raise ValueError("engagement.json is missing required shared schema fields")
    for key in ("client_name", "engagement_id", "status", "current_phase"):
        if not isinstance(document[key], str) or not document[key].strip():
            raise ValueError(f"engagement.json field must be a non-empty string: {key}")
    for key in ("start_date", "target_end_date"):
        try:
            parsed_date = date.fromisoformat(document[key])
        except (TypeError, ValueError) as exc:
            raise ValueError(f"engagement.json field must be an ISO date: {key}") from exc
        if parsed_date.isoformat() != document[key]:
            raise ValueError(f"engagement.json field must use YYYY-MM-DD: {key}")
    phases = document["phases"]
    if not isinstance(phases, dict) or not REQUIRED_PHASES <= set(phases):
        raise ValueError("engagement.json must retain all four shared phases")
    if document["current_phase"] not in phases:
        raise ValueError("engagement.json current_phase must name an existing phase")
    if not isinstance(document["overall_rag"], str) or document["overall_rag"] not in {"GREEN", "YELLOW", "RED"}:
        raise ValueError("engagement.json overall_rag must be GREEN, YELLOW, or RED")
    for key in ("blockers", "next_actions", "updates"):
        if not isinstance(document[key], list):
            raise ValueError(f"engagement.json field must be an array: {key}")
    for phase_name, phase in phases.items():
        if not isinstance(phase, dict) or not {"name", "status", "progress", "milestones"} <= set(phase):
            raise ValueError(f"engagement.json phase is missing shared fields: {phase_name}")
        progress = phase["progress"]
        if isinstance(progress, bool) or not isinstance(progress, (int, float)) or not 0 <= progress <= 100:
            raise ValueError(f"engagement.json phase progress must be between 0 and 100: {phase_name}")
        if not isinstance(phase["milestones"], list):
            raise ValueError(f"engagement.json phase milestones must be an array: {phase_name}")
        for milestone in phase["milestones"]:
            if not isinstance(milestone, dict) or not {"id", "name", "status", "date"} <= set(milestone):
                raise ValueError(f"engagement.json contains a malformed milestone in {phase_name}")


def save(project_root: Path | str, client_name: str, files: dict,
         expected_sha256: dict, authorized: bool = False) -> list[Path]:
    """Save approved replacements and append-only log entries with stale-read checks."""
    if not authorized:
        raise PermissionError("explicit user save approval is required")
    if not isinstance(files, dict) or not files or not set(files) <= ALLOWED_FILES:
        raise ValueError("files must contain only supported tracker output paths")
    if not isinstance(expected_sha256, dict) or set(expected_sha256) != set(files):
        raise ValueError("expected_sha256 must include one snapshot value per changed file")
    if any(not isinstance(content, str) or not content.strip() for content in files.values()):
        raise ValueError("every tracker output must contain non-empty text")

    _, client = _client_root(project_root, client_name)
    targets = {relative: _target(client, relative) for relative in files}

    def assert_snapshot() -> None:
        for relative, path in targets.items():
            if _sha256(path) != expected_sha256[relative]:
                raise RuntimeError(f"tracker changed since snapshot; reread before saving: {relative}")

    assert_snapshot()
    staged: dict[str, Path] = {}
    try:
        for relative, content in files.items():
            if relative in REPLACE_FILES:
                if relative == "engagement.json":
                    try:
                        parsed = json.loads(content)
                    except json.JSONDecodeError as exc:
                        raise ValueError("engagement.json content must be valid JSON") from exc
                    validate_engagement(parsed)
                target = targets[relative]
                target.parent.mkdir(parents=True, exist_ok=True)
                fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(content.rstrip() + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                staged[relative] = Path(temporary)

        # Recheck immediately before the first mutation so stale previews do not
        # clobber an edit made while the replacement files were staged.
        assert_snapshot()
        for relative, content in files.items():
            target = targets[relative]
            if relative in APPEND_FILES:
                target.parent.mkdir(parents=True, exist_ok=True)
                separator = "\n---\n\n" if target.exists() and target.stat().st_size else ""
                entry = content.strip()
                flags = os.O_WRONLY | os.O_APPEND
                flags |= os.O_CREAT if expected_sha256[relative] is not None else os.O_CREAT | os.O_EXCL
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(target, flags, 0o644)
                with os.fdopen(fd, "a", encoding="utf-8") as handle:
                    handle.write(separator + entry + "\n")
                    handle.flush()
                    os.fsync(handle.fileno())
            else:
                os.replace(staged[relative], target)
        return [targets[name] for name in sorted(files)]
    finally:
        for path in staged.values():
            path.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("snapshot", "write"))
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--client-name", required=True)
    parser.add_argument("--authorized", action="store_true",
                        help="record that the user explicitly approved saving this preview")
    args = parser.parse_args()
    try:
        if args.action == "snapshot":
            result = snapshot(args.project_root, args.client_name)
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("write input must be a JSON object")
        paths = save(args.project_root, args.client_name, payload.get("files"),
                     payload.get("expected_sha256"), authorized=args.authorized)
    except (OSError, ValueError, PermissionError, RuntimeError, json.JSONDecodeError) as exc:
        print(f"engagement-tracker save refused: {exc}", file=sys.stderr)
        return 2
    for path in paths:
        print(path.relative_to(Path(args.project_root).resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
