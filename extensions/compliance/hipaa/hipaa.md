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
  - patient
  - medical-record
  - mrn
  - hl7
  - fhir
  - dicom
  - npi
  - baa
summary: "HIPAA Security Rule — 10 rules covering PHI access, audit, encryption, integrity, authentication, transmission, and BAA obligations."
---

# HIPAA Compliance Pack

> Original work (claude-agents). Maps to the HIPAA Security Rule (45 CFR §§ 164.308, 164.312, 164.314). This pack covers **code-level technical safeguards** only — administrative safeguards (training, sanctions, contingency planning) and physical safeguards (facility access, media controls) remain the customer's responsibility.

## Overview

This pack enforces 10 HIPAA Security Rule technical safeguards via the `code-reviewer` agent's Section 0. Violations are flagged as `[EXT:compliance/hipaa/HIPAA-NNNx] BLOCKING` findings.

**Enforcement (claude-agents advisory model — LD-1)**: `/implement` and `/pr` halt on unresolved BLOCKING findings until fixed or waived via `/extensions waive compliance/hipaa/HIPAA-NNNx "rationale"`. Waivers MUST include explicit rationale (free text, ≥10 characters). Restrictiveness is 5 — the highest — reflecting healthcare regulation's no-tolerance posture.

**Disclaimer**: This pack provides internal posture tracking, not a HIPAA audit deliverable. Customer organizations must engage qualified compliance counsel before relying on this pack's evidence for OCR audits or BAAs.

---

## Rule HIPAA-308a: Risk Analysis Reference (§164.308(a)(1)(ii)(A))

**Rule**: The codebase MUST reference an external Risk Analysis document. A Risk Analysis is required by the HIPAA Security Rule to identify potential risks and vulnerabilities to ePHI. It is conducted by your security team or compliance officer — not by the toolkit.

**Verification**:
- A `docs/compliance/RISK-ANALYSIS.md` exists or points to where the Risk Analysis is maintained (e.g., a link to an internal tool)
- The Risk Analysis is dated and reviewed at least annually (date visible in the document)
- High-risk findings from the latest Risk Analysis are reflected in the codebase (e.g., as TODO comments, tracked issues, or remediation tasks)

---

## Rule HIPAA-308d: Workforce Sanction + Security Awareness Reference (§164.308(a)(1)(ii)(C), §164.308(a)(5))

**Rule**: The codebase MUST reference policies for workforce sanctions (consequences for security policy violations) and security awareness training. These are administrative safeguards; the pack only verifies that code-level references exist.

**Verification**:
- `SECURITY.md` (or equivalent) references the organization's security awareness training program
- Workforce sanction policy is referenced or linked
- Onboarding documentation for new engineers includes the security training requirement

---

## Rule HIPAA-312a1: Unique User Identification (§164.312(a)(2)(i))

**Rule**: Every access to PHI MUST be attributable to a uniquely identified user or service account. Shared accounts handling PHI are prohibited.

- User authentication produces a unique identifier (user ID, email, or service account principal)
- Service-to-service access uses scoped service accounts — not shared credentials
- "Break glass" emergency access still produces an attributable record (named individual + reason)

**Verification**:
- No shared/group accounts exist in the auth system for PHI-accessing roles
- Audit logs (HIPAA-312b) capture the unique principal for every PHI access
- Service accounts are uniquely named per service (e.g., `svc-billing`, `svc-fhir-ingestion`) — not a generic `app-prod` account
- No code path bypasses auth for "internal" callers without producing a principal record

---

## Rule HIPAA-312a2: Encryption of PHI at Rest (§164.312(a)(2)(iv), §164.312(e)(2)(ii))

**Rule**: All PHI at rest MUST be encrypted. This addresses both §164.312(a)(2)(iv) (Access Control - Encryption and Decryption) and §164.312(e)(2)(ii) (Transmission Security - Encryption). The Security Rule treats encryption as "addressable" — meaning if you don't encrypt, you must document why and use an equivalent alternative. In practice, encryption is the only defensible choice for production PHI.

