-- Run read-only with an authorized inventory role that can see the two buckets and all metadata.
-- The 24-hour creation check flags unlinked objects for reconciliation. It cannot
-- establish orphan status or start the retention period after reconciliation.
-- The dates trigger human review only. Never delete a disputed record or an original signed input.
with records as (
  select f.storage_path, f.scan_status, f.content_sha256, f.created_at,
    exists(select from public.filing_handoffs h where h.submission_id=f.submission_id)
      or exists(select from public.submission_runs r where r.submission_id=f.submission_id)
      or exists(select from public.submissions s where s.id=f.submission_id and s.status='submitted')
      as filing_hold, 'attachment' as version_state
  from public.submission_files f
  union all
  select d.storage_path, d.scan_status, d.content_sha256, d.created_at,
    exists(select from public.submission_document_links l
      join public.submissions s on s.id=l.submission_id
      where l.document_id=d.id and (s.status='submitted'
        or exists(select from public.filing_handoffs h where h.submission_id=l.submission_id)
        or exists(select from public.submission_runs r where r.submission_id=l.submission_id))),
    case when d.archived_at is not null then 'archived'
         when d.is_latest then 'active' else 'superseded' end
  from public.document_library d
), objects as (
  select bucket_id || '/' || name as storage_path, created_at from storage.objects
  where bucket_id in ('submission-files', 'document-library')
), inventory as (
  select coalesce(r.storage_path, o.storage_path) as storage_path,
    case
      when r.storage_path is null then 'unreferenced'
      when o.storage_path is null then 'missing'
      when r.scan_status is distinct from 'clean' or
           coalesce(r.content_sha256,'') !~ '^[0-9a-f]{64}$' then 'quarantined'
      else 'linked'
    end as state, r.filing_hold, r.version_state,
    case when r.storage_path is null then o.created_at + interval '24 hours'
         when o.storage_path is null or r.scan_status is distinct from 'clean'
           or coalesce(r.content_sha256,'') !~ '^[0-9a-f]{64}$' then now()
         else r.created_at + interval '7 days' end as review_at
  from records r full join objects o using (storage_path)
)
select state, storage_path, review_at, coalesce(review_at <= now(),true) as review_due,
    coalesce(version_state, 'unreferenced') as version_state,
    case when filing_hold then 'preserve-filing'
         when state <> 'linked' or review_at is null then 'reconcile-first'
         else 'review-only' end as disposition
from inventory order by state, storage_path;
