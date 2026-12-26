"""Optional, language-filtered competitor research with Context.dev web search."""

import os
import re
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import urllib3


_LANGUAGES = set(
    "am ar az be bg bn ca ceb cs cy da de el en es et eu fa fi fr gu ha haw he hi hr "
    "hu hy id is it ja ka kk kn ko ku ky lo lt lv mk ml mn mr ms ne nl no or pa pl "
    "ps pt ro ru sk sl so sq sr sv sw ta te th tl tr uk ur uz vi yo zh".split()
)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _matching_domain(item, groups, start, end):
    """Keep only dated HTTP links within the requested sites and UTC window."""
    if not isinstance(item, dict):
        return None
    url, stamp = item.get("url"), item.get("published_at")
    if not isinstance(url, str) or not isinstance(stamp, str) or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        page = urlsplit(url)
        host = page.hostname
        if page.scheme not in ("http", "https") or not host or page.username is not None:
            return None
        if page.port == 0:
            return None
        published = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if published.tzinfo is None:
            return None
        day = published.astimezone(timezone.utc).date().isoformat()
    except (ValueError, OverflowError):
        return None
    if not start <= day <= end:
        return None
    # The most specific requested domain owns overlapping subdomains.
    while host not in groups and "." in host:
        host = host.split(".", 1)[1]
    return host if host in groups else None


class ContextDevSearch:
    """Search selected publishers without changing the SERP or analytics pipeline."""

    def __init__(self, api_key: Optional[str] = None):
        key = os.getenv("CONTEXT_DEV_API_KEY", "") if api_key is None else api_key
        self._key = key.strip()
        if not re.fullmatch(r"[!-~]+", self._key):
            raise ValueError("Set a valid CONTEXT_DEV_API_KEY")

    def find_competitor_content(
        self,
        topic: str,
        competitor_domains: List[str],
        *,
        language: str,
        start_date: str,
        end_date: str,
        num_results: int = 10,
    ) -> Dict[str, Any]:
        """Group one page of search results by competitor, including subdomains.

        Dates are inclusive UTC publication days (YYYY-MM-DD). The result limit
        applies to the whole query, not each site. A search consumes API credits.
        """
        topic = topic.strip()
        if not 1 <= len(topic) <= 500:
            raise ValueError("Topic must be 1 to 500 characters")
        if type(num_results) is not int or not 1 <= num_results <= 100:
            raise ValueError("num_results must be an integer from 1 to 100")
        if language not in _LANGUAGES:
            raise ValueError("Unsupported Context.dev web language")
        if not isinstance(competitor_domains, list) or not 1 <= len(competitor_domains) <= 100:
            raise ValueError("Provide 1 to 100 competitor domains")
        domains = list(dict.fromkeys(d.lower().strip() for d in competitor_domains))
        for domain in domains:
            if (len(domain) > 253 or "." not in domain
                    or not all(_LABEL.fullmatch(label) for label in domain.split("."))):
                raise ValueError("Use bare domains, not URLs")
        for day in (start_date, end_date):
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError("Use YYYY-MM-DD dates")
        if start_date > end_date:
            raise ValueError("start_date must not follow end_date")

        body = {
            "query": topic,
            "limit": num_results,
            "index": {
                "id": "web",
                "includeDomains": domains,
                "languages": [language],
                "date": {"from": start_date, "to": end_date},
            },
        }
        try:
            response = urllib3.request(
                "POST", "https://api.context.dev/v1/search",
                headers={"Authorization": f"Bearer {self._key}"},
                json=body, timeout=urllib3.Timeout(connect=5, read=30),
                redirect=False, retries=False,
            )
        except (urllib3.exceptions.HTTPError, OSError):
            raise RuntimeError("Context.dev search request failed") from None
        if response.status != 200:
            raise RuntimeError(f"Context.dev search failed (HTTP {response.status})")
        try:
            results = response.json()["results"]
        except (ValueError, KeyError, TypeError):
            raise RuntimeError("Invalid Context.dev search response") from None
        if not isinstance(results, list):
            raise RuntimeError("Invalid Context.dev search results")

        by_domain = {domain: [] for domain in domains}
        seen = set()
        for item in results:
            host = _matching_domain(item, by_domain, start_date, end_date)
            if host and item["url"] not in seen:
                by_domain[host].append({
                    "url": item["url"],
                    "title": item.get("title"),
                    "description": item.get("description"),
                    "published_at": item["published_at"],
                })
                seen.add(item["url"])
        return {
            "topic": topic,
            "competitor_domains": domains,
            "results_by_domain": by_domain,
            "total_results": len(seen),
        }
