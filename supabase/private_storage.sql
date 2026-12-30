-- Supabase Storage only. Review existing objects and policies before application.
-- Applies only to the two Procura buckets. Never silently adopt a public bucket.
begin;
do $$
begin
 if exists(select from storage.buckets where id in ('submission-files','document-library') and public is not false)
 then raise exception 'Reconcile pre-existing public buckets first'; end if;
end $$;
insert into storage.buckets(id,name,public) values
 ('submission-files','submission-files',false),('document-library','document-library',false)
 on conflict(id) do nothing;
create policy procura_service_objects on storage.objects as restrictive
 for all to anon,authenticated
 using (bucket_id not in ('submission-files','document-library'))
 with check (bucket_id not in ('submission-files','document-library'));
commit;
