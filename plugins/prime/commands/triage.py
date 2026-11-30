"""Deterministic, read-only keyword classification for the incident workflow."""
from __future__ import annotations

import argparse
import json
import re


SEVERITY_TERMS = {
    "CRITICAL": ("down", "outage", "crash", "500 in production", "data loss", "security breach"),
    "HIGH": ("slow", "timeout", "degraded", "errors increasing", "staging broken"),
    "MEDIUM": ("failing", "broken", "error", "not working", "regression"),
    "LOW": ("flaky", "intermittent", "warning", "minor", "cosmetic"),
}

TYPE_TERMS = (
    ("CI Failure", ("ci", "pipeline", "build failed", "lint", "test fail", "actions", "workflow"), "/ci-fix"),
    ("Infrastructure", ("deploy", "health", "down", "outage", "production", "staging", "500", "502", "503"), "/sre debug"),
    ("Code Bug", ("bug", "regression", "broken feature", "wrong behavior", "fix", "issue #"), "/fix"),
    ("Performance", ("slow", "performance", "timeout", "latency", "memory", "cpu"), "/sre debug (performance)"),
    ("Local Ops", ("restart", "start", "stop", "hung", "frozen", "local"), "/restart"),
    ("Data Issue", ("database", "migration", "schema", "data corruption"), "/sre debug (data)"),
    ("Auth Issue", ("auth", "login", "permission", "401", "403"), "diagnose before routing"),
)


def classify(description: str) -> dict[str, str]:
    text = re.sub(r"\s+", " ", description).strip().lower()
    has = lambda term: re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", text) is not None
    matched_severity = next((level for level, terms in SEVERITY_TERMS.items()
                             if any(has(term) for term in terms)), None)
    matched_type = next(((name, route) for name, terms, route in TYPE_TERMS
                         if any(has(term) for term in terms)), None)
    return {
        "severity": matched_severity or "MEDIUM",
        "severity_basis": "keyword table" if matched_severity else "default; no severity keyword matched",
        "type": matched_type[0] if matched_type else "Unknown / Ambiguous",
        "route": matched_type[1] if matched_type else "/sre status, then decide",
        "description": description,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("description", help="incident text (quote shell metacharacters)")
    args = parser.parse_args()
    print(json.dumps(classify(args.description), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
