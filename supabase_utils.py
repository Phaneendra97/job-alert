from supabase import create_client
import os
from dotenv import load_dotenv
load_dotenv()

SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")

supabase = None


def get_client():
    global supabase
    if supabase is None:
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or SUPABASE_KEY
        supabase = create_client(SUPABASE_URL, key)
    return supabase

def fetch_existing_job_ids(job_ids: list) -> set:
    """Return which of the given job IDs already exist in Supabase."""
    existing = set()
    chunk_size = 200  # keep the request URL a reasonable length
    for i in range(0, len(job_ids), chunk_size):
        chunk = job_ids[i:i + chunk_size]
        response = get_client().table("jobs").select("id").in_("id", chunk).execute()
        existing.update(item["id"] for item in response.data or [])
    return existing

def insert_new_jobs(jobs: list, source: str, company: str) -> list:
    """Insert jobs not already in Supabase and return the ones actually inserted."""
    existing_ids = fetch_existing_job_ids([job["id"] for job in jobs])

    new_jobs = []
    for job in jobs:
        if job["id"] in existing_ids:
            continue
        existing_ids.add(job["id"])  # also drops duplicates within this batch
        job["source"] = source
        job["company"] = company
        new_jobs.append(job)

    if new_jobs:
        get_client().table("jobs").insert(new_jobs).execute()
    return new_jobs

def log_error(error_message: str, scraper_name: str):
    """Log errors into the database."""
    get_client().table("job_scraper_errors").insert({
        "scraper_name": scraper_name,
        "error_message": error_message
    }).execute()


def get_app_config():
    rows = get_client().table("app_config").select("*").eq("singleton", True).execute().data
    if len(rows or []) != 1:
        raise RuntimeError("Application config is missing or inaccessible; apply the migration and configure SUPABASE_SERVICE_ROLE_KEY")
    return rows[0]


def get_jobright_credentials():
    """Fetch only the fixed Jobright secret through a backend-only Vault RPC."""
    try:
        credentials = get_client().rpc("get_jobright_credentials", {}).execute().data
    except Exception:
        # Database exceptions may contain response details. Keep secret-related
        # failures generic so developer alerts cannot reveal decrypted data.
        raise RuntimeError("Could not read Jobright credentials from Supabase Vault; check the secret, migration and backend key") from None
    if not isinstance(credentials, dict) or not all(
        isinstance(credentials.get(key), str) and credentials[key].strip()
        for key in ("email", "password")
    ):
        raise RuntimeError("Jobright credentials in Supabase Vault are missing or invalid")
    return {"email": credentials["email"], "password": credentials["password"]}


def get_ycombinator_credentials():
    """Read the fixed YC secret through a service-role-only Vault function."""
    try:
        credentials = get_client().rpc("get_ycombinator_credentials", {}).execute().data
    except Exception:
        raise RuntimeError("Could not read Y Combinator credentials from Supabase Vault") from None
    if not isinstance(credentials, dict) or not all(
        isinstance(credentials.get(key), str) and credentials[key].strip()
        for key in ("email", "password")
    ):
        raise RuntimeError("Y Combinator credentials in Supabase Vault are missing or invalid")
    return {key: credentials[key] for key in ("email", "password")}


def get_pending_jobs(source):
    jobs = []
    offset = 0
    while True:
        rows = (get_client().table("jobs")
                .select("id,title,location,url,company,source,posted_date")
                .eq("source", source).is_("email_sent_at", "null").order("id")
                .range(offset, offset + 999).execute().data or [])
        jobs.extend(rows)
        if len(rows) < 1000:
            return jobs
        offset += 1000


def record_job_email_delivery(jobs, source, company):
    return get_client().rpc("record_job_email_delivery", {
        "p_job_ids": [job["id"] for job in jobs], "p_source": source, "p_company": company,
    }).execute().data


def daily_job_email_totals(report_date, timezone):
    rows = get_client().rpc("daily_job_email_totals", {
        "p_report_date": report_date.isoformat(), "p_timezone": timezone,
    }).execute().data or []
    return {row["source"]: int(row["job_count"]) for row in rows}


def latest_report_date(timezone):
    rows = (get_client().table("daily_job_reports").select("report_date")
            .eq("report_timezone", timezone).eq("status", "sent")
            .order("report_date", desc=True).limit(1).execute().data or [])
    return rows[0]["report_date"] if rows else None


def claim_daily_report(report_date, timezone):
    return get_client().rpc("claim_daily_job_report", {
        "p_report_date": report_date.isoformat(), "p_timezone": timezone,
    }).execute().data


def finish_daily_report(token, sent):
    from datetime import datetime, timezone
    update = {"status": "sent" if sent else "pending"}
    if sent:
        update["sent_at"] = datetime.now(timezone.utc).isoformat()
    get_client().table("daily_job_reports").update(update).eq("claim_token", token).execute()
