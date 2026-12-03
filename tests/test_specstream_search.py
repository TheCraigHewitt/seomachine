import importlib.util
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


MODULES_DIR = Path(__file__).resolve().parents[1] / "data_sources" / "modules"


def load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, MODULES_DIR / filename)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {filename}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


specstream_module = load_module("specstream_search_under_test", "specstream_search.py")


class FakeResponse:
    def __init__(self, status_code=200, payload=None, reason="OK"):
        self.status_code = status_code
        self.ok = status_code < 400
        self.reason = reason
        self._payload = payload

    def json(self):
        if self._payload is None:
            raise ValueError("No JSON")
        return self._payload


class SpecStreamSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = specstream_module.SpecStreamSearch(api_key="test-key")
        self.calls = []
        self.responses = []

        def fake_post(url, json=None, timeout=None):
            self.calls.append({"url": url, "json": json, "timeout": timeout})
            return self.responses.pop(0)

        self.client.session.post = fake_post

    def test_search_sends_bearer_auth_and_fast_speed(self):
        self.responses.append(FakeResponse(payload={"data": {"sources": []}}))

        self.client.search("podcast hosting", num_results=5)

        call = self.calls[0]
        self.assertEqual(call["url"], "https://api.specstream.ai/v1/web-search")
        self.assertEqual(call["json"], {"q": "podcast hosting", "num": 5, "speed": "fast"})
        self.assertEqual(
            self.client.session.headers["Authorization"], "Bearer test-key"
        )

    def test_search_passes_filters_and_clamps_num(self):
        self.responses.append(FakeResponse(payload={"data": {"sources": []}}))

        self.client.search(
            "podcast hosting",
            num_results=500,
            news=True,
            include_domains=["a.com"],
            exclude_domains=["b.com"],
            country="us",
        )

        payload = self.calls[0]["json"]
        self.assertEqual(payload["num"], 200)
        self.assertTrue(payload["news"])
        self.assertEqual(payload["include_domains"], ["a.com"])
        self.assertEqual(payload["exclude_domains"], ["b.com"])
        self.assertEqual(payload["country"], "us")

    def test_search_parses_data_envelope(self):
        self.responses.append(
            FakeResponse(
                payload={
                    "data": {
                        "request_id": "req_1",
                        "sources": [
                            {
                                "url": "https://example.com/a",
                                "title": "Guide A",
                                "snippet": "Snippet A",
                                "published": "2026-11-30",
                            },
                            {
                                "url": "https://example.com/b",
                                "title": "Guide B",
                                "snippet": "",
                                "highlights": ["First", "Second"],
                                "published": None,
                            },
                            {"title": "No URL", "snippet": "skipped"},
                        ],
                    }
                }
            )
        )

        result = self.client.search("podcast hosting")

        self.assertEqual(result["total_results"], 2)
        self.assertEqual(
            result["results"],
            [
                {
                    "title": "Guide A",
                    "url": "https://example.com/a",
                    "content": "Snippet A",
                    "published_date": "2026-11-30",
                },
                {
                    "title": "Guide B",
                    "url": "https://example.com/b",
                    "content": "First\nSecond",
                },
            ],
        )

    def test_search_handles_missing_sources(self):
        self.responses.append(FakeResponse(payload={"data": {}}))

        result = self.client.search("podcast hosting")

        self.assertEqual(result, {"results": [], "total_results": 0})

    def test_search_handles_invalid_payload(self):
        self.responses.append(FakeResponse(payload=["not", "an", "object"]))
        self.responses.append(FakeResponse(payload=None))

        self.assertEqual(
            self.client.search("podcast hosting"), {"results": [], "total_results": 0}
        )
        with self.assertRaises(RuntimeError) as ctx:
            self.client.search("podcast hosting")

        self.assertIn("not JSON", str(ctx.exception))

    def test_http_error_surfaces_api_message(self):
        self.responses.append(
            FakeResponse(
                status_code=401,
                reason="Unauthorized",
                payload={"error": {"code": "unauthorized", "message": "Invalid API key"}},
            )
        )

        with self.assertRaises(RuntimeError) as ctx:
            self.client.search("podcast hosting")

        self.assertIn("401", str(ctx.exception))
        self.assertIn("Invalid API key", str(ctx.exception))

    def test_http_error_without_json_falls_back_to_status(self):
        self.responses.append(FakeResponse(status_code=502, reason="Bad Gateway"))

        with self.assertRaises(RuntimeError) as ctx:
            self.client.search("podcast hosting")

        self.assertIn("502", str(ctx.exception))
        self.assertIn("Bad Gateway", str(ctx.exception))

    def test_extract_keeps_only_ok_results(self):
        self.responses.append(
            FakeResponse(
                payload={
                    "data": {
                        "results": [
                            {
                                "url": "https://example.com/a",
                                "status": "ok",
                                "title": "Guide A",
                                "text": "# Guide A",
                            },
                            {
                                "url": "https://example.com/bad",
                                "status": "failed",
                                "reason": "timeout",
                                "text": "",
                            },
                        ]
                    }
                }
            )
        )

        result = self.client.extract(["https://example.com/a", "https://example.com/bad"])

        self.assertEqual(
            self.calls[0]["json"],
            {
                "urls": ["https://example.com/a", "https://example.com/bad"],
                "format": "markdown",
            },
        )
        self.assertEqual(self.calls[0]["url"], "https://api.specstream.ai/v1/extract")
        self.assertEqual(result["total_results"], 1)
        self.assertEqual(result["results"][0]["content"], "# Guide A")
        self.assertEqual(
            result["failed"], [{"url": "https://example.com/bad", "reason": "timeout"}]
        )

    def test_extract_batches_twenty_urls_per_request(self):
        urls = [f"https://example.com/{i}" for i in range(25)]
        self.responses.extend(
            [
                FakeResponse(payload={"data": {"results": []}}),
                FakeResponse(payload={"data": {"results": []}}),
            ]
        )

        self.client.extract(urls)

        self.assertEqual([len(c["json"]["urls"]) for c in self.calls], [20, 5])

    def test_text_mode_replaces_snippets_with_page_text(self):
        self.responses.extend(
            [
                FakeResponse(
                    payload={
                        "data": {
                            "sources": [
                                {"url": "https://example.com/a", "title": "A", "snippet": "s"}
                            ]
                        }
                    }
                ),
                FakeResponse(
                    payload={
                        "data": {
                            "results": [
                                {
                                    "url": "https://example.com/a",
                                    "status": "ok",
                                    "title": "A",
                                    "text": "full page",
                                }
                            ]
                        }
                    }
                ),
            ]
        )

        result = self.client.search("podcast hosting", content_mode="text")

        self.assertEqual(result["results"][0]["content"], "full page")
        self.assertEqual(self.calls[1]["json"]["urls"], ["https://example.com/a"])

    def test_find_competitor_content_groups_by_domain(self):
        self.responses.append(
            FakeResponse(
                payload={
                    "data": {
                        "sources": [
                            {"url": "https://www.a.com/1", "title": "1"},
                            {"url": "https://b.com/2", "title": "2"},
                            {"url": "https://a.com/3", "title": "3"},
                        ]
                    }
                }
            )
        )

        result = self.client.find_competitor_content("podcasts", ["a.com", "b.com"])

        self.assertEqual(self.calls[0]["json"]["include_domains"], ["a.com", "b.com"])
        self.assertEqual(len(result["results_by_domain"]["a.com"]), 2)
        self.assertEqual(len(result["results_by_domain"]["b.com"]), 1)
        self.assertEqual(result["total_results"], 3)


