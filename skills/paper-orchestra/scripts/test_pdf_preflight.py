#!/usr/bin/env python3
"""
test_pdf_preflight.py — regression tests for the compiled-PDF preflight.

No LaTeX needed: the log is a trimmed pdfTeX log and the PDFs are written by
hand. The end-to-end cases need pypdf or pdftotext and skip without them.

    python3 skills/paper-orchestra/scripts/test_pdf_preflight.py
"""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import unittest

import pdf_preflight as pp

HAVE_READER = bool(importlib.util.find_spec("pypdf") or shutil.which("pdftotext"))

# Trimmed from a real pdfTeX run. Two warnings are hard-wrapped at 79 columns,
# one of them in the middle of a label.
LONG_LABEL = "fig:missing-with-a-really-long-label-name-that-forces-the-log-to-wrap"
_REF = f"LaTeX Warning: Reference `{LONG_LABEL}' on page 3 undefined on input line 4."
_CITE = "Package natbib Warning: Citation `nobody2020' on page 3 undefined on input line 4."


def wrap(line):
    return "\n".join(line[i:i + pp.LOG_WRAP] for i in range(0, len(line), pp.LOG_WRAP))


BAD_LOG = "\n".join([
    "This is pdfTeX, Version 3.141592653",
    wrap(_REF), "", wrap(_CITE), "", wrap(_CITE), "",
    r"Overfull \hbox (154.86235pt too wide) in paragraph at lines 6--7", "[] ", " []", "",
    r"Overfull \hbox (154.86235pt too wide) in paragraph at lines 6--7", "[] ", " []", "",
    r"Overfull \hbox (1.2pt too wide) in paragraph at lines 9--12", " []", "",
    r"Overfull \vbox (30.0pt too high) has occurred while \output is active", "",
    r"Underfull \hbox (badness 10000) in paragraph at lines 20--21", "",
    "LaTeX Warning: There were undefined references.",
    "Output written on paper.pdf (5 pages, 53395 bytes).", ""])
CLEAN_LOG = "This is pdfTeX\nOutput written on paper.pdf (3 pages, 100 bytes).\n"


def make_pdf(path, pages):
    """Write a minimal PDF; `pages` is a list of lists of text lines."""
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for lines in pages:
        body = "BT /F1 12 Tf 72 720 Td " + " ".join(
            f"({ln}) Tj 0 -16 Td" for ln in lines) + " ET"
        objs.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(body), body.encode()))
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                    b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objs))
        kids.append(b"%d 0 R" % len(objs))
    objs[1] = b"<< /Type /Pages /Count %d /Kids [%s] >>" % (len(kids), b" ".join(kids))
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    with open(path, "wb") as f:
        f.write(out)


class TestPageLimit(unittest.TestCase):
    def limit(self, text):
        found = pp.parse_page_limit(text)
        return found and found["limit"]

    def test_bundled_example(self):
        here = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(here, "../../../examples/minimal/inputs/conference_guidelines.md")
        with open(path, encoding="utf-8") as f:
            found = pp.parse_page_limit(f.read())
        self.assertEqual(found["limit"], 9)
        self.assertFalse(found["counts_references"])

    def test_phrasings(self):
        for text, want in [
            ("- Page limit: 8", 8),
            ("Papers have a 9-page limit.", 9),
            ("Submissions may be up to eight pages long.", 8),
            ("Main text must not exceed 10 content pages.", 10),
            ("## Page limit\n\n8 pages, excluding references.", 8),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.limit(text), want)

    def test_range_uses_upper_bound_and_notes_references(self):
        found = pp.parse_page_limit(
            "- Target length: 12-16 pages (including figures, tables, and references)")
        self.assertEqual((found["limit"], found["counts_references"]), (16, True))

    def test_other_limits_are_not_the_body_limit(self):
        self.assertEqual(self.limit(
            "The camera-ready version may be up to 10 pages. Submissions are limited to 9 pages."), 9)
        self.assertEqual(self.limit(
            "- References may use up to 2 pages.\n- Main text: at most 8 pages."), 8)

    def test_no_limit(self):
        self.assertIsNone(self.limit("Write clearly. Number all pages. Deadline: May 5 2025."))


