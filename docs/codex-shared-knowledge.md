# Shared calibration and knowledge across Claude and Codex

Arth uses one set of project materials. The `.claude` name on the existing data
paths is retained for compatibility; it does not imply a separate Codex copy.
For install steps in both hosts, see [Use Arth with Claude Code and Codex](guides/claude-codex-shared-setup.md).

| Material | Shared location |
|---|---|
| Calibration | `.claude/project-profile.md` |
| Core knowledge | `.claude/knowledge/shared/{conventions,domain,patterns,decisions,vocabulary}.md` |
| Extended durable knowledge | Top-level `*.md` files under `.claude/knowledge/shared/`, including deployment, critical rules, best practices and behavior corrections |
| Learning log | `.claude/knowledge/shared/completion-failures.jsonl` (readable across hosts; updates stay append-only) |
| Derived graph | `.claude/knowledge/graph/graph.jsonl` |
| Configured store | `memory_dir/<scope-with-slashes-replaced-by-underscores>/` |
| Exported org knowledge | `kb_dir/repos/<owner>/<repo>/` and `kb_dir/org/` |

Memory tier resolution remains environment override, configured marker/config,
then off. Off uses in-project material and excludes external memory pointers and
org exports. Local/cloud use the configured scoped store, with existing lowercase
calibration directories recognized when no exact-spelling store exists. Transport
scope keeps the original Git remote spelling. Only the active repo and shared org
export are included; neighboring repository exports are not automatically loaded.

The read-only `skills/_lib/runtime-context.py PROJECT --read` works for either
`--harness claude-code` or `--harness codex-cli`. Host instructions are ordered for
the selected host; profile/knowledge inputs are otherwise the same. The resolver
loads the five core files, every safe top-level Markdown material, and the shared
completion-failure log; machine-local nested metadata is excluded. Output is bounded
to 24K characters, with truncation identified. Read full source files when necessary.

`skills/_lib/shared-knowledge.py read PROJECT --material profile` returns the exact
material path, content and SHA256. Shared Markdown materials can be addressed by
filename slug, for example `--material deployment`; completion failures are
readable as `--material completion-failures` and remain append-only. After
reconciling a draft, `write PROJECT --material deployment --content-file DRAFT
--expected-sha256 HASH` replaces that same file atomically. Use `missing` only when
the read reported missing. The helper
preserves symlinks to the active store, fails on conflicting local/store copies,
rejects stale content hashes, and uses an exclusive per-material lock. These locks
coordinate helper writers; external editors do not participate, so coordinate
simultaneous calibration sessions rather than relying on locks alone. A surviving
lock after a process crash requires inspecting the writer before removing it.

`graph-build PROJECT` and `graph-query PROJECT --query TEXT` invoke the same existing
Arth graph engine for both hosts. Its schema, source sections, weights and IDs are
unchanged. The scripts work with macOS Bash 3.2 and later versions and require jq and
Python. Rebuild preserves the previous graph until atomic replacement. Query exit 3
means stale; use source KB context when retrieval is stale, empty or fails.

Codex also installs a dedicated `$knowledge-graph` workflow by default through
`arthai codex install PROJECT` (or `arthai codex update PROJECT`). Invoke it to
build or query the same shared graph. It uses the installed shared-knowledge helpers;
it does not create a Codex-specific KB or enable native hook trust. Other Codex skills
can use these helpers without invoking the graph workflow directly.

Cross-host fixtures cover profile creation, reading later Claude edits, writing
through shared symlinks, stale-write rejection, scope isolation, org exports,
calibration scope case compatibility and real graph ingestion/query/reinforcement.
These tests do not certify deployed memory hydration, replica setup, remote writes,
or model-generated calibration quality. Native calibration/memory adapters must
report those operations separately and only claim success with actual evidence.

## Live rescan and handoff fixture

`tests/codex/calibration-smoke.py --run --model gpt-5.6-luna --toolkit TOOLKIT`
installs the actual compiler output into a disposable Git repository seeded with a
Claude profile and five authored KB files. The successful 2026-09-20 run
`calibration-20260920T105123` passed nine independent checks: native calibration was
read, the current source port replaced the stale observation, the exact authored
tenant constraint survived, both hosts resolved identical six shared materials, a
real graph was generated and independently queried, protected files stayed unchanged,
and no commit was created. The model completed within the 180-second ceiling.

An earlier outer-sandbox initialization failure and an initial 180-second timeout
remain failed runs. The timeout produced artifacts but was not counted as successful
completion. Reports are kept locally under ignored `tests/reports/`; the runner now
retains partial output on timeout. This demonstrates one local rescan/handoff fixture,
not remote synchronization, every calibration mode, or general model quality parity.
