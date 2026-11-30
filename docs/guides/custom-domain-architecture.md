<!-- Backfilled 2026-05-30 from SKILL.md; maintainer review recommended. -->

# `custom-domain` — architecture guide

## Overview

The custom-domain skill solves the operational problem of configuring custom domains for Railway-hosted web apps that use third-party auth providers (Stytch, Auth0, Clerk, Supabase). Domain configuration spans four loosely-coupled systems — DNS provider (Cloudflare or manual CNAME), Railway platform (custom domain feature + environment variables), auth provider (authorized origins/callback URLs), and backend CORS policy. The skill operates at the operational/DevOps layer: it provides discovery patterns (CLI queries, env var inspection, DNS lookups) and executable procedures (setup, check, fix) but does not yet automate them. Currently documentation-only; no agent or implementation layer exists.

## Data flow

```
┌─────────────────────────────────────────────────────────────────┐
│                        SKILL INVOCATION                          │
│         /custom-domain setup | check | fix [<domain>]           │
└────────────────┬────────────────────────────────────────────────┘
                 │
        ┌────────▼──────────┐
        │ DISCOVERY PHASE   │  (all commands)
        │ (SKILL.md lines   │
        │  18–42)           │
        └────────┬──────────┘
                 │
    ┌────────────┼────────────┐
    │            │            │
    ▼            ▼            ▼
┌─────────┐  ┌──────────┐  ┌────────────┐
│   DNS   │  │ Railway  │  │   Auth     │
│ Provider│  │   CLI    │  │  Provider  │
│ Detection│  │(service, │  │  Config    │
│ (dig,   │  │ domain,  │  │ (grep env) │
│nslookup)│  │vars)     │  │            │
└────┬────┘  └────┬─────┘  └────┬───────┘
     │            │             │
     └────────────┼─────────────┘
                  │
          ┌───────▼────────┐
          │ DISCOVERED     │
          │ VALUES         │
          │ (hostname,     │
          │  CNAME target, │
          │  CORS config,  │
          │  auth env)     │
          └───────┬────────┘
                  │
        ┌─────────┴──────────┐
        │                    │
    ┌───▼────────┐  ┌────────▼──────┐
    │ SETUP      │  │ CHECK / FIX   │
    │ command    │  │ commands      │
    │ (SKILL.md  │  │ (SKILL.md     │
    │ lines      │  │ lines 135–237)│
    │ 46–116)    │  │               │
    └────────────┘  └────────────────┘
```

**Files/scripts involved:**
- SKILL.md: Complete discovery, setup, check, fix procedures (no code implementation yet)

## Component layout

```
skills/custom-domain/
└── SKILL.md              [268 lines] Discovery patterns, setup/check/fix procedures,
                                      error index, project reference template.
```

No supporting scripts, agents, or implementation files currently exist.

## Key design decisions

### Decision: Documentation-first, no implementation yet

**Why:** Custom domain setup is a sequential, user-facing procedure with many manual steps (auth provider dashboard registration, waiting for cert provisioning). Automating without understanding the exact user flow and error messages risked creating fragile brittle code. Starting with reference docs allowed operators to build confidence and discover gotchas before automating.

**Trade-offs:** Users follow the skill as a checklist, not as an autonomous tool. Manual auth provider steps are error-prone. No programmatic verification that the procedure succeeded (health checks are manual).

### Decision: Single auth provider path per setup (no multi-auth)

**Why:** Most SaaS projects use one auth provider. Multi-auth setups are advanced and rare enough that they should be documented separately or require manual operator intervention.

**Trade-offs:** Does not support projects that rotate or migrate between auth providers in-flight.

### Decision: Keep old Railway URL active during migration

**Why:** Minimizes downtime for existing users and allows gradual traffic migration. DNS TTL and client caches ensure old URL remains usable.

**Trade-offs:** Doubles CORS configuration complexity (must keep both URLs in the allow list). Confuses users about which domain is "primary."

### Decision: Cloudflare one-click integration preferred but not required

**Why:** Cloudflare integration auto-provisions SSL certs instantly (vs. 2–10 min wait for Let's Encrypt). However, integration availability is undocumented by Railway; falling back to manual CNAME is safer.

**Trade-offs:** If one-click integration is available, user might miss the option if directed to manual setup first.

## Gotchas

1. **CORS_ORIGINS JSON quoting is fragile.** The MCP `set-variables` tool strips inner quotes from JSON arrays. The skill documents this but has no automated fix — users must verify with `railway variables --kv | grep CORS_ORIGINS` after setting. If quotes are missing, the backend config parser crashes on deploy.

2. **SSL cert provisioning timing is silent.** Railway does not expose cert status via CLI. The skill documents "2–10 min wait" but does not poll or verify. Users must manually retry the SSL check after waiting.

3. **Auth provider registration is manual.** The skill provides a checklist for Stytch, Auth0, Clerk, and Supabase but does not automate dashboard access or registration. User can miss a step without realizing it, leading to "session refresh failed" errors hours later.

4. **Cloudflare one-click integration availability is undocumented.** Railway dashboard may or may not show the "Connect to Cloudflare" button; skill assumes it might be present but does not verify. Fallback to manual CNAME is safe but user might not know one-click was an option.

5. **CSP violation with Cloudflare Insights is non-blocking.** Cloudflare proxy injects analytics script that violates CSP. Skill documents the workaround (add domain to script-src) but does not automate it. User must manually edit security headers.

6. **No rollback or domain removal workflow.** If setup fails or user wants to switch domains, skill provides no documented cleanup procedure (DNS record removal, CORS reset, auth provider de-registration, old Railway URL decommissioning).

## Extension points

1. **Implement automation layer.** Create `skills/custom-domain/cli.sh` or agent to execute discovery and setup steps programmatically. Use Railway CLI, DNS APIs (Route53, GCP Cloud DNS, etc.), and auth provider SDKs to automate registration.

2. **Add multi-provider DNS support.** Extend discovery and setup to detect and handle Route53, GCP Cloud DNS, Azure DNS, etc. Requires provider-specific credential sourcing (env vars, MCP tools, or local config files).

3. **Integrate auth provider APIs.** Instead of manual dashboard steps, call Auth0, Clerk, Supabase APIs to register custom domain. Requires user to provide API credentials (stored securely).

4. **Add rollback/removal workflow.** Document and automate domain cleanup: DNS record deletion, CORS reset, auth provider de-registration.

5. **Implement cert provisioning monitor.** Poll Railway custom domain status or SSL cert endpoint until cert is provisioned; report if provisioning times out.

6. **Add Cloudflare integration auto-detect.** Check Railway dashboard API or UI to determine if one-click Cloudflare integration is available; suggest it if so.

## Dependencies

**Tools required on user's PATH:**
- `railway` (Railway CLI)
- `dig`, `nslookup` (DNS lookup utilities, usually pre-installed on Unix)
- `curl` (HTTP client, usually pre-installed)

**Environment/credentials assumed:**
- User is authenticated to Railway CLI (`railway login`)
- User has access to DNS provider dashboard (manual; not automated)
- User has access to auth provider dashboard (manual; not automated)

**Other skills/agents:** None called by this skill currently. Skill is user-invocable only.
