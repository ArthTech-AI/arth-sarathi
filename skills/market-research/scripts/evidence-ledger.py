#!/usr/bin/env python3
"""Validate citations, dates, provenance and confidence in a market-research ledger."""
import argparse
from datetime import date
import json
from pathlib import Path, PurePosixPath
import re
import sys
from urllib.parse import urlparse

DATE = re.compile(r'\d{4}-\d{2}-\d{2}\Z')
CLAIM_KINDS = {'client_fact', 'market_evidence', 'inference', 'unknown'}
CONFIDENCE = {'high', 'medium', 'low'}
TEMPORAL = {'current', 'historical', 'undated', 'not_applicable'}
SEARCH_HOSTS = {'google.com', 'www.google.com', 'bing.com', 'www.bing.com',
                'search.yahoo.com', 'duckduckgo.com', 'www.duckduckgo.com'}


def parse_date(value, field, errors, allow_unknown=False):
    if allow_unknown and value == 'unknown':
        return None
    if not isinstance(value, str) or not DATE.fullmatch(value):
        errors.append(f'{field} must be an ISO date' + (' or unknown' if allow_unknown else ''))
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        errors.append(f'{field} is not a real calendar date')
        return None


def validate_ledger(ledger, client):
    errors = []
    if not isinstance(ledger, dict) or ledger.get('schema_version') != 1:
        return ['ledger must be an object with schema_version 1']
    if ledger.get('client') != client:
        errors.append('ledger client does not match the requested client')
    research_date = parse_date(ledger.get('research_date'), 'research_date', errors)
    if ledger.get('mode') not in {'industry', 'competitors', 'trends'}:
        errors.append('mode must be industry, competitors, or trends')
    sources = ledger.get('sources')
    claims = ledger.get('claims')
    if not isinstance(sources, list) or not isinstance(claims, list):
        return errors + ['sources and claims must be arrays']
    if not claims:
        errors.append('ledger must include at least one claim or explicit unknown')
    elif not any(isinstance(claim, dict) and claim.get('kind') == 'market_evidence'
                 for claim in claims):
        errors.append('a completed research report requires at least one sourced market_evidence claim')

    source_by_id = {}
    for index, source in enumerate(sources):
        label = f'sources[{index}]'
        if not isinstance(source, dict):
            errors.append(f'{label} must be an object')
            continue
        sid = source.get('id')
        if not isinstance(sid, str) or not re.fullmatch(r'S[1-9][0-9]*', sid):
            errors.append(f'{label}.id must use S1, S2, ... form')
        elif sid in source_by_id:
            errors.append(f'duplicate source id {sid}')
        else:
            source_by_id[sid] = source
        for field in ('title', 'publisher'):
            if not isinstance(source.get(field), str) or not source[field].strip():
                errors.append(f'{label}.{field} is required')
        url = source.get('url')
        parsed = urlparse(url) if isinstance(url, str) else None
        if (not parsed or parsed.scheme != 'https' or not parsed.netloc or
                parsed.hostname in SEARCH_HOSTS or parsed.path in ('', '/')):
            errors.append(f'{label}.url must be a direct HTTPS source page, not a search/results page')
        published = parse_date(source.get('published_date'), f'{label}.published_date', errors, allow_unknown=True)
        accessed = parse_date(source.get('accessed_date'), f'{label}.accessed_date', errors)
        if research_date and accessed and accessed != research_date:
            errors.append(f'{label}.accessed_date must equal the ledger research_date')
        if research_date and published and published > research_date:
            errors.append(f'{label}.published_date cannot be after research_date')

    claim_ids = set()
    for index, claim in enumerate(claims):
        label = f'claims[{index}]'
        if not isinstance(claim, dict):
            errors.append(f'{label} must be an object')
            continue
        cid = claim.get('id')
        if not isinstance(cid, str) or not re.fullmatch(r'C[1-9][0-9]*', cid):
            errors.append(f'{label}.id must use C1, C2, ... form')
        elif cid in claim_ids:
            errors.append(f'duplicate claim id {cid}')
        else:
            claim_ids.add(cid)
        if not isinstance(claim.get('text'), str) or not claim['text'].strip():
            errors.append(f'{label}.text is required')
        kind = claim.get('kind')
        if kind not in CLAIM_KINDS:
            errors.append(f'{label}.kind must be one of {", ".join(sorted(CLAIM_KINDS))}')
        if claim.get('confidence') not in CONFIDENCE:
            errors.append(f'{label}.confidence must be high, medium, or low')
        temporal = claim.get('temporal')
        if temporal not in TEMPORAL:
            errors.append(f'{label}.temporal must be one of {", ".join(sorted(TEMPORAL))}')
        refs = claim.get('source_ids', [])
        if not isinstance(refs, list) or any(not isinstance(ref, str) for ref in refs):
            errors.append(f'{label}.source_ids must be an array of source ids')
            refs = []
        for ref in refs:
            if ref not in source_by_id:
                errors.append(f'{label} cites missing source {ref}')
        client_ref = claim.get('client_ref')
        if kind == 'client_fact':
            if not isinstance(client_ref, str):
                errors.append(f'{label}.client_ref is required for a client fact')
            else:
                path = PurePosixPath(client_ref)
                if (path.is_absolute() or '..' in path.parts or len(path.parts) < 3 or
                        path.parts[0] != 'clients' or path.parts[1] != client):
                    errors.append(f'{label}.client_ref must stay within clients/{client}/')
            if refs:
                errors.append(f'{label} client facts must cite client_ref, not market source ids')
        elif kind in {'market_evidence', 'inference'} and not refs:
            errors.append(f'{label} {kind} requires at least one source citation')
        elif kind == 'unknown':
            if not isinstance(claim.get('text'), str) or '[DATA NEEDED:' not in claim['text']:
                errors.append(f'{label} unknown must be visibly marked [DATA NEEDED: ...]')
            if refs:
                errors.append(f'{label} unknown cannot be presented as source-supported evidence')
        if temporal == 'current' and kind in {'market_evidence', 'inference'}:
            cited_dates = [parse_date(source_by_id[ref].get('published_date'),
                                      f'{label}.source {ref}.published_date', [], allow_unknown=True)
                           for ref in refs if ref in source_by_id]
            fresh = [published for published in cited_dates if published and research_date and
                     0 <= (research_date - published).days <= 365]
            if not fresh:
                errors.append(f'{label} is labeled current but has no cited source published within 12 months')
        if temporal == 'undated' and kind in {'market_evidence', 'inference'} and any(
                source_by_id[ref].get('published_date') != 'unknown'
                for ref in refs if ref in source_by_id):
            errors.append(f'{label} is labeled undated but a cited source has a publication date')
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger', type=Path, help='JSON evidence ledger to validate')
    parser.add_argument('--client', required=True, help='Expected client slug')
    args = parser.parse_args()
    try:
        ledger = json.loads(args.ledger.read_text())
        errors = validate_ledger(ledger, args.client)
    except (OSError, json.JSONDecodeError) as error:
        parser.exit(2, f'evidence-ledger: {error}\n')
    if errors:
        print('Research output blocked: evidence ledger is incomplete or invalid.')
        for error in errors:
            print(f'- {error}')
        return 1
    print(f"Evidence ledger passed: {len(ledger['claims'])} claims; {len(ledger['sources'])} sources; research date {ledger['research_date']}.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
