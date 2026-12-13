import subprocess
import os
import sys
from functools import partial

# 📦 Ensure Chromium is installed before scraping
def ensure_playwright_browser_installed():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser_path = p.chromium.executable_path
    if not os.path.exists(browser_path):
        print("Installing Chromium (Playwright)...")
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)

# Your imports
from scrapers.servicenow import fetch_jobs as fetch_servicenow_jobs
from supabase_utils import insert_new_jobs, get_pending_jobs, record_job_email_delivery
from email_utils import send_job_alert_email
from utils import matches_title_filter
from monitoring import load_config, notify_failure, send_due_daily_reports, DEFAULT_CONFIG
from scrapers.adobe import fetch_jobs as fetch_adobe_jobs
from scrapers.amazon import fetch_jobs as fetch_amazon_jobs
from scrapers.apple import fetch_jobs as fetch_apple_jobs
from scrapers.cisco import fetch_jobs as fetch_cisco_jobs
from scrapers.google import fetch_jobs as fetch_google_jobs
from scrapers.hiringcafe import fetch_jobs as fetch_hiringcafe_jobs
from scrapers.jobright import fetch_jobs as fetch_jobright_jobs
from scrapers.ycombinator import fetch_jobs as fetch_ycombinator_jobs
from scrapers.insightglobal import fetch_jobs as fetch_insightglobal_jobs
from scrapers.intelliswift import fetch_jobs as fetch_intelliswift_jobs
from scrapers.nvidia import fetch_jobs as fetch_nvidia_jobs
from scrapers.paypal import fetch_jobs as fetch_paypal_jobs
from scrapers.uber import fetch_jobs as fetch_uber_jobs
from scrapers.linkedin import fetch_linkedin_jobs, LinkedInSearchSkipped

SCRAPERS = [
    ("servicenow_site", fetch_servicenow_jobs),
    ("adobe_site", fetch_adobe_jobs),
    ("amazon_site", fetch_amazon_jobs),
    ("apple_site", fetch_apple_jobs),
    ("cisco_site", fetch_cisco_jobs),
    ("google_site", fetch_google_jobs),
    ("hiringcafe_site", fetch_hiringcafe_jobs),
    ("jobright_site", fetch_jobright_jobs),
    ("ycombinator_site", fetch_ycombinator_jobs),
    ("insightglobal_site", fetch_insightglobal_jobs),
    ("intelliswift_site", fetch_intelliswift_jobs),
    ("nvidia_site", fetch_nvidia_jobs),
    ("paypal_site", fetch_paypal_jobs),
    ("linkedin_project_manager", partial(fetch_linkedin_jobs, 'https://www.linkedin.com/jobs/search/?currentJobId=4388296709&distance=50&f_E=1%2C2%2C3&f_TPR=r3600&geoId=106233382&keywords=project%20manager&origin=JOB_SEARCH_PAGE_JOB_FILTER&refresh=true&sortBy=R', 'linkedin_project_manager')),
    ("linkedin_product_manager", partial(fetch_linkedin_jobs, 'https://www.linkedin.com/jobs/search/?currentJobId=4388586727&distance=50&f_E=1%2C2%2C3&f_TPR=r3600&geoId=106233382&keywords=product%20manager&origin=JOB_SEARCH_PAGE_SEARCH_BUTTON&refresh=true&sortBy=R', 'linkedin_product_manager')),
    ("linkedin_program_manager", partial(fetch_linkedin_jobs, 'https://www.linkedin.com/jobs/search/?currentJobId=4388586727&distance=50&f_E=1%2C2%2C3&f_TPR=r3600&geoId=106233382&keywords=program%20manager&origin=JOB_SEARCH_PAGE_SEARCH_BUTTON&refresh=true&sortBy=R', 'linkedin_program_manager')),
    ("linkedin_scrum_master", partial(fetch_linkedin_jobs, 'https://www.linkedin.com/jobs/search/?currentJobId=4388735820&distance=50&f_E=1%2C2%2C3&f_TPR=r3600&geoId=106233382&keywords=scrum%20master&origin=JOB_SEARCH_PAGE_KEYWORD_AUTOCOMPLETE&refresh=true&sortBy=R', 'linkedin_scrum_master')),
    ("linkedin_project_manager_intern", partial(fetch_linkedin_jobs, 'https://www.linkedin.com/jobs/search/?currentJobId=4402768395&distance=50&f_E=1%2C2%2C3&f_TPR=r3600&geoId=106233382&keywords=project%20manager%20intern&origin=JOB_SEARCH_PAGE_SEARCH_BUTTON&refresh=true&sortBy=R', 'linkedin_project_manager_intern')),
]

def main():
    config = load_config()
    failure_config = config or DEFAULT_CONFIG
    if config:
        try:
            send_due_daily_reports(config, [source for source, _ in SCRAPERS])
        except Exception as error:
            notify_failure("daily_report", error, failure_config)
    try:
        ensure_playwright_browser_installed()
    except Exception as error:
        notify_failure("browser_setup", error, failure_config)

    for source, scraper in SCRAPERS:
        try:
            jobs = scraper()
            total = len(jobs)
            jobs = [job for job in jobs if matches_title_filter(job)]
            print(f"Title filter kept {len(jobs)}/{total} jobs for {source}")
            groups = {}
            for job in jobs:
                if job["source"] != source:
                    raise ValueError(f"Scraper returned unexpected source {job['source']}")
                groups.setdefault(job["company"], []).append(job)
            for company, company_jobs in groups.items():
                insert_new_jobs(company_jobs, source, company)
        except LinkedInSearchSkipped as reason:
            print(f"Skipped {source}: {reason}; will retry next scheduled run")
        except Exception as error:
            notify_failure(source, error, failure_config)

        # Previously inserted jobs whose email failed are retried even when
        # this scrape is empty or fails. Each employer is handled separately.
        try:
            pending = get_pending_jobs(source)
            groups = {}
            for job in pending:
                if matches_title_filter(job):
                    groups.setdefault(job["company"], []).append(job)
        except Exception as error:
            notify_failure(f"{source}: pending emails", error, failure_config)
            continue
        for company, company_jobs in groups.items():
            try:
                send_job_alert_email(company_jobs, company)
                record_job_email_delivery(company_jobs, source, company)
            except Exception as error:
                notify_failure(f"{source}: {company} email", error, failure_config)


if __name__ == "__main__":
    main()
