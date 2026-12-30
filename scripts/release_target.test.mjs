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

import { fixtureGuard } from './release_target.mjs';

const target = stage(config);
const loginUrl = target.auth + '/auth/v1/token?grant_type=password';
const fileUrl = root + '/api/submissions/' + target.account.sid + '/files';
const user = {email:target.account.email, id:'officer'};
const profile = {success:true, data:{...user,role:'contract_officer'}};
const fixture = {id:target.account.sid, owner_id:user.id, status:'draft',portal:'fixture',
  opportunity:{external_ref:'SYN-001',agency:'Fixture'},files:[],handoffs:[]};
function start() {
  const guard = fixtureGuard(target, 'staging');
  const {revision} = target;
  assert.equal(guard.permit('POST', loginUrl), false);
  guard.ready({revision}, {environment:'staging', revision, status:'healthy', checks:{database:'connected',uploads:'current'}});
  assert.equal(guard.permit('POST', loginUrl), true);
  assert.equal(guard.permit('POST', loginUrl), false);
  return guard;
}
test('upload requires the session, server role and draft owner to agree', () => {
  for (const change of [{role:'admin'}, {role:'viewer'}, {id:'someone-else'}, {email:'other@example.com'}]) {
    const guard = start();
    assert.throws(() => guard.identify({user}, {success:true,data:{...profile.data,...change}}));
    assert.equal(guard.permit('POST', fileUrl),false);
  }
  const guard = start();
  guard.identify({user},profile);
  assert.throws(() => guard.authorize({...fixture,owner_id:'another'}));
  assert.equal(guard.permit('POST',fileUrl),false);
});
test('only one upload to the reviewed draft and one logout are permitted', () => {
  const guard = start();
  const logout = target.auth + '/auth/v1/logout?scope=global';
  guard.identify({user},profile);
  assert.equal(guard.permit('POST',fileUrl),false);
  guard.authorize(fixture);
  for (const url of [logout, fileUrl+'?other',fileUrl.replace(config.FIXTURE_ID,'other'),
    root+'/auth/v1/token', target.auth+'/auth/v1/signup',root+'/api/submissions',root+'/api/admin/ai/test']) {
    assert.equal(guard.permit('POST',url),false);
  }
  assert.equal(guard.permit('GET','https://other.example.org/'),false);
  assert.equal(guard.permit('POST',fileUrl),true);
  assert.equal(guard.permit('POST',fileUrl),false);
  guard.downloaded();
  assert.equal(guard.permit('POST',logout),true);
  assert.equal(guard.permit('POST',logout),false);
  assert.equal(guard.permit('POST',fileUrl),false);
});
