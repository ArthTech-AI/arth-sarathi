# MemPalace Integration Plan — claude-agents Toolkit

> **Status**: Plan  
> **Date**: 2026-04-10  
> **Source**: [github.com/milla-jovovich/mempalace](https://github.com/milla-jovovich/mempalace)  
> **Branch**: `claude/memory-agents-integration-EWokQ`

---

## What is MemPalace

MemPalace is an open-source AI memory system that stores conversation history verbatim in ChromaDB (vector DB) + SQLite (knowledge graph), all local. It scored 96.6% on LongMemEval — highest published result for any free system.

- **Language**: Python 3.9+, pip-installable (`pip install mempalace`)
- **Dependencies**: chromadb (>=0.5.0), pyyaml (>=6.0)
- **Integration**: 24 MCP tools, CLI (`mempalace init|mine|search|status|wake-up`), Claude Code plugin
- **License**: MIT

### The Palace Metaphor

| Concept | Maps To | Example |
|---------|---------|---------|
| Wing | Project or person | `platform`, `alice` |
| Room | Topic category | `auth`, `deployment`, `billing` |
| Hall | Memory type corridor | facts, events, discoveries, preferences, advice |
| Drawer | Verbatim original content | Stored in ChromaDB with embeddings |
| Closet | Summary pointing to originals | Compressed reference |
| Tunnel | Cross-reference across wings | `platform/auth` ←→ `product/decisions` |

### 4-Layer Memory Stack

| Layer | What | Tokens | When |
|-------|------|--------|------|
| L0 Identity | User traits, role, preferences | ~100 | Always loaded |
| L1 Essential Story | Auto-generated top moments by room | ~500-800 | Always loaded |
| L2 On-Demand | Topic-filtered retrieval | ~200-500/query | When topic surfaces |
| L3 Deep Search | Full semantic search against all drawers | Unlimited | Explicit query |

Wake-up (L0+L1) costs ~600-900 tokens — leaves 95%+ of context window free.

### 24 MCP Tools

- **Read**: `mempalace_status`, `mempalace_list_wings`, `mempalace_list_rooms`, `mempalace_get_taxonomy`, `mempalace_search`, `mempalace_check_duplicate`, `mempalace_get_aaak_spec`
- **Graph**: `mempalace_traverse`, `mempalace_find_tunnels`, `mempalace_graph_stats`
- **Write**: `mempalace_add_drawer`, `mempalace_delete_drawer`
- **Knowledge Graph**: `mempalace_kg_query`, `mempalace_kg_add`, `mempalace_kg_invalidate`, `mempalace_kg_timeline`, `mempalace_kg_stats`
- **Agent Diary**: `mempalace_diary_write`, `mempalace_diary_read`

---

## Integration: Two Paths

### Path A — Local Toolkit Integration (New "memory" Category)

MemPalace becomes a first-class category in the toolkit alongside core, development, quality, operations, etc.

```
NEW "memory" Category
├── Agent:   agents/memory-curator.md (Sonnet)
├── Skills:  skills/mempalace/SKILL.md    — /mempalace init|search|mine|status|wake-up
│            skills/memory-mine/SKILL.md  — /memory-mine --all|--project|--recent N
├── Hooks:   hooks/mempalace-bootstrap.sh — SessionStart → L0+L1 wake-up
│            hooks/mempalace-save.sh      — SessionEnd + PreCompact → auto-save
│            hooks/mempalace-diary.sh     — SubagentStop → agent diary writes
├── Script:  scripts/ensure-mempalace.sh  — dependency check, graceful degradation
│            scripts/mempalace-knowledge-sync.sh — .claude/knowledge/ → palace bridge
└── Bundle:  bundles/palace.json          — marketplace distribution
```

#### Data Flow

```
Session Start
  ├── session-bootstrap.sh (existing) → git state, Docker, PRs
  ├── mempalace-bootstrap.sh (NEW) → L0 identity + L1 essential story
  │     calls: mempalace wake-up --wing <project>
  │     ChromaDB → top-weighted drawers → ~600-900 tokens injected
  │
  ↓ User works with agents throughout session
  │
  ├── SubagentStop events
  │     mempalace-diary.sh → mempalace diary_write <agent-name> <summary>
  │     (architect, sre, qa agents build persistent memory over time)
  │
  ├── PreCompact (context getting full)
  │     mempalace-save.sh → emergency mine last 10 messages → drawers
  │
  ↓ Session End
  ├── session-end.sh (existing) → saves to ~/.claude/projects/
  ├── mempalace-save.sh → mine last 20 messages → drawers
  │     also triggers knowledge-sync.sh:
  │     .claude/knowledge/shared/*.md → MemPalace drawers (one-directional)
```

#### Registration (5 places per CLAUDE.md rules)

1. **`portable.manifest`** — add entries:
   ```
   agent agents/memory-curator.md
   skill-dir skills/mempalace
   skill-dir skills/memory-mine
   hook hooks/mempalace-bootstrap.sh
   hook hooks/mempalace-save.sh
   hook hooks/mempalace-diary.sh
   ```

2. **`install.sh` → `get_category_items()`**:
   ```
   memory)
       echo "agents/memory-curator.md skills/mempalace skills/memory-mine hooks/mempalace-bootstrap.sh hooks/mempalace-save.sh hooks/mempalace-diary.sh"
       ;;
   ```

3. **`install.sh` → `get_category_label()`**: `"Memory (1 agent, 2 skills, 3 hooks)"`

4. **`install.sh` → `get_category_desc()`**: `"MemPalace persistent memory — cross-session recall, auto-save, agent diaries"`

5. **`install.sh` → `--help`**: `"  memory      MemPalace persistent memory (cross-session recall, auto-save)"`

6. **`hook-defs.json`** — add 3 hook definitions:
   ```json
   "mempalace-bootstrap": {
     "script": "mempalace-bootstrap.sh",
     "entries": [{ "event": "SessionStart", "matcher": "", "timeout": 8 }]
   },
   "mempalace-save": {
     "script": "mempalace-save.sh",
     "entries": [
       { "event": "SessionEnd", "matcher": "", "timeout": 15 },
       { "event": "PreCompact", "matcher": "", "timeout": 10 }
     ]
   },
   "mempalace-diary": {
     "script": "mempalace-diary.sh",
     "entries": [{ "event": "SubagentStop", "matcher": "", "timeout": 5 }]
   }
   ```

#### Knowledge Bridge

`.claude/knowledge/` and MemPalace are complementary, not competing:

| | .claude/knowledge/ | MemPalace |
|---|---|---|
| Format | Markdown files in git | ChromaDB vectors + SQLite |
| Scope | Per-project | Cross-project, cross-session |
| Authority | Authoritative for this project | Authoritative for recall/search |
| Search | File read (exact match) | Semantic similarity |
| Edited by | Agents write corrections | Hooks auto-mine sessions |

Data flows **one direction**: `.claude/knowledge/` → MemPalace. MemPalace never auto-writes back.

---

### Path B — Cloud-Hosted Team Memory via Arth Intelligence

For teams/orgs: MemPalace provides the memory model, Arth Intelligence provides the team infrastructure (auth, multi-tenancy, cloud storage, API gateway, dashboard, auto-mining).

#### Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Arth Intelligence (cloud)                  │
│                                                               │
│  ┌─────────────┐  ┌──────────────┐  ┌──────────────────┐   │
│  │ Auth+Identity │  │  Memory API   │  │  Arth Engine     │   │
│  │              │  │  /wake-up     │  │  Session ingest   │   │
│  │ API keys per │  │  /search      │  │  (every 60s)     │   │
│  │ team member  │  │  /store       │  │  Auto-mines into  │   │
│  │              │  │  /diary       │  │  cloud palace     │   │
│  │ ACLs per     │  │  /kg/*        │  │                   │   │
│  │ wing         │  │              │  │                   │   │
│  └─────────────┘  └──────┬───────┘  └───────────────────┘   │
│                          │                                    │
│  ┌───────────────────────▼───────────────────────────────┐   │
│  │  Palace Storage (cloud)                                 │  │
│  │  ChromaDB Cloud — vector embeddings + semantic search   │  │
│  │  PostgreSQL — knowledge graph, agent diaries, ACLs      │  │
│  └─────────────────────────────────────────────────────────┘  │
│                                                               │
│  ┌─────────────────────────────────────────────────────────┐  │
│  │  Arth Dashboard — Memory Tab                             │  │
│  │  Palace map, timeline, KG explorer, agent diary viewer   │  │
│  └─────────────────────────────────────────────────────────┘  │
└──────────────────────────┬──────────────────────────────────┘
                           │
           ┌───────────────┼──────────────────┐
           ▼               ▼                  ▼
    ┌────────────┐  ┌────────────┐   ┌────────────┐
    │ Alice       │  │ Bob         │   │ Carol       │
    │ (terminal)  │  │ (phone)     │   │ (VS Code)   │
    │ $ claude    │  │ Remote/Arth │   │ Extension   │
    └────────────┘  └────────────┘   └────────────┘
```

#### Palace Structure for Teams

```
Org: Acme Corp
├── Shared Wings (everyone reads, leads write)
│   ├── wing: platform     — auth, deployment, database, architecture
│   ├── wing: product      — decisions, roadmap, incidents
│   └── wing: onboarding   — setup, gotchas, who-knows-what
│
├── Personal Wings (only the member + their agents)
│   ├── wing: alice        — preferences, wip, learnings
│   ├── wing: bob          — preferences, wip
│   └── wing: carol        — ...
│
├── Agent Wings (cross-member agent knowledge)
│   ├── wing: agent-architect — diary entries from all members
│   ├── wing: agent-sre       — incident knowledge across team
│   └── wing: agent-qa        — test patterns across projects
│
└── Tunnels (cross-references)
    ├── platform/auth ←→ product/decisions
    └── agent-sre/bob ←→ product/incidents
```

#### Access Control

| Wing | Alice (lead) | Bob (member) | Dana (new hire) |
|------|-------------|-------------|----------------|
| platform (shared) | read/write | read/write | read |
| product (shared) | read/write | read/write | read |
| alice (personal) | read/write | — | — |
| bob (personal) | — | read/write | — |
| agent-architect | read | read | read |

#### Arth Memory API

```
POST /api/memory/wake-up     ← SessionStart hook → L0+L1 scoped by permissions
POST /api/memory/search      ← /mempalace search → semantic search, filtered by ACLs
POST /api/memory/store       ← SessionEnd hook → store drawer with dedup
POST /api/memory/diary       ← SubagentStop hook → agent diary entry
GET  /api/memory/status      ← /mempalace status or dashboard
POST /api/memory/kg/query    ← knowledge graph queries with temporal filtering
POST /api/memory/kg/add      ← add temporal fact triples
POST /api/memory/kg/invalidate ← mark facts as no longer true
GET  /api/memory/kg/timeline ← chronological fact view
DELETE /api/memory/drawer/:id ← remove specific memory (requires wing write perm)
```

#### Mode Detection

Hooks detect local vs cloud mode automatically:

```bash
# In ensure-mempalace.sh:
if [ -n "$ARTH_API_KEY" ] && [ -n "$ARTH_URL" ]; then
    MEMPALACE_MODE="cloud"   # team/org via Arth
elif command -v mempalace &>/dev/null; then
    MEMPALACE_MODE="local"   # solo, local palace
else
    MEMPALACE_AVAILABLE=false
fi
```

Same hooks, same skills — just different backend.

#### What Lives Where

| Layer | Solo / Local | Team / Cloud |
|-------|-------------|-------------|
| Vector DB | ~/.mempalace/chromadb/ | ChromaDB Cloud |
| Knowledge Graph | ~/.mempalace/knowledge.db (SQLite) | Arth PostgreSQL |
| Agent Diaries | ~/.mempalace/ local | Arth PostgreSQL |
| Identity | ~/.mempalace/identity.txt | Arth member_profiles table |
| Access Control | N/A (single user) | Arth wing_permissions table |
| Audit Log | Write-ahead log | Arth access_log table |
| Gateway | mempalace CLI | Arth Intelligence API |
| Dashboard | mempalace status (CLI) | Arth Dashboard Memory tab |

---

## Implementation Phases

### Phase 1: Foundation (Local)
- `scripts/ensure-mempalace.sh` — dependency check with graceful degradation
- `hooks/mempalace-bootstrap.sh` — SessionStart L0+L1 injection
- `hooks/mempalace-save.sh` — SessionEnd + PreCompact auto-save
- Registration in install.sh, portable.manifest, hook-defs.json

### Phase 2: Skills + Agent
- `skills/mempalace/SKILL.md` — /mempalace init|search|mine|status|wake-up
- `skills/memory-mine/SKILL.md` — batch transcript mining (Haiku agents, cheap)
- `agents/memory-curator.md` — palace structure management (Sonnet)

### Phase 3: Agent Diaries + Knowledge Bridge
- `hooks/mempalace-diary.sh` — SubagentStop auto-diary for heavyweight agents
- `scripts/mempalace-knowledge-sync.sh` — .claude/knowledge/ → palace bridge
- Modification to /calibrate skill (optional Phase 7: MemPalace sync)
- Enhancements to triage-router.sh and session-bootstrap.sh

### Phase 4: Cloud / Arth Integration (parallel with Phase 2-3)
- Arth Engine: 3 MCP proxy tools (search, store, status)
- Arth Memory API: REST endpoints for cloud palace operations
- Cloud storage: ChromaDB Cloud + PostgreSQL (replaces SQLite)
- Access control: wing permissions, member auth, audit logging
- Arth Dashboard: Memory tab (palace map, timeline, KG explorer)
- Auto-mining pipeline: extend 60s ingestion loop to mine sessions

### Phase 5: Polish
- Triage router: route memory keywords to /mempalace search
- Pre-task context: inject brief memory hint for spawned agents
- Bundle: `bundles/palace.json` for marketplace distribution

### Dependency Graph

```
Phase 1 ←── No dependencies, start immediately
Phase 2 ←── Depends on Phase 1
Phase 3 ←── Depends on Phase 2
Phase 4 ←── Depends on Phase 1 only (parallel with 2/3)
Phase 5 ←── Depends on all prior phases
```

---

## Cost Analysis

| Component | Tokens | Frequency | Cost Tier |
|-----------|--------|-----------|-----------|
| L0+L1 wake-up | ~600-900 | Once/session | Free (CLI output) |
| Session-end mining | ~200-500 | Once/session | Haiku (1/60th) |
| Agent diary writes | ~50-100 | Per agent invocation | Free (CLI call) |
| Pre-task context | ~100 | Per agent spawn | Free (CLI output) |
| **Total overhead** | **~800-1400** | **Per session** | **Negligible vs 50-200K session** |

---

## Risks

| Risk | Severity | Mitigation |
|------|----------|------------|
| Python dependency in bash toolkit | Medium | Opt-in category (default off), graceful degradation, never add pip to install.sh |
| ChromaDB cold start (2-5s) | Low | 8s timeout, L0 loads instantly even if L1 times out |
| Transcript privacy (secrets in memory) | Medium | Redact patterns (sk-*, ghp_*, passwords), configurable via MEMPALACE_REDACT_PATTERNS |
| Two knowledge systems confusion | Medium | Clear ownership: .claude/knowledge/ = per-project authority, MemPalace = cross-project semantic layer |
| Arth coupling | Low | Local MemPalace works without Arth; Arth proxies are simple CLI shells |
| Cloud multi-tenancy complexity | Medium | PostgreSQL row-level security, all queries scoped by org+member, audit log |

---

## Key Design Decisions

1. **Opt-in** — memory category defaults to off. Requires pip install (higher bar than bash-only toolkit).
2. **Graceful degradation** — every hook checks for MemPalace, exits silently if absent. Zero impact on non-users.
3. **One-directional bridge** — `.claude/knowledge/` → MemPalace only. Markdown files remain per-project authority.
4. **Same hooks, two backends** — `ARTH_API_KEY` set = cloud mode. Missing = local CLI mode. No code duplication.
5. **Agent diaries** — toolkit's 26 agents automatically build persistent memory. Architect's diary informs future reviews. QA tracks patterns across projects.
6. **Cloud via Arth** — MemPalace provides the memory model. Arth provides team infrastructure (auth, storage, API, dashboard).