class SpecStreamSearchKeyTests(unittest.TestCase):
    def test_missing_key_raises_without_network(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            specstream_module.requests, "Session"
        ) as session:
            with self.assertRaises(ValueError) as ctx:
                specstream_module.SpecStreamSearch()

        self.assertIn("SPECSTREAM_API_KEY", str(ctx.exception))
        session.assert_not_called()

    def test_key_is_read_from_environment(self):
        with mock.patch.dict(os.environ, {"SPECSTREAM_API_KEY": "env-key"}, clear=True):
            client = specstream_module.SpecStreamSearch()

        self.assertEqual(client.session.headers["Authorization"], "Bearer env-key")


def load_data_aggregator_module():
    stubs = {}
    for module_name, class_name in [
        ("google_analytics", "GoogleAnalytics"),
        ("google_search_console", "GoogleSearchConsole"),
        ("dataforseo", "DataForSEO"),
        ("exa_search", "ExaSearch"),
    ]:
        stub = types.ModuleType(module_name)
        setattr(stub, class_name, mock.MagicMock(name=class_name))
        stubs[module_name] = stub
    stubs["specstream_search"] = specstream_module

    with mock.patch.dict(sys.modules, stubs):
        return load_module("data_aggregator_under_test", "data_aggregator.py")


class DataAggregatorSpecStreamTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = load_data_aggregator_module()
        self.module.load_dotenv = lambda *args, **kwargs: None

    def test_specstream_disabled_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            aggregator = self.module.DataAggregator()

        self.assertIsNone(aggregator.specstream)

    def test_specstream_enabled_with_key(self):
        with mock.patch.dict(os.environ, {"SPECSTREAM_API_KEY": "test-key"}, clear=True):
            aggregator = self.module.DataAggregator()

        self.assertIsInstance(aggregator.specstream, specstream_module.SpecStreamSearch)


if __name__ == "__main__":
    unittest.main()
