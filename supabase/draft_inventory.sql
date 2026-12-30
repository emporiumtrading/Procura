-- Run read-only in an isolated synthetic project with full metadata visibility.
-- Cover drafts without uploads too. A review date is never deletion authority.
with drafts as (
  select s.id, s.created_at + interval '7 days' as review_at,
    exists(select from public.filing_handoffs h where h.submission_id=s.id)
    or exists(select from public.submission_runs r where r.submission_id=s.id)
      as filing_hold
  from public.submissions s
  where s.status='draft'
)
select id, review_at, coalesce(review_at <= now(), true) as review_due,
  case when filing_hold then 'preserve-filing'
       when review_at is null then 'reconcile-first'
       else 'review-only' end as disposition
from drafts order by review_at nulls first, id;
