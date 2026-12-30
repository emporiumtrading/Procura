-- Forward migration. Apply once after the supplied bootstrap or an equivalent validated 14 schema.
begin;
create policy workspace_tasks_read on submission_tasks for select to authenticated
 using (is_admin() or exists(select from submissions s where s.id=submission_id and s.owner_id=auth.uid()));
revoke truncate, references, trigger on submissions, submission_files, approval_workflows,
 submission_tasks, submission_runs, audit_logs, profiles, document_library from public,anon,authenticated;
alter function public.get_user_role() set search_path=pg_catalog,public;
alter function public.is_admin() set search_path=pg_catalog,public;
revoke insert, update, delete on profiles from public, anon, authenticated;
grant update(full_name,department,last_active) on profiles to authenticated;
grant select on profiles to authenticated;

create function public.assign_profile_role(target uuid, desired user_role) returns void
language plpgsql security definer set search_path=pg_catalog,public as $$
begin
  if public.is_admin() is not true or target = auth.uid() or desired is null then
    raise insufficient_privilege;
  end if;
  update profiles set role=desired where id=target;
  if not found then raise no_data_found; end if;
  insert into activity_logs(user_id,action,entity_type,entity_id,details)
    values(auth.uid(),'role_change','profiles',target,jsonb_build_object('role',desired));
end $$;
revoke all on function assign_profile_role(uuid,user_role) from public,anon,authenticated;
grant execute on function assign_profile_role(uuid,user_role) to authenticated;

alter table submissions add column package_version bigint not null default 1;
alter table submission_files add column content_sha256 text;
alter table document_library add column content_sha256 text;
alter table document_library add column scan_status text not null default 'quarantined';
alter table submission_runs add column if not exists evidence_dir text;
-- Old "clean" classifications were header checks only.
update submission_files set scan_status='quarantined' where scan_status='clean' and content_sha256 is null;

create table public.filing_handoffs (
 id uuid primary key default gen_random_uuid(),
 submission_id uuid not null references submissions(id),
 package_version bigint not null,
 package_sha256 text not null check(package_sha256 ~ '^[a-f0-9]{64}$'),
 prepared_by uuid not null references profiles(id),
 prepared_at timestamptz not null default now(),
 state text not null default 'prepared' check(state in ('prepared','needs_review','confirmed')),
 receipt text check(length(btrim(receipt)) between 3 and 200),
 reported_by uuid references profiles(id),
 verified_by uuid references profiles(id),
 verified_at timestamptz,
 unique(submission_id,package_version)
);
alter table filing_handoffs enable row level security;
revoke all on filing_handoffs from public,anon,authenticated;
grant select on filing_handoffs to authenticated;
grant select,insert,update on filing_handoffs to service_role;
create policy handoff_read on filing_handoffs for select to authenticated
 using (is_admin() or exists(select 1 from submissions s where s.id=submission_id and s.owner_id=auth.uid()));
revoke insert,update,delete on submission_runs,approval_workflows,audit_logs,submission_files
 from public,anon,authenticated;
revoke insert,update,delete on submissions from public,anon,authenticated;
grant insert(opportunity_id,owner_id,title,portal,due_date,notes), update(proposal_sections,notes,due_date,estimated_value) on submissions to authenticated;
grant select on submissions,submission_files,approval_workflows,submission_tasks to authenticated;
create policy officer_writes on submissions as restrictive for insert to authenticated
 with check(owner_id=auth.uid() and get_user_role() in ('admin','contract_officer'));
create policy officer_edits on submissions as restrictive for update to authenticated
 using(get_user_role() in ('admin','contract_officer'));