**Verification**:
- All databases storing PHI use encryption at rest (KMS, customer-managed keys, or storage-layer encryption)
- Object storage holding PHI (S3, GCS, Azure Blob) has bucket-level encryption configured + public access blocked
- Backups and snapshots inherit encryption from source
- No PHI is written to unencrypted ephemeral storage (instance volumes, temp files) without immediate cleanup
- Keys used to encrypt PHI are themselves protected (KMS, HSM, sealed)

---

## Rule HIPAA-312b: Audit Controls (§164.312(b))

**Rule**: Every access to PHI MUST be captured in an audit log entry. Audit logs are not optional under HIPAA — they are the primary evidence used during OCR audits to verify access patterns.

Required audit log fields per PHI access:
- Timestamp (ISO 8601, including timezone)
- Unique user identifier (per HIPAA-312a1)
- Action performed (read, create, update, delete, export)
- Resource identifier (which patient, record, document)
- Source (IP address, application name, or service principal)
- Outcome (success, denied, error)

Audit logs MUST be stored in append-only or tamper-evident storage. Application code MUST NOT have permissions to delete or modify audit log entries.

**Verification**:
- Every PHI-reading code path emits a structured audit log entry
- Audit log writes go to a dedicated logger/sink separate from operational logs
- Audit log fields include all required attributes (verified in log schema or test fixtures)
- The application IAM role / service principal has no `audit:Delete*` or equivalent permission
- Audit log retention is configured to meet your covered entity's retention policy (default 6 years)

---

## Rule HIPAA-312c1: Data Integrity (§164.312(c)(1))

**Rule**: PHI MUST be protected from improper alteration or destruction. Specifically:
- Code paths modifying PHI MUST validate the actor's permission to make the change (per HIPAA-312a1)
- Modifications MUST produce audit log entries (per HIPAA-312b) with before/after values for critical fields (or hashes thereof)
- Database-level constraints MUST prevent direct PHI corruption (foreign key integrity, schema validation, transactional boundaries)
- Integrations with downstream systems MUST verify the integrity of PHI transmitted (checksums, signed payloads where supported)

**Verification**:
- PHI-mutating endpoints have authorization checks (covered by SECURITY-08 if `security/baseline` is also enabled)
- Audit log for PHI mutations includes the modified field and pre/post values (or content hash)
- Schema-level constraints enforce valid states (no orphaned medical records, no null required fields)
- Inter-service PHI transmissions include integrity verification (HMAC, signature, checksum)

---

## Rule HIPAA-312d: Person or Entity Authentication (§164.312(d))

**Rule**: Before granting access to PHI, the system MUST verify that the person or entity seeking access is the one claimed:
- Authentication uses something more than just a username (password + MFA, certificate, or equivalent)
- Service-to-service authentication uses mutually-authenticated mechanisms (mTLS, signed tokens)
- "Remember me" functions for PHI-accessing applications MUST have a strict timeout (≤30 days) and re-authenticate for sensitive operations
- Session timeouts apply to PHI-accessing sessions (≤30 minutes idle, configurable per role)

**Verification**:
- Login flow for PHI-accessing users enforces MFA (covered by SECURITY-12 if `security/baseline` enabled)
- Service-to-service PHI exchange uses mTLS or signed tokens
- Session middleware enforces idle timeout (≤30 minutes) and absolute timeout (≤24 hours) for PHI-accessing sessions
- "Sensitive operations" (data export, bulk view, admin actions) trigger re-authentication

---

## Rule HIPAA-312e1: Transmission Security (§164.312(e)(1))

**Rule**: All PHI transmitted over networks MUST be protected against unauthorized access during transmission:
- All PHI transmissions use TLS 1.2 or higher
- Plain HTTP endpoints accepting PHI are prohibited (TLS-only)
- Email containing PHI MUST be encrypted (TLS during transmission + at-rest encryption on the mail server) OR sent via a secure messaging channel (patient portal, encrypted attachment)
- Inter-service PHI transmissions over internal networks still use TLS (no "trusted internal network" assumption)
- Integrations with external systems (HL7, FHIR endpoints) use mTLS or equivalent

