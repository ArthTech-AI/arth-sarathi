<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `license` — architecture guide

## Overview

License management operates at the distribution layer, authorizing users to install and use claude-agents tools. The system solves the problem of offline license validation (users behind corporate firewalls, no internet at session start) by maintaining two independent validation surfaces: a Cloudflare Worker for cloud-based verification and an authorized-keys.txt file in the git repo for offline verification. Both surfaces track the same SHA-256 key hashes; revocation requires removal from both to be complete. The architecture prioritizes failover (if Worker is down, git-based path still works) and eventual consistency (authorized-keys.txt updates propagate to users on next git pull and session start).

## Data flow

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                         ISSUE NEW LICENSE                                   │
│                   (admin: /license issue org-name)                           │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                        ┌───────────┴───────────┐
                        ▼                       ▼
           1. Generate random key       2. Compute SHA-256 hash
        (openssl rand, format check)   (shasum -a 256, stored)
                        │                       │
                        └───────────┬───────────┘
                                    ▼
                    ┌───────────────────────────────────┐
                    │   Seed to TWO surfaces:           │
                    ├───────────────────────────────────┤
                    │ • Cloudflare KV (LICENSES NS)    │
                    │   └─ key:ARTH-XXXX → {hash,org} │
                    │ • authorized-keys.txt (git repo)  │
                    │   └─ SHA hash + # comment         │
                    └───────────────────────────────────┘
                                    │
                        ┌───────────┴───────────┐
                        ▼                       ▼
                   git add/push         wrangler kv key put
              (sync-agents.sh cache  (Cloudflare KV updated
               invalidation on .ak)   immediately)


┌─────────────────────────────────────────────────────────────────────────────┐
│                      VALIDATE LICENSE (two paths)                            │
└─────────────────────────────────────────────────────────────────────────────┘

PATH A: npm install (requires internet)
┌──────────────────────────────────────────────────────────────┐
│ User: /plugins install forge@arthai                          │
│ CLI reads ~/.arthai/license (key stored by arthai-activate) │
│ POST /validate to Cloudflare Worker                          │
│ {"key": "ARTH-XXXX-XXXX-XXXX-XXXX"}                        │
└──────────────────────────────────────────────────────────────┘
                           │
                           ▼
         ┌────────────────────────────────┐
         │   license-worker (index.ts)    │
         │   ──────────────────────────   │
         │ 1. Validate format (regex)     │
         │ 2. Hash incoming key (SHA-256) │
         │ 3. Lookup key:ARTH-X in KV    │
         │ 4. Compare hash                │
         │ 5. Check status (active|revok) │
         └────────────────────────────────┘
                           │
        ┌──────────────────┴──────────────────┐
        ▼                                      ▼
  {"valid": true,                    {"valid": false,
   "org": "...",                       "reason": "..."}
   "tier": "indie"}

