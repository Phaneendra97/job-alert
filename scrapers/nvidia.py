"""Read Workday's public job search with the saved NVIDIA filters."""
from urllib.parse import parse_qs, urlparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
import time

from curl_cffi import requests
from utils import extract_company_from_url

NVIDIA_URL = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite?locations=91336993fab910af6d702fae0bb4c2e8&locations=91336993fab910af6d716528e9d4c406&timeType=5509c0b5959810ac0029943377d47364&workerSubType=0c40f6bd1d8f10adf6dae161b1844a15&workerSubType=ab40a98049581037a3ada55b087049b7&workerSubType=0c40f6bd1d8f10adf6dae2cd57444a16&jobFamilyGroup=0c40f6bd1d8f10ae43ffc668c6847e8c"
SEARCH_ENDPOINT = "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs"
JOB_BASE_URL = "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite"
PAGE_DELAY_SECONDS = 3
RETRY_DELAY_SECONDS = 30
MAX_RETRY_DELAY_SECONDS = 60


def _retry_delay(response):
    """Honor Retry-After; defer long waits to the next scheduled run."""
    value = response.headers.get("Retry-After")
    delay = RETRY_DELAY_SECONDS
    if isinstance(value, str):
        value = value.strip()
        if value.isdigit():
            delay = max(delay, int(value))
        else:
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                delay = max(delay, ceil((retry_at - datetime.now(timezone.utc)).total_seconds()))
            except (ValueError, TypeError, OverflowError):
                pass
    if delay > MAX_RETRY_DELAY_SECONDS:
        raise RuntimeError("NVIDIA HTTP 429 requests a long Retry-After; deferring to the next scheduled run")
    return delay


def fetch_jobs():
    jobs = {}
    offset = 0
    expected_total = None
    retried = False
    facets = parse_qs(urlparse(NVIDIA_URL).query)
    with requests.Session() as session:
        while True:
            if offset:
                time.sleep(PAGE_DELAY_SECONDS)
            body = {"appliedFacets": facets, "limit": 20, "offset": offset, "searchText": ""}
            response = session.post(SEARCH_ENDPOINT, json=body, impersonate="chrome", timeout=45)
            if response.status_code == 429 and not retried:
                delay = _retry_delay(response)
                print(f"NVIDIA HTTP 429 at offset {offset}; retrying once after {delay} seconds.")
                time.sleep(delay)
                retried = True
                response = session.post(SEARCH_ENDPOINT, json=body, impersonate="chrome", timeout=45)
            if response.status_code >= 400:
                challenge = response.headers.get("cf-mitigated") == "challenge"
                reason = "Cloudflare challenge" if challenge else "job search request failed"
                raise RuntimeError(f"NVIDIA {reason} (HTTP {response.status_code}, offset {offset}, "
                                   f"collected {len(jobs)}/{expected_total if expected_total is not None else 'unknown'} jobs)")
            payload = response.json()
            postings = payload.get("jobPostings")
            total = payload.get("total")
            if not isinstance(postings, list) or type(total) is not int or total < 0:
                raise RuntimeError("NVIDIA returned invalid job search results")
            # Workday reports zero totals on subsequent pages, even with jobs.
            if expected_total is None:
                expected_total = total
            previous_count = len(jobs)
            for job in postings:
                fields = job.get("bulletFields") or []
                path = job.get("externalPath") or ""
                if not fields or not fields[0] or not job.get("title") or not path.startswith("/job/"):
                    raise RuntimeError("NVIDIA returned a job without its ID, title or application path")
                job_id = fields[0]
                url = JOB_BASE_URL + path
                jobs[job_id] = {
                    "id": job_id, "title": job["title"],
                    "location": job.get("locationsText", "Unknown"), "url": url,
                    "company": extract_company_from_url(url), "source": "nvidia_site",
                    "posted_date": job.get("postedOn", "Unknown"),
                }
            if len(jobs) >= expected_total:
                break
            if len(jobs) == previous_count:
                raise RuntimeError("NVIDIA pagination stopped before all jobs were returned")
            offset += len(postings)
    print(f"NVIDIA scraper fetched {len(jobs)} jobs.")
    return list(jobs.values())
