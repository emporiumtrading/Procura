# Remediation and evidence register

Baseline [890e56a](https://github.com/emporiumtrading/Procura/commit/890e56a8875292462a4604d8f755db071e89d3b5). Use the final revision's [pull request checks](https://github.com/emporiumtrading/Procura/pull/13/checks) for results. This is a mapping of controls and residual gates. No row represents independent production acceptance.

**Repository** means the original failure can be checked in source and CI within the manual pilot boundary. **External** means the audit also requires evidence beyond that boundary. Independent review of all P0 findings remains mandatory.

## 1. Contain

- **P-06 · P0 · Repository.** The API prepares a manual handoff. The browser agent and credential configuration are removed. The Docker job imports the package engine. No worker dispatches to a real portal. A future automated worker requires a separate qualification.
- **P-07 · P0 · Repository.** No credential injection, portal replay or screenshots in the filing flow. Named discovery connectors have fixed destinations. Backend tests check a synthetic marker in qualification and block an unapproved connector without making a network call. Historical disclosure was not established.
- **P-09 · P0 · Repository.** Backend context exclusions and source allowlist are checked with a synthetic environment file and layer inspection in the Docker job. Review any historical image distribution separately and rotate affected credentials if exposure is established.

## 2. Rebuild

- **P-04 · P1 · Repository.** Both creators call open_workspace. The transaction seeds tasks, legal and finance steps and the assigned tracker. The database test checks retries and an older uninitialized draft. Review ambiguous historic approvals separately.
- **P-05 · P0 · External.** Deterministic package construction validates review state, proposal content, attachment ownership paths, sizes and hashes. Tests cover wrong paths, quarantined and modified bytes, revision invalidation and restart with fixture content. Require an actual private object restore and complete document inventory.
- **P-08 · P0 · External.** Profile grants restrict updates. A role change uses the audited administrator operation. Embedded SQL verifies denial and allowed cases. Require the managed database grants and real viewer, officer and administrator sessions.
- **P-10 · P0 · External.** Build guards, local bundled styles and explicit Vercel or Compose routing replace implicit browser defaults. Chromium exercises a local release bundle. Verify hostname ownership, JSON routing, CORS, CSP, sign-in, refresh and upload at the approved release origin.
- **P-12 · P1 · External.** The shared registry resolves the provider model for generation and connection checks. Fixtures cover invalid scores, model outages, generated sections and preservation of the previous draft. Require provider approval and a reviewed synthetic sample using the actual resolved deployment model.
- **P-20 · P1 · External.** The scanner must return a complete clean verdict before private upload. Storage policy tests deny browser access under broad fixture grants. Require real scanner, storage permissions, lifecycle enforcement and managed restore evidence. Investigate orphaned uploads before expiry.

## 3. Prove the flow

- **P-01 · P0 · Repository.** Client tests cover single-attempt writes on abort, timeout and HTTP errors. A database lock and unique submission/version pair return one durable handoff. Embedded queries share one database connection. A parallel managed session test remains useful.
- **P-02 · P0 · External.** Simulation, preparation, receipt reporting and administrator verification are distinct. Rejected and repeated confirmation are tested. Humans must compare independent portal evidence. No external portal acknowledgment or live reconciliation was exercised.
- **P-03 · P0 · Repository.** A failed audit insertion rolls the entire confirmation back to needs_review. The next confirmation uses the same handoff. A replay is rejected. The migration adds the historical evidence field without invoking legacy code.
- **P-14 · P1 · Repository.** Notice ID and solicitation number remain distinct in raw source data. An amendment, mismatch, timeout and unsupported source are covered. Manual and scheduled checks preserve portal disposition.
- **P-15 · P0 · External.** The versioned signature covers immutable receipt fields. The fixture signs with application code and verifies a restored PostgreSQL row and JSON copy. An altered receipt fails. Require a managed staging export and retained key history.
- **P-19 · P1 · Repository.** The client surfaces HTTP 200 failures, the API returns a terminal read-only simulation and the workspace reloads persistent handoff states. Chromium tests failure, preparation, pending review and confirmation.

## 4. Rehearse failure

- **P-11 · P1 · External.** Render is manual-only. Compose specifies a broker, one scheduler and a worker. A CI worker consumes the five schedule entries with synthetic bodies. It stops, stale timestamps yield 503 and queued messages finish on restart. Verify Beat timing, real alert delivery and recovery in the selected topology.
- **P-13 · P1 · Repository.** Discovery distinguishes valid empty, partial and failed results. Failure does not refresh last good. Provider, normalization and database error fixtures cover this boundary. Monitor job freshness in scheduled mode.
- **P-16 · P1 · External.** Startup validation, bounded database readiness, job freshness and independent liveness have outage and recovery coverage. Verify actual load balancer withdrawal and readmission.

## 5. Decide

- **P-17 · P0 · External.** CI gates installs, compile, typecheck, lint, format, tests, audits, frontend build, browser smoke and Docker builds. Test-only Python tools are pinned. The workflow retains local image IDs, distinct from published registry digests. Require protected main, exact-revision review and release image provenance. Existing dependency PRs require rebase and review before merge.
- **P-18 · P1 · External.** Release builds reject test mode. Browser fixtures exist only in Playwright. The reset request, failed login and protected workspace are synthetic. The manually dispatched staging suite needs dedicated users, isolated secrets, inbox recovery and logout evidence.
- **P-21 · P1 · External.** [Pilot scope](../PRD.md) and [operations](PILOT.md) define authority, recovery, stop criteria and proposed retention. Obtain named responders, processor approvals, timed operational recovery, incident and rollback evidence and signed acceptance before live use.

## Test scope and owners

QA owns the four former mock-only suites. Their [original specifications](https://github.com/emporiumtrading/Procura/tree/890e56a8875292462a4604d8f755db071e89d3b5/tests) used placeholders and were excluded at baseline. Their replacements exercise client integrity, timeout and concurrent reads, write replay and ingestion with real code. Database transactions, discovery errors and worker restart are exercised separately. Synthetic concurrency does not measure production throughput. QA must still qualify provider load, large batches and capacity in staging.

QA owns legacy UI dashboard and filtering coverage in tests/e2e/dashboard.spec.ts. Identity owns onboarding through landing, auth and role tests. The submission team owns the contractor workflow through the workspace smoke, staging submissions and database tests. Those older UI and UAT specifications remain outside Vitest. Real account and end-to-end equivalence is pending.

## February compliance backlog

The [historical action plan](compliance/FedRAMP-POAM.md) has separate identifiers. Operations owns 001 TLS, 002 centralized logging, 004 managed restore, 008 image scanning, 012 WAF and 014 contingency. Only the embedded restore, layer marker check and a draft procedure have repository evidence here. Security owns 003 incident response, 007 independent assessment and 009 alert review. Procedures are drafted and exercises remain open. Identity owns 005 staging, 010 password enforcement and 011 inactivity. The UI policy and test harness do not establish managed enforcement. Engineering owns 006 dependency audits implemented in CI. Product and Procurement own 013 access agreements and 015 processor agreements. Both require executed records. No compliance authorization is implied.
