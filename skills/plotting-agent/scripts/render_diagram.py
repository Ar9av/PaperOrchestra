#!/usr/bin/env python3
"""
render_diagram.py — Render a boxes-and-arrows conceptual diagram from a JSON
spec using matplotlib. 300 DPI PNG, plus a `<out>.layout.json` sidecar that
figure_lint.py checks.

The layout is computed, not typed: boxes sit on a grid, arrows leave from named
sides and run horizontally and vertically, edge labels sit in the gutters, and
every piece of text is measured against its box before anything is saved. The
renderer refuses to write a figure that figure_lint would fail (text leaving
its box, an arrow through a box or a label, overlapping labels).

Spec format (JSON):
    {
      "aspect_ratio": "16:9",              // one of the 12 in aspect-ratios.md
      "style": "plain",                    // "plain" (default) | "palette"
      "include_width_in": 3.4,             // optional: width the paper includes it at
      "nodes": [
        {"id": "sealer", "col": 0, "row": 0,           // grid cell (0-based)
         "colspan": 1, "rowspan": 1,                   // optional
         "title": "Sealer",                            // bold line
         "detail": "closes 1-minute bars",             // grey line (optional)
         "accent": true,                               // at most one node
         "kind": "agent"}                              // palette style only
      ],
      "edges": [
        {"from": "sealer.right", "to": "rows.left", "label": "closed minutes"}
      ]
    }

`label` is accepted as a synonym for `title`. An endpoint is `id.side` with side
in left/right/top/bottom; a bare `id` picks the side facing the other node.
Several edges on one side are spread along it. Straight arrows are exactly
horizontal or vertical; boxes that do not line up get a Z-shaped route, and a
loop-back (same side to same side) gets a U-shaped one.

Styles:
  plain    white boxes, thin black outline, sans-serif, black arrows, one
           optional accent colour for the single box the paper is about.
  palette  the older look: a tint per `kind`, blue outline, serif.

Usage:
    python render_diagram.py --spec diagram.json --out figure.png
"""
import argparse
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from figure_lint import check_layout  # noqa: E402

DPI = 300

ASPECT_TO_SIZE = {
    "1:1":  (3.4, 3.4),  "1:4":  (1.8, 7.2),  "2:3":  (3.4, 5.1),
    "3:2":  (5.1, 3.4),  "3:4":  (3.0, 4.0),  "4:1":  (7.0, 1.75),
    "4:3":  (4.0, 3.0),  "4:5":  (3.2, 4.0),  "5:4":  (4.5, 3.6),
    "9:16": (2.8, 4.97), "16:9": (5.5, 3.09), "21:9": (7.0, 3.0),
}

KIND_COLORS = {
    "input":   "#cfe2f3",
    "agent":   "#9fc5e8",
    "output":  "#b6d7a8",
    "control": "#ead1dc",
    "default": "#e8e8f0",
}

STYLES = {
    "plain": {
        "fonts": ["Helvetica", "Arial", "Liberation Sans", "DejaVu Sans"],
        "face": "#ffffff", "edge": "#000000", "lw": 0.6, "radius": 0.05,
        "title_color": "#000000", "detail_color": "#666666",
        "arrow": "#000000", "label_color": "#333333",
        "accent": "#2060cc", "accent_face": "#eef3fb", "accent_lw": 1.1,
        "per_kind": False,
    },
    "palette": {
        "fonts": ["Times New Roman", "Liberation Serif", "DejaVu Serif"],
        "face": "#e8e8f0", "edge": "#2060cc", "lw": 0.8, "radius": 0.12,
        "title_color": "#000000", "detail_color": "#444444",
        "arrow": "#2060cc", "label_color": "#2060cc",
        "accent": "#cc3030", "accent_face": "#f6dada", "accent_lw": 1.2,
        "per_kind": True,
    },
}

TITLE_PT, DETAIL_PT, LABEL_PT = 8.0, 7.0, 7.0
MARGIN = 0.10          # inches of clear space around the diagram
PAD_X, PAD_Y = 0.09, 0.07   # inner padding of a box
LINE_GAP = 0.04        # between the title block and the detail block
MIN_BOX_H = 0.55
GUTTER_X, GUTTER_Y = 0.34, 0.30
MAX_GUTTER = 0.9
SIDES = ("left", "right", "top", "bottom")
OPPOSITE = {"left": "right", "right": "left", "top": "bottom", "bottom": "top"}


class SpecError(Exception):
    pass


