---
pack_id: compliance/hipaa
version: 1.0.0
source: original
license: MIT-0
restrictiveness: 5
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
  - phi
  - protected-health-information
  - patient
  - medical-record
  - mrn
  - hipaa
  - hl7
  - fhir
  - dicom
  - icd-10
  - cpt
  - npi
  - baa
  - business-associate
  - covered-entity
  - epic
  - cerner
summary: "HIPAA Security Rule — 10 rules covering PHI access control, audit logging, encryption, integrity, authentication, transmission security, and Business Associate obligations."
---

# HIPAA Compliance Pack — Opt-In

**Pack**: `compliance/hipaa` v1.0.0
**Source**: original (claude-agents)
**Rules**: 10 (HIPAA-308a through HIPAA-314a, code-level subset of the HIPAA Security Rule)
**Restrictiveness**: 5 (very high — waivers must include a written rationale and the rule cannot be silently bypassed)

## What this pack does

When enabled, this pack injects 10 code-level HIPAA Security Rule controls into agent planning context. The `code-reviewer` agent flags violations as BLOCKING findings, with the higher restrictiveness (5) reflecting healthcare regulation's no-tolerance posture.

This is a **code-level subset** of HIPAA. The full HIPAA Privacy + Security + Breach Notification Rules also include administrative safeguards (workforce training, sanctions, contingency planning) and physical safeguards (facility access, device controls) that are not enforceable from code review. Those remain the customer's responsibility.

Rules cover:
- **Administrative safeguards** (light touch — HIPAA-308a, 308d): policy/training references
- **Technical safeguards** (§164.312, the meat of the pack): access controls, audit controls, integrity, authentication, transmission security
- **Organizational requirements** (§164.314, HIPAA-314a): Business Associate Agreement (BAA) handling

## When to enable

- Codebases handling Protected Health Information (PHI)
- B2B SaaS where customers are Covered Entities or Business Associates under HIPAA
- Systems integrating with EHR/EMR (Epic, Cerner, Athenahealth) or health-data formats (HL7, FHIR, DICOM)
- Pre-launch readiness for healthcare verticals

## When to skip

- Codebases that handle no PHI (most consumer apps, general SaaS)
- Codebases protected by upstream de-identification (you receive only de-identified data per Safe Harbor or Expert Determination)
- Prototypes pre-PHI

## Pair with security/baseline + compliance/soc2

HIPAA is most defensible when layered:
- `security/baseline` enforces the OWASP technical controls (encryption configs, input validation, auth headers)
- `compliance/soc2` enforces process controls (change management, vulnerability response, incident response)
- `compliance/hipaa` adds the PHI-specific overlay (access logging granularity, BAA enforcement, transmission integrity)

Enable all three for maximum coverage. Per LD-3 conflict resolution, HIPAA's restrictiveness=5 wins over SOC2 (4) and security/baseline (4) on overlapping concerns.

## Opt-in prompt

```
PHI/healthcare vocabulary detected (matched: {N} terms in {M} files).
Enable compliance/hipaa pack? [y/N/details]

[y]       Enable — 10 HIPAA Security Rule controls enforced as BLOCKING findings
[N]       Skip   — do not enable; you'll be re-prompted only on version bump
[details] Show this file before deciding
```

## Disclaimer

This pack provides **internal posture tracking** for the technical safeguards portion of the HIPAA Security Rule. It is **not** a substitute for:
- A signed Business Associate Agreement with your customer
- A formal Risk Analysis (45 CFR §164.308(a)(1)(ii)(A)) by your security team or external counsel
- Implementation of administrative safeguards (workforce training, sanctions, contingency planning)
- Physical safeguards (facility access controls, device and media controls)
- A breach notification process meeting §164.404-§164.408 requirements
- Evidence collection sufficient for an OCR audit

This pack helps your code *be* HIPAA-conformant on the technical safeguards axis. It does not by itself *make you* HIPAA-compliant. Engage qualified compliance counsel before relying on this pack for an external audit.
