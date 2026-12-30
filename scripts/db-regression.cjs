// Disposable embedded PostgreSQL. No external services or real users.
const { PGlite } = require('@electric-sql/pglite');
const { uuid_ossp } = require('@electric-sql/pglite/contrib/uuid_ossp');
const {execFileSync} = require('node:child_process');
const fixture = payload => execFileSync(process.env.PYTHON || 'python3',['scripts/filing_fixture.py'],{
  input:JSON.stringify(payload),encoding:'utf8'
}).trim();
const fs = require('node:fs');
const assert = require('node:assert/strict');
const db = new PGlite({extensions: {uuid_ossp}});
const read = (file) => fs.readFileSync('supabase/migrations/' + file,'utf8');
const exec = async sql => db.exec(sql);
const scalar = async sql => Object.values((await db.query(sql)).rows[0])[0];
// Keep exceptional metadata in its own database. The regular migration
// rehearsal must still enforce all schema constraints on the filing fixture.
async function inventoryChecks() {
  const sandbox = new PGlite();
  try {
    await sandbox.exec(`
create table submissions(id int, created_at timestamptz, status text);
create table filing_handoffs(submission_id int);
create table submission_runs(submission_id int);
create table submission_files(submission_id int,storage_path text,scan_status text,content_sha256 text,created_at timestamptz);
create table document_library(id int,storage_path text,scan_status text,content_sha256 text,created_at timestamptz,archived_at timestamptz,is_latest bool);
create table submission_document_links(document_id int,submission_id int);
create schema storage;
create table storage.objects(bucket_id text,name text,created_at timestamptz);
insert into submissions values (1,now(),'draft'),(2,now()-interval '8 days','draft'),(3,null,'draft'),(4,now()-interval '7 days','draft'),(5,now(),'draft'),(6,now(),'submitted'),(7,now(),'approved');
insert into filing_handoffs values (4);
insert into submission_runs values (5);
insert into submission_files values (1,'submission-files/missing','clean',repeat('a',64),now()),(1,'submission-files/badhash','clean','abc',now()),(6,'submission-files/held',null,null,now()),(2,'submission-files/ok','clean',repeat('e',64),now()-interval '8 days'),(2,'submission-files/nodate','clean',repeat('e',64),null);
insert into document_library values(10,'document-library/history','clean',repeat('f',64),now()-interval '10 days',now(),false);
insert into submission_document_links values(10,5);
insert into storage.objects values('unrelated','private',now()),('submission-files','held',now()),('submission-files','ok',now()),('submission-files','badhash',now()),('submission-files','nodate',now()),('document-library','history',now()),('submission-files','new',now()),('submission-files','old',now()-interval '25 hours');
`);
    await sandbox.exec('begin read only');
    const inventory = async name => (await sandbox.query(
      fs.readFileSync('supabase/' + name + '_inventory.sql','utf8')
    )).rows;
    const drafts = await inventory('draft');
    assert.deepEqual(drafts.map(r => [r.id,r.review_due,r.disposition]), [
      [3,true,'reconcile-first'], [2,true,'review-only'], [4,true,'preserve-filing'],
      [1,false,'review-only'], [5,false,'preserve-filing']
    ]);
    const files = await inventory('storage');
    assert.equal(files.length,8);
    assert.deepEqual(Object.fromEntries(files.map(r => [
      r.storage_path.split('/')[1], [r.state,r.review_due,r.disposition]
    ])), {
      missing: ['missing',true,'reconcile-first'],
      badhash: ['quarantined',true,'reconcile-first'],
      held: ['quarantined',true,'preserve-filing'],
      ok: ['linked',true,'review-only'],
      nodate: ['linked',true,'reconcile-first'],
      history: ['linked',true,'preserve-filing'],
      new: ['unreferenced',false,'reconcile-first'],
      old: ['unreferenced',true,'reconcile-first']
    });
    await sandbox.exec('rollback');
    console.log('PASS inventory exceptions, draft dates, unresolved copies and filing holds');
  } finally {
    await sandbox.close();
  }
}

