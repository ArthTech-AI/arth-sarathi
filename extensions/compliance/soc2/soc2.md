---
pack_id: compliance/soc2
version: 1.0.0
source: original
license: MIT-0
restrictiveness: 4
applies_to:
  skills:
    - planning
    - implementation-plan
    - implement
    - review-pr
    - pr
    - calibrate
  agents:
    - code-reviewer
    - calibrate-scanner
enforced_at:
  - code-reviewer.section-0
detection_vocabulary:
  - audit-log
  - access-control
  - rbac
  - mfa
  - change-management
  - vulnerability-scan
  - pii
  - data-classification
summary: "SOC2 Trust Service Criteria for Security + Confidentiality — 12 code-level rules."
---

# SOC2 Compliance Pack

> Original work (claude-agents). Maps to AICPA Trust Services Criteria (2017 edition, common criteria 1-9). This pack covers **code-level** subset only — process/org/physical controls remain the customer's responsibility.

## Overview

This pack injects SOC2 code-level controls into the `code-reviewer` agent's evaluation context during PR review. Each rule's verification criteria are concrete checks the reviewer can perform against a diff or the current state of the repo.

**Enforcement (claude-agents advisory model — LD-1)**: Violations are flagged as `[EXT:compliance/soc2/SOC2-CCx.y] BLOCKING` findings. `/implement` and `/pr` halt until fixed or waived via `/extensions waive compliance/soc2/SOC2-CCx.y "reason"`.

**Disclaimer**: Generated evidence is internal posture tracking, not external audit attestation. Customer organizations seeking SOC2 certification must engage a licensed auditor.

---

## Rule SOC2-CC1.1: Governance Documentation

**Rule**: The codebase MUST maintain documentation reflecting management's commitment to integrity and control. At minimum:
- A `CODE_OF_CONDUCT.md` or equivalent at the repo root
- A `CHANGELOG.md` (or release notes) tracking material changes
- Architecture Decision Records (ADRs) for significant technical decisions, stored under `docs/adr/` or `.claude/knowledge/shared/decisions.md`

**Verification**:
- CODE_OF_CONDUCT.md exists at repo root
- CHANGELOG.md is updated as part of the diff when behavior changes
- New architectural choices in the diff reference or create an ADR

---

## Rule SOC2-CC2.1: System Documentation

**Rule**: The system MUST be documented sufficiently for new engineers + auditors to understand its scope. Required:
- `README.md` with project purpose, supported environments, and operational entry points
- Service inventory: each deployable component has a description, owner, and runbook reference
- Data flow documentation when the system handles regulated data (PII, financial, healthcare)

**Verification**:
- README.md exists and includes purpose + setup
- Each service has an identifiable owner (CODEOWNERS file or service registry)
- If the diff introduces a new service or data flow involving regulated data, documentation is updated in the same change

---

## Rule SOC2-CC4.1: Audit Logging of Sensitive Operations

**Rule**: All sensitive operations MUST emit audit log entries that include actor, action, resource, timestamp, and outcome. Sensitive operations include:
- Authentication events (login success, login failure, password reset, MFA challenge)
- Authorization changes (role grant/revoke, permission boundary changes)
- Access to regulated data (PII read, customer data export, financial data view)
- Configuration changes (feature flags, security settings, integration credentials)
- Data mutations of high-value records (account close, billing change, KYC status change)

Audit logs MUST be persisted to a write-mostly store separate from operational logs and retained per the customer's retention policy.

**Verification**:
- Authentication and authorization changes produce structured audit entries (not just generic application logs)
- PII access paths emit an audit entry per access
- Audit log writes go to a dedicated logger/sink, not stdout-only
- No `audit_log.delete()` or equivalent call exists in the application code paths

---

## Rule SOC2-CC5.1: Code Review and Branch Protection

**Rule**: All changes to production code MUST go through code review. The repo MUST be configured to:
- Disallow direct pushes to the default branch (or `main`/`master`)
- Require at least one approving review on every PR
- Require CI checks (lint, tests, security scan) to pass before merge

