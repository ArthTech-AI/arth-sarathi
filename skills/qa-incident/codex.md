# Create QA Incident — Codex

Use this workflow only to record a known issue or a verified escalation resolution
in the current project. It does not run QA, change application code, or create a
regression test. The QA framework may use the recorded incident on a later run.

## Manual incident flow

1. Take the issue description from the user's request. If absent, ask what issue
   they want recorded and wait for their answer.
2. Preserve the source workflow's interactive questions. Ask for severity
   (high/medium/low), affected files (or unknown), and root cause (or unknown).
   Ask only for details not already supplied. Do not infer a root cause or claim
   affected files based only on guesses. A short reply such as `unknown` is valid.
3. Prepare a complete incident draft using today's local date in `YYYY-MM-DD`
   format and a lowercase hyphenated slug derived from the issue title. Include:

   ```markdown
   ---
   date: YYYY-MM-DD
   severity: high|medium|low
   status: uncovered
   affected_files:
     - path/or/unknown
   ---
   # Issue title

   ## Root Cause
   User-provided cause or `To be investigated`

   ## How QA Missed It
   Clearly labeled inference from the supplied issue, or `Unknown -- needs investigation`

   ## Regression Test Recommendation
   A specific proposed check grounded in the issue and affected files; label any
   assumptions and say when there is not enough detail to make a useful proposal.
   ```

4. Show the draft and ask the user to authorize saving it. Do not create the
   incident directory or file until they approve. Save only to
   `.claude/qa-knowledge/incidents/{date}-{slug}.md` under the current project.
   Check the resolved destination remains inside that project and do not follow
   symlinks. Never overwrite an existing incident; if the name is taken, choose
   the next unused `-2`, `-3`, ... suffix and tell the user the final path.
5. Confirm the saved path and that its status is `uncovered`. Say the next `/qa`
   run can use it to generate a regression test; do not say a test was created.

## Escalation-resolution logging

The source workflow also records an escalation when a real stuck situation was
resolved after the circuit breaker tripped. Do this only when the current
conversation or readable project escalation state establishes all of the
following: at least three consecutive failures tripped the guard, a subsequent
fix resolved that same issue, and the exact error, attempts, affected files and
fix can be reported. Do not infer a trip from an ordinary failed command or
claim attempts that are not evidenced. If evidence is incomplete, ask for the
missing facts and use the manual flow instead.

Prepare an escalation incident at the same project-local directory, named
`{date}-escalation-{slug}.md`, with `severity: medium`, `status: covered`,
`type: escalation-resolution`, and the observed `error_signature`. Include the
source format's sections: Error (exact text), What Was Tried (failed), Root
Cause, Fix Applied, How to Prevent, and Search Keywords. Mark every unavailable
value `unknown`; never fill it from speculation. Show the complete draft and
obtain explicit approval before saving. Never overwrite; resolve collisions
with a numeric suffix. Propose a `bug-patterns.md` addition separately and make
it only after the user explicitly approves that additional edit.

The source's automatic logging assumes access to escalation state and a trusted
workflow lifecycle. Codex must not claim that automatic detection happened when
those signals were unavailable. If a draft cannot be grounded safely, report
what evidence is missing and leave project files unchanged.

## Boundaries

- Keep incident files within the current project; never use a global or toolkit
  copy of `.claude/qa-knowledge`.
- Do not modify `bug-patterns.md` during manual issue logging.
- Do not run tests, generate or install tests, alter the incident's status, or
  update escalation state as part of logging.
- Report the incident path only after verifying the saved file exists and
  contains the approved draft.