async function main() {
  await inventoryChecks();
  await exec(`
    create role authenticated; create role anon; create role service_role bypassrls;
    create schema auth;
    create table auth.users(id uuid primary key,email text,raw_user_meta_data jsonb,created_at timestamptz default now());
    create function auth.uid() returns uuid language sql as $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
    create function auth.role() returns text language sql as $$ select current_user::text $$;
    alter default privileges in schema public grant execute on functions to authenticated,anon,service_role;
    alter default privileges in schema public grant all on tables to authenticated,anon,service_role;
  `);
  for(const file of fs.readFileSync('supabase/bootstrap.list','utf8').trim().split('\n')) {
    console.log(file);
    await exec(read(file));
  }
  const [owner,admin,viewer,opp,,legacy] = Array.from({length:6},(_,i)=>'11111111-1111-4111-8111-11111111111'+i);
  await exec(`
    insert into auth.users(id,email) values ('${owner}','a@example.invalid'),('${admin}','b@example.invalid'),('${viewer}','c@example.invalid');
    update profiles set role='admin' where id='${admin}';
    update profiles set role='contract_officer' where id='${owner}';
    insert into opportunities(id,external_ref,source,title,agency,posted_date,due_date)
    values('${opp}','TEST','fixture','Title','Test',current_date,current_date+1);
    insert into submissions(id,opportunity_id,owner_id,title,portal,due_date)
    values('${legacy}','${opp}','${admin}','old','fixture',current_date+1);
  `);
  // Fork the pre-upgrade database so the original fresh-workspace tests stay independent.
  const prior = await db.dumpDataDir('gzip');
  const history = await PGlite.create({loadDataDir:prior, extensions:{uuid_ossp}});
  try {
    await history.exec(`
      insert into approval_workflows(submission_id,step_name,step_order,status,approver_id,notes)
        values('${legacy}','legal',1,'approved','${owner}','preserve legacy review');
      insert into submission_files(submission_id,file_name,file_size,storage_path,scan_status,uploaded_by)
        values('${legacy}','old.txt',12,'submission-files/old.txt','clean','${admin}');
      insert into audit_logs(submission_id,submission_ref,portal,action,status,receipt_id,confirmation_hash,created_by)
        values('${legacy}','SYN-HISTORY','fixture','legacy','UNKNOWN','OLD-1','legacy-marker','${admin}');
    `);
    const rows = async table => (await history.query('select * from '+table+' order by id')).rows;
    const oldReview = await rows('approval_workflows');
    const oldAudit = await rows('audit_logs');
    for (const file of fs.readFileSync('supabase/release.list','utf8').trim().split('\n')) {
      await history.exec(read(file));
    }
    assert.deepEqual(await rows('approval_workflows'),oldReview);
    assert.deepEqual(await rows('audit_logs'),oldAudit);
    assert.equal((await rows('filing_handoffs')).length,0);
    assert.equal((await rows('submissions'))[0].approval_status,'pending');
    const files=await rows('submission_files');
    assert.equal(files.length,1);
    assert.equal(files[0].storage_path,'submission-files/old.txt');
    assert.equal(files[0].scan_status,'quarantined');
    assert.equal(files[0].content_sha256,null);
    console.log('PASS historical upgrade preserved ambiguous approval and audit evidence, quarantined old file, no invented handoff');
  } finally {
    await history.close();
  }
  for (const file of fs.readFileSync('supabase/release.list','utf8').trim().split('\n')) {
    await exec(read(file));
  }
  await exec(`create schema storage;
    create table storage.buckets(id text primary key,name text,public boolean);
    create table storage.objects(bucket_id text,name text);
    grant usage on schema storage to anon,authenticated,service_role;
    grant all on storage.objects to anon,authenticated,service_role;
    alter table storage.objects enable row level security;
    create policy fixture_broad_access on storage.objects using(true) with check(true);`);
  await exec(fs.readFileSync('supabase/private_storage.sql','utf8'));
  await exec("set role service_role; insert into storage.objects values('submission-files','demo'); reset role;");
  for(const role of ['anon','authenticated']) {
    for(const signature of ['prepare_filing(uuid,bigint,text,uuid)','confirm_filing(uuid,uuid,jsonb,text)',
                            'add_library_version(uuid,uuid,jsonb)','seed_workspace(submissions)']) {
      assert.equal(await scalar(`select has_function_privilege('${role}','${signature}','EXECUTE')`),false);
    }
  }
  const asUser = id => exec(`reset role; set test.uid='${id}'; set role authenticated;`);
  const denied = async (sql, pattern) => assert.rejects(db.query(sql),pattern);
  const count = table => scalar('select count(*)::int from '+table);
  await asUser(viewer);
  assert.equal(await count('storage.objects'),0);
  await denied("insert into storage.objects values('document-library','demo')",/row-level security/);
  await denied("update profiles set role='admin' where id=auth.uid()",/insufficient_privilege|permission denied/);
  await denied(`select assign_profile_role('${viewer}','admin')`,/insufficient_privilege|permission denied/);
  await exec("update profiles set full_name='Viewer' where id=auth.uid()");
  assert.equal(await count('submissions'),0);
  await exec("reset role; insert into system_settings(key,value) values ('api_key.SAMPLE','null');");
  await asUser(admin);
  assert.equal(await scalar("select count(*)::int from system_settings where key='api_key.SAMPLE'"),0);
  await denied("insert into system_settings(key,value) values('api_key.OTHER','null')",/row-level security/);
  await denied("insert into system_settings(key,value) values('llm_unregistered','null')",/row-level security/);
  await exec("delete from system_settings where key in ('api_key.SAMPLE','llm_provider')");
  await exec("reset role");
  assert.equal(await scalar("select count(*)::int from system_settings where key in ('api_key.SAMPLE','llm_provider')"),2);
  console.log('PASS credential rows restricted to server and model settings protected from generic writes');
  await asUser(admin);
  await exec(`select assign_profile_role('${viewer}','viewer')`);
  assert.equal(await count('activity_logs'),1);
  assert.equal(await count('approval_workflows'),2);
  const open = actor => `select open_workspace('${JSON.stringify({
    opportunity_id:opp,owner_id:actor,title:'fresh',portal:'fixture',due_date:'2027-01-01'
  })}')`;
  await asUser(viewer);
  await denied(open(owner),/insufficient_privilege|permission denied/);
  await asUser(owner);
  const id = await scalar(open(owner));
  assert.equal(await scalar(open(owner)),id);
  await exec("reset role; set role service_role");
  assert.equal(await scalar(open(owner)),id);
  assert.equal(await count('approval_workflows'),4);
  assert.equal(await count('submission_tasks'),10);
  assert.equal(await count('follow_ups'),2);
  assert.equal(await scalar(`select assigned_to from follow_ups where submission_id='${id}'`),owner);
  await asUser(owner);
  const review=(v,step)=>`select review_package('${id}',${v},'${step}',null)`;
  await denied(review(1,'finance'),/Invalid review order/);
  await denied("update submissions set approval_status='complete'",/insufficient_privilege|permission denied/);
  await exec(review(1,'legal'));
  await exec(`update submissions set proposal_sections='{"cover":{"status":"generated","content":"ok"}}' where id='${id}'`);
  await denied(review(1,'finance'),/insufficient_privilege|permission denied/);
  assert.equal(await scalar(`select approval_status from submissions where id='${id}'`),'pending');
  await exec(review(2,'legal')); await exec(review(2,'finance'));
  await exec('reset role; set role service_role');
  const addFile = `insert into submission_files(submission_id,file_name,file_size,storage_path,
    scan_status,content_sha256,uploaded_by) values('${id}','fixture.txt',6,
    'submission-files/${id}/${'b'.repeat(32)}','clean','af2bdbe1aa9b6ec1e2ade1d694f41fc71a831d0268e9891562113d8a62add1bf','${owner}')`;
  await exec(addFile);
  await asUser(owner);
  await denied(review(2,'finance'),/insufficient_privilege|permission denied/);
  await exec(review(3,'legal')); await exec(review(3,'finance'));
  const workspace = `select to_jsonb(s) || jsonb_build_object('opportunity',jsonb_build_object('external_ref',o.external_ref),
    'files',(select jsonb_agg(f) from submission_files f where f.submission_id=s.id))
    from submissions s join opportunities o on s.opportunity_id=o.id where s.id='${id}'`;
  const row=await scalar(workspace);
  const digest=fixture({row});

  const prepare=`select (prepare_filing('${id}',3,'${digest}','${owner}')).id`;
  await denied(prepare,/insufficient_privilege|permission denied/);
  await exec('reset role; set role service_role');
  const [hid,concurrent]=await Promise.all([scalar(prepare),scalar(prepare)]);
  assert.equal(concurrent,hid);
  await denied(addFile,/Frozen filing/);
  assert.equal(await scalar(prepare),hid);
  await asUser(owner);
  await denied(`update submissions set notes='edit' where id='${id}'`,/Frozen filing/);
  await exec(`select record_receipt('${hid}','TEST-RECEIPT')`);
  await exec('reset role; set role service_role');
  const handoff=await scalar(`select to_jsonb(h) from filing_handoffs h where id='${hid}'`);
  const {event,signature}=JSON.parse(fixture({row,handoff,reviewer:admin}));
  const confirm=(actor,key)=>`select confirm_filing('${hid}','${actor}','${JSON.stringify(event)}',${key})`;
  await denied(confirm(owner,"'invalid'"),/Independent verification/);
  await denied(confirm(admin,'null'),/null value/);
  assert.equal(await scalar(`select state from filing_handoffs where id='${hid}'`),'needs_review');
  assert.equal(await count('audit_logs'),0);
  await exec(confirm(admin,`'${signature}'`));
  await denied(confirm(admin,`'${signature}'`),/Independent verification/);
  assert.equal(await count('audit_logs'),1);
  assert.equal(await count('filing_handoffs'),1);
  assert.equal(await scalar(`select status from submissions where id='${id}'`),'submitted');
  await exec('reset role');
  const doc=await scalar(`insert into document_library(name,file_name,storage_path,uploaded_by,scan_status)
    values('Private source','doc.txt','document-library/fixture','${admin}','clean') returning id`);
  const archive=`select archive_library_version('${doc}')`;
  await asUser(viewer);
  assert.equal(await scalar(archive),false);
  await asUser(owner);
  assert.equal(await scalar(archive),false);
  await exec(`update document_library set name='unapproved' where id='${doc}'`);
  assert.equal(await scalar(`select name from document_library where id='${doc}'`),'Private source');
  await denied(`delete from document_library where id='${doc}'`,/permission denied/);
  await asUser(admin);
  assert.equal(await scalar(archive),true);
  assert.equal(await scalar(archive),false);
  assert.equal(await scalar(`select archived_by from document_library where id='${doc}'`),admin);
  await exec('reset role');
  assert.equal(await scalar("select count(*)::int from activity_logs where action='archive'"),1);
  console.log('PASS archive ownership, repeat request, restricted metadata and one retained event');
  await exec('set role service_role');
  for (const table of ['submission_files','document_library']) {
    await denied(`delete from ${table}`, /permission denied/);
    assert.equal(await scalar(`select has_table_privilege(current_user,'${table}','TRUNCATE')`),false);
    await denied(`update ${table} set storage_path='changed'`, /new file version/);
    await denied(`update ${table} set content_sha256=repeat('a',64)`, /new file version/);
  }
  await denied('update document_library set archived_at=null,is_latest=true', /version history/);
  await exec('reset role');
  await denied('delete from document_library', /Preserve file record/);
  assert.equal(await count('document_library'),1);
  assert.equal(await count('submission_files'),1);
  console.log('PASS retained versions reject service deletion, history changes and storage reassignment');
  const snapshot=await db.dumpDataDir('gzip');
  const started=Date.now();
  const restored=await PGlite.create({loadDataDir:snapshot,extensions:{uuid_ossp}});
  const saved=(await restored.query('select * from audit_logs')).rows;
  assert.equal(saved.length,1);
  assert.equal(fixture({saved:saved[0]}),'verified');
  const recovered=(await restored.query(workspace)).rows[0];
  const restoredRow=Object.values(recovered)[0];
  assert.equal(restoredRow.status,'submitted');
  assert.equal(fixture({row:{...restoredRow,status:'draft'}}),digest);
  assert.equal((await restored.query('select state from filing_handoffs')).rows[0].state,'confirmed');
  await restored.close();
  console.log('Restored embedded PostgreSQL and rechecked one signed receipt and fixture bytes in ms',Date.now()-started);
  console.log('PASS migration, roles, ownership, approvals, stale versions, duplicate preparation, independent receipt, rollback and replay');

}
main().then(()=>db.close()).catch(e=>{console.error(e.message,e.detail,e.position,e.where);process.exitCode=1;});
