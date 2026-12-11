"""SMTP delivery helpers. Delivery failures propagate to monitoring."""
import os
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage

from dotenv import load_dotenv

load_dotenv()


def _send_email(recipients, subject, body):
    sender = os.environ["EMAIL_ADDRESS"]
    password = os.environ["EMAIL_PASSWORD"]
    if isinstance(recipients, str):
        recipients = [value.strip() for value in recipients.split(",") if value.strip()]
    if not recipients:
        raise ValueError("No email recipients configured")
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
        server.starttls()
        server.login(sender, password)
        refused = server.sendmail(sender, recipients, msg.as_string())
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)
    print(f"Email sent to {', '.join(recipients)}")


def send_job_alert_email(new_jobs, company):
    body = "Here are the latest job openings:\n\n"
    for job in new_jobs:
        body += f"{job['title']} - {job['location']}\n{job['url']}\n\n"
    _send_email(os.environ.get("EMAIL_RECIPIENT", os.environ["EMAIL_ADDRESS"]),
                f"{len(new_jobs)} New Jobs at {company}", body)


def send_failure_email(dev_email, source, error):
    details = str(error)
    for key in ("EMAIL_PASSWORD", "SUPABASE_KEY", "SUPABASE_SERVICE_ROLE_KEY", "DB_PASSWORD", "DATABASE_URL", "JOBRIGHT_PASSWORD", "FIRECRAWL_API_KEY", "RENDER_API_KEY"):
        secret = os.environ.get(key)
        if secret:
            details = details.replace(secret, "[redacted]")
    body = (f"Job alert failure\n\nSource: {source}\n"
            f"Time (UTC): {datetime.now(timezone.utc).isoformat()}\n\n{details}\n")
    _send_email(dev_email, f"Job alert failure: {source}", body)


def send_daily_report_email(dev_email, report_date, counts, report_timezone, tracking_started_at):
    body = (f"Jobs successfully emailed on {report_date.isoformat()} ({report_timezone})\n\n")
    body += "\n".join(f"{label}: {count}" for label, count in counts.items())
    body += f"\n\nTotal: {sum(counts.values())}\n"
    body += f"\nDelivery tracking started: {tracking_started_at}. The first day may be partial.\n"
    _send_email(dev_email, f"Daily job report: {report_date.isoformat()}", body)
