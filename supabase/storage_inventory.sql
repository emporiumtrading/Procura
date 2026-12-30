-- Run read-only with an authorized inventory role that can see the two buckets and all metadata.
-- The dates trigger human review only. Never delete a disputed record or an original signed input.
with records as (
  select storage_path, scan_status, content_sha256, created_at from public.submission_files
  union all
  select storage_path, scan_status, content_sha256, created_at from public.document_library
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
    end as state,
    case when r.storage_path is null then o.created_at + interval '24 hours'
         when o.storage_path is null or r.scan_status is distinct from 'clean'
           or coalesce(r.content_sha256,'') !~ '^[0-9a-f]{64}$' then now()
         else r.created_at + interval '7 days' end as review_at
  from records r full join objects o using (storage_path)
)
select state, storage_path, review_at, coalesce(review_at <= now(),true) as review_due
from inventory order by state, storage_path;