**Verification**:
- `.github/CODEOWNERS` or equivalent exists, defining owners for critical paths
- Branch protection rules are documented (in README, CONTRIBUTING.md, or as IaC under `.github/`)
- No CI configuration allows tests to be skipped on protected branches
- The current PR is being submitted (not direct-push) — this rule is self-attested at PR time

---

## Rule SOC2-CC6.1: Logical Access — Authentication and Authorization

**Rule**: Every application surface that accesses customer data or makes privileged operations MUST authenticate the principal and check authorization before granting access. Specifically:
- No endpoint accepts customer-data requests without an authenticated session/token
- Authorization checks use role/permission boundaries — not just "is logged in"
- Authorization is enforced server-side; client-side hiding is not a control
- Service-to-service calls use mutually-authenticated mechanisms (mTLS, signed tokens) — not just IP allowlists

**Verification**:
- All controllers/handlers accessing customer data have an auth middleware applied
- Authorization checks are present in code (not just in API gateway / proxy)
- No endpoint with `@PublicAccess` or equivalent annotation handles customer data
- Service-to-service calls reference mTLS / signed-token mechanism in code or config

---

## Rule SOC2-CC6.2: Multi-Factor Authentication

**Rule**: MFA MUST be enforced for all access to the production environment and any administrative interfaces. Specifically:
- Production-environment SSO MUST require MFA (no password-only access)
- Administrative tooling (admin panel, support tools, on-call/oncall dashboards) MUST require MFA
- CI/CD systems with deploy authority MUST require MFA for human users
- Service accounts and CI runners use scoped tokens or OIDC federation, not human-MFA bypasses

**Verification**:
- SSO config (Okta, Auth0, Azure AD, etc.) referenced in IaC or docs requires MFA for prod
- Admin tools have MFA enforced (verified in code or auth middleware config)
- No MFA-bypass mechanism exists (e.g., "skip MFA for internal IPs") in critical paths
- CI deploy roles use OIDC or scoped tokens, not long-lived credentials

---

## Rule SOC2-CC6.6: Encryption at Rest and in Transit

**Rule**: Customer data MUST be encrypted both at rest and in transit:
- At rest: managed keys (cloud KMS) or customer-managed keys for databases, object storage, backups
- In transit: TLS 1.2+ for all communication paths (client-to-service, service-to-service, service-to-database)
- Database connection strings MUST enforce SSL/TLS
- Secret storage uses a managed secret manager — not env files in repos

**Verification**:
- All data stores have encryption at rest configured (storage encryption, KMS-managed keys)
- Database connection strings use `sslmode=require` or equivalent
- No HTTP-only endpoints accept customer data (HTTP redirects to HTTPS)
- Secrets are read from a managed secret manager (AWS Secrets Manager, Vault, etc.) — not committed to the repo

*(Note: overlaps with `security/baseline` SECURITY-01 — both packs should be enabled together. Conflict resolution per LD-3.)*

---

## Rule SOC2-CC6.7: Data Classification and Handling

**Rule**: Code handling customer data MUST recognize and respect data classification levels:
- A documented data classification scheme exists (e.g., Public / Internal / Confidential / Restricted)
- Higher classifications carry stricter handling rules (no logging in plain text, no exposure in error messages, no export without authorization)
- PII fields are tagged in code (decorators, type wrappers, schema annotations) so reviewers can audit handling
- Customer data extracted for analytics is pseudonymized or anonymized before leaving the production boundary

**Verification**:
- A `docs/DATA-CLASSIFICATION.md` (or equivalent) defines the levels and handling rules
- PII or higher-classification fields are explicitly marked in code (e.g., `@PII`, `Sensitive[str]`, schema decorators)
- Logs containing higher-classification fields are masked or redacted
- Analytics extracts use pseudonymized identifiers, not raw customer IDs

---

## Rule SOC2-CC6.8: Logical Access De-Provisioning

**Rule**: When a user or service account no longer needs access, its access MUST be removed promptly:
- Departed employees' SSO accounts are deactivated as part of offboarding
- Rotated service-account tokens invalidate prior tokens on rotation
- API keys have explicit expiry; long-lived keys (>90 days) require a documented exception
- Inactive sessions are terminated after a reasonable idle period

