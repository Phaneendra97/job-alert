from playwright.sync_api import sync_playwright
from utils import extract_company_from_url
import time
from urllib.parse import urlparse


class LinkedInSearchSkipped(RuntimeError):
    """LinkedIn denied guest access; try again on the next scheduled run."""


def fetch_linkedin_jobs(url: str, source: str):
    jobs = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36",
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
                "Accept": "application/json",
                "Origin": "https://www.linkedin.com",
                "Referer": url,
            }
        )

        page = context.new_page()
        print(f"🌐 Navigating to {source} job search page...")

        response = page.goto(url, timeout=60000)
        status = response.status if response is not None else None
        path = urlparse(page.url).path.rstrip("/")
        if status in (403, 429, 999):
            browser.close()
            raise LinkedInSearchSkipped(f"LinkedIn access blocked (HTTP {status}) for {source}")
        if response is not None and response.status >= 400:
            browser.close()
            raise RuntimeError(f"LinkedIn search blocked or unavailable (HTTP {status}) for {source}")
        if path in ("", "/login", "/uas/login") or path.startswith(("/authwall", "/checkpoint")):
            browser.close()
            raise LinkedInSearchSkipped(f"LinkedIn redirected to a sign-in or access-check page for {source}")

        print(f"⏳ Waiting for job list or 'No matching jobs found' text...")
        found = False
        no_jobs_texts = ["No matching jobs found", "We couldn’t find a match", "We couldn't find a match"]
        for _ in range(15):  # 15 seconds timeout
            # Check for no jobs text first
            if any(page.get_by_text(t, exact=False).is_visible() for t in no_jobs_texts):
                print(f"ℹ️ No matching jobs found on page for {source}.")
                browser.close()
                return []
            if page.locator("ul.jobs-search__results-list").is_visible():
                found = True
                break
            time.sleep(1)

        # Check for no jobs text again to handle cases where a recommendation list (Jobs you may be interested in)
        # loaded and triggered the visible list check before the 'No matching jobs found' text was checked or rendered.
        if any(page.get_by_text(t, exact=False).is_visible() for t in no_jobs_texts):
            print(f"ℹ️ No matching jobs found on page for {source} (confirmed after list visibility).")
            browser.close()
            return []

        if not found:
            print(f"⚠️ Job list container not found for {source} (Timeout).")
            final_url = page.url.split("?")[0]
            page_title = page.title()
            browser.close()
            if any(text in page_title.lower() for text in ("security verification", "security check", "just a moment")):
                raise LinkedInSearchSkipped(f"LinkedIn security check prevented results for {source}")
            raise RuntimeError(f"Job list container not found for {source} (Timeout; page={final_url}; title={page_title})")

        container_selector = "ul.jobs-search__results-list"
        previous_height = 0

        while True:
            page.evaluate(
                f'document.querySelector("{container_selector}").scrollTo(0, document.querySelector("{container_selector}").scrollHeight)'
            )
            time.sleep(2)

            current_height = page.evaluate(
                f'document.querySelector("{container_selector}").scrollHeight'
            )

            if current_height == previous_height:
                break
            previous_height = current_height

        print("✅ Finished scrolling.")

        job_cards = page.query_selector_all("ul.jobs-search__results-list li")
        if not job_cards:
            print(f"ℹ️ No job cards found for {source}.")
            browser.close()
            return []

        # Define keywords for URL-based skipping
        skip_url_keywords = ["lensa"]

        for card in job_cards:
            title_el = card.query_selector("h3.base-search-card__title")
            company_el = card.query_selector("h4.base-search-card__subtitle a")
            location_el = card.query_selector(".job-search-card__location")
            date_el = card.query_selector(".job-search-card__listdate--new")
            job_url_el = card.query_selector("a.base-card__full-link")

            # Skip jobs via Dice
            dice_link = card.query_selector('a.hidden-nested-link')
            if dice_link and dice_link.inner_text().strip().lower() == "jobs via dice":
                print("⏭️ Skipping job via Dice.")
                continue

            if not (title_el and company_el and location_el and job_url_el):
                continue

            job_url_original = job_url_el.get_attribute("href").strip()
            job_url_lower = job_url_original.lower()

            # Skip based on blocked URL keywords
            if any(keyword in job_url_lower for keyword in skip_url_keywords):
                print(f"⏭️ Skipping job from blocked source (URL): {job_url_original}")
                continue

            base_card = card.query_selector("div.base-search-card")
            job_id_attr = base_card.get_attribute("data-entity-urn") if base_card else None
            if not job_id_attr:
                continue

            job_id = job_id_attr.split(":")[-1]
            jobs.append({
                "id": job_id,
                "title": title_el.inner_text().strip(),
                "company": source,
                "location": location_el.inner_text().strip(),
                "posted_date": date_el.inner_text().strip() if date_el else "Unknown",
                "url": job_url_original,
                "source": source
            })

        browser.close()

    print(f"✅ {source} scraper fetched {len(jobs)} jobs.")
    return jobs
