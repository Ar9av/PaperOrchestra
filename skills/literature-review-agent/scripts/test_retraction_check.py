#!/usr/bin/env python3
"""
test_retraction_check.py — retraction handling in the Crossref and OpenAlex
clients and in cross_verify.py. HTTP is mocked; nothing touches the network.

    python3 skills/literature-review-agent/scripts/test_retraction_check.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cross_verify  # noqa: E402
import crossref_client  # noqa: E402
import openalex_client  # noqa: E402

TITLE = "Ileal-lymphoid-nodular hyperplasia and developmental disorder in children"
DOI = "10.1016/s0140-6736(97)11096-0"
NOTICE = "10.1016/s0140-6736(10)60175-4"


def update(kind, doi=NOTICE, date=(2010, 2, 6)):
    return {"DOI": doi, "type": kind, "label": kind.title(), "source": "retraction-watch",
            "updated": {"date-parts": [list(date)]}}


def crossref_work(title=TITLE, doi=DOI, updates=None):
    work = {"DOI": doi.upper(), "title": [title], "type": "journal-article",
            "issued": {"date-parts": [[1998, 2]]}}
    if updates is not None:
        work["updated-by"] = updates
    return work


def openalex_work(title=TITLE, doi=DOI, retracted=False):
    return {"id": "https://openalex.org/W1", "title": title, "doi": f"https://doi.org/{doi}",
            "publication_year": 1998, "is_retracted": retracted}


class FakeHTTP:
    """Stands in for urlopen: serves one work per index and records the URLs."""

    def __init__(self, crossref, openalex):
        self.works = {"api.crossref.org": crossref, "api.openalex.org": openalex}
        self.urls = []

    def __call__(self, request, timeout=None):
        self.urls.append(request.full_url)
        url = urllib.parse.urlparse(request.full_url)
        work = self.works[url.netloc]
        is_search = url.path == "/works"
        if url.netloc == "api.crossref.org":
            body = {"message": {"items": [work]} if is_search else work}
        else:
            body = {"results": [work]} if is_search else work
        return io.BytesIO(json.dumps(body).encode())


def patched(fake):
    return mock.patch("urllib.request.urlopen", fake)


class TestClients(unittest.TestCase):
    def test_openalex_keeps_is_retracted(self):
        with patched(FakeHTTP(None, openalex_work(retracted=True))):
            self.assertIs(openalex_client.lookup_doi(DOI)["data"][0]["is_retracted"], True)
            self.assertIs(openalex_client.search(TITLE, 5)["data"][0]["is_retracted"], True)
        self.assertIs(openalex_client._normalize_work({"title": "x"})["is_retracted"], False)

    def test_crossref_keeps_retraction_notices_only(self):
        work = crossref_work(updates=[update("correction"), update("retraction"),
                                      update("expression_of_concern"), update("withdrawal")])
        with patched(FakeHTTP(work, None)):
            notices = crossref_client.lookup_doi(DOI)["data"][0]["retraction_notices"]
        self.assertEqual([n["type"] for n in notices], ["retraction", "withdrawal"])
        self.assertEqual(notices[0], {"type": "retraction", "doi": NOTICE, "date": "2010-02-06",
                                      "source": "retraction-watch"})

    def test_crossref_search_requests_updated_by(self):
        fake = FakeHTTP(crossref_work(updates=[update("retraction")]), None)
        with patched(fake):
            hit = crossref_client.search(TITLE, 5)["data"][0]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(fake.urls[0]).query)
        self.assertIn("updated-by", query["select"][0].split(","))
        self.assertEqual(len(hit["retraction_notices"]), 1)

    def test_crossref_tolerates_sparse_updates(self):
        for updates in (None, [], [{}], [{"type": "retraction"}],
                        [{"type": "retraction", "updated": {"date-parts": [[None]]}}]):
            with self.subTest(updates=updates):
                crossref_client._normalize_work(crossref_work(updates=updates))


class TestCrossVerify(unittest.TestCase):
    def run_verify(self, crossref, openalex, with_doi=True):
        paper = {"title": TITLE, "year": 1998, "bibtex_key": "w1998ileal"}
        if with_doi:
            paper["externalIds"] = {"DOI": DOI}
        with tempfile.TemporaryDirectory() as d:
            pool_path = os.path.join(d, "pool.json")
            with open(pool_path, "w") as f:
                json.dump({"papers": [paper]}, f)
            out = io.StringIO()
            argv = ["cross_verify.py", "--pool", pool_path, "--inplace", "--sleep", "0"]
            with patched(FakeHTTP(crossref, openalex)), mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(out):
                code = cross_verify.main()
            with open(pool_path) as f:
                annotated = json.load(f)["papers"][0]["cross_verification"]
            with open(os.path.join(d, "cross_verification_report.json")) as f:
                report = json.load(f)
        return code, out.getvalue(), annotated, report

    def test_clean_paper_is_not_flagged(self):
        code, out, annotated, report = self.run_verify(
            crossref_work(updates=[update("correction")]), openalex_work())
        self.assertEqual(code, 0, out)
        self.assertFalse(annotated["retracted"])
        self.assertEqual((report["flagged"], report["retracted_count"]), ([], 0))

    def test_retracted_paper_is_flagged_even_at_high_confidence(self):
        code, out, annotated, report = self.run_verify(
            crossref_work("RETRACTED: " + TITLE, updates=[update("retraction")]),
            openalex_work("RETRACTED: " + TITLE, retracted=True))
        self.assertEqual(code, 1)
        self.assertEqual((annotated["confidence"], annotated["retracted"]), ("high", True))
        self.assertEqual(report["retracted_count"], 1)
        self.assertTrue(report["flagged"][0]["retracted"])
        self.assertIn("[RETRACTED] w1998ileal", out)
        self.assertIn(f"RETRACTED per crossref: retraction 2010-02-06 (notice {NOTICE})", out)
        self.assertIn("RETRACTED per openalex: marked as retracted", out)

    def test_either_index_is_enough(self):
        for crossref, openalex in [
            (crossref_work(updates=[update("withdrawal")]), openalex_work()),
            (crossref_work(), openalex_work(retracted=True)),
        ]:
            code, _, annotated, _ = self.run_verify(crossref, openalex)
            self.assertEqual((code, annotated["retracted"]), (1, True))

    def test_title_match_flags_but_asks_for_confirmation(self):
        _, out, annotated, _ = self.run_verify(
            crossref_work("RETRACTED ARTICLE: " + TITLE, updates=[update("retraction")]),
            openalex_work(), with_doi=False)
        self.assertTrue(annotated["retracted"])
        self.assertIn("matched by title, confirm", out)

    def test_similar_title_does_not_taint_the_paper(self):
        other = "Ileal hyperplasia and developmental disorder in adults"
        _, _, annotated, _ = self.run_verify(
            crossref_work(other, "10.1/other", [update("retraction")]),
            openalex_work(other, "10.1/other", retracted=True), with_doi=False)
        self.assertFalse(annotated["per_index"]["crossref"]["strong"])
        self.assertFalse(annotated["retracted"])

    def test_label_is_stripped_only_as_a_label(self):
        strip = cross_verify._strip_retraction_label
        for labelled in ("RETRACTED: Foo", "Retracted Article: Foo", "[Retracted] Foo",
                         "WITHDRAWN: Foo"):
            self.assertEqual(strip(labelled), "Foo")
        self.assertEqual(strip("Retracted papers keep being cited"),
                         "Retracted papers keep being cited")


if __name__ == "__main__":
    unittest.main(verbosity=2)