**Verification**:
- SSO offboarding workflow documented (in HR/security runbook, referenced from CONTRIBUTING.md or SECURITY.md)
- Token rotation logic invalidates old tokens (not just issues new ones)
- API keys have expiration in their schema/storage
- Session middleware enforces idle-session timeout

---

## Rule SOC2-CC7.1: Vulnerability Management

**Rule**: The system MUST have an active vulnerability management process:
- Dependency vulnerability scanning runs on every PR and on a scheduled cadence (Dependabot, Snyk, GitHub Advanced Security, or equivalent)
- A documented severity-to-SLA mapping exists (e.g., Critical = 7 days, High = 30 days)
- Findings are tracked to closure (in issue tracker, not just scanner output)
- The base image / runtime for production deployments is patched on a known cadence

**Verification**:
- A dependency scanner is configured in CI (config file present in `.github/`, `.gitlab/`, or equivalent)
- A SECURITY.md or vulnerability-policy doc exists with the severity SLA
- Open scanner findings are visible in the issue tracker (not silently ignored in scanner output)
- Dockerfile or base image references are pinned (not `:latest`) and updated on cadence

---

## Rule SOC2-CC7.4: Incident Response Readiness

**Rule**: The system MUST have a documented incident response capability:
- A runbook directory or page exists (`docs/runbooks/`, internal wiki) covering at minimum: service down, data leak suspicion, security incident
- On-call rotation is documented (PagerDuty, Opsgenie, Slack handoff channel)
- Postmortems are conducted for production incidents and stored where the team can reference them
- Alerting is configured for critical security events (auth failures, unusual access patterns) — see `security/baseline` SECURITY-14

**Verification**:
- A runbooks directory exists with at least 3 entries (covering different incident classes)
- On-call rotation is documented or linked from README/CONTRIBUTING
- A postmortem template exists (e.g., `docs/postmortems/TEMPLATE.md`)
- Security-event alerting is configured (covered by SECURITY-14 if `security/baseline` is also enabled)

---

## Rule SOC2-CC8.1: Change Management

**Rule**: All production-affecting changes MUST follow a documented change management process:
- Changes go through PR review (per CC5.1)
- High-risk changes (schema migrations, security-sensitive code, infrastructure) require additional review
- Production deployments are traceable to the originating PR
- Rollback procedure exists and is testable

**Verification**:
- `CODEOWNERS` includes additional reviewers for high-risk paths (e.g., migrations, IAM policies, billing)
- Deployment tooling tags artifacts with the source commit SHA / PR number
- A rollback procedure is documented (in runbooks or deployment docs)
- Migrations include a documented rollback plan (down-migration, blue/green, or feature-flag rollback)

---

## Appendix: Trust Services Criteria Mapping

These rules map to AICPA's Trust Services Criteria (TSC 2017, common criteria CC1-CC9). The pack covers the **code-level** subset; the full SOC2 audit also requires process-, org-, and physical-control evidence collected outside the codebase.

| Rule | TSC | Category |
|---|---|---|
| SOC2-CC1.1 | CC1 | Control Environment |
| SOC2-CC2.1 | CC2 | Communication and Information |
| SOC2-CC4.1 | CC4 | Monitoring Activities |
| SOC2-CC5.1 | CC5 | Control Activities |
| SOC2-CC6.1 | CC6 | Logical and Physical Access — Authentication |
| SOC2-CC6.2 | CC6 | Logical and Physical Access — MFA |
| SOC2-CC6.6 | CC6 | Logical and Physical Access — Encryption |
| SOC2-CC6.7 | CC6 | Logical and Physical Access — Data Classification |
| SOC2-CC6.8 | CC6 | Logical and Physical Access — De-Provisioning |
| SOC2-CC7.1 | CC7 | System Operations — Vulnerability Mgmt |
| SOC2-CC7.4 | CC7 | System Operations — Incident Response |
| SOC2-CC8.1 | CC8 | Change Management |

Categories CC3 (Risk Assessment) and CC9 (Risk Mitigation — vendor/business continuity) are deliberately out of scope for a code-level pack. They remain the customer's responsibility and typically draw evidence from outside the repo.
