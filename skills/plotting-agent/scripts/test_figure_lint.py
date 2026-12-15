#!/usr/bin/env python3
"""
test_figure_lint.py — regression tests for the figure/caption linter.

Stdlib only; PNG fixtures are synthesized in a temp directory rather than
committed as binaries:

    python3 skills/plotting-agent/scripts/test_figure_lint.py
"""
import json
import os
import struct
import tempfile
import unittest
import zlib

from figure_lint import (check_layout, included_width_in, lint, png_geometry,
                         referenced_figures)

PIPELINE_CAPTION = ("System architecture of the proposed pipeline, showing the three "
                    "enforcement layers and the order in which they evaluate a call.")


VIEWED = {"inspected": True, "rounds": [{"round": 1, "fixed": []}]}


def chunk(ctype: bytes, payload: bytes) -> bytes:
    return (struct.pack(">I", len(payload)) + ctype + payload
            + struct.pack(">I", zlib.crc32(ctype + payload) & 0xFFFFFFFF))


def make_png(path: str, width: int, height: int, dpi: int | None = None) -> None:
    """Write a structurally valid PNG header; pixel data is not needed here."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    if dpi:
        ppm = round(dpi / 0.0254)
        data += chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
    data += chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(data)


def codes(findings: list[dict]) -> set[str]:
    return {f["code"] for f in findings}


class TestPngGeometry(unittest.TestCase):
    def test_dimensions(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.png")
            make_png(p, 2370, 1770)
            geo = png_geometry(p)
            self.assertEqual((geo["width"], geo["height"]), (2370, 1770))

    def test_dpi_from_phys(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.png")
            make_png(p, 1200, 900, dpi=300)
            self.assertEqual(png_geometry(p)["dpi"], 300)

    def test_dpi_absent_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.png")
            make_png(p, 1200, 900)
            self.assertIsNone(png_geometry(p)["dpi"])

    def test_non_png_returns_none(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.png")
            with open(p, "wb") as f:
                f.write(b"not a png at all")
            self.assertIsNone(png_geometry(p))


class TestReferencedFigures(unittest.TestCase):
    def test_paths_and_extensions_are_stripped(self):
        tex = (r"\includegraphics[width=0.8\textwidth]{../figures/fig_one.png}"
               r"\includegraphics{fig_two}")
        self.assertEqual(referenced_figures(tex), {"fig_one", "fig_two"})


class LintCase(unittest.TestCase):
    """Base class providing a temp figures directory."""

    def run_lint(self, figures: dict, captions: dict, tex=None,
                 inspection="all", layouts=None) -> set[str]:
        """`inspection`: "all" records every figure as viewed, None writes no
        inspection.json, or pass a dict to write verbatim."""
        with tempfile.TemporaryDirectory() as d:
            for stem, dims in figures.items():
                make_png(os.path.join(d, stem + ".png"), *dims)
            if inspection == "all":
                inspection = {"figures": {s: VIEWED for s in figures}}
            if inspection is not None:
                with open(os.path.join(d, "inspection.json"), "w") as f:
                    json.dump(inspection, f)
            for stem, layout in (layouts or {}).items():
                with open(os.path.join(d, stem + ".layout.json"), "w") as f:
                    json.dump(layout, f)
            return codes(lint(d, captions, tex))


class TestResolution(LintCase):
    def test_print_quality_figure_passes(self):
        found = self.run_lint({"fig_arch": (2370, 1770)}, {"fig_arch": PIPELINE_CAPTION})
        self.assertEqual(found, set())

    def test_low_resolution_warns(self):
        found = self.run_lint({"fig_arch": (800, 600)}, {"fig_arch": PIPELINE_CAPTION})
        self.assertIn("low-resolution", found)
        self.assertNotIn("unusable-resolution", found)

    def test_tiny_figure_errors(self):
        found = self.run_lint({"fig_arch": (320, 240)}, {"fig_arch": PIPELINE_CAPTION})
        self.assertIn("unusable-resolution", found)

    def test_extreme_aspect_warns(self):
        found = self.run_lint({"fig_arch": (4800, 600)}, {"fig_arch": PIPELINE_CAPTION})
        self.assertIn("extreme-aspect", found)

    def test_wide_but_reasonable_aspect_passes(self):
        found = self.run_lint({"fig_arch": (4770, 1770)}, {"fig_arch": PIPELINE_CAPTION})
        self.assertNotIn("extreme-aspect", found)


class TestCaptions(LintCase):
    def test_figure_without_caption_errors(self):
        found = self.run_lint({"fig_arch": (2370, 1770), "fig_extra": (2370, 1770)},
                              {"fig_arch": PIPELINE_CAPTION})
        self.assertIn("missing-caption", found)

    def test_caption_without_figure_errors(self):
        found = self.run_lint({"fig_arch": (2370, 1770)},
                              {"fig_arch": PIPELINE_CAPTION, "fig_ghost": PIPELINE_CAPTION})
        self.assertIn("orphan-caption", found)

    def test_empty_caption_errors(self):
        found = self.run_lint({"fig_arch": (2370, 1770), "fig_b": (2370, 1770)},
                              {"fig_arch": PIPELINE_CAPTION, "fig_b": "   "})
        self.assertIn("empty-caption", found)

    def test_self_numbered_caption_warns(self):
        found = self.run_lint({"fig_arch": (2370, 1770)},
                              {"fig_arch": "Figure 3: " + PIPELINE_CAPTION})
        self.assertIn("self-numbered-caption", found)

    def test_thin_caption_warns(self):
        found = self.run_lint({"fig_arch": (2370, 1770), "fig_b": (2370, 1770)},
                              {"fig_arch": PIPELINE_CAPTION, "fig_b": "Accuracy results."})
        self.assertIn("thin-caption", found)

    def test_missing_pipeline_figure_warns(self):
        found = self.run_lint(
            {"fig_acc": (2370, 1770)},
            {"fig_acc": "Accuracy of each variant across the four evaluation splits "
                        "reported in the main comparison."})
        self.assertIn("no-pipeline-figure", found)


class TestPaperCrossCheck(LintCase):
    def test_unused_figure_errors(self):
        found = self.run_lint({"fig_arch": (2370, 1770)}, {"fig_arch": PIPELINE_CAPTION},
                              tex=r"\section{Method} No figures included here at all.")
        self.assertIn("unused-figure", found)

    def test_missing_file_errors(self):
        found = self.run_lint({"fig_arch": (2370, 1770)}, {"fig_arch": PIPELINE_CAPTION},
                              tex=r"\includegraphics{../figures/fig_arch.png}"
                                  r"\includegraphics{../figures/fig_absent.png}")
        self.assertIn("missing-file", found)

    def test_fully_consistent_workspace_passes(self):
        found = self.run_lint({"fig_arch": (2370, 1770)}, {"fig_arch": PIPELINE_CAPTION},
                              tex=r"\includegraphics[width=\linewidth]{../figures/fig_arch.png}")
        self.assertEqual(found, set())


class TestInspection(LintCase):
    FIG = {"fig_arch": (2370, 1770)}
    CAP = {"fig_arch": PIPELINE_CAPTION}

    def test_no_inspection_file_warns_for_every_figure(self):
        found = self.run_lint(self.FIG, self.CAP, inspection=None)
        self.assertIn("not-inspected", found)

    def test_figure_missing_from_inspection_warns(self):
        found = self.run_lint({**self.FIG, "fig_b": (2370, 1770)},
                              {**self.CAP, "fig_b": PIPELINE_CAPTION},
                              inspection={"figures": {"fig_arch": VIEWED}})
        self.assertIn("not-inspected", found)

    def test_host_without_vision_warns(self):
        found = self.run_lint(self.FIG, self.CAP,
                              inspection={"figures": {"fig_arch": {"inspected": False}}})
        self.assertIn("not-inspected", found)

    def test_recorded_rounds_pass(self):
        rounds = [{"round": 1, "fixed": ["arrow crossed the Rows box"]},
                  {"round": 2, "fixed": []}]
        found = self.run_lint(self.FIG, self.CAP,
                              inspection={"figures": {"fig_arch": {"inspected": True,
                                                                   "rounds": rounds}}})
        self.assertEqual(found, set())

    def test_more_than_three_rounds_warns(self):
        rounds = [{"round": i, "fixed": ["x"]} for i in range(1, 5)]
        found = self.run_lint(self.FIG, self.CAP,
                              inspection={"figures": {"fig_arch": {"inspected": True,
                                                                   "rounds": rounds}}})
        self.assertIn("inspection-rounds-exceeded", found)

    def test_unreadable_inspection_errors(self):
        with tempfile.TemporaryDirectory() as d:
            make_png(os.path.join(d, "fig_arch.png"), 2370, 1770)
            with open(os.path.join(d, "inspection.json"), "w") as f:
                f.write("{not json")
            self.assertIn("bad-inspection", codes(lint(d, self.CAP, None)))


def box(bid, x0, y0, x1, y1, **kw):
    return {"id": bid, "bbox": [x0, y0, x1, y1], **kw}


def text(tid, owner, x0, y0, x1, y1, pt=8.0):
    return {"id": tid, "owner": owner, "bbox": [x0, y0, x1, y1], "font_pt": pt, "text": tid}


def layout(boxes, texts, arrows, width_in=3.4, **fig):
    return {"figure": {"id": "fig_d", "width_in": width_in, "dpi": 300, **fig},
            "boxes": boxes, "texts": texts, "arrows": arrows}


def clean_layout():
    """a -> b side by side, with a label above the arrow in the gutter."""
    return layout(
        [box("a", 50, 100, 350, 200), box("b", 550, 100, 850, 200)],
        [text("a.title", "a", 100, 130, 300, 160), text("b.title", "b", 600, 130, 800, 160),
         text("a->b.label", None, 380, 70, 520, 95)],
        [{"id": "a->b", "from": "a", "to": "b", "segments": [[350, 150, 550, 150]]}])


def layout_codes(lo, include=None):
    return codes(check_layout(lo, include))


class TestDiagramLayout(unittest.TestCase):
    def test_clean_layout_has_no_findings(self):
        self.assertEqual(check_layout(clean_layout()), [])

    def test_text_overflows_box(self):
        lo = clean_layout()
        lo["texts"][0]["bbox"] = [100, 110, 380, 130]      # 30px past a's right edge
        found = check_layout(lo)
        self.assertEqual(codes(found), {"text-overflows-box"})
        msg = next(f["message"] for f in found if f["code"] == "text-overflows-box")
        self.assertIn("a.title", msg)
        self.assertIn("'a'", msg)

    def test_arrow_crosses_box(self):
        lo = clean_layout()
        lo["boxes"].append(box("c", 400, 120, 500, 180))     # sits in the gutter
        lo["texts"] = lo["texts"][:2]
        found = check_layout(lo)
        self.assertEqual(codes(found), {"arrow-crosses-box"})
        self.assertIn("'a->b'", found[0]["message"])
        self.assertIn("'c'", found[0]["message"])

    def test_arrow_touching_its_own_boxes_is_not_a_crossing(self):
        self.assertNotIn("arrow-crosses-box", layout_codes(clean_layout()))

    def test_arrow_crosses_text(self):
        lo = clean_layout()
        lo["texts"][2]["bbox"] = [380, 135, 520, 165]        # label sits on the line
        found = check_layout(lo)
        self.assertIn("arrow-crosses-text", codes(found))
        msg = next(f["message"] for f in found if f["code"] == "arrow-crosses-text")
        self.assertIn("a->b.label", msg)

    def test_labels_overlap(self):
        lo = clean_layout()
        lo["texts"].append(text("a->b.note", None, 400, 60, 500, 90))
        found = check_layout(lo)
        self.assertIn("labels-overlap", codes(found))
        msg = next(f["message"] for f in found if f["code"] == "labels-overlap")
        self.assertIn("a->b.label", msg)
        self.assertIn("a->b.note", msg)

    def test_label_overlaps_box(self):
        lo = clean_layout()
        lo["texts"][2]["bbox"] = [300, 85, 520, 115]         # runs onto box a
        self.assertIn("label-overlaps-box", layout_codes(lo))

    def test_diagonal_arrow_warns(self):
        lo = clean_layout()
        lo["arrows"][0]["segments"] = [[350, 130, 550, 170]]
        found = check_layout(lo)
        self.assertEqual(codes(found), {"diagonal-arrow"})
        self.assertEqual(found[0]["severity"], "WARN")

    def test_elbow_arrow_is_not_diagonal(self):
        lo = clean_layout()
        lo["arrows"][0]["segments"] = [[350, 130, 450, 130], [450, 130, 450, 170],
                                       [450, 170, 550, 170]]
        lo["texts"] = lo["texts"][:2]
        self.assertEqual(layout_codes(lo), set())

    def test_text_too_small_at_inclusion_width(self):
        lo = clean_layout()                                  # 8pt text, 3.4in native
        self.assertNotIn("text-too-small", layout_codes(lo))
        found = check_layout(lo, include_width_in=2.0)        # 8 * 2.0/3.4 = 4.7pt
        self.assertIn("text-too-small", codes(found))
        self.assertEqual(found[0]["severity"], "WARN")

    def test_sidecar_include_width_is_used(self):
        lo = clean_layout()
        lo["figure"]["include_width_in"] = 2.0
        self.assertIn("text-too-small", layout_codes(lo))

    def test_multiple_accents_warn(self):
        lo = clean_layout()
        lo["boxes"][0]["accent"] = lo["boxes"][1]["accent"] = True
        self.assertIn("multiple-accents", layout_codes(lo))
        lo["boxes"][1]["accent"] = False
        self.assertNotIn("multiple-accents", layout_codes(lo))

    def test_malformed_layout_errors(self):
        self.assertEqual(codes(check_layout({"boxes": [{"id": "a"}]})), {"bad-layout"})


class TestLayoutSidecarInLint(LintCase):
    FIG = {"fig_arch": (2370, 1770)}
    CAP = {"fig_arch": PIPELINE_CAPTION}

    def test_clean_sidecar_passes(self):
        found = self.run_lint(self.FIG, self.CAP, layouts={"fig_arch": clean_layout()})
        self.assertEqual(found, set())

    def test_defective_sidecar_fails_lint(self):
        lo = clean_layout()
        lo["boxes"].append(box("c", 400, 120, 500, 180))
        found = self.run_lint(self.FIG, self.CAP, layouts={"fig_arch": lo})
        self.assertIn("arrow-crosses-box", found)

    def test_paper_include_width_drives_text_size(self):
        tex = r"\includegraphics[width=0.5\linewidth]{../figures/fig_arch.png}"
        found = self.run_lint(self.FIG, self.CAP, tex=tex, layouts={"fig_arch": clean_layout()})
        self.assertIn("text-too-small", found)           # 8pt * (1.7/3.4) = 4pt

    def test_included_width_parsing(self):
        tex = (r"\includegraphics[width=\linewidth]{a.png}"
               r"\includegraphics[width=0.5\textwidth]{b.png}"
               r"\includegraphics[width=2in]{c.png}"
               r"\includegraphics{d.png}")
        self.assertAlmostEqual(included_width_in(tex, "a", 3.4, 7.0), 3.4)
        self.assertAlmostEqual(included_width_in(tex, "b", 3.4, 7.0), 3.5)
        self.assertAlmostEqual(included_width_in(tex, "c", 3.4, 7.0), 2.0)
        self.assertIsNone(included_width_in(tex, "d", 3.4, 7.0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
