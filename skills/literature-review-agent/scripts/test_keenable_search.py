#!/usr/bin/env python3
"""
test_keenable_search.py — request shape of the optional Keenable backend, with
and without `objective`. urlopen is mocked; nothing touches the network.

    python3 skills/literature-review-agent/scripts/test_keenable_search.py
"""
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keenable_search  # noqa: E402

RESULT = {"results": [{"title": "T", "url": "https://example.org/a", "snippet": "s"}]}


def body_of(req):
    return json.loads(req.data.decode("utf-8"))


class ObjectiveRequestTests(unittest.TestCase):
    def test_without_objective_body_is_unchanged(self):
        req = keenable_search.build_request("sparse attention", 10, None)
        self.assertEqual(req.data, json.dumps({"query": "sparse attention", "max_results": 10}).encode())

    def test_blank_objective_is_not_sent(self):
        for blank in (None, "", "   ", "\n\t"):
            req = keenable_search.build_request("q", 5, None, blank)
            self.assertEqual(body_of(req), {"query": "q", "max_results": 5})

    def test_objective_is_trimmed_and_sent(self):
        req = keenable_search.build_request("q", 5, None, "  Find the 2024 survey.  ")
        self.assertEqual(body_of(req), {"query": "q", "max_results": 5, "objective": "Find the 2024 survey."})

    def test_objective_is_capped_at_1000_chars(self):
        req = keenable_search.build_request("q", 5, "k", "é" * 1500)
        self.assertEqual(len(body_of(req)["objective"]), 1000)

    def test_headers_and_endpoint_unchanged_by_objective(self):
        for key, url in ((None, keenable_search.KEENABLE_PUBLIC_ENDPOINT),
                         ("k", keenable_search.KEENABLE_KEYED_ENDPOINT)):
            plain = keenable_search.build_request("q", 5, key)
            with_obj = keenable_search.build_request("q", 5, key, "goal")
            self.assertEqual(plain.full_url, url)
            self.assertEqual(with_obj.full_url, url)
            self.assertEqual(plain.headers, with_obj.headers)
            self.assertEqual(with_obj.get_header("X-keenable-title"), "PaperOrchestra")

    def test_cli_flag_reaches_the_request(self):
        seen = []

        def fake_urlopen(req, timeout=None):
            seen.append(req)
            return io.BytesIO(json.dumps(RESULT).encode())

        argv = ["keenable_search.py", "--query", "q", "--objective", "Find the survey."]
        with mock.patch.dict(os.environ, {}, clear=False), \
                mock.patch.object(sys, "argv", argv), \
                mock.patch.object(keenable_search.urllib.request, "urlopen", fake_urlopen), \
                mock.patch.object(sys, "stdout", io.StringIO()):
            os.environ.pop("KEENABLE_API_KEY", None)
            self.assertEqual(keenable_search.main(), 0)
        self.assertEqual(body_of(seen[0])["objective"], "Find the survey.")

    def test_help_carries_the_guidance(self):
        self.assertIn("At most 1,000 characters.", keenable_search.OBJECTIVE_HELP)


class OtherBackendsUntouched(unittest.TestCase):
    def test_other_backends_have_no_objective_option(self):
        for mod in ("tavily_search", "exa_search", "serply_search"):
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), mod + ".py")
            with open(path, encoding="utf-8") as f:
                self.assertNotIn("objective", f.read(), mod)


if __name__ == "__main__":
    unittest.main()
