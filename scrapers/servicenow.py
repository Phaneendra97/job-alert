"""Fetch server-rendered ServiceNow results without browser navigation challenges."""
from urllib.parse import urljoin, urlparse

from curl_cffi import requests
from playwright.sync_api import sync_playwright
from utils import extract_company_from_url

BASE_URL = "https://careers.servicenow.com"
JOBS_URL = (
    f"{BASE_URL}/jobs/?search=program+manager&country=&region=California&"
    "location=Santa+Clara&remote=true&origin=global"
)


def fetch_jobs():
    jobs = {}
    seen_pages = set()
    expected_total = None
    url = JOBS_URL
    with requests.Session() as session, sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page(java_script_enabled=False)
            # Only parse the fetched HTML. Do not load scripts or other resources.
            page.route("**/*", lambda route: route.abort())
            while url:
                if url in seen_pages:
                    raise RuntimeError("ServiceNow pagination repeated a page")
                seen_pages.add(url)
                response = session.get(url, impersonate="chrome", timeout=45)
                response.raise_for_status()
                page.set_content(response.text, wait_until="domcontentloaded")
                results = page.locator("#js-job-search-results")
                if len(seen_pages) == 1 and results.count():
                    count = results.get_attribute("data-results")
                    if count is not None:
                        if not count.isdigit():
                            raise RuntimeError("ServiceNow returned an invalid advertised result count")
                        expected_total = int(count)
                cards = page.locator("#js-job-search-results .card.card-job")
                if not cards.count():
                    if not jobs and (expected_total == 0 or
                                     (expected_total is None and "no jobs found" in page.locator("body").inner_text().lower())):
                        return []
                    raise RuntimeError(f"ServiceNow returned no recognizable job results (HTTP {response.status_code}; title={page.title()})")
                previous_count = len(jobs)
                for card in cards.all():
                    title = card.locator("a.js-view-job")
                    location = card.locator("ul.job-meta li.list-inline-item").first
                    actions = card.locator("div.card-job-actions")
                    if not title.count() or not location.count() or not actions.count():
                        raise RuntimeError("ServiceNow job missing title, location or ID")
                    job_id = actions.get_attribute("data-id")
                    path = title.get_attribute("href")
                    if not job_id or not path:
                        raise RuntimeError("ServiceNow job missing ID or application URL")
                    job_url = urljoin(BASE_URL, path)
                    jobs[job_id] = {
                        "id": job_id, "title": title.inner_text().strip(),
                        "location": location.inner_text().strip(), "url": job_url,
                        "company": extract_company_from_url(job_url), "source": "servicenow_site",
                    }
                if len(jobs) == previous_count:
                    raise RuntimeError("ServiceNow pagination repeated results")
                # Do not follow a stale next-page link after collecting the
                # complete advertised set. Empty out-of-range pages are HTTP 200.
                if expected_total is not None and len(jobs) >= expected_total:
                    if len(jobs) != expected_total:
                        raise RuntimeError("ServiceNow collected more jobs than its advertised result count")
                    break
                next_page = page.locator('.pagination a[rel~="next"]').first
                url = urljoin(BASE_URL, next_page.get_attribute("href")) if next_page.count() else None
                if url and urlparse(url).netloc != urlparse(BASE_URL).netloc:
                    raise RuntimeError("ServiceNow pagination left the careers site")
                if not url and expected_total is not None and len(jobs) < expected_total:
                    raise RuntimeError(f"ServiceNow pagination ended early: collected {len(jobs)}/{expected_total} jobs")
        finally:
            browser.close()
    print(f"ServiceNow scraper fetched {len(jobs)} jobs.")
    return list(jobs.values())
