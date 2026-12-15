#!/usr/bin/env python3
"""
test_render_diagram.py — tests for the grid/orthogonal diagram renderer.

Needs matplotlib (in requirements.txt); skipped without it:

    python3 skills/plotting-agent/scripts/test_render_diagram.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

try:
    import matplotlib  # noqa: F401
    HAVE_MPL = True
except ImportError:
    HAVE_MPL = False

HERE = os.path.dirname(os.path.abspath(__file__))
EXAMPLE = os.path.join(HERE, "..", "references", "example-diagram.json")
sys.path.insert(0, HERE)

from figure_lint import check_layout, png_geometry  # noqa: E402


def run(spec, name="fig_d"):
    """Render `spec` in a temp dir. Returns (returncode, stderr, out png path, dir)."""
    d = tempfile.mkdtemp()
    spec_path = os.path.join(d, "spec.json")
    with open(spec_path, "w") as f:
        json.dump(spec, f)
    out = os.path.join(d, name + ".png")
    r = subprocess.run([sys.executable, os.path.join(HERE, "render_diagram.py"),
                        "--spec", spec_path, "--out", out],
                       capture_output=True, text=True)
    return r.returncode, r.stderr + r.stdout, out, d


def three_in_a_row(**edge):
    return {"aspect_ratio": "16:9",
            "nodes": [{"id": "a", "col": 0, "row": 0, "title": "A"},
                      {"id": "b", "col": 1, "row": 0, "title": "B"},
                      {"id": "c", "col": 2, "row": 0, "title": "C"}],
            "edges": [{"from": "a.right", "to": "c.left", **edge}]}


@unittest.skipUnless(HAVE_MPL, "matplotlib not installed")
class TestRenderDiagram(unittest.TestCase):
    def test_worked_example_renders_clean(self):
        with open(EXAMPLE) as f:
            spec = json.load(f)
        rc, msg, out, d = run(spec)
        self.assertEqual(rc, 0, msg)
        geo = png_geometry(out)
        self.assertEqual((geo["width"], geo["height"], geo["dpi"]), (2100, 900, 300))
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            layout = json.load(f)
        self.assertEqual(check_layout(layout), [])
        self.assertEqual(len(layout["boxes"]), 9)
        self.assertEqual(len(layout["arrows"]), 10)

    def test_every_arrow_segment_is_horizontal_or_vertical(self):
        with open(EXAMPLE) as f:
            rc, msg, out, d = run(json.load(f))
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            layout = json.load(f)
        for a in layout["arrows"]:
            for x0, y0, x1, y1 in a["segments"]:
                self.assertTrue(abs(x1 - x0) < 1 or abs(y1 - y0) < 1, a["id"])

    def test_arrow_through_a_box_is_refused(self):
        rc, msg, out, d = run(three_in_a_row())
        self.assertEqual(rc, 1)
        self.assertIn("arrow-crosses-box", msg)
        self.assertIn("'b'", msg)
        self.assertIn("REFUSED", msg)
        self.assertFalse(os.path.exists(out))

    def test_unbreakable_word_wider_than_box_is_refused(self):
        spec = {"aspect_ratio": "4:3",
                "nodes": [{"id": "a", "col": 0, "row": 0, "title": "A" * 80},
                          {"id": "b", "col": 1, "row": 0, "title": "B"}]}
        rc, msg, out, d = run(spec)
        self.assertEqual(rc, 1)
        self.assertIn("wider than its box", msg)
        self.assertFalse(os.path.exists(out))

    def test_long_text_wraps_and_stays_inside_its_box(self):
        spec = {"aspect_ratio": "16:9",
                "nodes": [{"id": "a", "col": 0, "row": 0, "title": "Section writing agent",
                           "detail": "drafts every remaining section in a single call"},
                          {"id": "b", "col": 1, "row": 0, "title": "B"}],
                "edges": [{"from": "a", "to": "b"}]}
        rc, msg, out, d = run(spec)
        self.assertEqual(rc, 0, msg)
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            self.assertEqual(check_layout(json.load(f)), [])

    def test_edge_label_is_wrapped_into_the_gutter(self):
        spec = three_in_a_row(label="closed minutes")
        spec["edges"] = [{"from": "a.right", "to": "b.left", "label": "closed minutes"}]
        rc, msg, out, d = run(spec)
        self.assertEqual(rc, 0, msg)
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            layout = json.load(f)
        label = next(t for t in layout["texts"] if t["id"].endswith(".label"))
        a, b = layout["boxes"][0]["bbox"], layout["boxes"][1]["bbox"]
        self.assertGreaterEqual(label["bbox"][0], a[2])
        self.assertLessEqual(label["bbox"][2], b[0])

    def test_loop_back_routes_around_the_outside(self):
        spec = {"aspect_ratio": "16:9",
                "nodes": [{"id": "a", "col": 0, "row": 0, "title": "A"},
                          {"id": "b", "col": 1, "row": 0, "title": "B"}],
                "edges": [{"from": "a.top", "to": "b.top"}]}
        rc, msg, out, d = run(spec)
        self.assertEqual(rc, 0, msg)

    def test_misaligned_boxes_get_an_orthogonal_route(self):
        spec = {"aspect_ratio": "16:9",
                "nodes": [{"id": "a", "col": 0, "row": 0, "title": "A"},
                          {"id": "b", "col": 1, "row": 1, "title": "B"}],
                "edges": [{"from": "a.right", "to": "b.top"}]}
        rc, msg, out, d = run(spec)
        self.assertEqual(rc, 0, msg)
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            segs = json.load(f)["arrows"][0]["segments"]
        self.assertEqual(len(segs), 2)          # one elbow

    def test_default_style_is_plain_and_palette_is_opt_in(self):
        with open(EXAMPLE) as f:
            spec = json.load(f)
        spec.pop("style")
        rc, _, _, d = run(spec)
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            self.assertEqual(json.load(f)["figure"]["style"], "plain")
        spec["style"] = "palette"
        spec["nodes"][0]["kind"] = "input"
        rc, msg, _, d = run(spec)
        self.assertEqual(rc, 0, msg)
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            self.assertEqual(json.load(f)["figure"]["style"], "palette")

    def test_second_accent_warns(self):
        with open(EXAMPLE) as f:
            spec = json.load(f)
        spec["nodes"][0]["accent"] = True
        rc, msg, _, d = run(spec)
        self.assertEqual(rc, 0, msg)
        self.assertIn("accent", msg)
        with open(os.path.join(d, "fig_d.layout.json")) as f:
            codes = {x["code"] for x in check_layout(json.load(f))}
        self.assertIn("multiple-accents", codes)

    def test_old_coordinate_spec_gets_a_clear_error(self):
        spec = {"nodes": [{"id": "a", "x": 1, "y": 1, "w": 1, "h": 1, "label": "A"}]}
        rc, msg, _, _ = run(spec)
        self.assertEqual(rc, 1)
        self.assertIn("'col' and 'row'", msg)

    def test_unknown_node_in_edge_errors(self):
        spec = three_in_a_row()
        spec["edges"] = [{"from": "a.right", "to": "zzz.left"}]
        rc, msg, _, _ = run(spec)
        self.assertEqual(rc, 1)
        self.assertIn("zzz", msg)

    def test_nodes_sharing_a_cell_error(self):
        spec = {"nodes": [{"id": "a", "col": 0, "row": 0}, {"id": "b", "col": 0, "row": 0}]}
        rc, msg, _, _ = run(spec)
        self.assertEqual(rc, 1)
        self.assertIn("share cell", msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
