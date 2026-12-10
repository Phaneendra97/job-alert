"""Apply repository SQL migrations using DATABASE_URL or the existing DB_PASSWORD.

Install the optional migration driver: pip install 'psycopg[binary]'
"""
import os
from pathlib import Path
from urllib.parse import urlparse

import psycopg
from dotenv import load_dotenv


def connect_database():
    load_dotenv()
    if os.environ.get("DATABASE_URL"):
        return psycopg.connect(os.environ["DATABASE_URL"], sslmode="require", connect_timeout=10)
    else:
        ref = urlparse(os.environ["SUPABASE_URL"]).hostname.split(".")[0]
        return psycopg.connect(host=f"db.{ref}.supabase.co", port=5432,
                                     dbname="postgres", user="postgres", password=os.environ["DB_PASSWORD"],
                                     sslmode="require", connect_timeout=10)


def main():
    with connect_database() as connection:
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE IF NOT EXISTS public.job_alert_schema_migrations (name text PRIMARY KEY, applied_at timestamptz DEFAULT now())")
            cursor.execute("ALTER TABLE public.job_alert_schema_migrations ENABLE ROW LEVEL SECURITY")
            cursor.execute("REVOKE ALL ON public.job_alert_schema_migrations FROM anon, authenticated")
            for path in sorted(Path(__file__).with_name("migrations").glob("*.sql")):
                cursor.execute("SELECT 1 FROM public.job_alert_schema_migrations WHERE name = %s", (path.name,))
                if cursor.fetchone():
                    print(f"Already applied: {path.name}")
                    continue
                # The connection context owns the transaction for both SQL and
                # migration tracking, so a partial application rolls back.
                sql = path.read_text(encoding="utf-8").replace("BEGIN;", "", 1)
                sql = sql.rsplit("COMMIT;", 1)[0]
                cursor.execute(sql)
                cursor.execute("INSERT INTO public.job_alert_schema_migrations (name) VALUES (%s)", (path.name,))
                print(f"Applied: {path.name}")


if __name__ == "__main__":
    main()
