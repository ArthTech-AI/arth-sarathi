#!/usr/bin/env python3
"""Opt-in PR-review routing pilot. Consumes a resolved Arth Decisions token; never calls Arth Decisions.

Route output is JSON: action=baseline|observe|execute|denied. Do not eval it.
Evidence is local JSONL. A routing suggestion is never recorded as an execution.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

VERSION = "review-routing-v1"
TOKEN_FIELDS = ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens')
MODEL = re.compile(r"claude-(haiku|sonnet|opus)-[a-zA-Z0-9.-]+\Z")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def post(path, body):
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("ARTH_ROUTER_TOKEN") or os.environ.get("ARTH_PLATFORM_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(os.environ["ARTH_ROUTER_URL"].rstrip('/') + path,
                                 data=json.dumps(body).encode(), headers=headers)
    with urllib.request.build_opener(NoRedirect).open(req, timeout=2) as response:
        raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("response too large")
        return json.loads(raw)


def append(path, row):
    # Caller chooses a project-local path; never store diff, prompt, or credentials.
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(row, allow_nan=False) + '\n').encode()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)


def requirements(gate_output, baseline, key, mode):
    lines = gate_output.splitlines()
    token = next((x[9:] for x in lines if x.startswith('decision=')), '')
    raw_ids = next((x[4:] for x in lines if x.startswith('ids=')), '{}')
    ids = json.loads(raw_ids)
    if not isinstance(ids, dict) or len(ids) > 32 or any(
            not isinstance(k, str) or not isinstance(v, str) or len(v) > 128 for k, v in ids.items()):
        raise ValueError('invalid Arth Decisions ids')
    parts = token.split()
    depth, flags = 'standard', []
    if len(parts) >= 3 and parts[1] in ('skim', 'standard', 'deep'):
        # Token's numeric confidence describes PR TYPE, not review depth.
        # Depth has already passed its own threshold in decisions-state.py.
        conf = float(parts[2])
        if not math.isfinite(conf) or not 0 <= conf <= 1:
            raise ValueError('invalid gate token')
        flags = [x for x in parts[3:] if x in ('auth', 'blocker', 'domain', 'migration')]
        depth = parts[1]
        # Match the current skill's additional 0.8 condition; never invent a new downgrade.
        if depth == 'skim' and (conf < .8 or set(flags) & {'auth', 'blocker'} or not ids):
            depth = 'standard'
    return dict(version=VERSION, baseline_llm=baseline, depth=depth,
                decision_ids=ids, flags=flags, mode=mode, review_key=key)


def route(args):
    mode = os.environ.get('ARTH_ROUTER_REVIEW_MODE', 'off')
    result = dict(action='baseline', reason='disabled')
    if mode not in ('shadow', 'enforce'):
        return result
    if not os.environ.get('ARTH_ROUTER_URL'):
        return dict(result, reason='router_unconfigured')
    llms = json.loads(args.llms)
    if (not isinstance(llms, list) or not llms or args.baseline not in llms
            or any(not isinstance(m, str) or not MODEL.fullmatch(m) for m in llms)):
        raise ValueError('use exact spawnable catalog IDs and include baseline')
    gate_output = Path(args.gate_output).read_text()
    gate = next((x[9:] for x in gate_output.splitlines() if x.startswith('decision=')), '').split()
    if len(gate) < 3 or gate[0] not in ('bug', 'feature', 'refactor', 'docs', 'chore', 'dependency', 'table') or gate[1] not in ('skim', 'standard', 'deep'):
        return dict(action='baseline', reason='decisions_gate_inactive')
    review = requirements(gate_output, args.baseline, args.review_key, mode)
    body = dict(task=dict(description='Review pull request', type_hint='code_review'),
                options=dict(llms=llms, harnesses=['claude-code'], platforms=[args.platform]),
                principal=dict(org=os.environ.get('ARTH_ORG', 'default'), project=args.repo),
                review=review)
    start = time.monotonic()
    response = post('/route', body)
    if not isinstance(response, dict):
        raise ValueError('invalid router response')
    attempt = str(uuid.uuid4())
    result = dict(action='observe' if mode == 'shadow' else 'execute', attempt_id=attempt,
                  mode=mode, review_key=args.review_key, baseline_llm=args.baseline,
                  decision_ids=review['decision_ids'])
    if response.get('denied') is True:
        result.update(action='denied' if mode == 'enforce' else 'observe', denied=True)
    else:
        policy = response.get('review_policy') or {}
        decision = response.get('decision') or {}
        if not isinstance(policy, dict) or not isinstance(decision, dict):
            raise ValueError('invalid policy or decision')
        if (policy.get('version') != VERSION or policy.get('baseline_llm') != args.baseline
                or decision.get('llm') not in llms or decision.get('platform') != args.platform
                or decision.get('harness') != 'claude-code'
                or decision.get('effort') not in ('low', 'medium', 'high')):
            # Do not execute a response from an old server that ignored review requirements.
            raise ValueError('unsupported review response')
        routing_policy = response.get('policy') or {}
        if not isinstance(routing_policy, dict):
            raise ValueError('invalid routing policy')
        did = routing_policy.get('decision_id')
        if not isinstance(did, str) or not did:
            raise ValueError('missing decision id')
        result.update(decision_id=did, decision=decision,
                      model_alias=MODEL.fullmatch(decision['llm']).group(1),
                      review_policy=policy, estimate=response.get('estimate'))
    result['latency_ms'] = round((time.monotonic() - start) * 1000, 2)
    # Persist before allowing execution. Failure to record must not silently activate a pilot.
    try:
        append(args.evidence, dict(kind='route', version=VERSION, ts=time.time(), **result))
    except OSError:
        if result['action'] != 'denied':
            raise
        # An unavailable journal cannot turn an explicit refusal into permission.
        result['evidence_error'] = 'write_failed'
    return result


def record(args):
    rows = [json.loads(x) for x in Path(args.evidence).read_text().splitlines() if x.strip()]
    routed = next((r for r in rows if r.get('kind') == 'route' and r.get('attempt_id') == args.attempt_id), None)
    if routed is None:
        raise ValueError('unknown attempt')
    if any(r.get('kind') == 'execution' and r.get('attempt_id') == args.attempt_id for r in rows):
        return dict(recorded=False, duplicate=True)
    if not MODEL.fullmatch(args.actual_llm):
        raise ValueError('invalid actual model')
    for value in (args.cost_usd, args.decisions_cost_usd, args.duration_secs):
        if value is not None and (not math.isfinite(value) or value < 0):
            raise ValueError('invalid actuals')
    tokens = {name: getattr(args, name, None) for name in TOKEN_FIELDS}
    if any(value is not None and (type(value) is not int or value < 0) for value in tokens.values()):
        raise ValueError('invalid token counts')
    telemetry_source = getattr(args, 'telemetry_source', None)
    if any(value is not None for value in tokens.values()) and not (telemetry_source or '').strip():
        raise ValueError('token counts require execution telemetry provenance')
    row = dict(kind='execution', version=VERSION, ts=time.time(), attempt_id=args.attempt_id,
               decision_id=routed.get('decision_id'), actual_llm=args.actual_llm,
               actual_platform=args.platform, review_completed=args.completed == 'true',
               review_cost_usd=args.cost_usd, decisions_cost_usd=args.decisions_cost_usd,
               duration_secs=args.duration_secs, adequate=args.adequate,
               missed_blockers=args.missed_blockers, assessment_source=args.assessment_source)
    row.update(tokens=tokens, telemetry_source=telemetry_source)
    if (args.adequate is not None or args.missed_blockers is not None) and not args.assessment_source:
        raise ValueError('quality judgments require independent assessment provenance')
    append(args.evidence, row)
    # Local evidence deliberately avoids charging shadow suggestions as executed models.
    return dict(recorded=True, attempt_id=args.attempt_id)


def assess(args):
    rows = [json.loads(x) for x in Path(args.evidence).read_text().splitlines() if x.strip()]
    if not any(r.get('kind') == 'execution' and r.get('attempt_id') == args.attempt_id for r in rows):
        raise ValueError('assessment requires an executed review')
    append(args.evidence, dict(kind='assessment', version=VERSION, ts=time.time(),
           attempt_id=args.attempt_id, adequate=args.adequate,
           missed_blockers=args.missed_blockers, assessment_source=args.assessment_source))
    return dict(recorded=True, attempt_id=args.attempt_id)


def report(args):
    rows = [json.loads(x) for x in Path(args.evidence).read_text().splitlines() if x.strip()]
    routes = {r['attempt_id']: r for r in rows if r.get('kind') == 'route'}
    executions = {r['attempt_id']: r for r in rows if r.get('kind') == 'execution'}
    for row in rows:
        if row.get('kind') == 'assessment' and row.get('attempt_id') in executions:
            executions[row['attempt_id']].update({k: row[k] for k in ('adequate', 'missed_blockers', 'assessment_source')})
    out = {}
    for mode in ('shadow', 'enforce'):
        rr = {k: v for k, v in routes.items() if v['mode'] == mode}
        ee = [v for k, v in executions.items() if k in rr]
        known = [e for e in ee if e['review_cost_usd'] is not None and e['decisions_cost_usd'] is not None]
        assessed = [e for e in ee if e['adequate'] is not None]
        adequate = sum(e['adequate'] == 'yes' for e in assessed)
        complete_evidence = bool(ee) and len(known) == len(ee) == len(assessed)
        out[mode] = dict(routes=len(rr), executions=len(ee),
                        token_observations={name: {
                            'executions': sum((e.get('tokens') or {}).get(name) is not None for e in ee),
                            'sum': sum((e.get('tokens') or {}).get(name) or 0 for e in ee)
                                if any((e.get('tokens') or {}).get(name) is not None for e in ee) else None,
                        } for name in TOKEN_FIELDS},
                        cost_per_adequate_review_usd=(sum(e['review_cost_usd'] + e['decisions_cost_usd'] for e in known) / adequate) if complete_evidence and adequate else None,
                        changed_suggestions=sum(r.get('decision', {}).get('llm', r['baseline_llm']) != r['baseline_llm'] for r in rr.values()),
                        denials=sum(bool(r.get('denied')) for r in rr.values()),
                        known_total_cost_executions=len(known),
                        total_cost_usd=sum(e['review_cost_usd'] + e['decisions_cost_usd'] for e in known) if known else None,
                        assessed_reviews=len(assessed), adequate_reviews=sum(e['adequate'] == 'yes' for e in assessed),
                        missed_blockers=sum(e['missed_blockers'] for e in ee if e['missed_blockers'] is not None)
                            if any(e['missed_blockers'] is not None for e in ee) else None)
    return dict(cohorts=out, savings_claim=None,
                limitation='Observational pilot counts, not a paired quality/savings experiment. Unknown costs and quality remain unknown.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('route')
    for name in ('gate-output', 'baseline', 'llms', 'platform', 'repo', 'review-key', 'evidence'):
        r.add_argument('--' + name, required=True)
    o = sub.add_parser('record')
    for name in ('attempt-id', 'actual-llm', 'platform', 'evidence'):
        o.add_argument('--' + name, required=True)
    o.add_argument('--completed', choices=['true', 'false'], required=True)
    for name in ('cost-usd', 'decisions-cost-usd', 'duration-secs'):
        o.add_argument('--' + name, type=float)
    o.add_argument('--adequate', choices=['yes', 'no'])
    o.add_argument('--missed-blockers', type=int)
    o.add_argument('--assessment-source')
    for name in TOKEN_FIELDS:
        o.add_argument('--' + name.replace('_', '-'), type=int)
    o.add_argument('--telemetry-source')
    a = sub.add_parser('assess')
    for name in ('attempt-id', 'evidence', 'assessment-source'):
        a.add_argument('--' + name, required=True)
    a.add_argument('--adequate', choices=['yes', 'no'], required=True)
    a.add_argument('--missed-blockers', type=int, required=True)
    sub.add_parser('report').add_argument('--evidence', required=True)
    args = p.parse_args()
    try:
        if getattr(args, 'missed_blockers', None) is not None and args.missed_blockers < 0:
            raise ValueError('negative count')
        result = dict(route=route, record=record, assess=assess, report=report)[args.cmd](args)
    except urllib.error.HTTPError as exc:
        # Explicit access/budget refusal must not turn into a fallback approval.
        result = dict(action='denied' if exc.code in (401, 403) and os.environ.get('ARTH_ROUTER_REVIEW_MODE') == 'enforce' else 'baseline', reason='router_http_error')
    except (OSError, ValueError, KeyError, TypeError):
        result = dict(action='baseline', reason='unavailable_or_invalid')
    print(json.dumps(result, allow_nan=False))


if __name__ == '__main__':
    main()
