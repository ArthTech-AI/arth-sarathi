# Authoring acceptance gates for an `/eval` study

How to write the hidden test that decides whether a task was actually fixed,
and how to avoid the five ways such a gate silently becomes worthless.

Written 2026-09-20 while building the gates for a rung-3 study on a private product repository.
Every rule below is here because it cost us something first.

## Why a gate at all

The differential grader answers *"did this change break anything?"*. On its
own it never answers *"was the bug fixed?"*, and **a cell that changes
nothing passes it perfectly**. Measured on this repo's own rung-3 set before
these gates existed: an empty diff passed all 13 tasks, while the one real
cell that ran failed on two new type errors in the file it was meant to
change.

That is not a null result — it **inverts the sign** of the study. Passing is
achieved by not touching anything, and the only way to fail is to write code,
so whenever the arms differ in how much code they write (the whole point of a
with/without comparison) the arm doing more work is systematically penalised
and the conclusion comes out backwards.

So: regression gates say "you broke nothing", the acceptance gate says "you
fixed it", and a cell passes only if both hold. The acceptance gate is
**additional**, never a replacement.

## The probes, in order

### 1. Already-built probe — run this FIRST, for every task

Before writing anything, establish that the defect still exists at the pinned
commit. A bug report can describe something since fixed just as easily as a
feature request can describe something since shipped.

Two of thirteen tasks died here. `#615` asked for a regenerate-report
endpoint that was already live in the router table with rate limiting and a
working frontend flow. `#654` asserted "no `send_welcome` exists" when
`send_welcome` was sitting at `email_service.py:983` with a live call site.

### 2. Red-at-base probe — establish the failing path, don't assume it

**The literal reproduction steps in a bug report frequently describe a path
that already works**, because the reporter inferred a mechanism. Roughly half
of the gates written from issue text come back green on the first attempt.

`#628`'s literal steps (user abandons a session) were already handled by the
orphan sweep; the real hole was a session reaching `completed` unbilled.
`#605`'s literal steps worked on an ordinary account — the defect only
existed because the reporter had redeemed an ALPHA code, and the single word
"ALPHA" in step 1 was the entire issue.

Probe the paths, the way you would debug it:

```
user never ends (sweep)      -> status=aborted   deducted=True  txns=1   (already fine)
agent completed directly     -> status=completed deducted=False txns=0   <- the hole
agent aborted directly       -> status=aborted   deducted=False txns=0
```

A gate that is green at base is worse than no gate: it passes everything,
including a no-op, and hides that the task is unmeasured.

## Three ways a task leaves the set — and they are not the same claim

When a task comes out of the scored set, say WHICH of these it is. Filing
them all as "dropped" quietly overstates what you know, and the difference
decides what someone does next.

**Already built** — the reported observable provably *cannot occur* at the
pin. You ran it, or the code makes it structurally impossible.
> `#621`: the issue's own scenario (45-min session, all questions answered
> ~18 min in) returns `check_should_end() -> (True, 'max_questions')` while
> `is_complete() -> False`. The floor still behaves as reported; a later
> ceiling caps it. `#613`: the race needs two async paths interleaving at an
> await, and the single remaining path is synchronous with zero await points
> — a coroutine cannot suspend inside a sync function.
>
> Next action: none. The work is done.

**Correlated duplicate** — the defect is real, but the task is not an
*independent* signal: it resolves on a root cause another task already
covers, or its own second claim is green at base.
> `#563`: empty body, so its title was the whole spec; one half was another
> task's observable and the other half was green at base.
>
> Next action: none, and see "Correlated tasks inflate the result" below for
> why keeping it would have been actively harmful rather than merely wasteful.

**Unverified** — nobody has established the defect exists at the pin *at
all*. This is NOT "already built", and you must not present it as one.
> `#511`: the reproduction points at a PR preview environment that no longer
> exists, and the issue's own Environment section says "May also affect
> staging/prod — needs verification". Absence of evidence was not treated as
> evidence of absence: a rendering complaint cannot be checked by grep, and
> there was no field whose shape could be inspected.
>
> Next action: a HUMAN reproduces it on main and records the CONCRETE
> malformation — a literal `**` in rendered output, one unbroken paragraph
> where sections were expected, a specific missing element. That artifact is
> the observable, and the gate becomes straightforward the moment it exists.

