"""Restore only the pending synthetic fixture in an isolated CI database."""
import hashlib
import json
import os
import subprocess
import time
from uuid import UUID
from scripts.ci_backup import seal, check_copy

from backend.automation.submission_engine import build_package, receipt_event
from backend.security.audit import verify_audit_log

DB = "procura_receipt_recovery"
CONTAINER = ["docker", "exec", "-i", "supabase_db_procura_ci"]
OBJECTS = """
select storage_path, file_size, content_sha256 from submission_files
union all
select storage_path, file_size, content_sha256 from document_library
order by storage_path
"""


def require_lab():
    if (os.getenv("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.getenv("GITHUB_ACTIONS") != "true"
            or os.getenv("SUPABASE_URL") != "http://127.0.0.1:54321"):
        raise RuntimeError("Local GitHub CI fixture required")


def snapshot(sql, read_object):
    require_lab()
    assert sql("select state from filing_handoffs") == "needs_review"
    assert sql("select count(*) from audit_logs") == "0"
    # No workers run and the fixture performs no writes while capturing this set.
    archive = subprocess.check_output(CONTAINER + [
        "pg_dump", "-U", "postgres", "-d", "postgres", "-Fc", "--schema=public",
        "--no-publications", "--no-subscriptions"])
    objects = {}
    for row in sql(OBJECTS).splitlines():
        path, size, digest = row.split("|")
        data = read_object(path)
        assert len(data) == int(size) and hashlib.sha256(data).hexdigest() == digest
        objects[path] = data
    assert len(objects) == 3
    return seal(os.environ["RUNNER_TEMP"], archive, objects)


def restored(statement):
    require_lab()
    return subprocess.check_output(CONTAINER + [
        "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", DB],
        text=True, input=statement).strip()


def recover(sql, backup, users, event, ledger):
    require_lab()
    started = time.monotonic()
    path, recovery_key = backup
    try:
        archive, objects = check_copy(path, recovery_key)
    finally:
        path.unlink(missing_ok=True)
    sql("create database " + DB + " template template0")
    # Restore only fixture user IDs. Sessions, keys and password data never enter the dump.
    ids = {name: str(UUID(user["id"])) for name, user in users.items()}
    # The supplied public-schema archive creates its own schema. RESTRICT refuses
    # removal if the fresh template ever contains a public object.
    assert restored("select current_database()") == DB
    restored("""
        drop schema public restrict;
        create schema extensions;
        create extension "uuid-ossp" with schema extensions;
        create schema auth;
        create table auth.users (id uuid primary key);
        grant usage on schema auth to authenticated;
        create function auth.uid() returns uuid language sql as
          $$ select nullif(current_setting('test.uid',true),'')::uuid $$;
        create function auth.role() returns text language sql as $$ select current_user::text $$;
        insert into auth.users values """ + ",".join(f"('{uid}')" for uid in ids.values()) + ";")
    # The application role cannot redefine the hosted platform owner's defaults for
    # future objects. Exclude only those TOC entries, retaining all existing grants,
    # policies, constraints, application defaults and the single-transaction restore.
    listing = subprocess.check_output(CONTAINER + ["pg_restore", "--list"], input=archive)
    selected = [line for line in listing.splitlines()
                if not (b" DEFAULT ACL " in line and line.endswith(b" supabase_admin"))]
    subprocess.run(CONTAINER + ["sh", "-ec", "umask 077; cat > /tmp/procura-recovery.list"],
                   input=b"\n".join(selected) + b"\n", check=True)
    subprocess.run(CONTAINER + ["pg_restore", "-U", "postgres", "-d", DB,
        "--use-list=/tmp/procura-recovery.list", "--no-owner", "--single-transaction",
        "--exit-on-error"], input=archive, check=True)
    assert restored("""select has_table_privilege('authenticated','public.filing_handoffs','SELECT')
                       and not has_table_privilege('authenticated','public.filing_handoffs','UPDATE')
                       and exists(select from pg_policies where schemaname='public'
                           and tablename='filing_handoffs' and policyname='handoff_read')""") == "t"
    for role, visible in (("viewer", "0"), ("officer", "1"), ("admin", "1")):
        access = f"set test.uid='{ids[role]}'; set role authenticated;"
        assert restored(access + "select count(*) from filing_handoffs") == visible
        assert restored(access + "select count(*) from submissions") == visible
    assert restored("select count(*) from approval_workflows where status='approved'") == "2"
    assert restored("select count(*) from audit_logs") == "0"
    assert restored("""select count(*) from pg_trigger where not tgisinternal
        and tgenabled='O' and tgname in ('preserve_attachment','preserve_library')""") == "2"
    for table in ("document_library", "submission_files"):
        assert restored(f"""select has_table_privilege('service_role','public.{table}','DELETE')
             or has_table_privilege('service_role','public.{table}','TRUNCATE')""") == "f"
    print("PASS recovered attachment and library retention controls")
    assert restored("select count(*) from activity_logs where action='archive'") == "1"
    rows = restored(OBJECTS).splitlines()
    assert len(rows) == len(objects)
    for entry in rows:
        path, size, digest = entry.split("|")
        data = objects[path]
        assert len(data) == int(size) and hashlib.sha256(data).hexdigest() == digest
    row = json.loads(restored("""
        select to_jsonb(s) || jsonb_build_object(
          'opportunity', jsonb_build_object('external_ref', o.external_ref),
          'files', (select jsonb_agg(f) from submission_files f where f.submission_id=s.id),
          'links', (select jsonb_agg(jsonb_build_object('document', d))
                    from submission_document_links l join document_library d on d.id=l.document_id
                    where l.submission_id=s.id))
        from submissions s join opportunities o on o.id=s.opportunity_id"""))
    pending = json.loads(restored("select to_jsonb(h) from filing_handoffs h"))
    assert pending["state"] == "needs_review"
    assert row["links"][0]["document"]["archived_at"]
    _, digest = build_package(row, objects.__getitem__)
    evidence, = ledger
    assert digest == pending["package_sha256"] == evidence["package_sha256"]
    assert row["portal"] == evidence["portal"] and row["opportunity"]["external_ref"] == evidence["notice"]
    assert pending["receipt"] == evidence["reference"]
    print("PASS pending snapshot restored to separate database, three roles and three objects, identical package")

    # Reconcile the one post-snapshot decision from the independent ledger and signed export.
    # No portal method or client session is available in the recovery database.
    signature = event["confirmation_hash"]
    expected = receipt_event(row, pending, ids["admin"])
    assert verify_audit_log(event, signature) and verify_audit_log(expected, signature)
    assert not verify_audit_log(dict(expected, receipt_id="different"), signature)
    encoded = json.dumps(expected).encode().hex()
    assert len(bytes.fromhex(signature)) == 32
    statement = f"""select confirm_filing('{UUID(pending["id"])}', '{ids["admin"]}',
        convert_from(decode('{encoded}','hex'),'UTF8')::jsonb, '{signature}')"""
    restored("set role service_role;" + statement)
    restored(f"""set role service_role; do $$ begin
        perform {statement.removeprefix('select ')};
        raise exception 'Duplicate confirmation accepted';
      exception when raise_exception then
        if sqlerrm <> 'Independent verification required' then raise; end if;
      end $$""")
    assert restored("select state from filing_handoffs") == "confirmed"
    assert restored("select status from submissions") == "submitted"
    assert restored("select count(*) from audit_logs") == "1"
    result = json.loads(restored("select to_jsonb(a) from audit_logs a"))
    assert result["confirmation_hash"] == signature and verify_audit_log(result, signature)
    assert len(ledger) == 1
    print("PASS one post-snapshot decision reconciled, duplicate denied, elapsed ms",
          round((time.monotonic() - started) * 1000), flush=True)
