# Procura Ops Command

Procura supports discovery, qualification, drafting, review and manual filing preparation for a single organization. **Live rollout is on hold.** Use synthetic records. Automated portal submission is disabled.

## Review the candidate

- [Pilot scope and five phases](PRD.md)
- [Finding-by-finding evidence and residual gates](docs/REMEDIATION.md)
- [Installation, migration order, incident response and rollback](docs/PILOT.md)
- [Historical design and inventory](docs/HISTORICAL-README.md)

## Verify without production credentials

Use Python 3.11 and Node 22. The frontend needs the public variables in the frontend example. Use the same-origin API path for local development. Keep server secrets out of frontend builds.

```sh
python -m pip install -r backend/requirements-test.txt
python -m pytest backend/tests
python scripts/release_checks.py -v
npm ci
npm run typecheck
npm run lint
npm run format:check
npm test
VITE_API_URL=/api VITE_SUPABASE_URL=https://test.supabase.co VITE_SUPABASE_ANON_KEY=synthetic npm run build
```

The [CI workflow](.github/workflows/ci.yml) also provisions embedded PostgreSQL, a disposable Redis service, synthetic browser responses and Docker layer inspection. A separate staging workflow step requires a reviewed main revision and dedicated credentials.

## Filing invariant

Procura freezes an approved version for human review, exports a manifest and attachments, and records a reported receipt. A different administrator must verify acceptance in the portal. An uncertain outcome requires reconciliation before any further action. A simulation never sends a filing.

## License

Proprietary - All Rights Reserved
