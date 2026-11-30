# Distribution Strategy — Protecting IP While Serving Clients

## Problem

Distribute the claude-agents agentic workflow and skills to potential clients without exposing the underlying intellectual property (agent prompts, thought leader frameworks, workflow logic).

---

## Option 1: Hosted MCP Server (Best IP Protection)

**How it works:** Host the MCP server behind an API gateway. Clients connect Claude Desktop to a remote MCP endpoint over HTTP/SSE transport.

| Aspect | Detail |
|--------|--------|
| IP exposure | None — clients call tools, never see prompts |
| Engineering effort | Low — swap stdio → HTTP/SSE transport, add auth middleware |
| Revenue model | Per-seat subscription or usage-based billing |
| Access control | API keys, rate limiting, per-client scoping |
| Infrastructure | Railway / AWS / Fly.io |

**What changes from current architecture:**
- MCP server transport: stdio → HTTP/SSE (SDK supports both)
- Add auth middleware (API key validation)
- Deploy as a persistent service
- Add usage logging/metering

**Pros:** Strongest IP protection, easiest to iterate on pricing, centralized updates.
**Cons:** Requires hosting infrastructure, adds latency, clients need internet access.

---

## Option 2: Compiled/Obfuscated Package

**How it works:** Bundle agent prompts into compiled TypeScript. Distribute only the built `dist/` folder — functional but not human-readable.

| Aspect | Detail |
|--------|--------|
| IP exposure | Low — strings extractable but not obvious |
| Engineering effort | Low — already have build pipeline |
| Revenue model | Per-license fee |
| Access control | License key checked at startup |
| Infrastructure | None — runs locally |

**What changes from current architecture:**
- Embed `.md` agent content into compiled JS at build time
- Add license key validation to server startup
- Strip source maps from distribution

**Pros:** No hosting costs, works offline, simple distribution.
**Cons:** Determined reverse-engineers can extract strings; no usage visibility.

---

## Option 3: Tiered Access Model

**How it works:** Gate agent categories behind license tiers. The existing `install.sh --categories` flag already supports selective installation.

| Tier | Includes | Price Point |
|------|----------|-------------|
| Free | setup, explore-light, welcome, onboard | $0 |
| Pro | All 24 agents, all skills, all hooks | $X/month |
| Enterprise | Pro + custom agents + priority support | $Y/month |

**What changes from current architecture:**
- Add license key validation to `install.sh`
- Map categories to tiers (core=free, strategy+development+quality=pro)
- License server endpoint for key validation
- Already have category infrastructure — minimal new code

**Pros:** Low friction entry, upsell path, leverages existing `--categories` system.
**Cons:** Pro-tier `.md` files are on disk once installed — can be copied.

---

## Option 4: White-Label SaaS

**How it works:** Wrap the toolkit in a web application. Clients interact through a branded UI, never touching `.md` files or Claude Desktop.

| Aspect | Detail |
|--------|--------|
| IP exposure | None — fully server-side |
| Engineering effort | High — full web app build |
| Revenue model | SaaS subscription |
| Access control | Standard web auth (email/password, SSO) |
| Infrastructure | Full stack (Next.js + API + DB + Claude API) |

**What changes from current architecture:**
- Build web frontend (Next.js)
- Build API layer that calls Claude API with agent prompts server-side
- User management, billing, onboarding flows
- Agent prompts never leave the server

**Pros:** Maximum IP protection, best UX for non-engineers, full analytics.
**Cons:** Highest engineering investment, ongoing maintenance, Claude API costs.

---

## Option 5: Encrypted Agent Vault

**How it works:** Encrypt `.md` agent files at rest. A thin runtime loader decrypts them in-memory using a license key. Revoke access by rotating keys.

| Aspect | Detail |
|--------|--------|
| IP exposure | Low — files encrypted on disk |
| Engineering effort | Medium — encryption layer + key management |
| Revenue model | Per-license or subscription |
| Access control | Encryption keys tied to license |
| Infrastructure | Key management server |

**What changes from current architecture:**
- Build encryption/decryption tooling for `.md` files
- Runtime loader that decrypts agent content before passing to Claude
- Key management server for license validation and rotation
- Modified `install.sh` to handle encrypted bundles

**Pros:** Works offline after activation, strong protection, revocable.
**Cons:** Key management complexity, memory-resident decrypted content could be dumped.

---

## Recommended Approach

**Phase 1 — Start with Option 1 (Hosted MCP) + Option 3 (Tiered Access)**

Why this combination:
1. The MCP server already exists — add auth + remote transport
2. `install.sh` categories already support tiered installs
3. Zero IP exposure for MCP users
4. Tiered access creates an upsell funnel
5. Minimal engineering effort to launch

**Phase 2 — Add Option 4 (White-Label SaaS) for scale**

Once demand validates the model, build the full web experience for clients who don't use Claude Desktop.

### Implementation Priorities

1. Swap MCP transport from stdio → HTTP/SSE
2. Add API key auth middleware to MCP server
3. Deploy MCP server to Railway
4. Add license key validation to `install.sh`
5. Map existing categories to tiers (free / pro / enterprise)
6. Build billing integration (Stripe)
