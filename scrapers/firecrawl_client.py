"""Small Firecrawl REST client; errors never include tokens or response bodies."""
import os
import json
from pathlib import Path

import requests
from dotenv import load_dotenv


class FirecrawlClient:
    def __init__(self):
        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
        key = os.environ.get("FIRECRAWL_API_KEY", "").strip()
        if not key:
            raise RuntimeError("FIRECRAWL_API_KEY is required")
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {key}"})

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.session.close()

    def _scrape(self, url, **options):
        try:
            response = self.session.post(
                "https://api.firecrawl.dev/v2/scrape",
                json={"url": url, "formats": ["rawHtml"], "onlyMainContent": False,
                      "proxy": "enhanced", "maxAge": 0, "storeInCache": False,
                      "timeout": 60000, **options},
                timeout=(10, 90),
            )
        except requests.RequestException:
            raise RuntimeError("Firecrawl request failed before a response was received") from None
        if not 200 <= response.status_code < 300:
            raise RuntimeError(f"Firecrawl API returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError:
            raise RuntimeError("Firecrawl returned invalid JSON") from None
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise RuntimeError("Firecrawl did not complete the scrape successfully")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("Firecrawl returned no scrape data")
        return data

    def scrape_html(self, url):
        data = self._scrape(url)
        status = (data.get("metadata") or {}).get("statusCode")
        if type(status) is not int or status != 200:
            raise RuntimeError(f"Firecrawl target page returned HTTP {status if type(status) is int else 'unknown'}")
        html = data.get("rawHtml")
        if not isinstance(html, str) or not html.strip():
            raise RuntimeError("Firecrawl returned no raw HTML")
        return html

    def execute_javascript(self, url, script):
        data = self._scrape(url, actions=[{"type": "executeJavascript", "script": script}])
        actions = data.get("actions")
        returns = actions.get("javascriptReturns") if isinstance(actions, dict) else None
        if not isinstance(returns, list) or len(returns) != 1 or not isinstance(returns[0], dict):
            raise RuntimeError("Firecrawl returned no JavaScript query result")
        value = returns[0].get("value")
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                raise RuntimeError("Firecrawl returned an invalid JavaScript query result") from None
        if not isinstance(value, dict):
            raise RuntimeError("Firecrawl returned an invalid JavaScript query result")
        return value
