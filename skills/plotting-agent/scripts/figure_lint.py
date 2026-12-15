#!/usr/bin/env python3
"""
figure_lint.py — Check rendered figures and their captions before Step 4
splices them into the paper.

Figure defects are expensive in exactly the wrong way: they survive every
prose refinement iteration untouched, and they are the first thing a reviewer
sees. All of the checks here are mechanical — pixel dimensions, caption
coverage, whether the draft actually uses what Step 2 rendered.

PNG geometry is read from the IHDR chunk and DPI from pHYs directly, so this
script needs no imaging library (the repo ships deterministic helpers only).

Diagram layout (issue #42): when a renderer has written
`<figure>.layout.json` next to a figure (render_diagram.py does), the linter
also checks what is *inside* the diagram — text spilling out of its box, arrows
through boxes or labels, overlapping labels. See `check_layout`.

Inspection (issue #43): `figures/inspection.json` records that the host agent
opened each rendered figure. A figure with no entry, or one recorded with
`"inspected": false`, raises a WARN so the final report can say the figure was
never looked at.

Severity:
  ERROR — the paper will be wrong or incomplete (missing caption, unused
          figure, \\includegraphics pointing at a file that is not there,
          unusably small raster)
  WARN  — a reviewer will notice (low resolution, extreme aspect ratio,
          caption that numbers itself, caption too thin to carry a setting)

Exit codes:
    0 — no ERRORs (and no WARNs, if --strict)
    1 — at least one ERROR, or any WARN under --strict
    2 — figures directory or captions file missing

Usage:
    python figure_lint.py --figures workspace/figures \\
        --captions workspace/figures/captions.json \\
        [--paper workspace/drafts/paper.tex] [--json report.json] [--strict]
"""
import argparse
import json
import os
import re
import struct
import sys

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# A single-column figure in a two-column template is ~3.3in wide; 300 dpi is
# the usual camera-ready floor, so ~1000px is the practical minimum width.
MIN_WIDTH_WARN = 1000
MIN_WIDTH_ERROR = 600
MAX_ASPECT = 4.0

MIN_TEXT_PT = 6.0          # smallest text a reader can still use, as printed
MAX_INSPECTION_ROUNDS = 3
PX_TOL = 0.5               # pixel slack when comparing layout rectangles
SEG_TOL = 1.0              # an arrow touching its own box edge is not a crossing

CAPTION_NUMBERING = re.compile(r"^\s*(?:figure|fig\.?)\s*\d*\s*[:.]?\s", re.IGNORECASE)
PIPELINE_WORDS = re.compile(
    r"\b(?:architecture|pipeline|overview|framework|system|workflow|schematic)\b",
    re.IGNORECASE,
)


def png_geometry(path: str) -> dict | None:
    """Return {width, height, dpi} for a PNG, or None if it is not one."""
    with open(path, "rb") as f:
        head = f.read(33)
        if not head.startswith(PNG_SIGNATURE) or head[12:16] != b"IHDR":
            return None
        width, height = struct.unpack(">II", head[16:24])

        dpi = None
        f.seek(8)
        while True:
            header = f.read(8)
            if len(header) < 8:
                break
            length, ctype = struct.unpack(">I", header[:4])[0], header[4:8]
            if ctype == b"pHYs":
                ppu_x, _, unit = struct.unpack(">IIB", f.read(9))
                if unit == 1:                       # 1 = metre
                    dpi = round(ppu_x * 0.0254)
                break
            if ctype == b"IDAT":                    # pHYs always precedes IDAT
                break
            f.seek(length + 4, os.SEEK_CUR)         # payload + CRC
    return {"width": width, "height": height, "dpi": dpi}


