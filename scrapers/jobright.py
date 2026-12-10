"""Fetch authenticated Jobright recommendations using the account's preferences.

Credentials come from Supabase Vault; cookies live only for this run.
"""
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from curl_cffi import requests
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
BASE_URL = "https://jobright.ai"
SOURCE = "jobright_site"
PAGE_SIZE = 10


def _request(session, method, path, **kwargs):
    try:
        response = session.request(method, BASE_URL + path, timeout=30, **kwargs)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestsError, ValueError) as error:
        # Credentials, session cookies and response bodies must not reach logs.
        raise RuntimeError(f"Jobright {path} request failed ({type(error).__name__})") from None
    if not isinstance(data, dict) or data.get("success") is not True:
        code = data.get("errorCode") if isinstance(data, dict) else None
        code = code if type(code) is int else "unknown"
        raise RuntimeError(f"Jobright {path} was not successful (code: {code})")
    return data.get("result")


def _application_url(item, job_id):
    for field in ("applyLink", "originalUrl"):
        value = item.get(field)
        if not isinstance(value, str):
            continue
        value = value.strip()
        try:
            parsed = urlparse(value)
            host = (parsed.hostname or "").lower()
            if (parsed.scheme in ("http", "https") and host
                    and not parsed.username and not parsed.password
                    and host != "jobright.ai" and not host.endswith(".jobright.ai")):
                return value
        except ValueError:
            continue
    return f"{BASE_URL}/jobs/info/{job_id}"


def _parse_jobs(rows):
    jobs = {}
    for row in rows:
        item = row.get("jobResult") or {}
        if item.get("isDeleted"):
            continue
        company = (row.get("companyResult") or {}).get("companyName")
        job_id = item.get("jobId")
        title = item.get("jobTitle")
        location = item.get("jobLocation")
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-fA-F0-9]{24}", job_id) or not all((title, company, location)):
            raise ValueError("Jobright recommendation missing a valid ID, title, employer or location")
        key = f"jobright_{job_id}"
        jobs[key] = {"id": key, "title": title, "company": company, "location": location,
                     "url": _application_url(item, job_id), "source": SOURCE}
        if item.get("publishTimeDesc"):
            jobs[key]["posted_date"] = item["publishTimeDesc"]
    return list(jobs.values())


def fetch_jobs():
    from supabase_utils import get_jobright_credentials
    credentials = get_jobright_credentials()
    email, password = credentials["email"], credentials["password"]
    jobs, seen_ids = {}, set()
    position = 0
    with requests.Session(impersonate="chrome") as session:
        session.headers.update({"Origin": BASE_URL, "Referer": BASE_URL + "/jobs/recommend",
                                "X-Client-Type": "web"})
        _request(session, "POST", "/swan/auth/login/pwd", json={"email": email, "password": password})
        while True:
            result = _request(session, "GET", "/swan/recommend/list/jobs", params={
                "count": PAGE_SIZE, "position": position, "refresh": "true" if position == 0 else "false",
            })
            if not isinstance(result, dict) or not isinstance(result.get("jobList"), list):
                raise ValueError("Jobright returned an unrecognized recommendation list")
            rows = result["jobList"]
            if not rows:
                break
            ids = {(row.get("jobResult") or {}).get("jobId") for row in rows}
            if not (ids - seen_ids):
                raise RuntimeError("Jobright pagination repeated a page")
            seen_ids.update(ids)
            for job in _parse_jobs(rows):
                jobs[job["id"]] = job
            position += PAGE_SIZE
    print(f"Jobright scraper fetched {len(jobs)} recommendations.")
    return list(jobs.values())


if __name__ == "__main__":
    for job in fetch_jobs():
        print(f"{job['company']}: {job['title']} - {job['location']}\n{job['url']}\n")