def pick_font(candidates):
    for name in candidates:
        try:
            font_manager.findfont(name, fallback_to_default=False)
            return name
        except ValueError:
            continue
    return candidates[-1]


class Measurer:
    """Measures text with the figure's own renderer, in inches."""

    def __init__(self, fig, family):
        self.fig, self.family = fig, family
        self.renderer = fig.canvas.get_renderer()

    def size(self, s, pt, weight="normal"):
        t = self.fig.text(0, 0, s, fontsize=pt, fontweight=weight, fontfamily=self.family)
        bb = t.get_window_extent(self.renderer)
        t.remove()
        return bb.width / DPI, bb.height / DPI

    def wrap(self, s, max_w, pt, weight="normal"):
        """Greedy word wrap to `max_w` inches. Returns (text, widest_word_too_wide)."""
        lines, too_wide = [], None
        for para in str(s).split("\n"):
            cur = ""
            for word in para.split():
                if self.size(word, pt, weight)[0] > max_w and too_wide is None:
                    too_wide = word
                trial = f"{cur} {word}".strip()
                if cur and self.size(trial, pt, weight)[0] > max_w:
                    lines.append(cur)
                    cur = word
                else:
                    cur = trial
            lines.append(cur)
        return "\n".join(lines), too_wide


def parse_endpoint(raw, node_ids, what):
    nid, _, side = str(raw).partition(".")
    if nid not in node_ids:
        raise SpecError(f"edge {what}: unknown node '{nid}'")
    if side and side not in SIDES:
        raise SpecError(f"edge {what}: side '{side}' must be one of {', '.join(SIDES)}")
    return nid, side or None


def auto_sides(a, b):
    """Sides of a and b that face each other on the grid."""
    if b["col"] >= a["col"] + a["colspan"]:
        return "right", "left"
    if b["col"] + b["colspan"] <= a["col"]:
        return "left", "right"
    if b["row"] >= a["row"] + a["rowspan"]:
        return "bottom", "top"
    if b["row"] + b["rowspan"] <= a["row"]:
        return "top", "bottom"
    raise SpecError(f"nodes '{a['id']}' and '{b['id']}' occupy overlapping cells")