create function public.seed_workspace(s submissions) returns void
language plpgsql security definer set search_path=pg_catalog,public as $$
begin
 insert into submission_tasks(submission_id,title,subtitle,locked,created_at)
 select s.id,v.title,v.subtitle,v.seq>2,now()+v.seq*interval '1 microsecond'
 from (values (1,'Complete Checklist','Review all fields'),(2,'Upload Documents','Attach final files'),
  (3,'Legal Review','Obtain legal approval'),(4,'Finance Review','Obtain finance approval'),
  (5,'Final Review','Check the entire package')) v(seq,title,subtitle)
 where not exists(select 1 from submission_tasks t where t.submission_id=s.id and t.title=v.title);
 insert into approval_workflows(submission_id,step_name,step_order,approver_role)
 select s.id,v.step,v.n,'contract_officer' from (values ('legal',1),('finance',2)) v(step,n)
 where not exists(select 1 from approval_workflows w where w.submission_id=s.id and w.step_name=v.step);
 insert into follow_ups(submission_id,opportunity_id,next_check_at,assigned_to)
 select s.id,s.opportunity_id,now()+interval '1 day',s.owner_id
 where not exists(select 1 from follow_ups f where f.submission_id=s.id);
end $$;
revoke all on function seed_workspace(submissions) from public,anon,authenticated;
create function public.init_workspace() returns trigger language plpgsql security definer
set search_path=pg_catalog,public as $$
begin perform seed_workspace(new); return new; end $$;
revoke all on function init_workspace() from public,anon,authenticated;
create trigger workspace_insert after insert on submissions for each row execute function init_workspace();
-- Serialize retries for the same opportunity in both application entry points.
-- A completed or ambiguous historical pursuit must be reconciled before reuse.
create function public.open_workspace(item jsonb) returns uuid
language plpgsql security invoker set search_path=pg_catalog,public as $$
declare oid_arg uuid:=(item->>'opportunity_id')::uuid;
 actor uuid:=(item->>'owner_id')::uuid;
 existing uuid; previous text;
begin
 if current_user <> 'service_role' and
    (actor is distinct from auth.uid() or coalesce(get_user_role()::text,'') not in ('admin','contract_officer'))
 then raise insufficient_privilege; end if;
 if not exists(select from profiles where id=actor and role in ('admin','contract_officer'))
 then raise insufficient_privilege; end if;
 perform pg_advisory_xact_lock(hashtextextended(oid_arg::text,0));
 select id,status::text into existing,previous from submissions
 where owner_id=actor and opportunity_id=oid_arg order by created_at desc,id limit 1;
 if existing is not null then
   if previous <> 'draft' or exists(select from filing_handoffs where submission_id=existing)
   then raise exception 'Reconcile prior pursuit'; end if;
   return existing;
 end if;
 insert into submissions(opportunity_id,owner_id,title,portal,due_date,notes)
 values(oid_arg,actor,item->>'title',item->>'portal',(item->>'due_date')::date,item->>'notes')
 returning id into existing;
 return existing;
end $$;
revoke all on function open_workspace(jsonb) from public,anon,authenticated;
grant execute on function open_workspace(jsonb) to authenticated,service_role;

-- Do not infer approvals on old records. Leave ambiguous histories for reconciliation.
select seed_workspace(s) from submissions s where status='draft' and approval_status='pending'
 and owner_id is not null and not exists(select from approval_workflows w where w.submission_id=s.id and w.status<>'pending');
create function public.invalidate_reviews() returns trigger language plpgsql security definer
 set search_path=pg_catalog,public as $$
begin
 if new.package_version<>old.package_version or
  (new.proposal_sections,new.notes,new.due_date,new.portal,new.title,new.estimated_value)
  is distinct from (old.proposal_sections,old.notes,old.due_date,old.portal,old.title,old.estimated_value) then
   if old.status='submitted' or exists(select from filing_handoffs where submission_id=old.id) then
    raise exception 'Frozen filing. Reconcile first'; end if;
   new.package_version:=old.package_version+1;
   new.approval_status:='pending'; new.status:='draft';
   update approval_workflows set status='pending',approved_at=null,approver_id=null,notes=null,rejected_at=null
     where submission_id=old.id;
   update submission_tasks set completed=false,completed_at=null,completed_by=null,locked=true
    where submission_id=old.id and title in ('Legal Review','Finance Review','Final Review');
 end if;
 return new;
