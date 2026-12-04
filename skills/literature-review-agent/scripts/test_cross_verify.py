#!/usr/bin/env python3
"""
test_cross_verify.py — what counts as a verified citation. HTTP is mocked at
urlopen, including real 404s; nothing touches the network.

    python3 skills/literature-review-agent/scripts/test_cross_verify.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cross_verify  # noqa: E402
import crossref_client  # noqa: E402

PPO = "Proximal Policy Optimization Algorithms"
PPO_ID = "1707.06347"
PPO_DOI = f"10.48550/arXiv.{PPO_ID}"
FAKE = "A Survey of Hallucination Mitigation in Large Language Models"
# The nearest real papers the live indices return for that invented title.
NEAR_CROSSREF = "Explainable Hallucination Mitigation in Large Language Models: A Survey"
NEAR_OPENALEX = "A Comprehensive Survey of Hallucination Mitigation Techniques in Large Language Models"


def work(title, doi, year=2017, **extra):
    return {"title": title, "doi": doi, "year": year, **extra}


class FakeIndices:
    """Each index holds a list of works. Unknown DOIs 404; title search returns
    everything the index holds, as the real ones return their nearest papers."""

    def __init__(self, crossref=(), openalex=(), s2=(), down=()):
        self.crossref, self.openalex, self.s2, self.down = crossref, openalex, s2, down
        self.hosts = []

    def _crossref(self, w):
        return {"DOI": w["doi"], "title": [w["title"]], "issued": {"date-parts": [[w["year"]]]},
                "updated-by": w.get("updates", [])}

    def _openalex(self, w):
        return {"id": "W1", "title": w["title"], "doi": f"https://doi.org/{w['doi']}",
                "publication_year": w["year"]}

    def __call__(self, request, timeout=None):
        url = urllib.parse.urlparse(request.full_url)
        self.hosts.append(url.netloc)
        if url.netloc in self.down:
            raise urllib.error.URLError("down")
        if url.netloc == "api.semanticscholar.org":
            body = {"data": [{"title": w["title"], "year": w["year"],
                              "externalIds": {"ArXiv": w["arxiv"]}} for w in self.s2]}
            return io.BytesIO(json.dumps(body).encode())
        is_crossref = url.netloc == "api.crossref.org"
        works, render = ((self.crossref, self._crossref) if is_crossref
                         else (self.openalex, self._openalex))
        if url.path == "/works":
            hits = [render(w) for w in works]
            body = {"message": {"items": hits}} if is_crossref else {"results": hits}
            return io.BytesIO(json.dumps(body).encode())
        doi = urllib.parse.unquote(url.path[len("/works/"):]).removeprefix("doi:")
        for w in works:
            if w["doi"].lower() == doi.lower():
                body = {"message": render(w)} if is_crossref else render(w)
                return io.BytesIO(json.dumps(body).encode())
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, None)


class TestVerified(unittest.TestCase):
    def verify(self, fake, title=PPO, year=2017, **external_ids):
        paper = {"title": title, "year": year, "bibtex_key": "key", "paperId": "a" * 40,
                 "externalIds": external_ids}
        with tempfile.TemporaryDirectory() as d:
            pool = os.path.join(d, "pool.json")
            with open(pool, "w") as f:
                json.dump({"papers": [paper]}, f)
            argv = ["cross_verify.py", "--pool", pool, "--inplace", "--sleep", "0"]
            with mock.patch("urllib.request.urlopen", fake), mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cross_verify.main()
            with open(pool) as f:
                verdict = json.load(f)["papers"][0]["cross_verification"]
            with open(os.path.join(d, "cross_verification_report.json")) as f:
                report = json.load(f)
        return code, verdict, report

    def test_crossref_404_is_no_result(self):
        with mock.patch("urllib.request.urlopen", FakeIndices()):
            self.assertEqual(crossref_client.lookup_doi(PPO_DOI)["data"], [])

    def test_doi_missing_from_crossref_is_found_by_title(self):
        fake = FakeIndices(crossref=[work("Something Else", "10.1/x"), work(PPO, "10.1109/ppo")])
        code, verdict, _ = self.verify(fake, DOI=PPO_DOI)
        self.assertEqual((code, verdict["confidence"]), (0, "high"))
        crossref = verdict["per_index"]["crossref"]
        self.assertEqual((crossref["via"], crossref["matched_doi"], crossref["doi_state"]),
                         ("title", "10.1109/ppo", "preprint"))

    def test_retraction_is_seen_through_the_title_search(self):
        notice = {"type": "retraction", "DOI": "10.1109/notice"}
        fake = FakeIndices(crossref=[work("RETRACTED: " + PPO, "10.1109/ppo", updates=[notice])],
                           openalex=[work(PPO, PPO_DOI)])
        code, verdict, _ = self.verify(fake, DOI=PPO_DOI)
        self.assertEqual((code, verdict["retracted"]), (1, True))

    def test_fabricated_citation_is_flagged(self):
        fake = FakeIndices(crossref=[work(NEAR_CROSSREF, "10.1/near", 2025)],
                           openalex=[work(NEAR_OPENALEX, "10.48550/arxiv.2401.01313", 2024)],
                           s2=[work(NEAR_OPENALEX, "", 2024, arxiv="2401.01313")])
        self.assertGreater(cross_verify.title_ratio(FAKE, NEAR_OPENALEX), 70)
        for ids in ({"DOI": "10.1234/made.up"}, {"DOI": "10.48550/arXiv.2499.99999"},
                    {"ArXiv": "2499.99999"}, {}):
            with self.subTest(ids=ids):
                code, verdict, report = self.verify(fake, title=FAKE, year=2024, **ids)
                self.assertEqual((code, verdict["confidence"]), (1, "low"))
                self.assertEqual(report["flagged"][0]["bibtex_key"], "key")

    def test_fabricated_title_on_a_real_identifier_is_flagged(self):
        fake = FakeIndices(crossref=[work("Deep Learning", "10.1038/nature14539", 2015)],
                           openalex=[work("Deep Learning", "10.1038/nature14539", 2015)],
                           s2=[work(PPO, "", arxiv=PPO_ID)])
        for ids in ({"DOI": "10.1038/nature14539"}, {"ArXiv": PPO_ID}):
            with self.subTest(ids=ids):
                self.assertEqual(self.verify(fake, title=FAKE, **ids)[1]["confidence"], "low")

    def test_arxiv_only_paper_verified_by_openalex(self):
        fake = FakeIndices(crossref=[work("LogPPO: Proximal Policy Things", "10.3390/x", 2025)],
                           openalex=[work(PPO, PPO_DOI)])
        code, verdict, _ = self.verify(fake, DOI=PPO_DOI, ArXiv=PPO_ID)
        self.assertEqual((code, verdict["confidence"], verdict["indices_found"]),
                         (0, "high", ["openalex"]))
        self.assertNotIn("api.semanticscholar.org", fake.hosts)  # only asked when needed

    def test_arxiv_id_without_doi_is_looked_up_by_its_arxiv_doi(self):
        # Retitled between versions: below the title-search bar, fine for an exact id.
        cited = "Credential Leakage in LLM Agent Skills: A Large-Scale Empirical Study"
        indexed = "How Your Credentials Are Leaked by LLM Agent Skills: An Empirical Study"
        fake = FakeIndices(openalex=[work(indexed, "10.48550/arxiv.2604.03070", 2026)])
        code, verdict, _ = self.verify(fake, title=cited, year=2026, ArXiv="2604.03070v1")
        self.assertEqual((code, verdict["confidence"]), (0, "high"))
        self.assertEqual(verdict["per_index"]["openalex"]["via"], "doi")

    def test_arxiv_only_paper_verified_by_semantic_scholar(self):
        fake = FakeIndices(s2=[work("Other", "", arxiv="1.1"), work(PPO, "", arxiv=PPO_ID)])
        for ids in ({"ArXiv": PPO_ID + "v2"}, {"DOI": PPO_DOI}):
            with self.subTest(ids=ids):
                code, verdict, report = self.verify(fake, **ids)
                self.assertEqual((code, verdict["confidence"], verdict["indices_found"]),
                                 (0, "high", ["semanticscholar"]))
                self.assertIn("semanticscholar", report["indices_checked"])

    def test_semantic_scholar_down_is_reported_not_assumed(self):
        fake = FakeIndices(down=["api.semanticscholar.org"])
        code, verdict, report = self.verify(fake, ArXiv=PPO_ID)
        self.assertEqual((code, verdict["confidence"]), (1, "low"))
        self.assertEqual(report["indices_unavailable"], ["semanticscholar"])

    def test_doi_match_outranks_a_reprint_found_by_title(self):
        fake = FakeIndices(crossref=[work(PPO, "10.1/reprint", 2023)],
                           openalex=[work(PPO, "10.5555/ppo")])
        self.assertEqual(self.verify(fake, DOI="10.5555/ppo")[1]["confidence"], "high")

    def test_wrong_doi_on_a_real_title_is_still_a_conflict(self):
        fake = FakeIndices(crossref=[work(PPO, "10.1/right")])
        self.assertEqual(self.verify(fake, DOI="10.1/wrong")[1]["confidence"], "conflict")

    def test_missing_subtitle_still_fits_the_doi(self):
        title = "BERT: Pre-training of Deep Bidirectional Transformers"
        fake = FakeIndices(crossref=[work("BERT", "10.1/bert")])
        self.assertEqual(self.verify(fake, title=title, DOI="10.1/bert")[1]["confidence"], "high")


if __name__ == "__main__":
    unittest.main(verbosity=2)