class TestMeasureBody(unittest.TestCase):
    def body(self, pages, **kw):
        return pp.measure_body(pages, **kw)["body_pages"]

    def test_references_mid_page_counts_that_page(self):
        self.assertEqual(self.body(["Intro text", "Conclusion\nReferences\n[1] A", "[2] B"]), 2)

    def test_references_at_top_of_page_does_not(self):
        self.assertEqual(self.body(["Intro text", "Conclusion", "References\n[1] A"]), 2)

    def test_running_head_and_line_numbers_are_not_body_text(self):
        head = "Under review at ConfX 2025\n"
        pages = [head + f"body {w}\n{n}" for n, w in enumerate(("alpha", "beta", "gamma"), 1)]
        pages.append(head + "486\n487\nReferences\n[1] A\n4")
        self.assertEqual(self.body(pages), 3)

    def test_numbered_and_small_caps_headings(self):
        for heading in ("7 References", "R EFERENCES", "BIBLIOGRAPHY", "A. Appendix"):
            with self.subTest(heading=heading):
                self.assertEqual(self.body(["text", heading + "\nmore"]), 1)

    def test_prose_and_table_of_contents_do_not_end_the_body(self):
        pages = ["Contents\nIntroduction\nReferences\n9", "see References for details\nReferences 9",
                 "Appendix A for proofs", "more", "References\n[1] A"]
        self.assertEqual(self.body(pages), 4)

    def test_references_counted_when_venue_counts_them(self):
        pages = ["text", "text\nReferences\n[1]", "[2]", "Appendix\nproofs"]
        self.assertEqual(self.body(pages, counts_references=True), 3)

    def test_no_heading_counts_everything(self):
        got = pp.measure_body(["a", "b"])
        self.assertEqual((got["body_pages"], got["ended_by"]), (2, None))

    def test_extra_end_heading(self):
        pages = ["text", "Ethics Statement\nok", "References"]
        self.assertEqual(self.body(pages, end_headings=["Ethics Statement"]), 1)


class TestLog(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "paper.log")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return pp.parse_log(pp.read_log(path))

    def test_undefined_survive_hard_wrap_and_are_deduplicated(self):
        self.assertIn("\n", wrap(_REF))
        got = {(u["kind"], u["key"]) for u in self.parse(BAD_LOG)["undefined"]}
        self.assertEqual(got, {("reference", LONG_LABEL), ("citation", "nobody2020")})
        self.assertEqual(len(self.parse(BAD_LOG)["undefined"]), 2)

    def test_overfull_hbox_only_and_deduplicated(self):
        self.assertEqual([o["pt"] for o in self.parse(BAD_LOG)["overfull"]], [154.86235, 1.2])

    def test_summary_line_alone_still_fails(self):
        got = self.parse("LaTeX Warning: There were undefined references.\n")["undefined"]
        self.assertEqual(pp.check_undefined(got)["status"], "FAIL")

    def test_biblatex_missing_entry(self):
        got = self.parse("Package biblatex Warning: The following entry could not be found\n"
                         "(biblatex)                in the database:\n"
                         "(biblatex)                ghost2021\n"
                         "(biblatex)                Please verify the spelling.\n")
        self.assertEqual([u["key"] for u in got["undefined"]], ["ghost2021"])

    def test_overfull_tolerance(self):
        overfull = self.parse(BAD_LOG)["overfull"]
        self.assertEqual(len(pp.check_overfull(overfull, 5.0)["details"]), 1)
        self.assertEqual(len(pp.check_overfull(overfull, 0.0)["details"]), 2)
        self.assertEqual(pp.check_overfull(overfull, 200.0)["status"], "PASS")


@unittest.skipUnless(HAVE_READER, "needs pypdf or pdftotext")
class TestCommand(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.pdf = os.path.join(self.dir, "paper.pdf")
        make_pdf(self.pdf, [["Introduction", "text"], ["Conclusion", "done"],
                            ["References", "[1] A paper"]])

    def run_main(self, *extra, log=CLEAN_LOG):
        if log is not None:
            with open(os.path.join(self.dir, "paper.log"), "w") as f:
                f.write(log)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = pp.main(["--pdf", self.pdf, *extra])
        return code, out.getvalue() + err.getvalue()

    def test_clean_paper_passes(self):
        code, out = self.run_main("--page-limit", "2")
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: PASS", out)

    def test_over_limit_fails(self):
        code, out = self.run_main("--page-limit", "1")
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] page-limit: main body is 2 pages, limit 1 (3 total)", out)

    def test_log_problems_fail_and_reach_json(self):
        report = os.path.join(self.dir, "preflight.json")
        code, _ = self.run_main("--page-limit", "2", "--json", report, log=BAD_LOG)
        self.assertEqual(code, 1)
        with open(report) as f:
            data = json.load(f)
        self.assertFalse(data["passed"])
        self.assertEqual({c["name"]: c["status"] for c in data["checks"]},
                         {"page-limit": "PASS", "undefined-refs": "FAIL", "overfull-hbox": "FAIL"})

    def test_unknown_limit_is_skip_not_pass(self):
        code, out = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("[SKIP] page-limit", out)
        self.assertIn("1 skipped", out)

    def test_cannot_run(self):
        self.assertEqual(self.run_main(log=None)[0], 2)  # no log
        self.assertEqual(self.run_main("--no-log", "--page-limit", "2", log=None)[0], 0)
        code, out = self.run_main(log="!  ==> Fatal error occurred, no output PDF file produced!\n")
        self.assertEqual(code, 2)
        self.assertIn("stale", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