end $$;
revoke all on function invalidate_reviews() from public,anon,authenticated;
create trigger package_changed before update on submissions for each row execute function invalidate_reviews();
create function public.file_version() returns trigger language plpgsql security definer
 set search_path=pg_catalog,public as $$
begin
 if tg_op='UPDATE' and new.submission_id is distinct from old.submission_id then raise exception 'Immutable file owner'; end if;
 update submissions set package_version=package_version+1 where id=coalesce(new.submission_id,old.submission_id);
 return null;
end $$;
revoke all on function file_version() from public,anon,authenticated;
create trigger file_changed after insert or update or delete on submission_files for each row execute function file_version();

-- Service verifies scan results. Library policy remains single-organization.
revoke insert,update on document_library from public, anon, authenticated;
grant update(name,description,category,tags,usage_count,last_used_at) on document_library to authenticated;
grant select on document_library,submission_document_links to authenticated;
create policy restrict_document_link_owner on submission_document_links as restrictive
 for all to authenticated using (is_admin() or exists (
 select from submissions s where s.id=submission_id and s.owner_id=auth.uid()))
 with check (is_admin() or exists (
 select from submissions s where s.id=submission_id and s.owner_id=auth.uid()));
create trigger linked_file_changed after insert or update or delete on submission_document_links
 for each row execute function file_version();

-- Version changes and previous-version retirement succeed or roll back together.
create function public.add_library_version(previous uuid, actor uuid, item jsonb)
returns document_library language plpgsql security definer set search_path=pg_catalog,public as $$
declare old_record document_library; result document_library;
begin
 select * into strict old_record from document_library where id=previous and is_latest for update;
 if not exists(select from profiles where id=actor and (role='admin' or
     (role='contract_officer' and old_record.uploaded_by=actor))) then raise insufficient_privilege; end if;
 update document_library set is_latest=false where id=previous;
 insert into document_library(name,description,category,tags,file_name,file_size,file_type,storage_path,
  content_sha256,scan_status,version,parent_id,is_latest,uploaded_by)
 values(old_record.name,old_record.description,old_record.category,old_record.tags,item->>'file_name',
  (item->>'file_size')::bigint,item->>'file_type',item->>'storage_path',item->>'content_sha256',
  'clean',old_record.version+1,coalesce(old_record.parent_id,previous),true,actor) returning * into result;
 return result;
end $$;
revoke all on function add_library_version(uuid,uuid,jsonb) from public,anon,authenticated;
grant execute on function add_library_version(uuid,uuid,jsonb) to service_role;

create function public.review_package(sid uuid, version_seen bigint, decision text, comment_text text)
returns void language plpgsql security definer set search_path=pg_catalog,public as $$
declare s submissions;
begin
 select * into strict s from submissions where id=sid for update;
 if not (is_admin() or (get_user_role()='contract_officer' and s.owner_id=auth.uid())) is true
 or s.package_version is distinct from version_seen or s.status in ('rejected','submitted')
 or exists(select from filing_handoffs where submission_id=sid) then raise insufficient_privilege; end if;
 if decision='reject' then
  update submissions set status='rejected',approval_status='rejected' where id=sid;
  update approval_workflows set status='rejected',rejected_at=now(),notes=comment_text,approver_id=auth.uid()
   where submission_id=sid and status='pending';
 elsif (decision='legal' and s.approval_status='pending') or
       (decision='finance' and s.approval_status='legal_approved') then
  update approval_workflows set status='approved',approved_at=now(),approver_id=auth.uid(),notes=comment_text
   where submission_id=sid and step_name=decision and status='pending';
  if not found then raise exception 'Workflow requires reconciliation'; end if;
  update submissions set approval_status=case when decision='legal' then 'legal_approved'::approval_status
    else 'complete'::approval_status end where id=sid;
 else raise exception 'Invalid review order'; end if;
