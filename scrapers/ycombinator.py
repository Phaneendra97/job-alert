"""Collect both saved YC searches using the site's authenticated search index."""
import html
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

from curl_cffi import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BASE_URL = "https://www.workatastartup.com"
ACCOUNT_URL = "https://account.ycombinator.com"
SOURCE = "ycombinator_site"
QUERIES = ("Program Manager", "Project Manager")
SEARCH_FILTERS = '(role:operations) AND (us_visa_required:none OR us_visa_required:possible) AND (job_type:"fulltime")'
PAGE_SIZE = 100
MAX_PAGES = 20
SEARCH_OPTIONS = {
    "demographic": "any", "hasEquity": "any", "hasSalary": "any",
    "industry": "any", "interviewProcess": "any", "jobType": "fulltime",
    "layout": "list-compact", "role": "operations", "sortBy": "keyword",
    "tab": "any", "usVisaNotRequired": "true",
}


def _request(session, method, url, **kwargs):
    try:
        response = session.request(method, url, timeout=45, **kwargs)
    except requests.RequestsError:
        raise RuntimeError("YC request failed before a response was received") from None
    if response.status_code != 200:
        raise RuntimeError(f"YC request returned HTTP {response.status_code}")
    return response


def _json(response):
    try:
        return response.json()
    except ValueError:
        raise RuntimeError("YC returned invalid JSON") from None


def _csrf(text):
    match = re.search(r'<meta name="csrf-token" content="([^"]+)"', text)
    if not match:
        raise RuntimeError("YC login page is missing its CSRF token")
    return html.unescape(match[1])


def _login(session, credentials):
    login_url = ACCOUNT_URL + "/?" + urlencode({"continue": BASE_URL + "/"})
    page = _request(session, "GET", login_url)
    headers = {"X-CSRF-Token": _csrf(page.text), "Content-Type": "application/json",
               "Accept": "application/json", "Origin": ACCOUNT_URL, "Referer": login_url}
    identity = _json(_request(session, "POST", ACCOUNT_URL + "/start_sign_in",
                             json={"email": credentials["email"], "continue": BASE_URL + "/"},
                             headers=headers))
    if not isinstance(identity, dict) or identity.get("mode") not in ("password", "choice") or identity.get("requireYcid"):
        raise RuntimeError("YC account requires manual sign-in verification or a unique username")
    identifier = identity.get("ycid") or credentials["email"]
    if not isinstance(identifier, str) or not identifier.strip():
        raise RuntimeError("YC account returned an invalid sign-in identifier")
    result = _json(_request(session, "POST", ACCOUNT_URL + "/sign_in", json={
        "ycid": identifier, "password": credentials["password"], "captcha": None,
        "totp": "", "continue": BASE_URL + "/",
    }, headers=headers))
    if not isinstance(result, dict):
        raise RuntimeError("YC login returned an invalid response")
    if result.get("emailCode") or result.get("trustRequired") or result.get("totpRequired"):
        raise RuntimeError("YC login requires manual account verification")
    redirect = result.get("redirectTo")
    if not isinstance(redirect, str) or urlparse(redirect).scheme != "https" or urlparse(redirect).hostname not in (
        "account.ycombinator.com", "sso-auth.workatastartup.com", "www.workatastartup.com", "www.ycombinator.com",
    ):
        raise RuntimeError("YC login did not establish an authenticated session")
    _request(session, "GET", redirect)


def _search_credentials(text):
    match = re.search(r"window.AlgoliaOpts\s*=\s*", text)
    try:
        opts = json.JSONDecoder().raw_decode(text[match.end():])[0] if match else None
    except ValueError:
        opts = None
    if (not isinstance(opts, dict)
            or not re.fullmatch(r"[A-Za-z0-9]+", str(opts.get("app", "")))
            or not isinstance(opts.get("key"), str) or not opts["key"].strip()):
        raise RuntimeError("YC directory is missing its temporary search credentials")
    # Signed-out home pages also contain a key, but it is not the applicant key.
    if opts.get("tag_filters") != "(jobs_applicant)":
        raise RuntimeError("YC directory did not retain the authenticated session")
    return opts