**Verification**:
- No HTTP-only endpoint accepts PHI (verified in route definitions or API gateway config)
- Internal service-to-service PHI transmissions use TLS (verified in service mesh config or inter-service client config)
- Email integrations send PHI via secure channels (encrypted attachments, secure portal, or TLS-enforced mail relay)
- HL7/FHIR integrations use mTLS or equivalent authenticated TLS

---

## Rule HIPAA-312e2: Transmission Integrity (§164.312(e)(2)(i))

**Rule**: PHI transmitted over networks MUST be protected against improper modification during transit. TLS alone provides this for most paths, but additional controls apply for:
- Large payloads or file transfers: hash or signature verification on receipt
- Message queues / async pipelines: signed messages with verification at the consumer
- Long-running operations: integrity checks at completion (e.g., bulk export verified by row count + checksum)

**Verification**:
- File transfers of PHI include checksum or signature verification
- Async/message-queue PHI transmissions sign payloads and verify signatures at consumer
- Bulk export operations log row count + checksum at completion; downstream consumer verifies

---

## Rule HIPAA-314a: Business Associate Agreement Enforcement (§164.314(a))

**Rule**: When the system transmits PHI to a third-party service, a Business Associate Agreement (BAA) MUST be in place with that third party. The code MUST not transmit PHI to a service for which no BAA is on file.

This is enforced by maintaining a **PHI-transmission allowlist** in the codebase that names the third-party services with active BAAs. Any new outbound integration handling PHI requires updating the allowlist (and the underlying BAA file).

**Verification**:
- A `docs/compliance/BAA-INVENTORY.md` or equivalent exists, listing all third parties handling PHI with their BAA status and date
- Code that transmits PHI to external services references the allowlist (e.g., a config file `phi_baa_allowed_recipients`)
- New external integrations involving PHI are required by `code-reviewer` to update the BAA inventory in the same PR
- Common services that DO handle PHI (AWS, GCP, Azure when in HIPAA-eligible mode, Segment via BAA, Twilio via BAA, etc.) are listed with their HIPAA-eligibility status
- Common services that do NOT handle PHI by default (most consumer analytics, free-tier services) are explicitly excluded from PHI transmission paths

---

## Appendix: HIPAA Security Rule Mapping

The HIPAA Security Rule (45 CFR Part 164, Subpart C) is organized into three categories. This pack covers the **technical safeguards** (§164.312) in depth and references the administrative + organizational safeguards.

| Rule | Cite | Category |
|---|---|---|
| HIPAA-308a | §164.308(a)(1)(ii)(A) | Administrative — Risk Analysis |
| HIPAA-308d | §164.308(a)(1)(ii)(C), §164.308(a)(5) | Administrative — Sanctions + Training |
| HIPAA-312a1 | §164.312(a)(2)(i) | Technical — Unique User ID |
| HIPAA-312a2 | §164.312(a)(2)(iv), §164.312(e)(2)(ii) | Technical — Encryption |
| HIPAA-312b | §164.312(b) | Technical — Audit Controls |
| HIPAA-312c1 | §164.312(c)(1) | Technical — Integrity |
| HIPAA-312d | §164.312(d) | Technical — Person/Entity Authentication |
| HIPAA-312e1 | §164.312(e)(1) | Technical — Transmission Security |
| HIPAA-312e2 | §164.312(e)(2)(i) | Technical — Transmission Integrity |
| HIPAA-314a | §164.314(a) | Organizational — BAAs |

Categories not covered by code-level review:
- **Administrative**: §164.308 (workforce security, training, contingency, evaluation) — beyond risk-analysis reference
- **Physical**: §164.310 (facility access, workstation security, device controls) — facility-level
- **Breach Notification**: §164.400-§164.414 — process

These remain the covered entity's or business associate's responsibility under their compliance program.
