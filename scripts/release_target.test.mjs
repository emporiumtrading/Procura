import assert from 'node:assert/strict';
import { test } from 'node:test';
import { stage, checkTarget, checkDraft } from './release_target.mjs';

const root = 'https://staging.example.org';
const config = {APPROVED_STAGING_ORIGIN:root, APPROVED_AUTH_ORIGIN:'https://auth.example.org',
  REQUESTED_STAGING_ORIGIN:root, GITHUB_SHA:'a'.repeat(40), GITHUB_EVENT_NAME:'workflow_dispatch',
  GITHUB_REF:'refs/heads/main', FIXTURE_EMAIL:'fixture@example.com', FIXTURE_PASSWORD:'fixture',
  FIXTURE_ID:'00000000-0000-0000-0000-000000000000'};
test('staging requires an approved exact origin and synthetic account on a manual main run', () => {
  assert.equal(stage(config).root, root);
  for (const change of [{GITHUB_REF:'refs/heads/topic'}, {GITHUB_EVENT_NAME:'push'},
    {REQUESTED_STAGING_ORIGIN:root+'.other.org'}, {APPROVED_AUTH_ORIGIN:'http://auth.example.org'},
    {APPROVED_AUTH_ORIGIN:root+'/'}, {APPROVED_AUTH_ORIGIN:'https://u@auth.example.org'},
    {FIXTURE_EMAIL:'user@company.org'}, {FIXTURE_ID:'other'}, {FIXTURE_PASSWORD:''}]) {
    assert.throws(() => stage({...config,...change}));
  }
});
test('staging refuses production, mismatched revisions and scanner degradation', () => {
  const revision = config.GITHUB_SHA;
  const health = {environment:'staging', revision, status:'healthy', checks:{database:'connected',uploads:'current'}};
  const check = (api, web={revision}) => checkTarget(revision,web,api,'staging');
  check(health);
  assert.throws(() => check(health,{}));
  for (const change of [{revision:'other'}, {environment:'production'}, {checks:{uploads:'stale'}}, {status:'degraded'}]) {
    assert.throws(() => check({...health,...change}));
  }
});
test('upload requires an empty fixture with no earlier handoff', () => {
  const draft = {id:'id',status:'draft',portal:'fixture',opportunity:{external_ref:'SYN-001',agency:'Fixture'},files:[],handoffs:[]};
  checkDraft(draft,'id');
  for (const change of [{files:[{}]},{handoffs:[{}]},{id:'other'},{portal:'other'},{opportunity:{}},{status:'submitted'}]) {
    assert.throws(() => checkDraft({...draft,...change},'id'));
  }
});
