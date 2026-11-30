#!/usr/bin/env python3
"""Thin Arth Decisions caller for hooks/triage-router.sh (question: hooks/decisions/route.json).

Derived from feat/decisions-routing (2026-09-18); reshaped to the decisions-guard
contract (skills/_lib/decisions-guard.md). The branch's option set lives in the
question file; its option->routing-text mapping lives ONLY in
hooks/triage-router.sh (route_text) - never here (single source rule).

What this file does:
  1. builds the state JSON the question's state_keys ask for
     (user_message, has_active_goal, has_active_autopilot, project, org),
  2. skips the call entirely when the message looks like a credential paste
     or exceeds 8k chars (redaction proper is the wrapper's job),
  3. writes the state to a temp file and runs
        bash "$DECISIONS_SH" ask <state> <question> --gate route --skill triage-router
             --step compact-routing [--old-decision <regex_result>]
     with ARTH_DECISIONS_CONTEXT=hook and ARTH_DECISIONS_TIMEOUT_MS<=3000 (decisions-guard section 9),
  4. prints exactly one line `route=<choice> confidence=<c> mode=<mode>`
     when the wrapper returned a validated choice, else prints nothing,
     (R1/R2) when the question file is the router bundle
     (hooks/decisions/route-router.json: route + six judgments in ONE request) the
     line gains ` risk=<low|medium|high|-> complexity=<…|->
     blast=<isolated_file|feature_area|shared_component|infrastructure|->
     tool_rel=<…|-> latency=<…|-> protected=<true|false|-> id=<route decision
     id|->`; a Score level is `-` when its answer is missing or its confidence
     is below that question's act floor, and the noul is `-` between its flag
     and act probabilities. `id=` is always last. `--old-decision` is
     then sent as `{"route": <value>}` so only the route row carries it,
  5. remembers the row's decision id in the project's pending-outcome ledger
     (`.claude/.decisions-pending-outcomes.jsonl`, gate "route" - the same file
     /review-pr uses for pr_triage) so the route can be labelled later.

Outcome back-fill (`--outcome-for-skill NAME`, run by hooks/decisions-route-outcome.sh
on PreToolUse:Skill): takes the newest pending "route" row, maps the skill
that actually started back to a route option (SKILL_TO_ROUTE below - the
reverse of the hook's route_text keys; unmapped skills label nothing) and
writes `decisions.sh outcome <decision_id> <route> --source skill-start`. Prints
`route-outcome=<route> decision=<id>` on success, nothing otherwise. Every
pending route row is removed on the first skill start, labelled or not; rows
older than PENDING_MAX_AGE_S are never labelled (a skill hours later is not
the answer to that message). Deterministic - no judgment, no Arth Decisions call.

R3 (one label set): when that row is linked to an Arth Router decision
(`router.decision_id`, stamped by `decisions.sh router-link`) and ARTH_ROUTER_URL is
set, the same label goes to the router through `skills/_lib/arth-router.sh
hint-outcome` - idempotency key `decisions-route:<decisions decision id>`, no success
claim, `evaluation_id` = the 64-hex attempt id in `<project>/.arthai-eval-attempt`
when that file exists. The row is read through `decisions.sh row`, never from the
log. Fail-open, bounded (1.5 s + 2.5 s), never blocks the skill.

Exit code is 0 in every case. Stdlib only. No network of its own - the
wrapper is the only caller of the API. The hook decides what to do with the
line (shadow: ignore; enforce: act at or above the act threshold).

Inputs (argv):  --decisions-sh PATH  --question PATH  [--old-decision VALUE]
                --outcome-for-skill NAME  --decisions-sh PATH   (back-fill mode)
Inputs (env):   CLAUDE_USER_PROMPT, ARTH_DECISIONS_MODE (resolved by the hook),
                TRIAGE_HAS_GOAL, TRIAGE_HAS_AUTOPILOT, ARTH_PROJ, ARTH_ORG,
                ARTH_DECISIONS_TIMEOUT_MS (clamped to 3000 in hook context),
                CLAUDE_PROJECT_DIR (pending ledger location)
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile

MAX_MESSAGE_CHARS = 8000
HOOK_DEADLINE_MS = 3000

# Pending-outcome ledger (shared with decisions-state.py's pr_triage rows).
PENDING_OUTCOMES = ".decisions-pending-outcomes.jsonl"
PENDING_MAX_ROWS = 20          # route rows kept; older ones are dropped unlabelled
PENDING_MAX_AGE_S = 2 * 3600   # a skill starting later than this is not this message's answer

# Reverse of hooks/triage-router.sh route_text: the skill that actually
# started -> the route option that would have named it. Skills with no route
# (docs, onboard, ...) are absent on purpose: they label nothing.
SKILL_TO_ROUTE = {
    "incident": "incident",
    "ci-fix": "ci-fix",
    "fix": "bug-fix",
    "pr": "pr-creation",
    "implement": "implementation",
    "planning": "feature-planning",
    "implementation-plan": "feature-planning",
    "qa": "qa-testing",
    "review-pr": "code-review",
    "wiki-knowledge-base": "research",
    "sre": "sre-ops",
    "restart": "restart",
    "explore": "codebase-search",
}

# Credential-looking prompts never leave the machine, even before the
# wrapper's redactor: the shapes here are the common key/token formats plus
# the generic "<name>[:=] <value>" assignment the contract lists (section 4).
_CREDENTIAL_PATTERNS = [
    re.compile(r"(?i)(api[_-]?key|token|secret|password|passwd|authorization|bearer)\s*[:=]\s*\S+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                       # AWS access key id
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),             # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),           # Slack
    re.compile(r"\bsk-(ant-)?[A-Za-z0-9_-]{20,}\b"),            # OpenAI / Anthropic
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),  # JWT
]


def _looks_like_credential(text):
    return any(p.search(text) for p in _CREDENTIAL_PATTERNS)


def _env_bool(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes")


def _parse_args(argv):
    opts = {"decisions_sh": "", "question": "", "old_decision": "", "outcome_for_skill": ""}
    i = 0
    while i < len(argv):
        a = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if a == "--decisions-sh":
            opts["decisions_sh"] = nxt
            i += 2
        elif a == "--question":
            opts["question"] = nxt
            i += 2
        elif a == "--old-decision":
            opts["old_decision"] = nxt
            i += 2
        elif a == "--outcome-for-skill":
            opts["outcome_for_skill"] = nxt
            i += 2
        else:
            i += 1
    return opts


def _clamped_timeout_ms():
    raw = (os.environ.get("ARTH_DECISIONS_TIMEOUT_MS", "").strip()
           or os.environ.get("JEV_TIMEOUT_MS", "").strip())  # legacy alias
    try:
        ms = int(raw) if raw else HOOK_DEADLINE_MS
    except ValueError:
        ms = HOOK_DEADLINE_MS
    if ms <= 0 or ms > HOOK_DEADLINE_MS:
        ms = HOOK_DEADLINE_MS
    return ms


def _extract_answer(stdout, criteria):
    """Return (choice, confidence, decision_id) from the wrapper's answers JSON or None.
    decision_id is "" when the wrapper did not report one (older wrappers, stubs)."""
    try:
        data = json.loads(stdout)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    ids = data.get("decision_ids")
    decision_id = ids.get("route", "") if isinstance(ids, dict) else ""
    if not isinstance(decision_id, str):
        decision_id = ""
    answers = data.get("answers", data)
    if not isinstance(answers, dict):
        return None
    ans = answers.get("route")
    if not isinstance(ans, dict):
        return None
    choice = ans.get("choice")
    conf = ans.get("confidence")
    if not isinstance(choice, str) or choice not in criteria:
        return None
    if isinstance(conf, bool) or not isinstance(conf, (int, float)):
        return None
    conf = float(conf)
    if conf != conf or conf < 0.0 or conf > 1.0:  # NaN / out of range
        return None
    return choice, conf, decision_id


def _load_questions(path):
    """(route criteria, {question_id: (levels, act floor)} for the bundle's Score
    questions and (None, act, flag) for its noul questions, is_bundle). A bundle
    lists question files relative to itself."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not (isinstance(data, dict) and "questions" in data and "question_id" not in data):
        return data.get("criteria", {}), {}, False
    base = os.path.dirname(os.path.abspath(path))
    criteria, scores = {}, {}
    for item in data.get("questions") or []:
        if isinstance(item, str):
            with open(item if os.path.isabs(item) else os.path.join(base, item), encoding="utf-8") as fh:
                item = json.load(fh)
        if not isinstance(item, dict):
            continue
        if item.get("question_id") == "route":
            criteria = item.get("criteria", {})
        elif item.get("type") == "score" and isinstance(item.get("criteria"), dict):
            act = (item.get("thresholds") or {}).get("act")
            scores[item.get("question_id")] = (list(item["criteria"]), act)
        elif item.get("type") == "noul":
            thresholds = item.get("thresholds") or {}
            scores[item.get("question_id")] = (None, thresholds.get("act"),
                                               thresholds.get("flag"))
    return criteria, scores, True


