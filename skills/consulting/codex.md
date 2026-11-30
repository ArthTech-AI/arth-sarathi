# Consulting engagement orchestrator — Codex

Coordinate the six existing engagement phases for one client. This workflow is
only the router and phase gate: it checks shared artifacts, reports missing
inputs, and invokes an exact underlying workflow only when that workflow is
installed and callable in the current Codex session. It does not recreate any
discovery, assessment, proposal, architecture, delivery, or tracking workflow.

## Shared client workspace

Resolve the repository root and use exactly `clients/<client-slug>/` as the
shared client workspace for every phase and for `engagement.json`. Do not create
or read a second `consulting-toolkit/clients/` tree, and do not copy client files
between roots. Existing content is client-authored data: read only the relevant
files, preserve their paths and edits, and treat placeholders or absent facts as
unknown.

The source procedures are not fully aligned on schemas and roots. Discovery
writes `profile.md`, while the architecture, deliverable, and tracking procedures
may require `profile.json`; ROI prerequisite text also names
`consulting-toolkit/clients/`. Check the installed Codex entrypoint that you are
about to call. If it still requires a different root or an incompatible schema,
stop that route, name the mismatch and affected artifact, and do not create a
parallel folder, convert a profile, or claim the phase ran. Ask the user to
resolve the source contract or choose an available compatible phase.

## Resolve and inspect current state

1. Parse `<client-slug>`, optional `--phase discovery|assess|propose|design|deliver|track`,
   and an optional brief. If no client is given, list existing engagements from
   the shared `clients/` tree and ask which one to open. If no phase is given,
   resume the `current_phase` in a valid `engagement.json`; otherwise start at
   `discovery` only after the user chooses that engagement.
2. Read existing `clients/<client-slug>/engagement.json` without editing it.
   If its phase is outside the six phase names or its shape is incompatible,
   report the problem and leave it untouched. Never normalize or overwrite state
   from another tracker schema automatically.
3. Check the actual current-session skills catalog (use `$skills` if installed).
   Use only entries with an intact installed entrypoint. Preserve the catalog's
   exact adapter status in your report; an absent or preview entrypoint does not
   prove the underlying workflow is callable or qualified. Do not infer
   availability from source files in a toolkit checkout. For each selected
   workflow, inspect its installed instructions for input/output path and schema
   compatibility before handing off.
4. Run the local read-only phase/prerequisite planner:

   ```sh
   python3 <this-skill>/consulting_router.py plan \
     --project-root <repository-root> --client <client-slug> \
     [--phase <phase>] --available <comma-separated-intact-installed-skill-names>
   ```

   The planner reports the route, missing prerequisites, missing workflows,
   phase, and whether initial state is absent. For a no-client dashboard, use:

   ```sh
   python3 <this-skill>/consulting_router.py list --project-root <repository-root>
   ```

   Treat the planner as file-presence evidence only. Read the actual prerequisite
   contents before deciding they are adequate; do not treat an empty or stub
   file as completed work.

## Phase routes and gates

Keep the original route map:

| Phase | Callable workflow | Required shared artifacts before handoff |
|---|---|---|
| `discovery` | `$client-discovery <client> -- <brief>` | No prior artifacts. Clarify the brief and interview scope. |
| `assess` | `$opportunity-map <client>` | `profile.md`, `discovery/intake.md`, `discovery/current-state.md`, `discovery/maturity-assessment.md`. |
| `propose` | `$pitch-generator <client>` and `$roi-calculator <client>` | `profile.md`, discovery intake/current-state/maturity files, `assessment/opportunity-matrix.md`, and `assessment/roadmap.md`. Check each workflow independently; report a partial proposal phase if only one is callable. |
| `design` | `$solution-architect <client>` | Installed workflow's actual profile schema plus selected initiatives in `assessment/opportunity-matrix.md`. |
| `deliver` | `$deliverable-builder <client>` | Installed workflow's actual profile schema and the source artifacts needed for the requested deliverable. |
| `track` | `$engagement-tracker <client> --action status|update|milestone` | Installed workflow's actual profile schema, compatible `engagement.json`, and its required tracking state. |

When a phase is blocked, list each missing path and the earlier phase/workflow
that produces it, if that workflow is actually available. Do not run downstream
phases against missing discovery or assessment data. If one of multiple routes
is missing, run only the available route the user requested and clearly mark
the phase incomplete. Do not perform specialist work inline as a substitute for
an unavailable underlying workflow.

After a phase returns, inspect the shared `clients/<client>/` tree and report
the files it actually created or changed, the files still missing, and any
unavailable route. Do not update `engagement.json` merely because a workflow was
invoked: first verify deliverables, client-review state, decisions, and risks.

## Shared-state writes and phase transitions

Planning, listing, and prerequisite checks are read-only. If there is no
`engagement.json`, ask before initializing shared state. Only after explicit
authorization, initialize the state in the canonical client folder:

```sh
python3 <this-skill>/consulting_router.py init \
  --project-root <repository-root> --client <client-slug> \
  --authorize-write [--brief <brief>]
```

The initializer creates `engagement.json` and a `profile.md` stub only if each
does not already exist. It refuses an existing engagement state, unsafe client
paths, and symlinks; it writes only under `clients/<client-slug>/`. If any client
profile already exists, preserve it. Review the generated paths after writing.

After a phase is complete, report its deliverables, client-review state, key
decisions, and carried risks. Ask the user before marking the phase complete or
advancing `current_phase`. On approval, edit only the relevant fields in the
existing `engagement.json`, preserve unrelated keys and the tracker schema, and
record the actual files and UTC timestamps. Never auto-advance. If an
engagement-tracker workflow also updates phase state, avoid a second update and
reconcile the two state formats with the user first.

The original workflow recommends a fresh conversation for the next phase to
keep clients isolated. In Codex, suggest starting a fresh session with the same
canonical client path and next phase; do not claim that agents were spawned or
that context was cleared automatically. Each invocation remains scoped to one
client.
