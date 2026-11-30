#!/usr/bin/env python3
"""Validate client-discovery intake and create its fixed, project-local output set."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile


INTAKE_QUESTIONS = (
    "What is the company's full legal name and any brand names?",
    "What is the company size? (headcount and/or revenue range)",
    "What industry or vertical does the company operate in?",
    "What is the approximate annual revenue range?",
    "What is the primary business model?",
    "What is your current tech stack?",
    "Describe your data infrastructure.",
    "Are you currently using any AI/ML? If so, what?",
    "What is the size and structure of your IT/engineering team?",
    "What are your top 3 business pain points right now?",
    "What are your goals for AI adoption?",
    "What is your timeline expectation for seeing results?",
    "What is your approximate budget range for an AI initiative?",
)

OUTPUT_FILES = frozenset({
    "profile.md",
    "profile.json",
    "discovery/intake.md",
    "discovery/current-state.md",
    "discovery/maturity-assessment.md",
    "discovery/stakeholder-map.md",
})


def missing_intake(answers: dict) -> list[int]:
    """Return one-based question numbers with no supplied or declined answer."""
    missing = []
    for number in range(1, len(INTAKE_QUESTIONS) + 1):
        value = answers.get(str(number), answers.get(number))
        if not isinstance(value, str) or not value.strip():
            missing.append(number)
    return missing


def client_slug(client_name: str) -> str:
    """Make a readable safe folder slug; reject path syntax instead of cleaning it."""
    name = client_name.strip()
    if not name or name in {".", ".."} or "/" in name or "\\" in name:
        raise ValueError("client name must be a non-empty name, not a path")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()
    if not slug or len(slug) > 64:
        raise ValueError("client name must produce a slug of 1 to 64 ASCII letters, digits, or hyphens")
    return slug


def _ensure_no_symlink_components(root: Path, target_parent: Path) -> None:
    """Reject symlinked ancestors so the nominal project-relative path cannot escape."""
    relative = target_parent.relative_to(root)
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"refusing symlinked output path component: {current}")


def create_outputs(project_root: Path | str, client_name: str, documents: dict,
                   allow_overwrite: bool = False) -> list[Path]:
    """Create the fixed Markdown set; replace it only after explicit user approval."""
    root = Path(project_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("project root must be a directory")
    slug = client_slug(client_name)
    if not isinstance(documents, dict) or set(documents) != OUTPUT_FILES:
        raise ValueError("documents must contain exactly the six client-discovery output paths")
    if any(not isinstance(text, str) or not text.strip() for text in documents.values()):
        raise ValueError("every output artifact must contain non-empty content")
    try:
        profile = json.loads(documents["profile.json"])
    except json.JSONDecodeError as exc:
        raise ValueError("profile.json must contain valid JSON") from exc
    if not isinstance(profile, dict) or profile.get("schema_version") != 1:
        raise ValueError("profile.json must be a version 1 client profile object")
    expected_profile = {
        "schema_version", "company_name", "industry", "company_size", "revenue_range",
        "business_model", "technology_stack", "competitors", "geography",
        "current_ai_maturity", "readiness_level",
    }
    if set(profile) != expected_profile:
        raise ValueError("profile.json must contain the exact version 1 client profile fields")
    for key in ("company_name", "industry", "company_size", "revenue_range",
                "business_model", "geography", "readiness_level"):
        value = profile.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"profile.json {key} must be a string or null")
    for key in ("technology_stack", "competitors"):
        value = profile.get(key)
        if value is not None and (not isinstance(value, list) or
                                  any(not isinstance(item, str) for item in value)):
            raise ValueError(f"profile.json {key} must be a list of strings or null")
    maturity = profile.get("current_ai_maturity")
    if maturity is not None and (isinstance(maturity, bool) or
                                 not isinstance(maturity, (int, float)) or
                                 not 1 <= maturity <= 5):
        raise ValueError("profile.json current_ai_maturity must be a score from 1 to 5 or null")

    clients_parent = root / "clients"
    destination = clients_parent / slug
    _ensure_no_symlink_components(root, clients_parent)
    if destination.is_symlink():
        raise ValueError(f"refusing symlinked client destination: {destination}")
    if destination.exists() and not allow_overwrite:
        raise FileExistsError(f"client destination already exists: {destination}")

    if destination.exists():
        _ensure_no_symlink_components(root, destination / "discovery")
        if not destination.is_dir():
            raise ValueError(f"client destination is not a directory: {destination}")

    # A temporary sibling lets us validate and fully stage every document before
    # claiming the final client directory. mkdir() is exclusive, so a racing writer
    # cannot be overwritten.
    clients_parent.mkdir(parents=True, exist_ok=True)
    _ensure_no_symlink_components(root, clients_parent)
    with tempfile.TemporaryDirectory(prefix=f".{slug}-staging-", dir=clients_parent) as staging_name:
        staging = Path(staging_name)
        for relative, text in documents.items():
            staged = staging / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_text(text.rstrip() + "\n", encoding="utf-8")

        created_destination = False
        if not destination.exists():
            try:
                os.mkdir(destination)
                created_destination = True
            except FileExistsError:
                if not allow_overwrite:
                    raise FileExistsError(f"client destination already exists: {destination}") from None

        try:
            discovery = destination / "discovery"
            if discovery.is_symlink():
                raise ValueError(f"refusing symlinked output directory: {discovery}")
            discovery.mkdir(exist_ok=True)
            for relative in sorted(OUTPUT_FILES):
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staging / relative, target)
        except Exception:
            if created_destination:
                shutil.rmtree(destination)
            raise

    return [destination / relative for relative in sorted(OUTPUT_FILES)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--client-name", required=True)
    parser.add_argument("--allow-overwrite", action="store_true",
                        help="replace the five generated artifacts after explicit user authorization")
    args = parser.parse_args()
    try:
        documents = json.load(sys.stdin)
        paths = create_outputs(args.project_root, args.client_name, documents,
                               allow_overwrite=args.allow_overwrite)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"client-discovery output refused: {exc}", file=sys.stderr)
        return 2
    for path in paths:
        print(path.relative_to(Path(args.project_root).resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