def _answers(stdout):
    """The wrapper's `answers` object, or {} — parsed once per run."""
    try:
        answers = json.loads(stdout)["answers"]
    except (ValueError, TypeError, KeyError):
        return {}
    return answers if isinstance(answers, dict) else {}


def _num(value):
    """A real number (not a bool), else None."""
    return None if isinstance(value, bool) or not isinstance(value, (int, float)) else value


def _extract_level(answers, qid, scores):
    """The Score level for `qid`, or "-" (missing, malformed, below its act floor)."""
    entry = scores.get(qid)
    if not isinstance(entry, tuple) or len(entry) != 2:
        return "-"
    levels, act = entry
    try:
        ans = answers[qid]
        level, conf = ans["level"], ans["confidence"]
    except (TypeError, KeyError):
        return "-"
    conf, act = _num(conf), _num(act)
    if level not in (levels or ()) or conf is None or act is None or not conf >= act:
        return "-"
    return level


def _extract_noul(answers, qid, scores):
    """A noul question's claim as "true" / "false" / "-". decisions-guard section 5:
    a noul answer is a probability with no confidence, so its act/flag are
    thresholds on the CLAIM — at/above act it is asserted, at/below flag it is
    denied, and in between nothing is sent (the router's own view decides)."""
    entry = scores.get(qid)
    if not isinstance(entry, tuple) or len(entry) != 3:
        return "-"
    _levels, act, flag = entry
    try:
        value = _num(answers[qid]["noul"])
    except (TypeError, KeyError):
        return "-"
    act, flag = _num(act), _num(flag)
    if value is None or act is None or flag is None or not 0.0 <= value <= 1.0:
        return "-"
    if value >= act:
        return "true"
    if value <= flag:
        return "false"
    return "-"


