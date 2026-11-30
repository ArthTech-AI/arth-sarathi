#!/usr/bin/env python3
"""kpi_composite.py — rung-1 KPI composite, a READ-ONLY client over the
arth-intelligence HTTP API (W3 / N3).

Renders the §5 composite (provider-registry-and-routing-feedback.md):

    gates (all must hold):  pass/fail outcome · git survival
    objective:              minimize cost_per_passing_task

Quality is a gate, never a term traded against cost. Cost is EFFECTIVE cost
from the local descriptor-priced ledger (~/.arthai/costs/effective-cost.jsonl,
written by `provider-registry.sh cost --record`) — never the harness's native
cost attribution, which is wrong under proxy aliasing. Time-to-complete is
wall clock including human turnaround (session duration), reported separately
from per-turn latency and never blended with it.

READ-ONLY contract (N3): the only HTTP verb this module ever issues is GET,
and it writes NOTHING — no files, no ledgers, no intelligence ingest. The
report goes to stdout. Fail-open: when the intelligence API is unreachable
the client says so plainly and renders the local-ledger-only view (exit 0).

Endpoint resolution (existing env only — no new vars): ARTH_ENGINE_URL, else
OTEL_EXPORTER_OTLP_ENDPOINT when it points at the arth engine (:4319), else
http://localhost:4319 — the same ladder scripts/install-arth-otel.sh uses.

Report shape (results-readability standard, issue #520): a plain-language
verdict paragraph FIRST, tables underneath.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

SCHEMA_VERSION = 1
UNREACHABLE_MSG = "intelligence unreachable — showing local-ledger-only view"


# ---------------------------------------------------------------------------
# Endpoint + fetch (GET only — the read-only contract lives here)
# ---------------------------------------------------------------------------

def resolve_endpoint() -> str:
    url = os.environ.get("ARTH_ENGINE_URL", "").strip()
    if url:
        return url.rstrip("/")
    otlp = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
    if ":4319" in otlp:
        return otlp.rstrip("/")
    return "http://localhost:4319"


def _get_json(url: str, timeout: float = 3.0):
    """GET a JSON document. GET is the ONLY verb in this module (N3)."""
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def fetch_intelligence(endpoint: str, fixture: str | None):
    """Return (reachable, sessions). Fixture dir replays canned responses
    (health.json / sessions.json) for deterministic tests — same pattern as
    provider-registry.sh probe --fixture."""
    if fixture:
        fdir = Path(fixture)
        try:
            health = json.loads((fdir / "health.json").read_text())
        except Exception:
            return False, []
        if not health.get("ok"):
            return False, []
        try:
            sessions = json.loads((fdir / "sessions.json").read_text())
        except Exception:
            sessions = []
        return True, _as_session_list(sessions)
    try:
        health = _get_json(endpoint + "/api/health")
        if not health.get("ok"):
            return False, []
    except Exception:
        return False, []
    try:
        sessions = _get_json(endpoint + "/api/sessions")
    except Exception:
        sessions = []
    return True, _as_session_list(sessions)


def _as_session_list(doc) -> list[dict]:
    if isinstance(doc, dict):
        doc = doc.get("sessions", doc.get("data", []))
    return [s for s in doc if isinstance(s, dict)] if isinstance(doc, list) else []


# ---------------------------------------------------------------------------
# Local ledgers (reads only)
# ---------------------------------------------------------------------------

def _home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def read_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    try:
        with path.open() as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        pass
    return rows


def read_cost_ledger() -> list[dict]:
    return read_jsonl(_home() / ".arthai" / "costs" / "effective-cost.jsonl")


def read_survival_ledger() -> list[dict]:
    return read_jsonl(_home() / ".arthai" / "survival" / "git-survival.jsonl")


# ---------------------------------------------------------------------------
# Join + composite
# ---------------------------------------------------------------------------

def _session_arm(s: dict) -> str:
    """Best-effort arm (model) key from a permissive session record."""
    for k in ("model_id_dated", "model_id", "model", "arm"):
        v = s.get(k)
        if v:
            return str(v)
    return "unknown"


def _session_outcome(s: dict):
    """True/False when the record carries a pass/fail signal, else None."""
    for k in ("passed", "pass", "success"):
        if k in s:
            return bool(s[k])
    status = str(s.get("outcome", s.get("status", ""))).lower()
    if status in ("pass", "passed", "success", "succeeded", "green"):
        return True
    if status in ("fail", "failed", "error", "red"):
        return False
    return None


def _session_cost(s: dict):
    for k in ("effective_cost_usd", "cost_usd", "cost"):
        v = s.get(k)
        if isinstance(v, (int, float)):
            return float(v)
    return None


def _session_duration_s(s: dict):
    for k in ("duration_s", "duration_seconds", "wall_clock_s"):
        v = s.get(k)
        if isinstance(v, (int, float)):
            return float(v)
    ms = s.get("duration_ms")
    if isinstance(ms, (int, float)):
        return float(ms) / 1000.0
    return None


def build_arms(sessions: list[dict], cost_rows: list[dict]) -> dict[str, dict]:
    """Aggregate per arm (dated model). Sessions carry outcomes and
    time-to-complete; the effective-cost ledger carries descriptor-priced
    cost per (provider, model) batch. The join key is the model id."""
    arms: dict[str, dict] = {}

    def arm(key: str) -> dict:
        return arms.setdefault(key, {
            "sessions": 0, "passed": 0, "failed": 0, "unknown": 0,
            "session_cost_usd": 0.0, "ledger_cost_usd": 0.0,
            "ledger_batches": 0, "durations_s": [],
        })

    for s in sessions:
        a = arm(_session_arm(s))
        a["sessions"] += 1
        outcome = _session_outcome(s)
        if outcome is True:
            a["passed"] += 1
        elif outcome is False:
            a["failed"] += 1
        else:
            a["unknown"] += 1
        c = _session_cost(s)
        if c is not None:
            a["session_cost_usd"] += c
        d = _session_duration_s(s)
        if d is not None:
            a["durations_s"].append(d)

    for row in cost_rows:
        key = str(row.get("model_id_dated") or row.get("model") or "unknown")
        a = arm(key)
        a["ledger_batches"] += 1
        v = row.get("effective_cost_usd")
        if isinstance(v, (int, float)):
            a["ledger_cost_usd"] += float(v)

    for a in arms.values():
        # Effective cost (descriptor-priced ledger) is authoritative when
        # present; the session-reported cost is the fallback, never added
        # on top (that would double-count the same tokens).
        total = a["ledger_cost_usd"] if a["ledger_batches"] else a["session_cost_usd"]
        a["total_cost_usd"] = round(total, 6)
        a["cost_per_passing_task"] = (
            round(total / a["passed"], 6) if a["passed"] else None
        )
        ds = sorted(a.pop("durations_s"))
        a["median_time_to_complete_s"] = ds[len(ds) // 2] if ds else None
    return arms


def survival_summary(rows: list[dict]) -> dict:
    mature = [r for r in rows if r.get("mature")]
    pending = len(rows) - len(mature)
    written = sum(r.get("lines_written", 0) for r in mature)
    surviving = sum(r.get("lines_surviving", 0) for r in mature)
    return {
        "records": len(rows),
        "mature": len(mature),
        "pending": pending,
        "lines_written": written,
        "lines_surviving": surviving,
        "survival_rate": round(surviving / written, 4) if written else None,
    }


# ---------------------------------------------------------------------------
# Report — plain verdict first, tables underneath
# ---------------------------------------------------------------------------

def _fmt_usd(v) -> str:
    return f"${v:.4f}" if isinstance(v, (int, float)) else "—"


def render(arms: dict[str, dict], surv: dict, reachable: bool) -> str:
    out: list[str] = []

    # --- verdict paragraph (always first, always prose) ---
    if not reachable:
        out.append(UNREACHABLE_MSG)
    ranked = [
        (k, a) for k, a in arms.items() if a["cost_per_passing_task"] is not None
    ]
    ranked.sort(key=lambda kv: kv[1]["cost_per_passing_task"])
    if ranked:
        best_key, best = ranked[0]
        sentence = (
            f"Verdict: {best_key} is the cheapest arm that passes, at "
            f"{_fmt_usd(best['cost_per_passing_task'])} per passing task "
            f"({best['passed']} passed / {best['sessions']} sessions, "
            f"total effective cost {_fmt_usd(best['total_cost_usd'])})."
        )
        if len(ranked) > 1:
            worst_key, worst = ranked[-1]
            sentence += (
                f" The most expensive passing arm is {worst_key} at "
                f"{_fmt_usd(worst['cost_per_passing_task'])} per passing task."
            )
        if surv["records"]:
            if surv["survival_rate"] is not None:
                sentence += (
                    f" Git survival across {surv['mature']} mature session(s): "
                    f"{surv['survival_rate'] * 100:.1f}% of written lines still in HEAD."
                )
            if surv["pending"]:
                sentence += f" {surv['pending']} survival record(s) not yet mature."
        out.append(sentence)
    elif arms:
        out.append(
            "Verdict: no pass/fail outcomes recorded yet — showing cost and "
            "activity only. Cost-per-passing-task needs outcomes (report them "
            "as sessions complete)."
        )
    else:
        out.append(
            "Verdict: no data yet — no intelligence sessions and no local "
            "ledger entries. Run work with the OTEL hook on, record effective "
            "costs with `provider-registry.sh cost --record`, and re-run."
        )

    # --- per-arm table ---
    if arms:
        out.append("")
        out.append("Per-arm composite (quality is a gate; objective is cost per passing task):")
        header = (
            f"  {'arm':<40} {'sessions':>8} {'pass':>5} {'fail':>5} {'n/a':>5} "
            f"{'eff. cost':>11} {'$/passing':>11} {'median t2c':>11}"
        )
        out.append(header)
        out.append("  " + "-" * (len(header) - 2))
        for key, a in sorted(arms.items()):
            t2c = a["median_time_to_complete_s"]
            out.append(
                f"  {key:<40} {a['sessions']:>8} {a['passed']:>5} {a['failed']:>5} "
                f"{a['unknown']:>5} {_fmt_usd(a['total_cost_usd']):>11} "
                f"{_fmt_usd(a['cost_per_passing_task']):>11} "
                f"{(str(round(t2c)) + 's') if t2c is not None else '—':>11}"
            )

    # --- survival table ---
    if surv["records"]:
        out.append("")
        out.append("Git survival (local, blame-based):")
        out.append(
            f"  records={surv['records']} mature={surv['mature']} "
            f"pending={surv['pending']} lines_written={surv['lines_written']} "
            f"lines_surviving={surv['lines_surviving']} "
            f"rate={surv['survival_rate'] if surv['survival_rate'] is not None else '—'}"
        )

    return "\n".join(out)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="kpi-composite.sh",
        description="Read-only KPI composite over the arth-intelligence API + local ledgers.",
    )
    p.add_argument("--fixture", default=None,
                   help="dir of canned API responses (health.json, sessions.json) for tests")
    p.add_argument("--json", action="store_true", help="emit the raw composite as JSON instead")
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    endpoint = resolve_endpoint()
    reachable, sessions = fetch_intelligence(endpoint, args.fixture)
    arms = build_arms(sessions, read_cost_ledger())
    surv = survival_summary(read_survival_ledger())
    if args.json:
        doc = {
            "schema_version": SCHEMA_VERSION,
            "intelligence_reachable": reachable,
            "endpoint": endpoint,
            "arms": arms,
            "git_survival": surv,
        }
        print(json.dumps(doc, indent=2, sort_keys=True))
    else:
        print(render(arms, surv, reachable))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
