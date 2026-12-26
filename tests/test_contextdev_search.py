import importlib.util
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import urllib3


MODULE_PATH = Path(__file__).resolve().parents[1] / "data_sources" / "modules" / "contextdev_search.py"
spec = importlib.util.spec_from_file_location("contextdev_under_test", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Unable to load {MODULE_PATH}")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
ContextDevSearch = module.ContextDevSearch


class ContextDevSearchTests(unittest.TestCase):
    def setUp(self):
        stub = patch("urllib3.request")
        self.request = stub.start()
        self.addCleanup(stub.stop)
        self.client = ContextDevSearch(" offline ")

    def search(self, **overrides):
        args = dict(topic=" Hosting ", competitor_domains=["Example.org", "other.test"],
                    language="de", start_date="2026-01-01", end_date="2026-01-31")
        return self.client.find_competitor_content(**{**args, **overrides})

    def respond(self, rows):
        self.request.return_value = urllib3.HTTPResponse(
            status=200, body=json.dumps({"results": rows}).encode()
        )

    def test_requires_valid_credentials(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                ContextDevSearch()
            os.environ["CONTEXT_DEV_API_KEY"] = "mock"
            ContextDevSearch()
            for key in ("", " ", "invalid\nkey", "invalid☃"):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    ContextDevSearch(key)
        self.request.assert_not_called()

    def test_validates_before_request(self):
        for field, values in {
            "topic": [" ", "a" * 501],
            "num_results": [0, 101, True, 1.5],
            "competitor_domains": [[], ["a.test"] * 101, [""], "a.test",
                                   ["-x.test"], ["x..test"], ["https://a.test/"]],
            "language": ["", "xx", "en-US"],
            "start_date": ["2026-02-01", "2026-01-32", "20260101"],
        }.items():
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.search(**{field: value})
        self.request.assert_not_called()

    def test_single_filtered_request(self):
        self.respond([])
        self.assertEqual(self.search()["total_results"], 0)
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.args, ("POST", "https://api.context.dev/v1/search"))
        options = self.request.call_args.kwargs
        self.assertEqual(options["headers"], {"Authorization": "Bearer offline"})
        self.assertEqual(options["json"], {
            "query": "Hosting", "limit": 10,
            "index": {"id": "web", "includeDomains": ["example.org", "other.test"],
                      "languages": ["de"], "date": {"from": "2026-01-01", "to": "2026-01-31"}},
        })
        self.assertFalse(options["redirect"])
        self.assertFalse(options["retries"])
        self.assertEqual(options["timeout"].read_timeout, 30)

    def test_groups_unique_links_by_closest_competitor(self):
        page = dict(url="https://blog.example.org/post", title="News",
                    description="Summary", published_at="2026-01-11T00:00:00Z")
        self.respond([None, {}, page, page, dict(page, url="https://notexample.org/"),
                      dict(page, url="https://["), dict(page, url="file://example.org/"),
                      dict(page, url="https://example.org/private", published_at=None)])
        report = self.search(competitor_domains=["example.org", "blog.example.org", "example.org"])
        self.assertEqual(report["total_results"], 1)
        self.assertEqual(report["results_by_domain"], {"example.org": [], "blog.example.org": [page]})

    def test_invalid_links_and_utc_boundaries(self):
        rows = [
            ("https://other.test\\.example.org/x", "2026-01-20T00:00:00Z"),
            ("https://example.org:invalid/x", "2026-01-20T00:00:00Z"),
            ("https://example.org/trail", ""),
            ("https://example.org/outside", "2025-01-01T00:00:00Z"),
            ("https://example.org/a", "2026-01-01T00:00:00+01:00"),
            ("https://example.org/a", "2026-01-01T00:00:00Z"),
            ("https://example.org/b", "2026-02-01T00:59:59+01:00"),
        ]
        self.respond([dict(url=url, published_at=stamp) for url, stamp in rows])
        pages = self.search()["results_by_domain"]["example.org"]
        self.assertEqual([p["url"] for p in pages], [url for url, _ in rows[-2:]])
        self.assertEqual(pages[0]["published_at"], rows[-2][1])

    def test_maximum_limits_and_one_day(self):
        self.respond([])
        domains = [f"site{i}.test" for i in range(100)]
        self.search(topic="a" * 500, num_results=100, language="haw",
                    competitor_domains=domains, end_date="2026-01-01")
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.kwargs["json"], {
            "query": "a" * 500, "limit": 100,
            "index": {"id": "web", "includeDomains": domains, "languages": ["haw"],
                      "date": {"from": "2026-01-01", "to": "2026-01-01"}},
        })

    def test_errors_do_not_retry_or_echo_sensitive_data(self):
        for status in (301, 401, 429, 503):
            with self.subTest(status=status):
                self.request.reset_mock()
                self.request.return_value = urllib3.HTTPResponse(status=status, body=b"offline")
                with self.assertRaisesRegex(RuntimeError, rf"^Context.dev search failed \(HTTP {status}\)$"):
                    self.search()
                self.request.assert_called_once()
        self.request.side_effect = urllib3.exceptions.HTTPError("offline")
        with self.assertRaisesRegex(RuntimeError, "^Context.dev search request failed$"):
            self.search()

    def test_invalid_responses_are_not_empty_reports(self):
        for body in (b"not JSON", b"{}", b"null", b'{"results": {}}'):
            self.request.return_value = urllib3.HTTPResponse(status=200, body=body)
            with self.subTest(body=body), self.assertRaises(RuntimeError):
                self.search()


if __name__ == "__main__":
    unittest.main()