# The ledger's two names (Arth Decisions rename, until 1.2.0). The name
# _pending_path() does not return is the legacy ledger: read, never written.
# A legacy row that is consumed or pruned is recorded as {"resolved": <key>}
# in the canonical ledger, so it is never read again.
PENDING_NAMES = (".decisions-pending-outcomes.jsonl", ".jev-pending-outcomes.jsonl")  # legacy alias


def _pending_path():
    project = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    return os.path.join(project, ".claude", PENDING_OUTCOMES)


def _legacy_pending_paths():
    canon = _pending_path()
    return [os.path.join(os.path.dirname(canon), n) for n in PENDING_NAMES if n != os.path.basename(canon)]


def _pending_key(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def _read_pending_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _pending_state():
    """(canonical live rows, resolved records, live legacy rows keyed)."""
    canon = _read_pending_file(_pending_path())
    resolved = [r for r in canon if "resolved" in r]
    done = {r.get("resolved") for r in resolved}
    legacy = [(r, _pending_key(r)) for p in _legacy_pending_paths() for r in _read_pending_file(p)]
    return ([r for r in canon if "resolved" not in r], resolved,
            [(r, k) for r, k in legacy if k not in done])


def _read_pending():
    """All live rows of the ledger, legacy rows first, in file order (non-route rows too)."""
    canon, _resolved, legacy = _pending_state()
    return [dict(r) for r, _k in legacy] + canon


def _write_pending(rows):
    """Write the live rows. Rows that came from the legacy ledger stay there;
    a legacy row missing from `rows` gets a resolved record instead."""
    path = _pending_path()
    _canon, resolved, legacy = _pending_state()
    keep = {_pending_key(r) for r in rows}
    out = list(resolved) + [{"resolved": k, "ts": _now_iso()} for r, k in legacy if k not in keep]
    legacy_keys = {k for _r, k in legacy}
    out += [r for r in rows if _pending_key(r) not in legacy_keys]
    if not out:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in out:
            fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _now_iso():
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _row_age_s(row):
    import calendar
    ts = row.get("ts")
    try:
        if isinstance(ts, (int, float)):
            t = float(ts)
        else:
            import time as _t
            t = calendar.timegm(_t.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return None
    import time
    return time.time() - t


def _remember_route(decision_id, choice, conf, mode, old_decision):
    """Append the pending route row; keep the ledger bounded."""
    rows = _read_pending()
    others = [r for r in rows if r.get("gate") != "route"]
    routes = [r for r in rows if r.get("gate") == "route"]
    routes.append({
        "gate": "route", "ids": {"route": decision_id}, "ts": _now_iso(),
        "decisions": choice, "confidence": round(conf, 3), "mode": mode,
        "old_decision": old_decision or "none",
    })
    routes = routes[-PENDING_MAX_ROWS:]
    _write_pending(others + routes)


def _eval_attempt_id():
    """The evaluation attempt id an eval handoff left at the project root
    (one line, 64 hex) or "". Never inferred from anything else."""
    project = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    try:
        with open(os.path.join(project, ".arthai-eval-attempt"), encoding="utf-8") as fh:
            value = fh.readline().strip()
    except OSError:
        return ""
    return value if re.match(r"^[0-9a-f]{64}$", value) else ""


def _report_to_router(decisions_sh, decision_id, route, hinted_route):
    """R3: the route label also goes to the Arth Router decision linked to the row."""
    if not os.environ.get("ARTH_ROUTER_URL"):
        return
    client = os.path.join(os.path.dirname(os.path.abspath(decisions_sh)), "arth-router.sh")
    if not os.path.isfile(client):
        return
    try:
        proc = subprocess.run(["bash", decisions_sh, "row", str(decision_id)],
                              capture_output=True, text=True, timeout=1.5)
        link = json.loads(proc.stdout or "{}").get("router")
    except (subprocess.TimeoutExpired, OSError, ValueError, AttributeError):
        return
    if not isinstance(link, dict) or not isinstance(link.get("decision_id"), str):
        return
    hint = link.get("hint") if isinstance(link.get("hint"), dict) else {}
    try:
        subprocess.run(
            ["bash", client, "hint-outcome", link["decision_id"], "decisions-route:%s" % decision_id,
             route, str(hinted_route or ""), str(hint.get("type_hint") or ""), _eval_attempt_id()],
            capture_output=True, text=True, timeout=2.5)
    except (subprocess.TimeoutExpired, OSError):
        pass


def outcome_for_skill(skill, decisions_sh):
    """Back-fill mode: label the newest pending route row with the started skill."""
    skill = (skill or "").strip()
    if ":" in skill:                       # plugin-prefixed name (forge:qa)
        skill = skill.rsplit(":", 1)[1]
    skill = skill.lstrip("/")
    rows = _read_pending()
    routes = [r for r in rows if r.get("gate") == "route"]
    if not routes:
        return 0
    others = [r for r in rows if r.get("gate") != "route"]
    newest = routes[-1]
    # Every route row is consumed on the first skill start, labelled or not:
    # the next routed message starts a fresh question.
    _write_pending(others)
    route = SKILL_TO_ROUTE.get(skill)
    ids = newest.get("ids") if isinstance(newest.get("ids"), dict) else {}
    decision_id = ids.get("route")
    if not route or not decision_id or not decisions_sh or not os.path.isfile(decisions_sh):
        return 0
    age = _row_age_s(newest)
    if age is None or age > PENDING_MAX_AGE_S:
        return 0
    try:
        proc = subprocess.run(
            ["bash", decisions_sh, "outcome", str(decision_id), route, "--source", "skill-start"],
            capture_output=True, text=True, timeout=3.0,
        )
    except (subprocess.TimeoutExpired, OSError):
        return 0
    if proc.returncode == 0:
        sys.stdout.write("route-outcome=%s decision=%s\n" % (route, decision_id))
        sys.stdout.flush()
        try:
            answer = newest.get("decisions")
            if answer is None:
                answer = newest.get("decisions", newest.get("jev"))  # legacy alias: rows from either release
            _report_to_router(decisions_sh, decision_id, route, answer)
        except Exception:  # noqa: BLE001 - fail open
            pass
    return 0


def main(argv):
    opts = _parse_args(argv)
    if opts["outcome_for_skill"]:
        return outcome_for_skill(opts["outcome_for_skill"], opts["decisions_sh"])
    decisions_sh = opts["decisions_sh"]
    question = opts["question"]
    if not decisions_sh or not os.path.isfile(decisions_sh):
        return 0
    if not question or not os.path.isfile(question):
        return 0

    message = os.environ.get("CLAUDE_USER_PROMPT", "")
    if not message.strip():
        return 0
    if len(message) > MAX_MESSAGE_CHARS or _looks_like_credential(message):
        return 0

    try:
        criteria, scores, bundle = _load_questions(question)
    except (OSError, ValueError, AttributeError):
        return 0
    if not isinstance(criteria, dict) or not criteria:
        return 0

    mode = (os.environ.get("ARTH_DECISIONS_MODE", "").strip()
            or os.environ.get("JEV_MODE", "").strip() or "shadow")  # legacy alias

    state = {
        "user_message": message,
        "has_active_goal": _env_bool("TRIAGE_HAS_GOAL"),
        "has_active_autopilot": _env_bool("TRIAGE_HAS_AUTOPILOT"),
        "project": os.environ.get("ARTH_PROJ", ""),
        "org": os.environ.get("ARTH_ORG", "default"),
    }

    timeout_ms = _clamped_timeout_ms()
    env = dict(os.environ)
    # The hook's own values must win under either name: set the new name and
    # its legacy alias to the SAME value (no conflict warning, until 1.2.0).
    env["ARTH_DECISIONS_CONTEXT"] = "hook"
    env["ARTH_DECISIONS_TIMEOUT_MS"] = str(timeout_ms)
    env["ARTH_DECISIONS_MODE"] = mode
    env["JEV_CONTEXT"] = "hook"  # legacy alias
    env["JEV_TIMEOUT_MS"] = str(timeout_ms)  # legacy alias
    env["JEV_MODE"] = mode  # legacy alias

    state_path = None
    try:
        fd, state_path = tempfile.mkstemp(prefix="triage-decisions-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh)

        cmd = [
            "bash", decisions_sh, "ask", state_path, question,
            "--gate", "route",
            "--skill", "triage-router",
            "--step", "compact-routing",
        ]
        if opts["old_decision"]:
            # A bundle's other rows must not inherit the route's old decision.
            cmd += ["--old-decision", json.dumps({"route": opts["old_decision"]})
                    if bundle else opts["old_decision"]]

        # Belt and braces: the wrapper owns the deadline, but a wedged wrapper
        # must never wedge the hook (hook-defs.json gives the hook 5 s).
        try:
            proc = subprocess.run(
                cmd, env=env, capture_output=True, text=True,
                timeout=(timeout_ms / 1000.0) + 0.5,
            )
        except (subprocess.TimeoutExpired, OSError):
            return 0
        if proc.returncode != 0 or not proc.stdout.strip():
            return 0

        got = _extract_answer(proc.stdout, criteria)
        if got is None:
            return 0
        choice, conf, decision_id = got
        line = "route=%s confidence=%.3f mode=%s" % (choice, conf, mode)
        if bundle:
            # R1 risk + complexity, R2 the four judgments the router cannot
            # compute. `id=` stays LAST: the hook reads every other key by its
            # trailing space, and the id by the ` id=` anchor.
            answers = _answers(proc.stdout)
            line += (" risk=%s complexity=%s blast=%s tool_rel=%s latency=%s"
                     " protected=%s id=%s") % (
                _extract_level(answers, "route_risk", scores),
                _extract_level(answers, "route_complexity", scores),
                _extract_level(answers, "route_blast_radius", scores),
                _extract_level(answers, "route_tool_reliability", scores),
                _extract_level(answers, "route_latency", scores),
                _extract_noul(answers, "route_protected_path", scores),
                decision_id if re.match(r"^[A-Za-z0-9-]{1,64}$", decision_id) else "-")
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        if decision_id:
            try:
                _remember_route(decision_id, choice, conf, mode, opts["old_decision"])
            except Exception:  # noqa: BLE001 - the ledger is best-effort
                pass
    except Exception:  # noqa: BLE001 - fail open, print nothing
        return 0
    finally:
        if state_path:
            try:
                os.unlink(state_path)
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:  # noqa: BLE001
        pass
    sys.exit(0)
