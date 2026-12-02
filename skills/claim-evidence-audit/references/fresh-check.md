# Fresh check (for claims that rest on one source or one labeller)

The audit shows a claim matches the log. It cannot show the log is independent evidence. When a headline
claim rests on a single result file, a single labeller (human or model), or a test set that shares a generator
with the training data, add one small check that does not share that source.

## When to trigger
- A headline number comes from one file or one labeller family.
- The test set was written by the same process as the training set (overlap risk).
- The only "real-world" set has almost no positive labels (see `metric_sanity.py`).

## How
1. Write 20-40 new cases yourself, outside the existing generators. Weight them toward kinds the main set
   under-covers. Write them to a file (not inline) with an id and a gold label.
2. Run the existing scorer on them. Do not tune anything afterwards.
3. Log them in a `## Fresh check` section with a `<!-- src: ... sha256:... -->` tag, the case count, who labelled,
   and the result as k/n.
4. In the paper, report it as supporting evidence only, and say its limits: small n, same model family as the
   labellers, author-written. Do not use it to replace the main result.
