"""Optional live Postgres checks; all fixtures and changes are rolled back.

Run from the repository root: python tests/verify_reporting_db.py
Requires the optional psycopg[binary] migration dependency.
"""
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from apply_migrations import connect_database


with connect_database() as connection:
    with connection.cursor() as cursor:
        cursor.execute("SELECT dev_email, report_timezone FROM public.app_config WHERE singleton")
        assert cursor.fetchone() == ('phaneendra1997@gmail.com', 'America/Los_Angeles')
        for table in ('app_config', 'job_email_deliveries', 'daily_job_reports'):
            cursor.execute("SELECT has_table_privilege('anon', %s, 'SELECT')", (f'public.{table}',))
            assert cursor.fetchone() == (False,)
        cursor.execute("SELECT has_function_privilege('anon', 'public.claim_daily_job_report(date,text)', 'EXECUTE')")
        assert cursor.fetchone() == (False,)

        for role in ('anon', 'authenticated'):
            cursor.execute("SELECT has_function_privilege(%s, 'public.get_jobright_credentials()', 'EXECUTE')", (role,))
            assert cursor.fetchone() == (False,)
            cursor.execute("SELECT has_table_privilege(%s, 'vault.decrypted_secrets', 'SELECT')", (role,))
            assert cursor.fetchone() == (False,)
        cursor.execute("SET LOCAL ROLE service_role")
        cursor.execute("SELECT public.get_jobright_credentials()")
        credentials = cursor.fetchone()[0]
        assert set(credentials) == {'email', 'password'}
        assert all(isinstance(value, str) and value for value in credentials.values())
        del credentials
        cursor.execute("RESET ROLE")

        source = 'verify_' + uuid4().hex
        ids = [source + '_1', source + '_2']
        for job_id in ids:
            cursor.execute("INSERT INTO public.jobs(id,title,company,source) VALUES(%s,'Test PM','Test',%s)", (job_id, source))
        for expected in (2, 0):
            cursor.execute("SELECT public.record_job_email_delivery(%s, %s, 'Test')", (ids, source))
            assert cursor.fetchone() == (expected,)
        cursor.execute("SELECT sum(job_count) FROM public.job_email_deliveries WHERE source = %s", (source,))
        assert cursor.fetchone() == (2,)

        # Spring DST day: midnight to midnight is only 23 hours in Pacific time.
        dst_source = source + '_dst'
        for timestamp, count in [('2026-03-08T07:59:59Z', 50), ('2026-03-08T08:00:00Z', 2),
                                 ('2026-03-09T06:59:59Z', 3), ('2026-03-09T07:00:00Z', 50)]:
            cursor.execute("INSERT INTO public.job_email_deliveries(source,company,job_count,sent_at) VALUES(%s,'Test',%s,%s)",
                           (dst_source, count, timestamp))
        cursor.execute("SELECT job_count FROM public.daily_job_email_totals('2026-03-08','America/Los_Angeles') WHERE source = %s", (dst_source,))
        assert cursor.fetchone() == (5,)

        cursor.execute("SELECT public.claim_daily_job_report('2099-12-31','America/Los_Angeles')")
        token = cursor.fetchone()[0]
        assert token
        cursor.execute("SELECT public.claim_daily_job_report('2099-12-31','America/Los_Angeles')")
        assert cursor.fetchone() == (None,)
        cursor.execute("UPDATE public.daily_job_reports SET status='pending' WHERE claim_token=%s", (token,))
        cursor.execute("SELECT public.claim_daily_job_report('2099-12-31','America/Los_Angeles')")
        next_token = cursor.fetchone()[0]
        assert next_token and next_token != token
        cursor.execute("UPDATE public.daily_job_reports SET status='sent' WHERE claim_token=%s", (next_token,))
        cursor.execute("SELECT public.claim_daily_job_report('2099-12-31','America/Los_Angeles')")
        assert cursor.fetchone() == (None,)
    connection.rollback()
print('Database checks passed: private config and Vault reader, idempotent delivery counts, Pacific DST boundaries, report claims. All fixtures rolled back.')
