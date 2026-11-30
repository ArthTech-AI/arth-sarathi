# Native CI failure remediation

Read the complete `references/arth-source.md` and `references/codex-runtime.md`. Preserve
all five required-context steps before mode detection; all ci/staging/prod modes,
`--decisions off|shadow|enforce`, classification, scoped fixes, toolkit-specific diagnostics,
local verification, escalation, knowledge updates and three distinct-attempt limit.
Use actual CI/platform CLI or MCP results. Missing auth, logs or connectivity is an
unknown/blocker, never a fabricated failure diagnosis or green run.

Use the same `.claude/monitors/.ci-fix-state.json` across hosts. The bundled helper
serializes mutations, preserves unknown fields/other branches and refuses corrupt state:

```text
python3 <this-skill>/scripts/shipping.py --project <root> status --branch <branch>
python3 <this-skill>/scripts/shipping.py --project <root> begin --branch <branch> --error "<actual bounded error summary>"
python3 <this-skill>/scripts/shipping.py --project <root> green --branch <branch> --run-id <observed-successful-CI-run-id> --head <exact-current-commit>
```

Count each actual attempt before fixing. At three attempts, stop remediation and retain
the incident/escalation context. Different strategy each retry; never delete tests,
weaken assertions, add blanket lint ignores, or run unrelated mass fixes. `green` is
allowed only after observing successful CI for that exact head; local passing checks
alone cannot reset the remote failure guard. Reset preserves authored branch metadata.
Use bundled `scripts/verify.py` for actual local commands and fresh receipts, then follow
the source's authorized push and wait-for-this-run sequence. Preserve current user scope;
read-only production investigation is not blanket authority to alter production data.

Delegate a bounded specialist task through a real installed native role where available
and authorized, passing its complete instructions as described in the runtime bridge.
Inherit configured Codex models, not Claude model aliases. Arth Decisions remains opt-in and must
use the actual shared helper/provider; unavailable decision services do not become
fabricated verdicts. Use exact service/endpoints from calibrated project knowledge.

The source's Claude Monitor/Cowork webhook registration is not a Codex scheduler.
For event-driven wakeup, discover an actual connected scheduler/runner supporting the
GitHub workflow_run trigger, access to this project and installed `$ci-fix`, and the
same bounded retry state. Use `$schedule-routine` for its actual capability discovery
and draft contract. Only mark a watcher active after creation returns a real ID and a
read-back verifies its trigger, repository, branch and enabled state. Never invoke
`claude monitor endpoint`, invent a Codex scheduler command, silently substitute polling,
or claim a saved .claude/monitors JSON file creates a running watcher. Without that
capability, retain a reusable draft and report activation pending; manual remediation
can still finish. A scheduler UI incapable of webhook triggers does not satisfy this mode.

On exhaustion create the shared QA incident. Send the source's Discord alert only when
the specific skill/user authorization and a real connected channel permit it; otherwise
provide the prepared escalation and its delivery status. Translate context guidance into
available Codex session controls; do not issue imaginary /clear or rewind actions.
Report actual attempt count, checks, CI run/head, remediation and remaining blockers.