def referenced_figures(tex: str) -> set[str]:
    """Basenames (without extension) of every \\includegraphics target."""
    out = set()
    for m in re.finditer(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", tex):
        out.add(os.path.splitext(os.path.basename(m.group(1).strip()))[0])
    return out


# --------------------------------------------------------------------------
# Diagram layout checks (sidecar `<figure>.layout.json`)
#
# Layout schema — every coordinate is in image pixels, origin top-left:
#   {"figure": {"id", "width_px", "height_px", "dpi", "width_in",
#               "include_width_in"?},
#    "boxes":  [{"id", "bbox": [x0, y0, x1, y1], "accent"?: bool}],
#    "texts":  [{"id", "owner": <box id> | null, "bbox": [...], "font_pt", "text"}],
#    "arrows": [{"id", "from": <box id>, "to": <box id>,
#                "segments": [[x0, y0, x1, y1], ...]}]}
# --------------------------------------------------------------------------

def _rects_intersect(a, b, tol: float = PX_TOL) -> bool:
    return a[0] < b[2] - tol and b[0] < a[2] - tol and a[1] < b[3] - tol and b[1] < a[3] - tol


def _segment_hits_rect(seg, rect, tol: float = SEG_TOL) -> bool:
    """Liang-Barsky clip of a segment against `rect` shrunk by `tol` pixels."""
    xmin, ymin, xmax, ymax = rect[0] + tol, rect[1] + tol, rect[2] - tol, rect[3] - tol
    if xmin >= xmax or ymin >= ymax:
        return False
    x0, y0, x1, y1 = seg
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0), (-dy, y0 - ymin), (dy, ymax - y0)):
        if p == 0:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return False
            t0 = max(t0, r)
        else:
            if r < t0:
                return False
            t1 = min(t1, r)
    return t0 <= t1


def _px(v: float) -> str:
    return f"{v:.0f}px"


def check_layout(layout: dict, include_width_in: float | None = None) -> list[dict]:
    """Findings for one diagram layout sidecar. Each names the items involved."""
    findings: list[dict] = []
    fig_info = layout.get("figure", {}) if isinstance(layout, dict) else {}
    fig = str(fig_info.get("id", ""))

    def add(sev: str, code: str, msg: str) -> None:
        findings.append({"severity": sev, "code": code, "figure": fig, "message": msg})

    try:
        boxes = {b["id"]: b["bbox"] for b in layout.get("boxes", [])}
        texts = layout.get("texts", [])
        arrows = layout.get("arrows", [])
        for t in texts:
            t["bbox"], t["id"]
        for a in arrows:
            a["segments"], a["id"]
        for bb in list(boxes.values()) + [t["bbox"] for t in texts]:
            if len(bb) != 4:
                raise ValueError("bbox must have four numbers")
    except (KeyError, TypeError, ValueError, AttributeError) as e:
        add("ERROR", "bad-layout", f"layout sidecar is malformed ({e!r})")
        return findings

    # text-overflows-box
    for t in texts:
        owner = t.get("owner")
        if owner is None or owner not in boxes:
            continue
        b, r = boxes[owner], t["bbox"]
        over = max(b[0] - r[0], b[1] - r[1], r[2] - b[2], r[3] - b[3])
        if over > PX_TOL:
            add("ERROR", "text-overflows-box",
                f"text '{t['id']}' extends {_px(over)} past box '{owner}'")

    # arrow-crosses-box / arrow-crosses-text / diagonal-arrow
    for a in arrows:
        ends = {a.get("from"), a.get("to")}
        for bid, b in boxes.items():
            if bid in ends:
                continue
            if any(_segment_hits_rect(s, b) for s in a["segments"]):
                add("ERROR", "arrow-crosses-box",
                    f"arrow '{a['id']}' passes through box '{bid}'")
        for t in texts:
            if any(_segment_hits_rect(s, t["bbox"], tol=0.5) for s in a["segments"]):
                add("ERROR", "arrow-crosses-text",
                    f"arrow '{a['id']}' passes through text '{t['id']}'")
        for s in a["segments"]:
            if abs(s[2] - s[0]) > SEG_TOL and abs(s[3] - s[1]) > SEG_TOL:
                add("WARN", "diagonal-arrow",
                    f"arrow '{a['id']}' has a diagonal segment; route it horizontally "
                    "and vertically")
                break

    # labels-overlap
    for i, t1 in enumerate(texts):
        for t2 in texts[i + 1:]:
            if _rects_intersect(t1["bbox"], t2["bbox"]):
                add("ERROR", "labels-overlap",
                    f"text '{t1['id']}' overlaps text '{t2['id']}'")

    # label-overlaps-box: a free-standing label (edge label) sitting on a box
    for t in texts:
        if t.get("owner") is not None:
            continue
        for bid, b in boxes.items():
            if _rects_intersect(t["bbox"], b):
                add("ERROR", "label-overlaps-box",
                    f"label '{t['id']}' overlaps box '{bid}'")

    # multiple-accents
    accents = [b["id"] for b in layout.get("boxes", []) if b.get("accent")]
    if len(accents) > 1:
        add("WARN", "multiple-accents",
            f"{len(accents)} boxes carry the accent colour ({', '.join(accents)}); "
            "use it for the one box the paper is about")

    # text-too-small, at the width the paper includes the figure
    width_in = fig_info.get("width_in")
    width_in_inc = include_width_in or fig_info.get("include_width_in") or width_in
    if width_in and width_in_inc:
        scale = width_in_inc / width_in
        for t in texts:
            pt = float(t.get("font_pt", 0)) * scale
            if 0 < pt < MIN_TEXT_PT:
                add("WARN", "text-too-small",
                    f"text '{t['id']}' prints at {pt:.1f}pt when the figure is "
                    f"{width_in_inc:.1f}in wide (floor {MIN_TEXT_PT:.0f}pt)")

    return findings


