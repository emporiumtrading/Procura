-- Retire the active version without removing bytes, history or prior package links.
begin;
alter table public.document_library add column archived_at timestamptz,
  add column archived_by uuid references public.profiles(id);
revoke delete on public.document_library from public, anon, authenticated;
revoke update on public.submission_document_links from public, anon, authenticated;

create policy library_owner_update on public.document_library as restrictive
  for update to authenticated
  using (public.is_admin() or uploaded_by=auth.uid())
  with check (public.is_admin() or uploaded_by=auth.uid());

create policy link_active_library_version on public.submission_document_links as restrictive
  for insert to authenticated with check (
    exists (select from public.document_library d
      where d.id=document_id and d.is_latest and d.archived_at is null and d.scan_status='clean'
        and (public.is_admin() or d.uploaded_by=auth.uid()))
    and linked_by=auth.uid()
  );

create function public.archive_library_version(target uuid) returns boolean
 language plpgsql security definer set search_path=pg_catalog,public as $$
begin
  update public.document_library
    set is_latest=false,archived_at=now(),archived_by=auth.uid()
    where id=target and is_latest and archived_at is null and
      (public.is_admin() or (public.get_user_role()='contract_officer' and uploaded_by=auth.uid()));
  if not found then return false; end if;
  insert into public.activity_logs(user_id,action,entity_type,entity_id,details)
    values(auth.uid(),'archive','document_library',target,'{}'::jsonb);
  return true;
end $$;
revoke all on function public.archive_library_version(uuid) from public, anon, authenticated;
grant execute on function public.archive_library_version(uuid) to authenticated;
commit;
