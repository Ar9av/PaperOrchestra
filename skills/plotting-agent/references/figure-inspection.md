# Figure Inspection (matplotlib fallback path)

The PaperBanana path has a Critic loop. The matplotlib fallback does not, so a
layout defect that is obvious at a glance reaches the paper unless you look.
This is a required step, between rendering and captioning.

## Procedure

1. Open **every** rendered PNG with the host's image-reading tool.
2. Check it against the list below.
3. Fix and re-render until the list passes, **at most three rounds**.
4. Record each round in `workspace/figures/inspection.json`.
5. If the host cannot read images, record `"inspected": false` for the figure.
   `figure_lint.py` raises a `not-inspected` WARN and the final report must tell
   the user the figures were not looked at. Do not pretend.

## Checklist

- [ ] No arrow crosses a box or a label.
- [ ] No two labels touch.
- [ ] All text sits inside its box, with visible padding.
- [ ] A legend covers no data and no value label.
- [ ] Axis labels, tick labels and titles are not clipped at the edge.
- [ ] The figure is legible at the width it will be included at (text at
      least 6 pt as printed: `font_pt * include_width / figure_width`).

For charts, also run the checks in `plotting-pipeline.md` (axes, units, scale,
legend). For diagrams from `render_diagram.py` the first three are enforced
mechanically through the layout sidecar, but look anyway: the lint cannot see a
legend or an arrowhead that reads wrong.

## inspection.json

```json
{
  "figures": {
    "fig_arch": {
      "inspected": true,
      "rounds": [
        {"round": 1, "fixed": ["'closed minutes' label sat on the Rows box edge"]},
        {"round": 2, "fixed": []}
      ]
    },
    "fig_main_results": {"inspected": false}
  }
}
```

- One entry per figure id (the PNG stem).
- `rounds[].fixed` lists what that round changed; an empty list means the round
  passed. A figure that passed first time has one round with `"fixed": []`.
- More than three rounds raises `inspection-rounds-exceeded`: stop iterating and
  say in the report that a defect may remain.
- Figures produced by PaperBanana were viewed by its Critic loop; record them
  as `"inspected": true` with `"rounds": []` and add `"method": "paperbanana-critic"`.