def build(spec):
    """Lay the diagram out. Returns (fig, layout, notes). Raises SpecError."""
    style_name = spec.get("style", "plain")
    if style_name not in STYLES:
        raise SpecError(f"unknown style '{style_name}' (use 'plain' or 'palette')")
    st = STYLES[style_name]
    size = ASPECT_TO_SIZE.get(spec.get("aspect_ratio", "16:9"))
    if size is None:
        raise SpecError(f"unknown aspect_ratio {spec.get('aspect_ratio')}")
    W, H = size

    nodes_in = spec.get("nodes") or []
    if not nodes_in:
        raise SpecError("spec has no nodes")
    nodes, grid = {}, {}
    for n in nodes_in:
        if "id" not in n:
            raise SpecError("every node needs an id")
        if "col" not in n or "row" not in n:
            raise SpecError(f"node '{n['id']}' needs 'col' and 'row' (grid placement; "
                            "x/y/w/h coordinates are no longer supported)")
        if n["id"] in nodes:
            raise SpecError(f"duplicate node id '{n['id']}'")
        node = dict(n)
        node["colspan"], node["rowspan"] = int(n.get("colspan", 1)), int(n.get("rowspan", 1))
        node["col"], node["row"] = int(n["col"]), int(n["row"])
        node["title"] = n.get("title", n.get("label", n["id"]))
        node["detail"] = n.get("detail", "")
        nodes[n["id"]] = node
        for c in range(node["col"], node["col"] + node["colspan"]):
            for r in range(node["row"], node["row"] + node["rowspan"]):
                if (c, r) in grid:
                    raise SpecError(f"nodes '{grid[(c, r)]}' and '{n['id']}' share cell "
                                    f"col={c} row={r}")
                grid[(c, r)] = n["id"]
    C = max(n["col"] + n["colspan"] for n in nodes.values())
    R = max(n["row"] + n["rowspan"] for n in nodes.values())

    notes = []
    accents = [n["id"] for n in nodes.values() if n.get("accent")]
    if len(accents) > 1:
        notes.append(f"WARN: {len(accents)} nodes set accent ({', '.join(accents)}); "
                     "use it for the one box the paper is about")
    if spec.get("title"):
        notes.append("WARN: 'title' is ignored; the caption carries the figure title")

    # ---- edges: resolve endpoints and sides ------------------------------
    edges = []
    for i, e in enumerate(spec.get("edges", [])):
        sid, s_side = parse_endpoint(e.get("from", ""), nodes, f"#{i} from")
        tid, t_side = parse_endpoint(e.get("to", ""), nodes, f"#{i} to")
        if sid == tid:
            raise SpecError(f"edge #{i}: '{sid}' points at itself")
        auto_s, auto_t = auto_sides(nodes[sid], nodes[tid])
        edges.append({"i": i, "src": sid, "dst": tid,
                      "s_side": s_side or auto_s, "t_side": t_side or auto_t,
                      "label": e.get("label", "")})
        edges[-1]["id"] = f"{sid}->{tid}" + (f"#{i}" if any(
            x["src"] == sid and x["dst"] == tid for x in edges[:-1]) else "")

    fig = plt.figure(figsize=(W, H), dpi=DPI)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, W)
    ax.set_ylim(H, 0)          # y grows downward, in inches; pixel = inch * DPI
    ax.axis("off")
    family = pick_font(st["fonts"])
    m = Measurer(fig, family)

    # ---- gutters: wide enough for the labels that live in them -----------
    gx, gy = [GUTTER_X] * max(C - 1, 0), [GUTTER_Y] * max(R - 1, 0)
    for e in edges:
        if not e["label"]:
            continue
        a, b = nodes[e["src"]], nodes[e["dst"]]
        nat_w, nat_h = m.size(e["label"], LABEL_PT)
        if (e["s_side"], e["t_side"]) == ("right", "left") and b["col"] == a["col"] + a["colspan"]:
            g = a["col"] + a["colspan"] - 1
            gx[g] = max(gx[g], min(nat_w + 0.14, MAX_GUTTER))
        elif (e["s_side"], e["t_side"]) == ("left", "right") and a["col"] == b["col"] + b["colspan"]:
            g = b["col"] + b["colspan"] - 1
            gx[g] = max(gx[g], min(nat_w + 0.14, MAX_GUTTER))
        elif (e["s_side"], e["t_side"]) == ("bottom", "top") and b["row"] == a["row"] + a["rowspan"]:
            g = a["row"] + a["rowspan"] - 1
            gy[g] = max(gy[g], nat_h + 0.12)
        elif (e["s_side"], e["t_side"]) == ("top", "bottom") and a["row"] == b["row"] + b["rowspan"]:
            g = b["row"] + b["rowspan"] - 1
            gy[g] = max(gy[g], nat_h + 0.12)

    avail_w = W - 2 * MARGIN
    col_w = (avail_w - sum(gx)) / C
    if col_w < 0.45:
        raise SpecError(f"{C} columns do not fit a {spec.get('aspect_ratio', '16:9')} figure; "
                        "use fewer columns or a wider aspect ratio")
    x_of = [MARGIN + c * col_w + sum(gx[:c]) for c in range(C)]

    def span_w(n):
        return n["colspan"] * col_w + sum(gx[n["col"]:n["col"] + n["colspan"] - 1])

    # ---- text: wrap to the box, measure the height it needs --------------
    for n in nodes.values():
        inner = span_w(n) - 2 * PAD_X
        n["title_w"], bad1 = m.wrap(n["title"], inner, TITLE_PT, "bold")
        n["detail_w"], bad2 = m.wrap(n["detail"], inner, DETAIL_PT) if n["detail"] else ("", None)
        bad = bad1 or bad2
        if bad:
            raise SpecError(f"node '{n['id']}': the word '{bad}' is wider than its box "
                            f"({inner:.2f}in of text width); shorten it or give the node "
                            "more columns")
        _, th = m.size(n["title_w"], TITLE_PT, "bold")
        dh = m.size(n["detail_w"], DETAIL_PT)[1] if n["detail_w"] else 0.0
        n["th"], n["dh"] = th, dh
        n["need_h"] = 2 * PAD_Y + th + (LINE_GAP + dh if dh else 0.0)

    # ---- rows ------------------------------------------------------------
    row_h = [MIN_BOX_H] * R
    for n in nodes.values():
        if n["rowspan"] == 1:
            row_h[n["row"]] = max(row_h[n["row"]], n["need_h"])
    for n in nodes.values():
        if n["rowspan"] > 1:
            r0, r1 = n["row"], n["row"] + n["rowspan"]
            have = sum(row_h[r0:r1]) + sum(gy[r0:r1 - 1])
            if have < n["need_h"]:
                row_h[r1 - 1] += n["need_h"] - have
    avail_h = H - 2 * MARGIN
    total = sum(row_h) + sum(gy)
    if total > avail_h and gy:
        floor = 0.2
        room = sum(gy) - floor * len(gy)
        cut = min(total - avail_h, max(room, 0))
        if room > 0:
            gy = [g - (g - floor) * cut / room for g in gy]
        total = sum(row_h) + sum(gy)
    if total > avail_h + 1e-6:
        raise SpecError(f"{R} rows of text need {total:.2f}in but the figure has "
                        f"{avail_h:.2f}in; shorten the text, use fewer rows, or a taller "
                        "aspect ratio")
    extra = avail_h - total
    if gy and extra > 0:
        add = min(extra / len(gy), 0.7 - max(gy)) if max(gy) < 0.7 else 0.0
        gy = [g + max(add, 0) for g in gy]
        total = sum(row_h) + sum(gy)
    top0 = MARGIN + (avail_h - total) / 2
    y_of = [top0 + sum(row_h[:r]) + sum(gy[:r]) for r in range(R)]

    for n in nodes.values():
        r0, r1 = n["row"], n["row"] + n["rowspan"]
        n["x0"], n["y0"] = x_of[n["col"]], y_of[r0]
        n["x1"] = n["x0"] + span_w(n)
        n["y1"] = y_of[r1 - 1] + row_h[r1 - 1]

    # ---- ports: spread edges that share a side ---------------------------
    inset = min(0.08, 0.2 * MIN_BOX_H)
    ports = {}
    for e in edges:
        ports.setdefault((e["src"], e["s_side"]), []).append((e, "s"))
        ports.setdefault((e["dst"], e["t_side"]), []).append((e, "t"))

    def center(n):
        return ((n["x0"] + n["x1"]) / 2, (n["y0"] + n["y1"]) / 2)

    coord = {}
    for (nid, side), items in ports.items():
        n = nodes[nid]
        horiz = side in ("left", "right")
        lo, hi = (n["y0"], n["y1"]) if horiz else (n["x0"], n["x1"])
        items.sort(key=lambda it: center(nodes[it[0]["dst" if it[1] == "s" else "src"]])[1 if horiz else 0])
        for k, (e, end) in enumerate(items):
            coord[(e["i"], end)] = lo + inset + (hi - lo - 2 * inset) * (k + 1) / (len(items) + 1)

    def rng(nid, side):
        n = nodes[nid]
        return ((n["y0"] + inset, n["y1"] - inset) if side in ("left", "right")
                else (n["x0"] + inset, n["x1"] - inset))

    facing = {("right", "left"), ("left", "right"), ("bottom", "top"), ("top", "bottom")}
    for e in edges:
        if (e["s_side"], e["t_side"]) not in facing:
            continue
        a, b = nodes[e["src"]], nodes[e["dst"]]
        ok = {("right", "left"): b["x0"] > a["x1"], ("left", "right"): b["x1"] < a["x0"],
              ("bottom", "top"): b["y0"] > a["y1"], ("top", "bottom"): b["y1"] < a["y0"]}
        if not ok[(e["s_side"], e["t_side"])]:
            continue
        ca, cb = coord[(e["i"], "s")], coord[(e["i"], "t")]
        ra, rb = rng(e["src"], e["s_side"]), rng(e["dst"], e["t_side"])
        single_a = len(ports[(e["src"], e["s_side"])]) == 1
        single_b = len(ports[(e["dst"], e["t_side"])]) == 1
        if abs(ca - cb) < 1e-6:
            continue
        if rb[0] <= ca <= rb[1] and single_b:
            coord[(e["i"], "t")] = ca
        elif ra[0] <= cb <= ra[1] and single_a:
            coord[(e["i"], "s")] = cb
        elif single_a and single_b and max(ra[0], rb[0]) <= min(ra[1], rb[1]):
            mid = (max(ra[0], rb[0]) + min(ra[1], rb[1])) / 2
            coord[(e["i"], "s")] = coord[(e["i"], "t")] = mid

    def point(nid, side, c):
        n = nodes[nid]
        return {"left": (n["x0"], c), "right": (n["x1"], c),
                "top": (c, n["y0"]), "bottom": (c, n["y1"])}[side]

    # ---- routes: horizontal and vertical segments only -------------------
    z_count = {}
    for e in edges:
        e["P"] = point(e["src"], e["s_side"], coord[(e["i"], "s")])
        e["Q"] = point(e["dst"], e["t_side"], coord[(e["i"], "t")])
        e["z_key"] = (e["s_side"], round(min(e["P"][0], e["Q"][0]), 2),
                      round(max(e["P"][0], e["Q"][0]), 2),
                      round(min(e["P"][1], e["Q"][1]), 2), round(max(e["P"][1], e["Q"][1]), 2))
        z_count[e["z_key"]] = z_count.get(e["z_key"], 0) + 1
    z_seen = {}

    def route(e):
        (px, py), (qx, qy), s, t = e["P"], e["Q"], e["s_side"], e["t_side"]
        eps = 0.004
        if (s, t) in facing:
            if s == "right" and not qx > px or s == "left" and not qx < px \
               or s == "bottom" and not qy > py or s == "top" and not qy < py:
                raise SpecError(f"edge {e['id']}: '{e['src']}.{s}' does not face "
                                f"'{e['dst']}.{t}'; pick other sides")
            horiz = s in ("left", "right")
            if (abs(py - qy) if horiz else abs(px - qx)) < eps:
                return [(px, py), (qx, py)] if horiz else [(px, py), (px, qy)]
            k = z_seen.get(e["z_key"], 0)
            z_seen[e["z_key"]] = k + 1
            frac = (k + 1) / (z_count[e["z_key"]] + 1)
            if horiz:
                xm = px + (qx - px) * frac
                return [(px, py), (xm, py), (xm, qy), (qx, qy)]
            ym = py + (qy - py) * frac
            return [(px, py), (px, ym), (qx, ym), (qx, qy)]
        if s == t:                                   # loop-back around the outside
            d = 0.12
            if s in ("left", "right"):
                xo = max(px, qx) + d if s == "right" else min(px, qx) - d
                if not -0.01 < xo < W + 0.01:
                    raise SpecError(f"edge {e['id']}: no room outside the diagram to loop back")
                return [(px, py), (xo, py), (xo, qy), (qx, qy)]
            yo = max(py, qy) + d if s == "bottom" else min(py, qy) - d
            if not 0.0 < yo < H:
                raise SpecError(f"edge {e['id']}: no room outside the diagram to loop back")
            return [(px, py), (px, yo), (qx, yo), (qx, qy)]
        h_start = s in ("left", "right")
        h_end = t in ("left", "right")
        if h_start != h_end:                         # one elbow
            ex, ey = (qx, py) if h_start else (px, qy)
            good_s = {"right": ex > px, "left": ex < px, "bottom": ey > py, "top": ey < py}[s]
            # the arrow arrives travelling toward the node, so it starts outside that side
            good_t = {"left": ex < qx, "right": ex > qx, "top": ey < qy, "bottom": ey > qy}[t]
            if not (good_s and good_t):
                raise SpecError(f"edge {e['id']}: '{e['src']}.{s}' to '{e['dst']}.{t}' "
                                "cannot be drawn with one elbow; pick other sides")
            return [(px, py), (ex, ey), (qx, qy)]
        raise SpecError(f"edge {e['id']}: '{e['src']}.{s}' to '{e['dst']}.{t}' faces away; "
                        "pick other sides")

    for e in edges:
        e["pts"] = route(e)

    # ---- draw ------------------------------------------------------------
    layout = {"figure": {"id": "", "width_px": round(W * DPI), "height_px": round(H * DPI),
                         "dpi": DPI, "width_in": W, "style": style_name},
              "boxes": [], "texts": [], "arrows": []}
    if spec.get("include_width_in"):
        layout["figure"]["include_width_in"] = float(spec["include_width_in"])

    def px_bbox(t):
        bb = t.get_window_extent(m.renderer)
        return [round(bb.x0, 1), round(H * DPI - bb.y1, 1),
                round(bb.x1, 1), round(H * DPI - bb.y0, 1)]

    def put_text(tid, owner, x, y, s, pt, weight, color, ha, va):
        t = ax.text(x, y, s, fontsize=pt, fontweight=weight, fontfamily=family,
                    color=color, ha=ha, va=va, linespacing=1.15)
        layout["texts"].append({"id": tid, "owner": owner, "bbox": px_bbox(t),
                                "font_pt": pt, "text": s})
        return t

    for n in nodes.values():
        accent = bool(n.get("accent"))
        face = st["accent_face"] if accent else (
            KIND_COLORS.get(n.get("kind", "default"), KIND_COLORS["default"])
            if st["per_kind"] else st["face"])
        ax.add_patch(FancyBboxPatch(
            (n["x0"], n["y0"]), n["x1"] - n["x0"], n["y1"] - n["y0"],
            boxstyle=f"round,pad=0,rounding_size={st['radius']}",
            ec=st["accent"] if accent else st["edge"], fc=face,
            lw=st["accent_lw"] if accent else st["lw"], zorder=2))
        layout["boxes"].append({"id": n["id"], "accent": accent,
                                "bbox": [round(n["x0"] * DPI, 1), round(n["y0"] * DPI, 1),
                                         round(n["x1"] * DPI, 1), round(n["y1"] * DPI, 1)]})
        cx, cy = (n["x0"] + n["x1"]) / 2, (n["y0"] + n["y1"]) / 2
        block = n["th"] + (LINE_GAP + n["dh"] if n["dh"] else 0.0)
        top = cy - block / 2
        put_text(f"{n['id']}.title", n["id"], cx, top, n["title_w"], TITLE_PT, "bold",
                 st["accent"] if accent and not st["per_kind"] else st["title_color"],
                 "center", "top").set_zorder(3)
        if n["detail_w"]:
            put_text(f"{n['id']}.detail", n["id"], cx, top + n["th"] + LINE_GAP, n["detail_w"],
                     DETAIL_PT, "normal", st["detail_color"], "center", "top").set_zorder(3)

    for e in edges:
        pts = e["pts"]
        segs = list(zip(pts[:-1], pts[1:]))
        for (x0, y0), (x1, y1) in segs[:-1]:
            ax.plot([x0, x1], [y0, y1], color=st["arrow"], lw=0.7, solid_capstyle="butt", zorder=1)
        (x0, y0), (x1, y1) = segs[-1]
        ax.add_patch(FancyArrowPatch(
            (x0, y0), (x1, y1), arrowstyle="->,head_length=0.35,head_width=0.18",
            mutation_scale=10, color=st["arrow"], lw=0.7, shrinkA=0, shrinkB=0, zorder=1))
        layout["arrows"].append({
            "id": e["id"], "from": e["src"], "to": e["dst"],
            "segments": [[round(a * DPI, 1), round(b * DPI, 1), round(c * DPI, 1), round(d * DPI, 1)]
                         for (a, b), (c, d) in segs]})
        if e["label"]:
            horiz = [s for s in segs if abs(s[0][1] - s[1][1]) < 1e-6 and abs(s[0][0] - s[1][0]) > 0.02]
            vert = [s for s in segs if abs(s[0][0] - s[1][0]) < 1e-6 and abs(s[0][1] - s[1][1]) > 0.02]
            tid = f"{e['id']}.label"
            if horiz:
                (x0, y0), (x1, y1) = max(horiz, key=lambda s: abs(s[1][0] - s[0][0]))
                text, _ = m.wrap(e["label"], abs(x1 - x0) - 0.06, LABEL_PT)
                put_text(tid, None, (x0 + x1) / 2, y0 - 0.035, text, LABEL_PT, "normal",
                         st["label_color"], "center", "bottom")
            else:
                (x0, y0), (x1, y1) = max(vert, key=lambda s: abs(s[1][1] - s[0][1]))
                text, _ = m.wrap(e["label"], 1.0, LABEL_PT)
                put_text(tid, None, x0 + 0.05, (y0 + y1) / 2, text, LABEL_PT, "normal",
                         st["label_color"], "left", "center")

    return fig, layout, notes


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--spec", required=True, help="path to JSON spec")
    p.add_argument("--out",  required=True, help="path to output PNG")
    args = p.parse_args()

    with open(args.spec) as f:
        spec = json.load(f)

    try:
        fig, layout, notes = build(spec)
    except SpecError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    for note in notes:
        print(note, file=sys.stderr)

    stem = os.path.splitext(os.path.basename(args.out))[0]
    layout["figure"]["id"] = stem
    findings = check_layout(layout)
    errors = [f for f in findings if f["severity"] == "ERROR"]
    for f in findings:
        print(f"{f['severity']}: [{f['code']}] {f['message']}", file=sys.stderr)
    if errors:
        print(f"REFUSED: not saving {args.out}; {len(errors)} layout error(s) above. "
              "Move nodes, change sides, or shorten text and re-run.", file=sys.stderr)
        plt.close(fig)
        return 1

    fig.savefig(args.out, dpi=DPI)
    plt.close(fig)
    sidecar = os.path.splitext(args.out)[0] + ".layout.json"
    with open(sidecar, "w") as f:
        json.dump(layout, f, indent=1)
    print(f"OK: rendered diagram {args.out} ({len(layout['boxes'])} nodes, "
          f"{len(layout['arrows'])} edges); layout in {sidecar}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