end $$;
revoke all on function review_package(uuid,bigint,text,text) from public,anon,authenticated;
grant execute on function review_package(uuid,bigint,text,text) to authenticated;

create function public.prepare_filing(sid uuid, version_seen bigint, digest text, actor uuid) returns filing_handoffs
language plpgsql security definer set search_path=pg_catalog,public as $$
declare s submissions; h filing_handoffs;
begin
 select * into strict s from submissions where id=sid for update;
 if not exists(select from profiles where id=actor and (role='admin' or (role='contract_officer' and s.owner_id=actor)))
 or s.package_version is distinct from version_seen or s.status in ('rejected','submitted')
 or s.approval_status is distinct from 'complete'
 or (select count(distinct step_name) from approval_workflows where submission_id=sid and status='approved'
 and step_name in ('legal','finance'))<>2 or exists(select from submission_runs where submission_id=sid)
 then raise exception 'Review the package and historical runs first'; end if;
 insert into filing_handoffs(submission_id,package_version,package_sha256,prepared_by)
 values(sid,version_seen,digest,actor) on conflict(submission_id,package_version) do nothing;
 select * into strict h from filing_handoffs where submission_id=sid and package_version=version_seen;
 if h.package_sha256<>digest then raise exception 'Package mismatch'; end if;
 return h;
end $$;
revoke all on function prepare_filing(uuid,bigint,text,uuid) from public,anon,authenticated;
-- Only the backend may attest a package digest. The service function below rechecks the actor.
grant execute on function prepare_filing(uuid,bigint,text,uuid) to service_role;
create function public.record_receipt(hid uuid, reference_text text) returns void
language plpgsql security definer set search_path=pg_catalog,public as $$
begin
 update filing_handoffs set state='needs_review',receipt=btrim(reference_text),reported_by=auth.uid()
 where id=hid and state='prepared' and reference_text is not null and prepared_by=auth.uid()
 and get_user_role() in ('contract_officer','admin');
 if not found then raise exception 'Receipt must be reported by preparer once'; end if;
end $$;
revoke all on function record_receipt(uuid,text) from public,anon,authenticated;
grant execute on function record_receipt(uuid,text) to authenticated;

create function public.confirm_filing(hid uuid, actor uuid, event jsonb, signature text) returns void
language plpgsql security definer set search_path=pg_catalog,public as $$
declare h filing_handoffs; s submissions;
begin
 select * into strict h from filing_handoffs where id=hid for update;
 select * into strict s from submissions where id=h.submission_id for update;
 if h.state<>'needs_review' or h.reported_by is null or actor=h.reported_by or
 not exists(select from profiles where id=actor and role='admin') or
 h.package_version<>s.package_version or s.approval_status is distinct from 'complete' or
 s.id::text is distinct from event->>'submission_id' or actor::text is distinct from event->>'created_by' or
 (select external_ref from opportunities where id=s.opportunity_id) is distinct from event->>'submission_ref' or
 h.receipt is distinct from event->>'receipt_id' or s.portal is distinct from event->>'portal' or
 h.package_sha256 is distinct from event#>>'{metadata,package_sha256}' or
 h.id::text is distinct from event#>>'{metadata,handoff_id}' then raise exception 'Independent verification required'; end if;
 update filing_handoffs set state='confirmed',verified_by=actor,verified_at=now() where id=hid;
 update submissions set status='submitted' where id=s.id;
 insert into audit_logs(submission_id,submission_ref,portal,action,status,receipt_id,metadata,created_by,confirmation_hash)
 values(s.id,event->>'submission_ref',s.portal,'MANUAL_RECEIPT','CONFIRMED',h.receipt,event->'metadata',actor,signature);
 update follow_ups set portal_status='submitted',next_check_at=now()+interval '1 day' where submission_id=s.id;
end $$;
revoke all on function confirm_filing(uuid,uuid,jsonb,text) from public,anon,authenticated;
grant execute on function confirm_filing(uuid,uuid,jsonb,text) to service_role;
commit;
