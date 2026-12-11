"""Compare HiringCafe browser fingerprints without database writes or emails.

Run in the deployed environment: python3 diagnose_hiringcafe.py
"""
import json
import os
import platform
from importlib.metadata import version

from curl_cffi import requests
from curl_cffi.requests import impersonate
from scrapers.hiringcafe import HIRINGCAFE_URL, SEARCH_STATE, _parse_page


def diagnose():
    chrome_target = getattr(impersonate, "REAL_TARGET_MAP", {}).get("chrome")
    print(json.dumps({
        "runtime": {"python": platform.python_version(), "os": platform.system(),
                    "curl_cffi": version("curl_cffi"), "chrome_alias": chrome_target,
                    "render": os.environ.get("RENDER") == "true",
                    "commit": os.environ.get("RENDER_GIT_COMMIT", "unknown")},
    }), flush=True)
    results = []
    for profile in ["chrome"] + ([chrome_target] if chrome_target and chrome_target != "chrome" else []):
        result = {"profile": profile}
        try:
            # Separate sessions match each other and do not share challenge cookies.
            with requests.Session() as session:
                response = session.get(HIRINGCAFE_URL, impersonate=profile, timeout=45)
                result.update(status=response.status_code,
                              server=response.headers.get("server"),
                              challenge=response.headers.get("cf-mitigated"),
                              ray=response.headers.get("cf-ray"),
                              retry_after=response.headers.get("retry-after"))
                if response.status_code == 200:
                    props = _parse_page(response.text, SEARCH_STATE, 0)
                    result.update(filters_preserved=True, jobs_on_page=len(props["ssrHits"]),
                                  total=props["ssrTotalCount"], last_page=props["ssrIsLastPage"])
        except Exception as error:
            # No response bodies, cookies, credentials or environment values in logs.
            result["error_type"] = type(error).__name__
        results.append(result)
        print(json.dumps(result), flush=True)
    return results


if __name__ == "__main__":
    results = diagnose()
    raise SystemExit(0 if all(r.get("filters_preserved") for r in results) else 1)
