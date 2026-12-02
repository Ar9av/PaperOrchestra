#!/usr/bin/env python3
"""
metric_sanity.py: catch metrics that cannot support the claim made about them.

Reads the experimental log (and optionally the paper) and reports:
  - every k/n fraction with its Wilson 95% interval; WARN when n < --min-n and the paper
    never mentions an interval/CI/uncertainty
  - "labels:" lines (e.g. `labels: allow=1450 ask=1`): WARN when a class is under --min-share
    of the total, because a constant predictor then scores ~perfectly on that set
  - WARN when the log has no "trivial baseline" line (e.g. `trivial baseline: always-allow 1450/1451`)

    python metric_sanity.py --log workspace/inputs/experimental_log.md [--paper workspace/final/paper.tex]

Exit: 0 no warnings, 1 warnings, 2 input error.
"""
import argparse, math, re, sys

FRAC = re.compile(r"(?<![\d./])(\d{1,6})\s*/\s*(\d{1,6})(?![\d/])")
LABELS = re.compile(r"labels:\s*(.+)", re.I)
KV = re.compile(r"([A-Za-z_][\w-]*)\s*=\s*(\d+)")


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def check(log, paper="", min_n=30, min_share=0.01):
    warns, fr, seen = [], [], set()
    for m in FRAC.finditer(log):
        k, n = int(m.group(1)), int(m.group(2))
        if n == 0 or k > n or (k, n) in seen:
            continue
        seen.add((k, n))
        lo, hi = wilson(k, n)
        fr.append((k, n, lo, hi))
    mentions_ci = bool(re.search(r"confidence interval|\bCI\b|Wilson|uncertain|interval", paper, re.I))
    small = [f for f in fr if f[1] < min_n]
    if small and paper and not mentions_ci:
        warns.append(f"{len(small)} fractions have n < {min_n} (e.g. {small[0][0]}/{small[0][1]}) "
                     "and the paper reports no interval or uncertainty")
    for m in LABELS.finditer(log):
        kv = {k: int(v) for k, v in KV.findall(m.group(1))}
        tot = sum(kv.values())
        for k, v in kv.items():
            if tot and v / tot < min_share:
                warns.append(f"labels: class '{k}' is {v}/{tot} ({v / tot:.2%}); a constant predictor scores "
                             f"{max(kv.values()) / tot:.2%} here")
    if not re.search(r"trivial baseline", log, re.I):
        warns.append("no 'trivial baseline' line in the log (e.g. always-majority-class score)")
    return {"fractions": fr, "warnings": warns}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", required=True)
    ap.add_argument("--paper", default="")
    ap.add_argument("--min-n", type=int, default=30)
    ap.add_argument("--min-share", type=float, default=0.01)
    a = ap.parse_args()
    try:
        log = open(a.log, encoding="utf-8").read()
        paper = open(a.paper, encoding="utf-8").read() if a.paper else ""
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr); return 2
    r = check(log, paper, a.min_n, a.min_share)
    print(f"Metric sanity: {len(r['fractions'])} fractions, {len(r['warnings'])} warnings")
    for k, n, lo, hi in r["fractions"]:
        if n < a.min_n:
            print(f"  small n  {k}/{n}  95% Wilson [{lo:.2f}, {hi:.2f}]")
    for w in r["warnings"]:
        print(f"  WARN  {w}")
    return 1 if r["warnings"] else 0


if __name__ == "__main__":
    sys.exit(main())
