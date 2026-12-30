// Disposable embedded PostgreSQL. No external services or real users.
const { PGlite } = require('@electric-sql/pglite');
const { uuid_ossp } = require('@electric-sql/pglite/contrib/uuid_ossp');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const db = new PGlite({extensions: {uuid_ossp}});
const read = (file) => fs.readFileSync('supabase/migrations/' + file,'utf8');
const exec = async sql => db.exec(sql);
const scalar = async sql => Object.values((await db.query(sql)).rows[0])[0];
async function main() {
  await exec(`
    create role authenticated; create role anon; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key,email text,raw_user_meta_data jsonb,created_at timestamptz default now());
    create function auth.uid() returns uuid language sql as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
    create function auth.role() returns text language sql as $$ select current_user::text $$;
    alter default privileges in schema public grant all on tables to authenticated,anon,service_role;
  `);
  for(const file of fs.readFileSync('supabase/bootstrap.list','utf8').trim().split('\n')) {
    console.log(file);
    await exec(read(file));
  }
  const [owner,admin,viewer,opp,sid,legacy] = Array.from({length:6},(_,i)=>'11111111-1111-4111-8111-11111111111'+i);
  await exec(`
    insert into auth.users(id,email) values ('${owner}','a@example.invalid'),('${admin}','b@example.invalid'),('${viewer}','c@example.invalid');
    update profiles set role='admin' where id='${admin}';
    update profiles set role='contract_officer' where id='${owner}';
    insert into opportunities(id,external_ref,source,title,agency,posted_date,due_date)
    values('${opp}','TEST','fixture','Title','Test',current_date,current_date+1);
    insert into submissions(id,opportunity_id,owner_id,title,portal,due_date)
    values('${legacy}','${opp}','${owner}','old','fixture',current_date+1);
  `);
  await exec(read(fs.readFileSync('supabase/release.list','utf8').trim()));
  const asUser = id => exec(`reset role; set test.uid='${id}'; set role authenticated;`);
  const denied = async (sql, pattern) => assert.rejects(db.query(sql),pattern);
  const count = table => scalar('select count(*)::int from '+table);
  await asUser(viewer);
  await denied("update profiles set role='admin' where id=auth.uid()",/permission denied/);
  await denied(`select assign_profile_role('${viewer}','admin')`,/insufficient_privilege|permission denied/);
  await exec("update profiles set full_name='Viewer' where id=auth.uid()");
  assert.equal(await count('submissions'),0);
  await asUser(admin);
  await exec(`select assign_profile_role('${viewer}','viewer')`);
  assert.equal(await count('activity_logs'),1);
  await asUser(owner);
  assert.equal(await count('approval_workflows'),2);
  await exec(`insert into submissions(opportunity_id,owner_id,title,portal,due_date)
   values('${opp}','${owner}','fresh','fixture',current_date+1)`);
  const id=await scalar("select id from submissions where title='fresh'");
  assert.equal(await count('approval_workflows'),4);
  assert.equal(await count('submission_tasks'),10);
  assert.equal(await count('follow_ups'),2);
  const review=(v,step)=>`select review_package('${id}',${v},'${step}',null)`;
  await denied(review(1,'finance'),/Invalid review order/);
  await denied("update submissions set approval_status='complete'",/permission denied/);
  await exec(review(1,'legal'));
  await exec(`update submissions set proposal_sections='{"cover":{"status":"generated","content":"ok"}}' where id='${id}'`);
  await denied(review(1,'finance'),/insufficient_privilege|permission denied/);
  assert.equal(await scalar(`select approval_status from submissions where id='${id}'`),'pending');
  await exec(review(2,'legal')); await exec(review(2,'finance'));
  const digest='b'.repeat(64);
  const prepare=`select (prepare_filing('${id}',2,'${digest}','${owner}')).id`;
  await denied(prepare,/permission denied/);
  await exec('reset role; set role service_role');
  const hid=await scalar(prepare);
  assert.equal(await scalar(prepare),hid);
  await asUser(owner);
  await denied(`update submissions set notes='edit' where id='${id}'`,/Frozen filing/);
  await exec(`select record_receipt('${hid}','TEST-RECEIPT')`);
  await exec('reset role; set role service_role');
  const confirm = (actor,ref)=>`select confirm_filing('${hid}','${actor}','${JSON.stringify({
    submission_ref:ref,portal:'fixture',receipt_id:'TEST-RECEIPT',metadata:{handoff_id:hid,package_sha256:digest}
  })}','test-signature')`;
  await denied(confirm(owner,'TEST'),/Independent verification/);
  await denied(confirm(admin,null),/null value/);
  assert.equal(await scalar(`select state from filing_handoffs where id='${hid}'`),'needs_review');
  assert.equal(await count('audit_logs'),0);
  await exec(confirm(admin,'TEST'));
  await denied(confirm(admin,'TEST'),/Independent verification/);
  assert.equal(await count('audit_logs'),1);
  assert.equal(await count('filing_handoffs'),1);
  assert.equal(await scalar(`select status from submissions where id='${id}'`),'submitted');
  console.log('PASS migration, roles, ownership, approvals, stale versions, duplicate preparation, independent receipt, rollback and replay');

}
main().then(()=>db.close()).catch(e=>{console.error(e.message,e.detail,e.position,e.where);process.exitCode=1;});
