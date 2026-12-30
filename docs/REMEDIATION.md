# Remediation and evidence register

Baseline [890e56a](https://github.com/emporiumtrading/Procura/commit/890e56a8875292462a4604d8f755db071e89d3b5). Use the final revision's [pull request checks](https://github.com/emporiumtrading/Procura/pull/13/checks) for results. This is a mapping of controls and residual gates. No row represents independent production acceptance.

**Repository** means the original failure can be checked in source and CI within the manual pilot boundary. **Synthetic** means the criterion is covered on an isolated CI stack with real local services and synthetic data. **External** means the audit also requires evidence beyond that boundary. Independent review of all P0 findings remains mandatory.

## 1. Contain

- **P-06 · P0 · Repository.** The API prepares a manual handoff. The browser agent and credential configuration are removed. The Docker job imports the package engine. No worker dispatches to a real portal. A future automated worker requires a separate qualification.
- **P-07 · P0 · Repository.** No credential injection, portal replay or screenshots in the filing flow. Named discovery connectors have fixed destinations. Backend tests check a synthetic marker in qualification and block an unapproved connector without making a network call. Historical disclosure was not established.
- **P-09 · P0 · Repository.** Backend context exclusions and source allowlist are checked with a synthetic environment file and layer inspection in the Docker job. Review any historical image distribution separately and rotate affected credentials if exposure is established.

## 2. Rebuild

- **P-04 · P1 · Repository.** Both creators use open_workspace. The SQL fixture verifies ordered reviews, tracker assignment, service retries and repair of a legacy pending draft. The API test exercises concurrent creation and checks the queue and task count. Ambiguous historical records still require review.
- **P-05 · P0 · Synthetic.** The test checks a revised section, renewed approval, a private scanned object, blocked viewer access and deterministic export after an API restart. Recovery checks the attachment and both library versions against restored metadata and reproduces the package digest. The officer remains responsible for portal-specific document completeness.
- **P-08 · P0 · Synthetic.** Explicit grants and restricted profile edits are checked under broad default permissions. The disposable stack tests three Supabase Auth sessions, self-service denial, administrative role assignment and restricted routes. Verify effective grants again before any rollout.
- **P-10 · P0 · External.** The [browser exercise](../scripts/ci_stack.sh) runs the frontend Docker image through Nginx and HAProxy with a temporary test issuer, certificate verification and wrong-host rejection. Chromium signs in as an officer, uploads a scanned file, reads JSON, reloads and downloads identical bytes without CSP or CORS errors. Preflight permits the configured test origin and rejects an unrelated origin. The approved release hostname and its proxy and browser behavior still require verification.
- **P-12 · P1 · External.** Admin and settings now share strict structured-response validation. The dashboard displays configured model overrides. Settings are saved together and a failed save preserves unsaved edits. The [offline SDK exercise](../scripts/ci_model.py) uses the installed Google client and synthetic HTTP replies. It checks model selection, scoring, a five-section draft and preservation of the previous version after truncated output. No external model ran. An approved provider and a reviewed sample from the deployed model remain necessary.
- **P-20 · P1 · External.** The [scanner check](../backend/scanner.py) requires a current database before streaming an upload. Missing, stale or unverified definitions suspend uploads with 503. CI simulates dated replies and tests a local ClamAV reload with inert signatures. Direct viewer object access is denied. The API restricts reads to an officer who owns the workspace or an administrator and verifies the scan, path, size and digest. Frozen drafts reject new uploads. The [archive migration](../supabase/migrations/202612290002_library_archive.sql) retains version links and records archival. The API rejects altered bytes and verifies restored content again after a restart. The [inventory query](../supabase/storage_inventory.sql) identifies unlinked objects, including possible upload races. Scanner updates, approved lifecycle enforcement and provider backups still require evidence.

## 3. Prove the flow

- **P-01 · P0 · Repository.** The client keeps the deadline active through body parsing. A timeout or server error never replays a write. The local Supabase test sends concurrent requests to the API and checks one durable handoff. The SQL fixture separately exercises serialization.
- **P-02 · P0 · Synthetic.** The synthetic portal records its own receipt, loses the reply and receives no second filing. The administrator compares its notice, portal, digest and receipt after a restart. Missing, incorrect and repeated confirmations are rejected. A live operator must independently enter and verify evidence.
- **P-03 · P0 · Repository.** A failed audit insertion rolls the entire confirmation back to needs_review. The next confirmation uses the same handoff. A replay is rejected. The migration adds the historical evidence field without invoking legacy code.
- **P-14 · P1 · Repository.** Notice ID and solicitation number remain distinct in raw source data. An amendment, mismatch, timeout and unsupported source are covered. Manual and scheduled checks preserve portal disposition.
- **P-15 · P0 · Synthetic.** Verification uses a versioned payload. The API stores and exports a signed event from local Supabase. The test restores the row into a separate schema, verifies the original signature and rejects an altered receipt. Preserve original keys and source inputs for historical records.
- **P-19 · P1 · Repository.** The client surfaces HTTP 200 failures, the API returns a terminal read-only simulation and the workspace reloads persistent handoff states. Chromium tests failure, preparation, pending review and confirmation.

## 4. Rehearse failure

- **P-11 · P1 · Synthetic.** Render remains manual-only. One Celery Beat scheduler dispatches all five entries twice with adjusted due times. A stopped worker leaves the second batch queued. The monitor detects stale HTTP job health and emits one alarm. Restart clears it with exactly two calls per entry. The task bodies are synthetic. Verify real cadence and delivery to the named operator before enabling scheduled operation.
- **P-13 · P1 · Repository.** Scheduled discovery distinguishes valid empty, partial and failed results. Errors preserve the last good time. Manual sync records background qualification separately, including missing rows and failed writes. Scheduled updates also require returned rows. Cached scores must match the prompt, UTC date, opportunity, provider and model. Freshness remains observable via job health.
- **P-16 · P1 · Synthetic.** The Compose HAProxy image and configuration remove the API from traffic after a PostgREST outage. A protected route returns 503 at the proxy while direct access still returns 401 and liveness stays 200. Normal routing resumes on recovery without restarting the API. Recheck any target ingress before rollout.

## 5. Decide

- **P-17 · P0 · External.** CI runs on the candidate SHA and checks installs, compile, typecheck, lint, formatting, tests, audits, Compose configuration and builds. The artifact records the checkout, tree, run, local image IDs and build digests. Protect main, require independent review and verify published registry digests before release. The [dependency configuration](../.github/dependabot.yml) groups the Python Supabase family. Reconcile overlapping dependency PRs before any merge.
- **P-18 · P1 · Synthetic.** The CI release build rejects test mode. Chromium exercises real local sign-in, reload, restricted navigation, logout, local inbox recovery, password update and reauthentication. Auth and API checks cover all three roles. No hosted identity environment is contacted.
- **P-21 · P1 · External.** [Pilot scope](../PRD.md) and [operations](PILOT.md) define authority, recovery, stop criteria and proposed retention. The [pending receipt drill](../scripts/ci_recovery.py) restores the public schema into a separate database, checks three roles and rebuilds the same package from the saved bytes. A signed decision after the snapshot is reconciled once against the synthetic ledger. Separate timers cover a confirmed receipt restore and rollback to the previously tested API followed by return to the candidate. Named responders, approved processors, managed recovery, operational incident review and signed acceptance remain open.

## Integration and recovery review

The synthetic-stack job runs the actual API against a new local Supabase project on a GitHub-hosted runner. It uses three generated identities, local mail, private object storage and a scanner with a harmless test-only signature. The TLS proxy adapts the Nginx configuration to loopback. The confirmed receipt check copies four tables into a separate schema and restores one submission attachment to a different private object key. A separate check simulates corruption of the disposable original, verifies rejection and restores the approved bytes. The pending receipt check separately restores library versions, approval history and a pending handoff. It uses in-memory object copies, fixture user IDs and the same test key. Both checks share the runner and database server. Neither restores a managed cluster, provider credentials or signing key history. The independent portal fixture is a test ledger. Automated portal dispatch remains disabled.

- [Routing and health checks](../haproxy.cfg)
- [Scheduler drill](../scripts/worker_drill.py) and [freshness monitor](../backend/job_monitor.py)
- [Service, storage, recovery and receipt checks](../scripts/ci_stack.py)
- [Browser and local email recovery](../scripts/ci_browser.mjs)
- [Database migration and authorization checks](../scripts/db-regression.cjs)
- [Provider and workflow regressions](../backend/tests/test_release_regressions.py)

## Test scope and owners

QA owns the four former mock-only suites. Their [original specifications](https://github.com/emporiumtrading/Procura/tree/890e56a8875292462a4604d8f755db071e89d3b5/tests) used placeholders and were excluded at baseline. Their replacements exercise client integrity, timeout and concurrent reads, write replay and ingestion with real code. Database transactions, discovery errors and worker restart are exercised separately. Synthetic concurrency does not measure production throughput. QA must still qualify provider load, large batches and capacity in staging.

QA owns legacy UI dashboard and filtering coverage in tests/e2e/dashboard.spec.ts. Identity owns onboarding through landing, auth and role tests. The submission team owns the contractor workflow through the workspace smoke, staging submissions and database tests. Those older UI and UAT specifications remain outside Vitest. Real account and end-to-end equivalence is pending.

## February compliance backlog

The [historical action plan](compliance/FedRAMP-POAM.md) has separate identifiers. Operations owns 001 TLS, 002 centralized logging, 004 managed restore, 008 image scanning, 012 WAF and 014 contingency. Synthetic restores, traffic withdrawal, API rollback and an image marker check cover parts of this work. Security owns 003 incident response, 007 independent assessment and 009 alert review. Procedures are drafted and exercises remain open. Identity owns 005 staging, 010 password enforcement and 011 inactivity. The UI policy and test harness do not establish managed enforcement. Engineering owns 006 dependency audits implemented in CI. Product and Procurement own 013 access agreements and 015 processor agreements. Both require executed records. No compliance authorization is implied.
