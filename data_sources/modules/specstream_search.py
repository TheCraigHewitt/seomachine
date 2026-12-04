"""
SpecStream Web Search Integration

Live web search and page extraction for SEO research.
Complements DataForSEO SERP data with fast web search, competitor content
lookups, and full page text via the SpecStream API.
"""

import os
import requests
from typing import Dict, List, Optional, Any
from datetime import datetime


class SpecStreamSearch:
    """SpecStream web search client for content research and discovery"""

    BASE_URL = "https://api.specstream.ai"

    # Valid search speeds ("fast" is the cheaper tier)
    SPEEDS = ["fast", "default"]

    # Max URLs per extract request
    EXTRACT_BATCH_SIZE = 20

    def __init__(self, api_key: Optional[str] = None, timeout: int = 60):
        """
        Initialize SpecStream search client

        Args:
            api_key: SpecStream API key (defaults to SPECSTREAM_API_KEY env var)
            timeout: Request timeout in seconds
        """
        self.api_key = api_key or os.getenv("SPECSTREAM_API_KEY")

        if not self.api_key:
            raise ValueError(
                "SPECSTREAM_API_KEY must be set. Get your key from https://specstream.ai"
            )

        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        })

    def _post(self, endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Make POST request to the SpecStream API and return the data envelope"""
        url = f"{self.BASE_URL}{endpoint}"
        response = self.session.post(url, json=payload, timeout=self.timeout)

        if not response.ok:
            message = None
            try:
                error = response.json().get("error")
                if isinstance(error, dict):
                    message = error.get("message")
            except ValueError:
                pass
            raise RuntimeError(
                f"SpecStream API error ({response.status_code}): "
                f"{message or response.reason or 'request failed'}"
            )

        try:
            body = response.json()
        except ValueError:
            raise RuntimeError("SpecStream API returned a response that is not JSON")

        data = body.get("data") if isinstance(body, dict) else None
        return data if isinstance(data, dict) else {}

    def search(
        self,
        query: str,
        num_results: int = 10,
        speed: str = "fast",
        content_mode: str = "highlights",
        news: bool = False,
        include_domains: Optional[List[str]] = None,
        exclude_domains: Optional[List[str]] = None,
        country: Optional[str] = None,
        language: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Search the web using SpecStream

        Args:
            query: Search query
            num_results: Number of results to return (max 200)
            speed: 'fast' (default) or 'default'
            content_mode: 'highlights' (snippets), 'text' (full page text
                via extract), or 'none'
            news: Search news results only
            include_domains: Only include results from these domains
            exclude_domains: Exclude results from these domains
            country: Two-letter country code for localized results
            language: Two-letter language code

        Returns:
            Dict with search results and metadata
        """
        payload = {
            "q": query,
            "num": max(1, min(num_results, 200)),
            "speed": speed if speed in self.SPEEDS else "fast",
        }

        # Add optional filters
        if news:
            payload["news"] = True
        if include_domains:
            payload["include_domains"] = include_domains
        if exclude_domains:
            payload["exclude_domains"] = exclude_domains
        if country:
            payload["country"] = country
        if language:
            payload["language"] = language

        data = self._post("/v1/web-search", payload)
        results = self._process_results(data, content_mode)

        if content_mode == "text" and results:
            pages = self.extract([item["url"] for item in results])
            text_by_url = {page["url"]: page["content"] for page in pages["results"]}
            for item in results:
                item["content"] = text_by_url.get(item["url"], item.get("content", ""))

        return {
            "results": results,
            "total_results": len(results),
        }

    def extract(
        self,
        urls: List[str],
        output_format: str = "markdown",
    ) -> Dict[str, Any]:
        """
        Fetch the readable text of a list of pages

        Args:
            urls: Page URLs to read
            output_format: 'markdown' (default), 'text', or 'html'

        Returns:
            Dict with the pages that were read and the URLs that failed
        """
        pages = []
        failed = []

        for start in range(0, len(urls), self.EXTRACT_BATCH_SIZE):
            batch = urls[start:start + self.EXTRACT_BATCH_SIZE]
            data = self._post("/v1/extract", {"urls": batch, "format": output_format})

            for item in data.get("results") or []:
                if not isinstance(item, dict):
                    continue
                if item.get("status") != "ok":
                    failed.append({
                        "url": item.get("url", ""),
                        "reason": item.get("reason") or item.get("status"),
                    })
                    continue
                entry = {
                    "url": item.get("url", ""),
                    "title": item.get("title") or "No Title",
                    "content": item.get("text") or "",
                }
                if item.get("published"):
                    entry["published_date"] = item["published"]
                pages.append(entry)

        return {
            "results": pages,
            "failed": failed,
            "total_results": len(pages),
        }

    def find_competitor_content(
        self,
        topic: str,
        competitor_domains: List[str],
        num_results: int = 10,
    ) -> Dict[str, Any]:
        """
        Find competitor content on a specific topic

        Args:
            topic: Topic or keyword to search for
            competitor_domains: List of competitor domains to search within
            num_results: Number of results to return

        Returns:
            Dict with competitor content analysis
        """
        results = self.search(
            query=topic,
            num_results=num_results,
            include_domains=competitor_domains,
        )

        # Group by domain
        by_domain = {}
        for item in results.get("results", []):
            domain = self._extract_domain(item.get("url", ""))
            by_domain.setdefault(domain, []).append(item)

        return {
            "topic": topic,
            "competitor_domains": competitor_domains,
            "results_by_domain": by_domain,
            "total_results": len(results.get("results", [])),
        }

    def discover_content_ideas(
        self,
        seed_topic: str,
        num_results: int = 20,
        exclude_domains: Optional[List[str]] = None,
        news: bool = False,
    ) -> Dict[str, Any]:
        """
        Discover content ideas and articles on a topic

        Args:
            seed_topic: Topic to explore
            num_results: Number of results to return
            exclude_domains: Domains to exclude (e.g. your own)
            news: Only look at news results

        Returns:
            Dict with discovered content and ideas
        """
        results = self.search(
            query=seed_topic,
            num_results=num_results,
            exclude_domains=exclude_domains,
            news=news,
        )

        return {
            "topic": seed_topic,
            "articles_found": len(results.get("results", [])),
            "results": results.get("results", []),
        }

    def research_topic(
        self,
        topic: str,
        num_results: int = 10,
        include_news: bool = True,
    ) -> Dict[str, Any]:
        """
        Topic research combining a general and a news search

        Args:
            topic: Topic to research
            num_results: Results per search
            include_news: Include recent news articles

        Returns:
            Dict with categorized research results
        """
        research = {
            "topic": topic,
            "researched_at": datetime.now().isoformat(),
            "general": [],
            "news": [],
        }

        general = self.search(query=topic, num_results=num_results)
        research["general"] = general.get("results", [])

        if include_news:
            news = self.search(query=topic, num_results=num_results, news=True)
            research["news"] = news.get("results", [])

        return research

    def _process_results(
        self, data: Dict[str, Any], content_mode: str
    ) -> List[Dict[str, Any]]:
        """Process SpecStream search sources into a standard list format"""
        processed = []

        for source in data.get("sources") or []:
            if not isinstance(source, dict) or not source.get("url"):
                continue

            entry = {
                "title": source.get("title") or "No Title",
                "url": source["url"],
            }

            if content_mode != "none":
                snippet = source.get("snippet") or "\n".join(
                    source.get("highlights") or []
                )
                if snippet:
                    entry["content"] = snippet

            if source.get("published"):
                entry["published_date"] = source["published"]

            processed.append(entry)

        return processed

    @staticmethod
    def _extract_domain(url: str) -> str:
        """Extract domain from URL"""
        import urllib.parse
        parsed = urllib.parse.urlparse(url)
        return parsed.netloc.replace("www.", "")


# Example usage
if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv("data_sources/config/.env")

    specstream = SpecStreamSearch()

    print("Searching for podcast hosting content...")
    results = specstream.search(
        query="best podcast hosting platforms for beginners",
        num_results=5,
    )

    for result in results["results"]:
        print(f"\n{result['title']}")
        print(f"  {result['url']}")
        if result.get("content"):
            print(f"  {result['content'][:200]}...")

    print("\n\nReading the top result...")
    if results["results"]:
        pages = specstream.extract([results["results"][0]["url"]])
        for page in pages["results"]:
            print(f"  {page['title']}: {len(page['content'])} characters")
