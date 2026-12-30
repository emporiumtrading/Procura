// A staging run may only use a reviewed HTTPS origin with the requested revision.
import { URL } from 'node:url';

export function stage(env) {
  const root = env.APPROVED_STAGING_ORIGIN;
  const auth = env.APPROVED_AUTH_ORIGIN;
  for (const value of [root, auth]) {
    const url = new URL(value);
    if (url.origin !== value || url.protocol !== 'https:' || url.port ||
        !/^[a-z0-9.-]+\.[a-z]{2,}$/.test(url.hostname) || url.hostname.endsWith('.localhost')) {
      throw new Error('Expected a canonical HTTPS origin');
    }
  }
  if (env.GITHUB_EVENT_NAME !== 'workflow_dispatch' || env.GITHUB_REF !== 'refs/heads/main' ||
      root !== env.REQUESTED_STAGING_ORIGIN || !/^[a-f0-9]{40}$/.test(env.GITHUB_SHA) ||
      !/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(env.FIXTURE_ID) ||
      !/^[a-z0-9._+-]+@example\.com$/i.test(env.FIXTURE_EMAIL) || !env.FIXTURE_PASSWORD) {
    throw new Error('Staging verification is not configured');
  }
  return {root, auth, revision:env.GITHUB_SHA, account:{
    email:env.FIXTURE_EMAIL, password:env.FIXTURE_PASSWORD, sid:env.FIXTURE_ID,
  }};
}

export function checkTarget(revision, frontend, health, environment) {
  if (!/^[a-f0-9]{40}$/.test(revision) || frontend?.revision !== revision ||
      health?.revision !== revision || health.environment !== environment ||
      health.status !== 'healthy' || health.checks?.database !== 'connected' ||
      health.checks?.uploads !== 'current') {
    throw new Error('Release identity or readiness mismatch');
  }
}

export function checkDraft(draft, id) {
  if (draft?.id !== id || draft?.status !== 'draft' || draft.portal !== 'fixture' ||
      draft.opportunity?.external_ref !== 'SYN-001' || draft.opportunity?.agency !== 'Fixture' ||
      !Array.isArray(draft.files) || draft.files.length || !Array.isArray(draft.handoffs) || draft.handoffs.length) {
    throw new Error('Expected a fresh synthetic officer draft');
  }
}
