-- Managed secrets are accessed through the API only. Model settings require validated writes.
begin;
create policy server_only_credentials on public.system_settings as restrictive
  for all to anon, authenticated
  using (left(key,8) <> 'api_key.') with check (left(key,8) <> 'api_key.');
create policy model_insert_via_api on public.system_settings as restrictive
  for insert to anon, authenticated with check (left(key,4) <> 'llm_');
create policy model_update_via_api on public.system_settings as restrictive
  for update to anon, authenticated
  using (left(key,4) <> 'llm_') with check (left(key,4) <> 'llm_');
create policy model_delete_via_api on public.system_settings as restrictive
  for delete to anon, authenticated using (left(key,4) <> 'llm_');
revoke truncate, references, trigger on public.system_settings from public, anon, authenticated;
commit;
