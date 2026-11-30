#!/bin/bash
# PostToolUse: compare shared spec body with its recorded hash; read-only.
set -euo pipefail
INPUT=$(cat)
# Claude Code shows a PostToolUse hook's plain stdout to the user only; the
# model sees hookSpecificOutput.additionalContext (verified live, 2.1.332).
_drift_event="$(printf '%s' "$INPUT" | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("hook_event_name") or "")
except Exception: print("")' 2>/dev/null || true)"
_drift_out="$(python3 - 3<<<"$INPUT" <<'PY'
import hashlib, json, os, re, sys
from pathlib import Path
try:
    with os.fdopen(3) as payload_stream:
        payload = json.load(payload_stream)
    args = payload.get('tool_input', {})
    file = Path(args.get('file_path', args.get('filePath', '')))
    if '/.claude/specs/' not in str(file) or file.suffix != '.md' or not file.is_file():
        sys.exit(0)
    if file.stat().st_size > 1048576:
        print('SPEC_DRIFT_UNVERIFIED: spec exceeds 1 MiB; compare manually.')
        sys.exit(0)
    content = file.read_text()
    match = re.match(r'^---\s*\n(.*?)\n---', content, re.DOTALL)
    if not match:
        sys.exit(0)
    metadata = {}
    for line in match.group(1).splitlines():
        if ':' in line:
            key, value = line.split(':', 1)
            metadata[key.strip()] = value.strip()
    stored = metadata.get('spec_hash')
    if not stored or stored == 'PENDING':
        sys.exit(0)
    body = re.sub(r'^---\s*\n.*?\n---\s*\n', '', content, count=1, flags=re.DOTALL)
    current = hashlib.sha256(' '.join(body.split()).encode()).hexdigest()
    if stored == current:
        sys.exit(0)
    feature = metadata.get('feature', 'unknown')[:200]
    if metadata.get('kind') == 'design-spec':
        print(f"DESIGN_SPEC_DRIFT_DETECTED: Design spec for '{feature}' has been edited (spec_hash mismatch). Run /planning {feature} --design-spec-only to regenerate from the PRD. (--sync mode lands in v1.1.)")
    else:
        print(f"SPEC_DRIFT_DETECTED: Spec for '{feature}' has changed since the plan was created. Run /planning {feature} --sync to update the plan, or /planning {feature} full to re-plan from scratch.")
except (OSError, ValueError, TypeError, AttributeError):
    print('SPEC_DRIFT_UNVERIFIED: could not read the edited spec.')
PY
)"
[ -n "$_drift_out" ] || exit 0
if [ "$_drift_event" = "PostToolUse" ]; then
    printf '%s' "$_drift_out" | python3 -c 'import json,sys; print(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": sys.stdin.read().strip()}}))'
else
    printf '%s\n' "$_drift_out"
fi
