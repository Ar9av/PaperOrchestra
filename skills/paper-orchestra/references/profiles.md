# Profiles

The default profile is a full conference paper (all five steps). Two lighter profiles are allowed; state the
profile in `workspace/inputs/conference_guidelines.md` so the skipped steps are a recorded choice.

## short-report
For an internal audit or short technical report built from existing results.
- May skip: Step 2 (plotting) and the deep search in Step 3, and the refinement loop (Step 5) down to one pass.
- Floor (do not skip): at least 4 verified references, at least one table or figure that carries the main
  result, a Limitations section, the claim-evidence audit, `metric_sanity.py`, `redaction_scan.py`.
- Name what was skipped in the final summary to the user.

## audit-report
For a report whose main output is an evaluation of a system, including negative results.
- Put limitations and "what the evidence does not show" before conclusions.
- Component scorecard: mark author-judgement scores with `\jscore{0.55}` (define `\newcommand{\jscore}[1]{#1}`);
  `numeric_consistency.py` skips them. Each score needs a "what would raise it" cell. Never present a
  `\jscore` as a measured value.
- Required log lines: `trivial baseline:` and, for each labelled set, `labels: a=N b=M` (checked by `metric_sanity.py`).
- Report negative results and rejected alternatives in their own paragraph.