PATH B: git clone (offline fallback)
┌──────────────────────────────────────────────────────────────┐
│ User: start Claude Code session                              │
│ sync-agents.sh fires (before Claude runs any tools)          │
│ 1. git pull (fetch latest authorized-keys.txt)               │
│ 2. Detect if authorized-keys.txt changed (check .ak-hash)    │
│    └─ If changed: invalidate 24h cache                       │
│ 3. Read ~/.claude-agents/.license (user's key)               │
│ 4. SHA-256 hash it                                           │
│ 5. grep hash against authorized-keys.txt                     │
└──────────────────────────────────────────────────────────────┘
                           │
        ┌──────────────────┴──────────────────┐
        ▼                                      ▼
  Hash found                            Hash not found
  (license valid)                       (revoked / invalid)
        │                                     │
        │                                     ▼
        │                    ┌────────────────────────────┐
        │                    │ Enforcement (sync-agents)  │
        │                    │ ───────────────────────── │
        │                    │ • Remove symlinks from:   │
        │                    │   - .claude/agents/       │
        │                    │   - .claude/skills/       │
        │                    │   - .claude/hooks/        │
        │                    │ • Purge settings.json     │
        │                    │ • Remove .claude-agents.* │
        │                    │   config files            │
        │                    │ • Display "License revoke"│
        │                    └────────────────────────────┘


┌─────────────────────────────────────────────────────────────────────────────┐
│                        REVOKE LICENSE                                        │
│                    (admin: /license revoke ARTH-X)                           │
└─────────────────────────────────────────────────────────────────────────────┘
                                    │
                        ┌───────────┴───────────┐
                        ▼                       ▼
         Remove from Cloudflare KV    Remove from authorized-keys.txt
         wrangler kv key delete        git edit + commit + push
         (npm users blocked            (git users blocked on
          immediately)                  next git pull + session)
                                              │
                                      Next sync-agents.sh run:
                                      • Detects .ak-hash change
                                      • Re-checks license
                                      • Fails hash lookup
                                      • Triggers enforcement
```

## Component layout

```
skills/license/
└── SKILL.md (this file; command reference, infrastructure details)

license-worker/
├── wrangler.toml (Cloudflare config: account_id, KV namespace binding)
└── src/
    └── index.ts (TypeScript Worker: POST /validate, POST /activate handlers)

[User-side validation — not in this repo]
~/.claude-agents/
├── authorized-keys.txt (source of truth; SHA hashes + # org comments)
└── .ak-hash (cached hash of authorized-keys.txt; used to detect changes)

[Encrypted key storage — admin only]
~/.arthai/
└── license-keys.env.enc (AES-256-CBC encrypted; ARTH_KEY_* env vars)
```

## Key design decisions

### Decision: Two validation surfaces (KV + authorized-keys.txt)

**Why:** KV provides real-time revocation for users with internet; authorized-keys.txt enables offline validation for users behind corporate firewalls or on unreliable networks.

**Trade-offs:**
- Complexity: revocation must remove from both surfaces, or partial revocation occurs
- Inconsistency window: authorized-keys.txt changes propagate on next `git pull` (could be hours for offline users)
- Mitigation: cache invalidation on `.ak-hash` change forces re-check even if 24h TTL is fresh

### Decision: SHA-256 hashes stored, not plaintext keys

**Why:** Hashes are safe to store in git; keys are never committed. Admin can verify keys against hashes without exposing plaintext.

**Trade-offs:**
- One-way: cannot reverse hash to key; must keep plaintext keys in encrypted store (~/.arthai/license-keys.env.enc)
- Admin burden: must use `shasum -a 256` to verify key matches hash during issue/revoke

### Decision: Activation array in KV (machine_id logging)

**Why:** Track which machines have activated a key; enables future machine-count quota enforcement (e.g., team tier = 3 machines).

**Trade-offs:**
- machine_id is unvalidated (client provides any string); no fingerprinting yet
- No explicit deactivation flow; once machine_id is in array, it stays (growth only)
- Future: need UUID or HWID format validation and explicit "remove machine" admin command

### Decision: Cache TTL 24h for npm path, sync-based for git path

**Why:** npm path (Worker) uses built-in HTTP cache to reduce Cloudflare API calls; git path (authorized-keys.txt) invalidates cache on file change (immediate revocation when file changes).

**Trade-offs:**
- npm users see revocation with up to 24h delay (after Worker cache expires)
- git users see revocation immediately on next session (if authorized-keys.txt is pushed)
- Users who pin a git commit see no revocation until they update

### Decision: Revocation enforcement deletes symlinks, not repo clone

**Why:** Users may have uncommitted work or pinned commits in ~/.claude-agents/; force-deleting the repo risks data loss.

**Trade-offs:**
- Revoked users can still read old tool code if they stay in old session
- If user re-enables toolkit (e.g., new license), symlinks are easily recreated
- Truly paranoid revocation requires manual deletion or security incident response

## Gotchas

1. **Always use `--remote` with `wrangler kv` commands** — without it, wrangler queries the local preview namespace (likely empty) instead of production KV. This is the #1 mistake in troubleshooting.

2. **authorized-keys.txt requires BOTH hash removal and comment line** — if you forget to remove the `# ORG_NAME` comment above the hash, the hash is still revoked (grep ignores comments) but the file looks messy. Clean it up.

3. **Cache invalidation on authorized-keys.txt relies on .ak-hash file** — if sync-agents.sh is manually edited to skip `.ak-hash` check, cache invalidation breaks and users won't see revocation until 24h TTL expires. Warn any fork maintainers.

4. **Partial revocation is a real problem** — if you only remove from KV (forget git), clone-path users stay valid. If you only remove from git (forget KV), npm-path users stay valid. The partial-revocation table in SKILL.md lists all scenarios.

5. **Worker cross-check: key hash must match stored hash** — the Worker computes SHA-256(incoming_key) and verifies it matches the stored hash. A typo in the KV record (wrong hash) makes that key permanently invalid. Always verify before seeding.

6. **Encrypted key store passphrase is machine-specific** — `~/.arthai/license-keys.env.enc` uses `hostname-whoami-arthai` as the passphrase. If you change hostname or username, you lose access to the encrypted keys. Document this for any key rotation ceremony.

7. **User session state is not revoked immediately** — if a user is in an active Claude Code session when you revoke their key, the toolkit keeps working until they close and restart the session. This is by design (don't force-kill running sessions), but users may be surprised. Mention this in the revocation notice.

## Extension points

1. **Machine fingerprinting**: Update `handleActivate()` to validate machine_id format (UUID or HWID), and add a `max_machines` field to LicenseRecord. Return 402 (quota exceeded) if activations.length >= max_machines.

2. **Key expiration**: Add `expires_at: string` field to LicenseRecord. Check it in `handleValidate()` and return `{valid: false, reason: "expired"}`.

3. **Tier-based feature gating**: Extend tier enum to `"indie" | "team" | "enterprise"`. Add a separate `features` table in KV (keyed by tier) and return `{valid: true, org: "...", tier: "...", features: [...]}`. Tools read the features array and gate commands.

4. **Audit logging**: Add a `/logs` endpoint that returns recent validate/activate calls. Cloudflare Durable Objects or Logpush can store logs; wire them into the Worker.

5. **Self-serve tier upgrade**: Add a POST `/upgrade` endpoint that validates the key and updates its tier in KV. Requires payment gateway integration (Stripe) outside the Worker.

6. **Batch seeding**: Expand `scripts/seed-kv.sh` to accept a CSV of orgs and tiers; generate bulk keys and seed them in parallel.

## Dependencies

**Tools (external):**
- `wrangler` (Cloudflare Workers CLI) — manage KV and deploy Worker
- `openssl` (AES-256-CBC encryption, SHA-256 hashing) — encrypt ~/.arthai/license-keys.env.enc
- `git` (push/pull authorized-keys.txt, commit changes)
- `curl` (test Worker endpoints manually)
- `jq` (parse JSON in seed/revoke scripts)

**Environment variables:**
- None exported; passphrase for ~/.arthai/license-keys.env.enc is derived from hostname/whoami

**Other skills:**
- No direct calls to other skills
- Called indirectly by sync-agents.sh (part of harness startup)
- Cloudflare Worker is external to this repo

**Cloudflare resources (configuration required):**
- Account: `Muddassar.shaikh@gmail.com` (ID: 11df566fe31483a540ecac329d3c1a5a)
- KV Namespace: LICENSES (ID: 4ce2c105e0964b4789dcc717a3fb0464)
- Worker: https://license-worker.muddassar-shaikh.workers.dev (deployed from license-worker/)