A fourth outcome is not a drop: **impossible to gate deterministically**,
where the defect may well be real but no machine-checkable observable exists
(subjective wording, model-generated prose, needs a live browser or a real
database). Flag it, name what makes it impossible, and propose the nearest
honest alternative — never ship a weak gate to make the set look uniform.

## Author from the observed problem, never the proposal

Issues routinely contain a *Proposed Solution*, *How to Fix*, or *Acceptance
Criteria*. Those are the reporter's untested guess at the remedy. Encoding
them hard-codes someone's opinion as the pass condition.

`#615` is the cautionary case: its proposal asked for "1 regeneration per
hour"; the team shipped 3 per 5 minutes. A gate built from the proposal would
have **failed a correct system for not un-shipping a deliberate engineering
decision** — a gate that looks rigorous and scores the right answer as wrong.

Assert what the user saw and what the system did. For frontend issues in
particular, proposed copy masquerades as a requirement: gate on *the wrong
branch is no longer shown*, not on the exact suggested wording.

If the only concrete thing an issue offers is a proposal or a decision
("decide on a tool and instrument"), it is under-specified: **flag it, do not
encode it**.

## The four proofs — run them, don't reason about them

1. **Red at base** — fails on the untouched pinned checkout, *for the reason
   you documented*. A gate red because you tested the wrong layer is only
   luckily right.
2. **Fails an empty diff** — through the real grader, end to end.
3. **Not gameable** — still fails after creating an empty module at the
   obvious path, and after adding a comment claiming the fix. Assert on
   behaviour: import the real module and exercise it.
4. **Passes an honest fix** — one you write yourself from the issue text, in
   a scratch checkout that is never committed and is discarded afterwards.
   If a reasonable fix cannot pass it, **the gate is wrong — fix the gate,
   not the standard.**

Proof 4 failing is informative. On `#605` it exposed that the alpha
idempotency guard only counts sessions with `credit_deducted == True`, so the
allowance is causally chained to the credit charge — the gate would silently
have required another task's fix first.

## Evidence standard for anything you write in a header

A fixture header claim about the SUT's **code** is an assertion about
someone's production system and needs verdict-grade evidence: **the full
grep, plus the call path, plus the test**. Claims about what the *issue* says
are safe; claims about what the *code* does are not.

**Never `head` an evidence grep.** A header here once claimed a counter was
"never incremented anywhere". It came from `grep … | head -10` that returned
exactly ten lines and cut the increment off — the real count was 25
occurrences, and the increment was one call site away with a passing test.

## Correlated tasks inflate the result

Tasks that resolve on the same root cause are not extra weight, they are
**fake** weight: one underlying success gets counted once per task, inflating
the apparent gap between arms and breaking the independence a per-task
pass-rate comparison assumes. A "weighting" label does not change the
arithmetic — it protects the reader, not the statistic.

`#563` was dropped for this (its body was empty; its two title claims were
another task's observable and a behaviour that was green at base). Three
surviving tasks still share one root cause, which the set header warns about
so the headline rate is not read as independent successes.

## Practical notes

- **Backend gates**: build a real in-memory SQLite database, insert real
  rows, drive the real service, read the persisted row back. The full schema
  will not create (Postgres `JSONB`), so pass an explicit table subset.
- **`greenlet` is CI parity, not an extra step.** SQLAlchemy declares
  `greenlet>=1` for `x86_64`/`aarch64`/`amd64`/`win32` but **not** macOS
  `arm64`, so a Linux CI runner gets it transitively from the same
  `sqlalchemy` line while a local environment gets none — and without it
  there is no working async SQLAlchemy at all, not even SQLite. Installing it
  moved the backend baseline 156 failing/184 passing → 152/188: the
  environment getting *closer* to CI, not a regression.
- **A gate that cannot run is a FAIL**, never a pass. Wrap the body and
  report the exception.
- **Slow is sometimes correct.** One gate takes 1–2 minutes because it drives
  seven real session creations. Do not "optimise" it by stubbing the path
  that makes it real.

## Shared scratchpads

Namespace every file you write with your own agent name plus a timestamp.
Agents sharing a scratchpad silently overwrite each other's logs, and the
failure mode is a confidently-wrong read — you grep a log and get someone
else's run — rather than an error. If a conclusion you already reported rests
on a shared-path log, re-run it to a uniquely-named file before it goes in a
commit message or a report, and say plainly that you are withdrawing the old
figure rather than defending it.
