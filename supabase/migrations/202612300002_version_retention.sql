-- Preserve the chain from application records to scanned bytes. No object deletion
-- or expiry schedule is authorized by this migration. Archive remains available.
begin;
revoke delete, truncate on public.document_library, public.submission_files
  from public, anon, authenticated, service_role;

create function public.preserve_file_record() returns trigger
language plpgsql set search_path=pg_catalog as $$
begin
  if tg_op='DELETE' then
    raise exception 'Preserve file record pending retention review';
  end if;
  if (new.id, new.storage_path, new.content_sha256, new.file_size, new.file_name,
      new.uploaded_by, new.created_at) is distinct from
     (old.id, old.storage_path, old.content_sha256, old.file_size, old.file_name,
      old.uploaded_by, old.created_at) then
    raise exception 'Create a new file version instead of rewriting evidence';
  end if;
  if tg_table_name='document_library' then
    if (old.archived_at is not null and
        (new.archived_at,new.archived_by) is distinct from (old.archived_at,old.archived_by))
       or (old.is_latest is false and new.is_latest is true)
       or (new.parent_id,new.version) is distinct from (old.parent_id,old.version) then
      raise exception 'Preserve library version history';
    end if;
  end if;
  return new;
end $$;
revoke all on function public.preserve_file_record() from public, anon, authenticated, service_role;
create trigger preserve_attachment before update or delete on public.submission_files
  for each row execute function public.preserve_file_record();
create trigger preserve_library before update or delete on public.document_library
  for each row execute function public.preserve_file_record();
commit;
