"""Failure notifications and daily reports run by the existing hourly job."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import email_utils
import supabase_utils as db

DEFAULT_CONFIG = {
    "dev_email": "phaneendra1997@gmail.com",
    "report_timezone": "America/Los_Angeles",
}
SOURCE_LABELS = {
    "servicenow_site": "ServiceNow", "adobe_site": "Adobe", "amazon_site": "Amazon",
    "apple_site": "Apple", "cisco_site": "Cisco", "google_site": "Google",
    "hiringcafe_site": "Hiring cafe", "insightglobal_site": "Insight Global",
    "jobright_site": "Jobright",
    "intelliswift_site": "Intelliswift", "nvidia_site": "NVIDIA", "paypal_site": "PayPal",
    "linkedin_project_manager": "LinkedIn project manager",
    "linkedin_product_manager": "LinkedIn product manager",
    "linkedin_program_manager": "LinkedIn program manager",
    "linkedin_scrum_master": "LinkedIn scrum master",
    "linkedin_project_manager_intern": "LinkedIn project manager intern",
}


def notify_failure(source, error, config):
    """Try email even if database logging fails; never recurse on SMTP failure."""
    print(f"Failure in {source}: {error}")
    details = str(error)
    try:
        db.log_error(details, source)
    except Exception as log_error:
        details += f"\n\nDatabase error logging also failed: {log_error}"
        print(f"Could not log failure for {source}")
    try:
        email_utils.send_failure_email(config["dev_email"], source, details)
    except Exception as mail_error:
        print(f"Could not send developer failure email: {mail_error}")
        try:
            db.log_error(str(mail_error), "developer_failure_email")
        except Exception:
            pass


def load_config():
    try:
        config = db.get_app_config()
        ZoneInfo(config["report_timezone"])
        if not config.get("dev_email") or "@" not in config["dev_email"]:
            raise ValueError("Invalid developer email in app_config")
        return config
    except Exception as error:
        # Keep failure alerts available during a database outage or bad config.
        notify_failure("app_config", error, DEFAULT_CONFIG)
        return None


def send_due_daily_reports(config, sources, now=None):
    zone = ZoneInfo(config["report_timezone"])
    now = now or datetime.now(timezone.utc)
    yesterday = now.astimezone(zone).date() - timedelta(days=1)
    started = datetime.fromisoformat(config["reporting_started_at"].replace("Z", "+00:00"))
    report_date = started.astimezone(zone).date()
    latest = db.latest_report_date(config["report_timezone"])
    if latest:
        report_date = max(report_date, date.fromisoformat(latest) + timedelta(days=1))
    while report_date <= yesterday:
        token = db.claim_daily_report(report_date, config["report_timezone"])
        if not token:
            # Another run owns this report, or it is already sent.
            return
        try:
            totals = db.daily_job_email_totals(report_date, config["report_timezone"])
            counts = {SOURCE_LABELS.get(source, source.replace("_", " ")): totals.get(source, 0)
                      for source in dict.fromkeys([*sources, *totals])}
            email_utils.send_daily_report_email(config["dev_email"], report_date, counts,
                                                config["report_timezone"], started.isoformat())
        except Exception:
            db.finish_daily_report(token, sent=False)
            raise
        # A database failure after SMTP success retains the sending lease.
        # SMTP and Postgres cannot be committed in one atomic transaction.
        db.finish_daily_report(token, sent=True)
        report_date += timedelta(days=1)
