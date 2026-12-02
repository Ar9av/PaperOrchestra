#!/usr/bin/env python3
"""Tests for log_provenance, metric_sanity, redaction_scan and the \\jscore skip. Stdlib only:
    python3 skills/claim-evidence-audit/scripts/test_evidence_gates.py"""
import os, tempfile, unittest

import log_provenance as lp
import metric_sanity as ms
import redaction_scan as rs
from numeric_consistency import check as numcheck


class Provenance(unittest.TestCase):
    def test_pinned_changed_missing_untagged(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.json")
            open(p, "w").write("[1]")
            h = lp.sha(p)
            log = f"## A\n<!-- src: a.json sha256:{h} -->\nacc 0.91\n## B\nacc 0.55 and 1234\n## Derived\nx 0.33\n"
            r = lp.check(log, d)
            self.assertEqual((r["ok"], r["bad"]), (1, []))
            self.assertEqual(len(r["untagged"]), 1)  # B only; Derived is exempt
            open(p, "w").write("[2]")
            self.assertEqual(len(lp.check(log, d)["bad"]), 1)
            self.assertEqual(len(lp.check("## A\n<!-- src: nope.json -->\n", d)["bad"]), 1)
            self.assertEqual(len(lp.check("## A\n<!-- src: a.json -->\n", d)["unpinned"]), 1)


class Metrics(unittest.TestCase):
    def test_wilson_small_n_labels_baseline(self):
        lo, hi = ms.wilson(10, 12)
        self.assertTrue(0.55 < lo < 0.6 and 0.95 < hi < 0.99)
        w = ms.check("hand 10/12\nlabels: allow=1450 ask=1\n", paper="we win")["warnings"]
        self.assertEqual(len(w), 3)  # small n no CI, class share, no baseline
        ok = ms.check("hand 10/12\ntrivial baseline: always-allow 1450/1451\nlabels: a=50 b=50\n",
                      paper="95% Wilson interval")["warnings"]
        self.assertEqual(ok, [])

    def test_dates_and_paths_not_fractions(self):
        self.assertEqual(ms.check("2026/12/02 and a/b 3/4/5")["fractions"], [])


class Redaction(unittest.TestCase):
    def test_flags_and_allowlist(self):
        txt = "see /Users/alice/work and 10.0.0.5 mail bob@corp.dev key sk-abcdefghijklmnopqrstuv host api.corp.dev\n" \
              "fine: /Users/dev/x, a@example.com, arxiv.org, 127.0.0.1\n% /Users/alice commented\n"
        kinds = sorted(k for _, k, _ in rs.scan(txt))
        self.assertEqual(kinds, ["email", "home path", "hostname", "hostname", "ipv4", "key prefix"])
        # note: corp.dev appears as email domain host and api host; email counted separately


class JScore(unittest.TestCase):
    def test_jscore_skipped(self):
        tex = "\\section{S}\nOverall \\jscore{0.55} and measured 0.91.\n"
        u = [x["number"] for x in numcheck(tex, "acc 0.91\n")["unmatched"]]
        self.assertEqual(u, [])
        u = [x["number"] for x in numcheck("\\section{S}\nOverall 0.55.\n", "acc 0.91\n")["unmatched"]]
        self.assertEqual(u, ["0.55"])


if __name__ == "__main__":
    unittest.main()
