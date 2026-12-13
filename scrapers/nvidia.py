"""Read Workday's public job search with the saved NVIDIA filters."""
from urllib.parse import parse_qs, urlparse
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
import time
import json

from curl_cffi import requests
from utils import extract_company_from_url
from scrapers.firecrawl_client import FirecrawlClient

NVIDIA_URL = "https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite?locations=91336993fab910af6d702fae0bb4c2e8&locations=91336993fab910af6d716528e9d4c406&timeType=5509c0b5959810ac0029943377d47364&workerSubType=0c40f6bd1d8f10adf6dae161b1844a15&workerSubType=ab40a98049581037a3ada55b087049b7&workerSubType=0c40f6bd1d8f10adf6dae2cd57444a16&jobFamilyGroup=0c40f6bd1d8f10ae43ffc668c6847e8c"
SEARCH_ENDPOINT = "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs"
JOB_BASE_URL = "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite"
PAGE_DELAY_SECONDS = 3
RETRY_DELAY_SECONDS = 30
MAX_RETRY_DELAY_SECONDS = 60
MAX_FIRECRAWL_PAGES = 10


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


def _collect_page(jobs, payload, expected_total):
    if not isinstance(payload, dict):
        raise RuntimeError("NVIDIA returned invalid job search results")
    postings = payload.get("jobPostings")
    total = payload.get("total")
    if not isinstance(postings, list) or type(total) is not int or total < 0:
        raise RuntimeError("NVIDIA returned invalid job search results")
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
    if len(jobs) > expected_total:
        raise RuntimeError("NVIDIA returned more jobs than its advertised result count")
    if len(jobs) < expected_total and len(jobs) == previous_count:
        raise RuntimeError("NVIDIA pagination stopped before all jobs were returned")
    return expected_total, len(postings)


def _fetch_direct():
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
            # Workday reports zero totals on subsequent pages, even with jobs.
            expected_total, batch_size = _collect_page(jobs, response.json(), expected_total)
            if len(jobs) >= expected_total:
                break
            offset += batch_size
    print(f"NVIDIA scraper fetched {len(jobs)} jobs.")
    return list(jobs.values())


def _firecrawl_script():
    query = {"appliedFacets": parse_qs(urlparse(NVIDIA_URL).query), "limit": 20, "searchText": ""}
    script = """(async () => {
      const query = QUERY_JSON;
      const pages = [];
      let offset = 0, total = null;
      for (let number = 0; number < PAGE_LIMIT; number++) {
        if (number) await new Promise(resolve => setTimeout(resolve, PAGE_DELAY));
        let response, payload;
        try {
          response = await fetch(ENDPOINT_JSON, {
            method: "POST", headers: {"Content-Type": "application/json"},
            body: JSON.stringify({...query, offset}), signal: AbortSignal.timeout(15000)
          });
          if (response.status !== 200) return {ok: false, stage: "request", status: response.status, offset};
          payload = await response.json();
        } catch { return {ok: false, stage: "request", offset}; }
        if (!Array.isArray(payload.jobPostings) || !Number.isInteger(payload.total) || payload.total < 0)
          return {ok: false, stage: "payload", offset};
        if (total === null) total = payload.total;
        pages.push({offset, payload: {total: payload.total, jobPostings: payload.jobPostings}});
        offset += payload.jobPostings.length;
        if (offset >= total) return {ok: true, query, pages};
        if (!payload.jobPostings.length) return {ok: false, stage: "pagination", offset};
      }
      return {ok: false, stage: "page limit", offset};
    })()"""
    return (script.replace("QUERY_JSON", json.dumps(query)).replace("ENDPOINT_JSON", json.dumps(SEARCH_ENDPOINT))
            .replace("PAGE_LIMIT", str(MAX_FIRECRAWL_PAGES)).replace("PAGE_DELAY", str(PAGE_DELAY_SECONDS * 1000)))


def _fetch_firecrawl():
    with FirecrawlClient() as client:
        result = client.execute_javascript(NVIDIA_URL, _firecrawl_script())
    if result.get("ok") is not True:
        status = result.get("status")
        detail = f"HTTP {status}" if type(status) is int else "query did not complete"
        raise RuntimeError(f"NVIDIA Firecrawl fallback failed: {detail}")
    expected_query = {"appliedFacets": parse_qs(urlparse(NVIDIA_URL).query), "limit": 20, "searchText": ""}
    if result.get("query") != expected_query:
        raise RuntimeError("NVIDIA Firecrawl fallback did not preserve the saved query")
    pages = result.get("pages")
    if not isinstance(pages, list) or not pages or len(pages) > MAX_FIRECRAWL_PAGES:
        raise RuntimeError("NVIDIA Firecrawl fallback returned invalid pages")
    jobs, expected_total, offset = {}, None, 0
    for number, page in enumerate(pages):
        if not isinstance(page, dict) or type(page.get("offset")) is not int or page["offset"] != offset:
            raise RuntimeError("NVIDIA Firecrawl fallback returned an unexpected page offset")
        expected_total, batch_size = _collect_page(jobs, page.get("payload"), expected_total)
        offset += batch_size
        if len(jobs) == expected_total and number != len(pages) - 1:
            raise RuntimeError("NVIDIA Firecrawl fallback returned extra pages")
    if len(jobs) != expected_total:
        raise RuntimeError(f"NVIDIA Firecrawl fallback returned incomplete results: {len(jobs)}/{expected_total}")
    print(f"NVIDIA Firecrawl fallback fetched {len(jobs)} jobs.")
    return list(jobs.values())


def fetch_jobs():
    try:
        return _fetch_direct()
    except Exception as direct_error:
        # The direct transport has no credentials, but suppress external error
        # text while retaining the controlled HTTP/pagination diagnostics.
        direct_reason = str(direct_error) if type(direct_error) is RuntimeError else type(direct_error).__name__
        print("NVIDIA direct scraper failed; trying the same query once through Firecrawl.")
        try:
            return _fetch_firecrawl()
        except Exception as fallback_error:
            fallback_reason = str(fallback_error) if type(fallback_error) is RuntimeError else type(fallback_error).__name__
            raise RuntimeError(f"NVIDIA direct scrape failed: {direct_reason}; Firecrawl fallback failed: {fallback_reason}") from None
