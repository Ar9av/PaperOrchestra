#!/usr/bin/env python3
"""Summary-derived experiments must be low confidence. python3 test_evidence_source.py"""
import contextlib, io, json, os, tempfile, unittest
from extract_experiments import validate_experiments


def run(exp):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "e.json")
        json.dump({"experiments": [dict({"experiment_id": "e1", "hypothesis": "h"}, **exp)]}, open(p, "w"))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return validate_experiments(p)


class T(unittest.TestCase):
    def test_summary_needs_low(self):
        self.assertFalse(run({"confidence": "high", "evidence_source": "summary"}))
        self.assertTrue(run({"confidence": "low", "evidence_source": "summary", "results": {"key_numbers": [1]}}))
        self.assertTrue(run({"confidence": "high", "evidence_source": "file"}))
        self.assertFalse(run({"confidence": "high", "evidence_source": "rumour"}))


if __name__ == "__main__":
    unittest.main()
