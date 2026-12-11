import json
from playwright.sync_api import sync_playwright
from utils import extract_company_from_url

ADOBE_URL = "https://careers.adobe.com/us/en/search-results?ak=1iykjkdv3glys"


def _is_sorted_search_response(response):
    request = response.request
    if "/widgets" not in response.url or request.method != "POST":
        return False
    try:
        body = json.loads(request.post_data or "{}")
    except (ValueError, TypeError):
        return False
    return (isinstance(body, dict) and body.get("ddoKey") == "eagerLoadRefineSearch"
            and body.get("sortBy") == "Most recent")


def _parse_search_response(payload):
    if not isinstance(payload, dict):
        raise RuntimeError("Adobe returned invalid search data")
    wrapper = payload.get("eagerLoadRefineSearch")
    data = wrapper.get("data") if isinstance(wrapper, dict) else None
    if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
        raise RuntimeError("Adobe returned no recognizable search results")
    return data

def fetch_jobs():
    jobs = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 1024},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/122.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        try:
            print("🌐 Navigating to Adobe job search...")
            # Visit the Adobe job search page
            page.goto(ADOBE_URL, timeout=60000)

            # Wait for the dropdown to be visible
            page.wait_for_selector("select#sortselect", timeout=15000)

            # Change sort to "Most recent"
            print("🔀 Switching sort to 'Most recent'...")
            with page.expect_response(_is_sorted_search_response, timeout=30000) as pending:
                page.select_option("select#sortselect", label="Most recent")
            response = pending.value
            if response.status != 200:
                raise RuntimeError(f"Adobe job search returned HTTP {response.status}")
            job_response_json = _parse_search_response(response.json())
            # The required response body is now read while the browser is alive.
            page.evaluate("window.scrollTo(0, document.body.scrollHeight)")

            # Grab the canonical careers.adobe.com job links rendered on the page,
            # keyed by job id, so we can send/store those instead of the Workday applyUrl.
            job_links = {}
            hrefs = page.eval_on_selector_all('a[href*="/job/"]', "els => els.map(e => e.href)")
            for href in hrefs:
                marker = "/job/"
                idx = href.find(marker)
                if idx == -1:
                    continue
                rest = href[idx + len(marker):]
                job_id = rest.split("/")[0]
                if job_id:
                    job_links[job_id] = href

        finally:
            browser.close()

    for job in job_response_json.get("jobs", []):
        job_id = job.get("jobId") or job.get("reqId")
        job_url = job_links.get(job_id) or job.get("applyUrl")
        if not job_url:
            continue

        title = job.get("title")
        location = job.get("location") or job.get("cityStateCountry")

        jobs.append({
            "id": job_id,
            "title": title,
            "location": location,
            "url": job_url,
            "company": extract_company_from_url(job_url),
            "source": "adobe_site"
        })

    print(f"✅ Adobe scraper fetched {len(jobs)} jobs.")
    return jobs
