# Conceptual Diagram Patterns

For `plot_type == "diagram"` figures: framework overviews, system pipelines,
algorithmic flows, architectural block diagrams.

The paper's Fig. 1 (PaperOrchestra overview) is a canonical example: boxes
representing agents, arrows showing data flow, grouped sub-systems with
labeled inputs and outputs.

## Tools

- **`render_diagram.py`** — grid placement, orthogonal arrows, measured text
  (matplotlib; no external deps). The default for the fallback path.
- **matplotlib patches** — only for what the helper cannot express (grouped
  sub-system rectangles, curved flows). Then you own the layout: follow the
  anti-patterns below and view the result.
- **graphviz** — best for DAGs where layout doesn't matter; requires the
  `graphviz` Python binding and the `dot` system binary. Use only if the
  diagram is purely topological.

This skill defaults to matplotlib because it ships in `requirements.txt` and
needs no system binary.

## Style convention

The default look is quiet, so it holds up at column width and in greyscale
print:

- white boxes, thin black outline, small corner radius
- a **bold title** line and a second line of **grey detail** in each box
- a sans-serif face for diagram text
- black arrows with small open heads
- **one accent colour**, used for the single box the paper is about

Colour must carry information the labels do not. Five tints for five kinds of
box carry none, so the per-kind palette is opt-in (`"style": "palette"`).

![Worked example](example-diagram.png)

## Block diagram pattern (boxes + arrows)

Do not type coordinates. Describe the grid and the edges and let
`scripts/render_diagram.py` place, route, wrap and measure. The example above
is this spec (`references/example-diagram.json`):

```json
{
  "aspect_ratio": "21:9",
  "style": "plain",
  "include_width_in": 7.0,
  "nodes": [
    {"id": "idea",     "col": 0, "row": 0, "title": "Idea",       "detail": "idea.md"},
    {"id": "log",      "col": 0, "row": 1, "title": "Exp. log",   "detail": "experimental_log.md"},
    {"id": "template", "col": 0, "row": 2, "title": "Template",   "detail": "LaTeX + guidelines"},
    {"id": "outline",  "col": 1, "row": 1, "title": "Outline",    "detail": "outline.json"},
    {"id": "plotting", "col": 2, "row": 0, "title": "Plotting",   "detail": "figures + captions"},
    {"id": "lit",      "col": 2, "row": 2, "title": "Literature", "detail": "verified refs.bib"},
    {"id": "writer",   "col": 2, "row": 1, "title": "Writer",     "detail": "one call, paper.tex"},
    {"id": "refine",   "col": 3, "row": 1, "title": "Refinement", "detail": "review, revise, gate", "accent": true},
    {"id": "paper",    "col": 3, "row": 2, "title": "Paper",      "detail": "paper.pdf"}
  ],
  "edges": [
    {"from": "idea.right",     "to": "outline.left"},
    {"from": "log.right",      "to": "outline.left"},
    {"from": "template.right", "to": "outline.left"},
    {"from": "outline.right",  "to": "plotting.left"},
    {"from": "outline.right",  "to": "writer.left"},
    {"from": "outline.right",  "to": "lit.left"},
    {"from": "plotting.bottom","to": "writer.top"},
    {"from": "lit.top",        "to": "writer.bottom"},
    {"from": "writer.right",   "to": "refine.left", "label": "draft"},
    {"from": "refine.bottom",  "to": "paper.top"}
  ]
}
```

- **Grid placement.** A node takes `col`, `row` and optional `colspan` /
  `rowspan`. Column widths and gutters are computed, so boxes in a column share
  edges and a gutter is as wide as the label that sits in it.
- **Title and detail.** `title` is drawn bold, `detail` in grey below it; the
  pair is centred vertically. `label` is a synonym for `title`.
- **Accent.** `"accent": true` on at most one node; a second one warns.
- **Ports and orthogonal arrows.** An endpoint is `id.side` (`left`, `right`,
  `top`, `bottom`). Arrows are horizontal or vertical only. Boxes that face
  each other and overlap get a straight arrow; otherwise a Z route, one elbow
  when a horizontal side meets a vertical one (`a.right` to `b.top`), and a
  U-shaped loop-back for the same side to the same side (`refine.top` to
  `writer.top`). Edges sharing a side are spread along it.
- **Labels live in gutters.** An edge label is centred above a horizontal arrow
  (or beside a vertical one), wrapped to the gutter width, and widens the gutter
  if it needs room.
- **Text is measured.** Wrapped text is measured with the figure's own renderer
  against its box. A box grows to fit; a word wider than the box, an arrow that
  would pass through a box or a label, or two labels that touch makes the script
  exit 1 with `REFUSED` and write nothing. Fix the spec (other sides, another
  column, shorter text) and re-run.

```bash
python skills/plotting-agent/scripts/render_diagram.py \
    --spec diagram_spec.json --out workspace/figures/<figure_id>.png
```

It also writes `workspace/figures/<figure_id>.layout.json` (pixel boxes of every
box, text item and arrow segment) which `figure_lint.py` re-checks. Set
`include_width_in` to the width the paper includes the figure at, so the lint
can warn about text that would print under 6 pt. Text is 8 pt / 7 pt at the
figure's own width: a 7in figure included at 3.4in prints at about 4 pt.

A route is refused when it cannot be drawn orthogonally without crossing
something. Typical fixes: move one box a column over so a straight arrow has a
clear path, route `a.bottom` to `b.top` instead of `right` to `left`, or put a
long skip-over edge on a loop-back.

## Pipeline / flowchart pattern (linear with branches)

Same spec, one row of nodes left to right with an edge between successive
nodes. For parallel branches (Steps 2 ∥ 3 in PaperOrchestra), give each branch
its own row and fork and join with `right`/`left` edges, as `plotting` and
`lit` do in the example.

## Algorithm-as-graph pattern

For diagrams that are *just* a topological graph (no labels of importance,
just nodes-and-edges), use graphviz:

```python
import graphviz
g = graphviz.Digraph(format='png')
g.attr(dpi='300', rankdir='LR', fontname='Times-Roman', fontsize='8')
g.attr('node', shape='box', style='rounded,filled',
       fillcolor='#cfe2f3', color='#2060cc', fontname='Times-Roman', fontsize='8')
g.attr('edge', color='#2060cc', fontname='Times-Roman', fontsize='7')
g.edge('Input', 'Encoder')
g.edge('Encoder', 'Decoder')
g.edge('Decoder', 'Output')
g.render(out_path.replace('.png', ''), cleanup=True)
```

## Anti-patterns

- Never use clip-art icons or emoji.
- Never use color as the *only* signal (always pair with shape or label).
- Never use more than one accent colour.
- Never use tinted fills that encode nothing (five kinds, five tints, same
  meaning as the label).
- Never let arrows cross labels or boxes. The helper refuses to save one; if
  you hand-write patches, route with horizontal and vertical segments only and
  put labels in the gutter.
- Never draw diagonal arrows between hand-typed coordinates.
- Never let text touch or leave its box outline.
- Never use a bitmap background.
- Always `axis('off')` for diagrams; no spines, no ticks, no grid.