def _parse_job(row):
    if not isinstance(row, dict):
        raise RuntimeError("YC returned an invalid job record")
    job_id = row.get("id")
    if type(job_id) is not int or job_id <= 0 or not all(
        isinstance(row.get(key), str) and row[key].strip() for key in ("title", "company_name", "search_path")
    ):
        raise RuntimeError("YC returned a job without its ID, title, employer or posting link")
    if row.get("role") != "operations" or row.get("job_type") != "fulltime" or row.get("us_visa_required") not in ("none", "possible"):
        raise RuntimeError("YC returned a job outside the saved filters")
    url = row["search_path"]
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ("www.ycombinator.com", "www.workatastartup.com") or "/jobs/" not in parsed.path or parsed.username or parsed.password:
        raise RuntimeError("YC returned an invalid posting link")
    locations = row.get("locations_for_search")
    if not isinstance(locations, list) or not all(isinstance(value, str) for value in locations):
        raise RuntimeError("YC returned invalid job locations")
    # The index includes country/state ancestors; keep the most specific places.
    locations = [value for value in locations if not any(other.endswith(", " + value) for other in locations)]
    location = "; ".join(locations)
    if row.get("remote") in ("yes", "only"):
        location = (location + " (Remote)") if location else "Remote"
    return {"id": f"ycombinator_{job_id}", "title": row["title"], "company": row["company_name"],
            "location": location or "Unknown", "url": url, "source": SOURCE,
            "posted_date": row.get("created_at") or "Unknown"}


def _search(session, opts, query):
    jobs, expected_total = {}, None
    endpoint = f"https://{opts['app'].lower()}-dsn.algolia.net/1/indexes/*/queries"
    for page in range(MAX_PAGES):
        if page:
            time.sleep(1)
        params = {"query": query, "filters": SEARCH_FILTERS, "page": page,
                  "hitsPerPage": PAGE_SIZE, "distinct": "false",
                  "attributesToHighlight": "[]", "attributesToSnippet": "[]"}
        data = _json(_request(session, "POST", endpoint, headers={
            "x-algolia-application-id": opts["app"], "x-algolia-api-key": opts["key"],
        }, json={"requests": [{"indexName": "WaaSPublicCompanyJob_production", "params": urlencode(params)}]}))
        results = data.get("results") if isinstance(data, dict) else None
        result = results[0] if isinstance(results, list) and len(results) == 1 else None
        if not isinstance(result, dict) or not isinstance(result.get("hits"), list) or any(
            type(result.get(key)) is not int or result[key] < 0 for key in ("nbHits", "nbPages", "page")
        ) or result["page"] != page:
            raise RuntimeError("YC returned invalid search pagination")
        if expected_total is None:
            expected_total = result["nbHits"]
        if result["nbHits"] != expected_total:
            raise RuntimeError("YC search results changed during pagination; retry next run")
        previous_count = len(jobs)
        for row in result["hits"]:
            job = _parse_job(row)
            jobs[job["id"]] = job
        if len(jobs) == expected_total:
            print(f"YC {query}: fetched {len(jobs)} jobs.")
            return list(jobs.values())
        if len(jobs) > expected_total or len(jobs) == previous_count or page + 1 >= result["nbPages"]:
            raise RuntimeError("YC pagination ended without the complete result count")
    raise RuntimeError("YC search exceeded its page limit; incomplete results rejected")


def fetch_jobs():
    from supabase_utils import get_ycombinator_credentials
    credentials = get_ycombinator_credentials()
    with requests.Session(impersonate="chrome") as session:
        _login(session, credentials)
        jobs = {}
        for query in QUERIES:
            page = _request(session, "GET", BASE_URL + "/companies?" + urlencode({**SEARCH_OPTIONS, "query": query}))
            opts = _search_credentials(page.text)
            for job in _search(session, opts, query):
                jobs[job["id"]] = job
    print(f"YC scraper fetched {len(jobs)} unique jobs across both searches.")
    return list(jobs.values())


if __name__ == "__main__":
    for job in fetch_jobs():
        print(f"{job['company']}: {job['title']} — {job['location']}\n{job['url']}\n")