_WIDTH_RE = re.compile(
    r"\\includegraphics\s*\[[^\]]*?width\s*=\s*([0-9.]*)\s*"
    r"(\\linewidth|\\columnwidth|\\textwidth|in|cm|mm|pt)[^\]]*\]\s*\{([^}]*)\}")


def included_width_in(tex: str, stem: str, column_in: float, text_in: float) -> float | None:
    """Width in inches at which `stem` is included, or None if it cannot be told."""
    for m in _WIDTH_RE.finditer(tex):
        if os.path.splitext(os.path.basename(m.group(3).strip()))[0] != stem:
            continue
        num = float(m.group(1)) if m.group(1) not in ("", ".") else 1.0
        unit = m.group(2)
        if unit in ("\\linewidth", "\\columnwidth"):
            return num * column_in
        if unit == "\\textwidth":
            return num * text_in
        return num * {"in": 1.0, "cm": 1 / 2.54, "mm": 1 / 25.4, "pt": 1 / 72.27}[unit]
    return None


def load_inspection(figures_dir: str) -> tuple[dict | None, str | None]:
    """(figures-map or None if no file, error message or None)."""
    path = os.path.join(figures_dir, "inspection.json")
    if not os.path.exists(path):
        return None, None
    try:
        with open(path) as f:
            data = json.load(f)
        figs = data.get("figures", data)
        if not isinstance(figs, dict):
            raise ValueError("expected an object keyed by figure id")
        return figs, None
    except (ValueError, OSError, AttributeError) as e:
        return None, f"inspection.json is unreadable ({e})"


