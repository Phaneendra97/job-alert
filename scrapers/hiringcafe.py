"""Collect HiringCafe classic results with the saved search filters intact."""
import json
import os
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlparse, urljoin

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scrapers.firecrawl_client import FirecrawlClient

SEARCH_STATE = {
    "locations": [
        {
            "id": "8Bk1yZQBoEtHp_8Uv-2X",
            "types": [
                "locality"
            ],
            "address_components": [
                {
                    "long_name": "San Jose",
                    "short_name": "San Jose",
                    "types": [
                        "locality"
                    ]
                },
                {
                    "long_name": "California",
                    "short_name": "CA",
                    "types": [
                        "administrative_area_level_1"
                    ]
                },
                {
                    "long_name": "United States",
                    "short_name": "US",
                    "types": [
                        "country"
                    ]
                }
            ],
            "geometry": {
                "location": {
                    "lat": 37.33939,
                    "lon": -121.89496
                }
            },
            "formatted_address": "San Jose, CA, US",
            "population": 1026908,
            "workplace_types": [],
            "options": {
                "radius": 60,
                "radius_unit": "miles",
                "ignore_radius": False
            }
        }
    ],
    "searchQuery": "technical program manager",
    "dateFetchedPastNDays": 2,
    "roleYoeRange": [
        0,
        3
    ],
    "securityClearances": [
        "None"
    ],
    "jobTitleQuery": "(\"project manager\" OR \"technical project manager\" OR \"technical program manager\" OR \"program manager\")"
}

BASE_URL = "https://hiringcafe.com/classic"
HIRINGCAFE_URL = BASE_URL + "?" + urlencode(
    {"searchState": json.dumps(SEARCH_STATE, separators=(",", ":"))}
)


class _PageDataParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_data = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "__NEXT_DATA__":
            self.in_data = True

    def handle_data(self, data):
        if self.in_data:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_data = False


def _parse_page(html, search_state, page_number):
    parser = _PageDataParser()
    parser.feed(html)
    if not parser.parts:
        raise ValueError("HiringCafe returned no embedded classic search data")
    props = json.loads("".join(parser.parts))["props"]["pageProps"]
    if props.get("ssrError"):
        raise RuntimeError(f"HiringCafe classic search failed: {props['ssrError']}")
    applied = props.get("initialSearchState", {})
    if any(applied.get(key) != value for key, value in search_state.items()):
        raise ValueError("HiringCafe did not preserve the requested classic search filters")
    if props.get("ssrPage") != page_number:
        raise ValueError("HiringCafe returned the wrong results page")
    if not isinstance(props.get("ssrHits"), list) or type(props.get("ssrIsLastPage")) is not bool:
        raise ValueError("HiringCafe returned unrecognized results or pagination data")
    total = props.get("ssrTotalCount")
    if type(total) is not int or total < 0:
        raise ValueError("HiringCafe returned an invalid result count")
    if (total == 0 and props["ssrHits"]) or (total > 0 and not props["ssrHits"]):
        raise ValueError("HiringCafe results did not match its advertised count")
    return props


def _parse_hits(hits):
    jobs = {}
    for hit in hits:
        processed = hit.get("v5_processed_job_data") or {}
        title = (hit.get("job_information") or {}).get("title")
        company = (hit.get("attributed_org") or {}).get("name") or processed.get("company_name")
        location = processed.get("formatted_workplace_location")
        job_id = hit.get("requisition_id")
        raw_url = hit.get("apply_url") or ""
        url = urljoin(BASE_URL, raw_url) if raw_url else ""
        parsed_url = urlparse(url)
        if not all((title, company, location, job_id)) or parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
            raise ValueError("HiringCafe job missing title, employer, location, ID or application URL")
        key = f"hiringcafe_{job_id}"
        jobs[key] = {
            "id": key, "title": title, "company": company, "location": location,
            "url": url, "source": "hiringcafe_site",
        }
        if processed.get("estimated_publish_date"):
            jobs[key]["posted_date"] = processed["estimated_publish_date"]
    return list(jobs.values())


def fetch_jobs(search_state=None):
    state = SEARCH_STATE if search_state is None else search_state
    jobs = {}
    page_number = 0
    with FirecrawlClient() as client:
        max_pages = int(os.environ.get("HIRINGCAFE_MAX_PAGES", "10"))
        if max_pages < 1:
            raise ValueError("HIRINGCAFE_MAX_PAGES must be positive")
        while True:
            if page_number >= max_pages:
                raise RuntimeError("HiringCafe exceeded HIRINGCAFE_MAX_PAGES; refusing partial results")
            url = BASE_URL + "?" + urlencode({
                "searchState": json.dumps(state, separators=(",", ":")), "page": page_number,
            })
            props = _parse_page(client.scrape_html(url), state, page_number)
            batch = _parse_hits(props["ssrHits"])
            previous_count = len(jobs)
            for job in batch:
                jobs[job["id"]] = job
            if props["ssrIsLastPage"]:
                break
            if len(jobs) == previous_count:
                raise RuntimeError("HiringCafe pagination repeated results before the last page")
            page_number += 1
    print(f"HiringCafe classic scraper fetched {len(jobs)} jobs across {page_number + 1} page(s).")
    return list(jobs.values())


if __name__ == "__main__":
    for job in fetch_jobs():
        print(f"{job['company']}: {job['title']} - {job['location']}\n{job['url']}\n")
