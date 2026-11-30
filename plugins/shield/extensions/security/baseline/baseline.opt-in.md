---
pack_id: security/baseline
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
  - aws-iam
  - terraform
  - kms
  - secrets-manager
  - cognito
  - oauth
  - jwt
  - encryption
  - https-only
  - csrf
  - cors
  - rate-limit
  - waf
  - cloudtrail
  - bcrypt
  - argon2
summary: "OWASP-aligned security baseline — 15 rules covering encryption, access control, input validation, auth, supply chain, alerting, and fail-safe error handling. Suitable for production-grade applications."
---

# Security Baseline — Opt-In

**Pack**: `security/baseline` v1.0.0
**Rules**: 15 (SECURITY-01 through SECURITY-15)
**Restrictiveness**: 4 (high — waivers require explicit rationale)

## What this pack does

When enabled, this pack injects 15 OWASP-aligned security rules into every spawned agent's planning context. The `code-reviewer` agent uses Section 0 to flag any violations as BLOCKING findings in PR review.

Rules cover:

- **Data protection**: encryption at rest/transit (SECURITY-01)
- **Logging**: network access logs + application logs without PII (SECURITY-02, 03)
- **Web security**: required HTTP headers (SECURITY-04)
- **Input handling**: validation + injection prevention (SECURITY-05)
- **Access control**: least-privilege policies + app-level authz + IDOR prevention (SECURITY-06, 08)
- **Network**: deny-by-default firewall rules (SECURITY-07)
- **Hardening**: no defaults, no stack traces in prod, patched runtimes (SECURITY-09)
- **Supply chain**: pinned deps + vuln scanning + SBOM (SECURITY-10)
- **Design**: separation of concerns + defense in depth + rate limiting (SECURITY-11)
- **Auth**: hashing + MFA + session mgmt + brute-force protection (SECURITY-12)
- **Integrity**: safe deserialization + SRI + audited critical data changes (SECURITY-13)
- **Monitoring**: security event alerts + tamper-evident logs (SECURITY-14)
- **Errors**: fail-closed defaults + global error handler (SECURITY-15)

## When to enable

- Production-grade web/API applications
- Anything handling user data, auth, or external traffic
- Cloud-deployed services (AWS, GCP, Azure)
- Codebases preparing for SOC2/HIPAA/PCI audits (use this pack alongside the relevant compliance pack)

## When to skip

- Prototypes, throwaway PoCs, experimental scripts
- Internal-only CLIs or scripts with no network exposure
- Codebases where security is intentionally being deferred to a later phase (in which case re-enable when that phase arrives)

## Opt-in prompt

```
Security baseline detected as applicable (matched: {N} terms in {M} files).
Enable security/baseline pack? [y/N/details]

[y]       Enable — 15 rules will be enforced as BLOCKING findings on PR review
[N]       Skip   — do not enable; you'll be re-prompted only on version bump
[details] Show this file (rule summary above) before deciding
```