def lint(figures_dir: str, captions: dict, tex: str | None,
         column_width_in: float = 3.4, text_width_in: float = 7.0) -> list[dict]:
    findings: list[dict] = []

    def add(sev: str, code: str, subject: str, msg: str) -> None:
        findings.append({"severity": sev, "code": code, "figure": subject, "message": msg})

    files = sorted(f for f in os.listdir(figures_dir)
                   if f.lower().endswith((".png", ".pdf", ".jpg", ".jpeg")))
    stems = {os.path.splitext(f)[0] for f in files}
    inspection, inspection_err = load_inspection(figures_dir)
    if inspection_err:
        add("ERROR", "bad-inspection", "(set)", inspection_err)
        inspection = {}
    inspection = inspection or {}

    for name in files:
        stem = os.path.splitext(name)[0]
        path = os.path.join(figures_dir, name)

        geo = png_geometry(path) if name.lower().endswith(".png") else None
        if geo:
            w, h = geo["width"], geo["height"]
            if w < MIN_WIDTH_ERROR:
                add("ERROR", "unusable-resolution", stem,
                    f"{w}x{h}px is too small to print; re-render at dpi>=300")
            elif w < MIN_WIDTH_WARN:
                add("WARN", "low-resolution", stem,
                    f"{w}x{h}px (~{w // 3}dpi at single-column width); "
                    "re-render at dpi>=300")
            ratio = max(w / h, h / w)
            if ratio > MAX_ASPECT:
                add("WARN", "extreme-aspect", stem,
                    f"aspect ratio {w}:{h} ({ratio:.1f}:1) will be illegible when "
                    "scaled to column width")

        if stem not in captions:
            add("ERROR", "missing-caption", stem, "rendered figure has no entry in captions.json")

        # Was the figure ever looked at?
        entry = inspection.get(stem)
        if not inspection_err:
            if not isinstance(entry, dict):
                add("WARN", "not-inspected", stem,
                    "no entry in inspection.json; open the figure and check it against "
                    "references/figure-inspection.md")
            elif entry.get("inspected") is False:
                add("WARN", "not-inspected", stem,
                    "recorded as not inspected (the host could not read images); the "
                    "report should say this figure was never looked at")
            elif len(entry.get("rounds") or []) > MAX_INSPECTION_ROUNDS:
                add("WARN", "inspection-rounds-exceeded", stem,
                    f"{len(entry['rounds'])} inspection rounds recorded; the cap is "
                    f"{MAX_INSPECTION_ROUNDS}, so a defect may remain")

        # Diagram layout sidecar, when the renderer wrote one.
        sidecar = os.path.join(figures_dir, stem + ".layout.json")
        if os.path.exists(sidecar):
            try:
                with open(sidecar) as f:
                    layout = json.load(f)
            except (ValueError, OSError) as e:
                add("ERROR", "bad-layout", stem, f"layout sidecar is unreadable ({e})")
            else:
                inc = included_width_in(tex, stem, column_width_in, text_width_in) if tex else None
                for fnd in check_layout(layout, inc):
                    fnd["figure"] = stem
                    findings.append(fnd)

        if tex is not None and stem not in referenced_figures(tex):
            add("ERROR", "unused-figure", stem,
                "not referenced by any \\includegraphics; the prompt requires every "
                "rendered figure to appear in the paper")

    for stem, caption in captions.items():
        if stem not in stems:
            add("ERROR", "orphan-caption", stem,
                "captions.json entry has no corresponding file in the figures directory")
        text = (caption or "").strip()
        if not text:
            add("ERROR", "empty-caption", stem, "caption is empty")
            continue
        if CAPTION_NUMBERING.match(text):
            add("WARN", "self-numbered-caption", stem,
                "caption starts with 'Figure N'; LaTeX numbers figures itself")
        if len(text.split()) < 8:
            add("WARN", "thin-caption", stem,
                f"caption is {len(text.split())} words; state what is plotted, on what "
                "axes, and what the reader should conclude")

    if captions and not any(PIPELINE_WORDS.search(c or "") for c in captions.values()):
        add("WARN", "no-pipeline-figure", "(set)",
            "no caption describes an architecture/pipeline/overview figure; papers "
            "without one make the reader reconstruct the method from prose")

    if tex is not None:
        for ref in referenced_figures(tex):
            if ref not in stems:
                add("ERROR", "missing-file", ref,
                    "\\includegraphics references a file that is not in the figures directory")

    return findings


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--figures", required=True, help="Path to workspace/figures")
    ap.add_argument("--captions", help="Path to captions.json (default: <figures>/captions.json)")
    ap.add_argument("--paper", help="Optional draft to cross-check \\includegraphics against")
    ap.add_argument("--column-width-in", type=float, default=3.4,
                    help="Inches that \\linewidth/\\columnwidth resolve to when --paper is given")
    ap.add_argument("--text-width-in", type=float, default=7.0,
                    help="Inches that \\textwidth resolves to when --paper is given")
    ap.add_argument("--json", help="Optional path for the machine-readable report")
    ap.add_argument("--strict", action="store_true", help="Exit 1 on WARNs too")
    args = ap.parse_args()

    captions_path = args.captions or os.path.join(args.figures, "captions.json")
    if not os.path.isdir(args.figures):
        print(f"ERROR: figures directory not found: {args.figures}", file=sys.stderr)
        return 2
    if not os.path.exists(captions_path):
        print(f"ERROR: captions file not found: {captions_path}", file=sys.stderr)
        return 2

    with open(captions_path) as f:
        captions = json.load(f)

    tex = None
    if args.paper:
        if not os.path.exists(args.paper):
            print(f"ERROR: paper not found: {args.paper}", file=sys.stderr)
            return 2
        with open(args.paper) as f:
            tex = f.read()

    findings = lint(args.figures, captions, tex, args.column_width_in, args.text_width_in)
    errors = [f for f in findings if f["severity"] == "ERROR"]
    warns = [f for f in findings if f["severity"] == "WARN"]

    print(f"figure_lint: {len(captions)} caption(s), {len(errors)} error(s), "
          f"{len(warns)} warning(s)")
    for f in findings:
        print(f"  {f['severity']:5s} [{f['code']}] {f['figure']}: {f['message']}")

    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)) or ".", exist_ok=True)
        with open(args.json, "w") as fh:
            json.dump({"findings": findings}, fh, indent=2, ensure_ascii=False)

    if errors or (warns and args.strict):
        return 1
    if not findings:
        print("OK: figures and captions are consistent")
    return 0


if __name__ == "__main__":
    sys.exit(main())
