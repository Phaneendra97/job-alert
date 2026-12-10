"""Collect Amazon A to Z jobs using the filters from the saved search."""

import json
import re
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright


SEARCH_FILTERS = [
    {
        "filterName": "category",
        "filterValues": [
            "Project/Program/Product Management--Technical",
            "Project/Program/Product Management--Non-Tech",
        ],
    },
    {
        "filterName": "industryExperience",
        "filterValues": ["one_to_three_years", "less_than_1_year"],
    },
    {"filterName": "city", "filterValues": ["San Francisco", "Sunnyvale"]},
    {"filterName": "state", "filterValues": ["California"]},
]
AMAZON_URL = "https://atoz.amazon/en-us/jobs/search?" + urlencode(
    {"filters": json.dumps(SEARCH_FILTERS, separators=(",", ":"))}
)
CARD_SELECTOR = '[data-testid="search-results-content"] > ul > li'
CARD_JS = """
cards => cards.map(card => {
    const link = card.querySelector('a[href*="/jobs/job/"]');
    const location = card.querySelector('[data-testid="job-card-location"]');
    const posted = card.querySelector('[data-test-id="posted-chip"]');
    return {
        url: link ? link.href.split('?')[0] : null,
        title: link ? link.textContent.trim() : null,
        location: location ? location.innerText.trim().replace(/\\s+/g, ' ') : 'Unknown',
        posted_date: posted ? posted.textContent.trim().replace(/^Posted\\s+/, '') : null
    };
})
"""


def _parse_cards(cards):
    jobs = []
    for card in cards:
        url = card.get("url") or ""
        match = re.fullmatch(r"https://atoz\.amazon/en-us/jobs/job/(\d+)/?", url)
        if not match or not card.get("title"):
            raise ValueError("Amazon returned a job card without a valid title or job URL")
        job = {
            "id": match.group(1),
            "title": card["title"],
            "location": card.get("location") or "Unknown",
            "url": url.rstrip("/"),
            # atoz.amazon has no .com suffix, so the shared domain helper
            # would incorrectly identify the company as 'atoz'.
            "company": "amazon",
            "source": "amazon_site",
        }
        if card.get("posted_date"):
            job["posted_date"] = card["posted_date"]
        jobs.append(job)
    return jobs


def fetch_jobs():
    jobs = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        try:
            page = browser.new_page(locale="en-US")
            page_number = 0  # Amazon's URL uses zero-based page numbers.
            while True:
                page.goto(
                    f"{AMAZON_URL}&page={page_number}",
                    # The initial render says "0 results" until search requests
                    # complete, so wait for those requests before reading it.
                    wait_until="networkidle",
                    timeout=60000,
                )
                # Wait for a real result count, rather than treating a loading
                # screen, timeout or changed markup as an empty search.
                page.wait_for_function("""() => {
                    const heading = document.querySelector('[data-testid="search-results-header"] h1');
                    const status = document.querySelector('[data-testid="status-announcement"]');
                    return heading && /^\\s*[\\d,]+ results?\\s*$/i.test(heading.textContent) &&
                        status && /Showing|No results found/i.test(status.textContent);
                }""", timeout=30000)
                heading = page.locator('[data-testid="search-results-header"] h1').inner_text()
                total = int(re.search(r"[\d,]+", heading).group().replace(",", ""))
                if total == 0 and page_number == 0:
                    break

                page.wait_for_function("""expectedPage => {
                    const status = document.querySelector('[data-testid="status-announcement"]');
                    const cards = document.querySelectorAll('[data-testid="search-results-content"] > ul > li');
                    const match = status && status.textContent.match(/Showing ([\\d,]+) of ([\\d,]+) results, page (\\d+)/i);
                    return match && Number(match[3]) === expectedPage &&
                        cards.length === Number(match[1].replace(/,/g, '')) && cards.length > 0;
                }""", arg=page_number + 1, timeout=30000)
                batch = _parse_cards(page.eval_on_selector_all(CARD_SELECTOR, CARD_JS))
                previous_count = len(jobs)
                for job in batch:
                    jobs[job["id"]] = job
                if len(jobs) >= total:
                    break
                if len(jobs) == previous_count:
                    raise RuntimeError("Amazon pagination repeated a page before all jobs were collected")
                page_number += 1
        finally:
            browser.close()

    print(f"Amazon scraper fetched {len(jobs)} jobs.")
    return list(jobs.values())


if __name__ == "__main__":
    for job in fetch_jobs():
        print(f"{job['title']} - {job['location']}\n{job['url']}\n")
