#!/usr/bin/env python3
"""
log_provenance.py: check that experimental_log.md sections point at real, unchanged source files.

A section (## heading) is "tagged" when it contains one or more lines like
    <!-- src: results/suite/v4/hand.json sha256:3f2a... -->
Paths resolve against --root. Without a sha256 the tag is "unpinned" (warning).
Numbers in untagged sections are listed so a human can tag them or mark them derived
(a section whose heading starts with "Derived" is exempt).

    python log_provenance.py --log workspace/inputs/experimental_log.md --root /path/to/data
    python log_provenance.py --pin results/a.json --root /path/to/data   # prints the tag to paste

Exit: 0 ok, 1 missing/changed source (or untagged numbers with --strict), 2 input error.
"""
import argparse, hashlib, os, re, sys

TAG = re.compile(r"<!--\s*src:\s*(\S+)(?:\s+sha256:([0-9a-fA-F]{8,64}))?\s*-->")
NUM = re.compile(r"\d+(?:\.\d+)?%?")


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(text, root):
    sections, cur = [], {"title": "(preamble)", "lines": []}
    for line in text.splitlines():
        if line.startswith("## "):
            sections.append(cur)
            cur = {"title": line[3:].strip(), "lines": []}
        else:
            cur["lines"].append(line)
    sections.append(cur)
    bad, unpinned, untagged, ok = [], [], [], 0
    for s in sections:
        tags = [m for l in s["lines"] for m in TAG.finditer(l)]
        body = [l for l in s["lines"] if not TAG.search(l)]
        for m in tags:
            p, want = m.group(1), m.group(2)
            full = os.path.join(root, p)
            if not os.path.isfile(full):
                bad.append(f"{s['title']}: missing source {p}")
            elif want is None:
                unpinned.append(f"{s['title']}: {p} has no sha256")
            elif not sha(full).startswith(want.lower()):
                bad.append(f"{s['title']}: {p} changed since it was pinned")
            else:
                ok += 1
        if not tags and not s["title"].lower().startswith(("derived", "(preamble)")):
            n = sum(len([x for x in NUM.findall(l) if len(x) > 2 or "." in x or "%" in x]) for l in body)
            if n:
                untagged.append(f"{s['title']}: {n} numbers, no src tag")
    return {"ok": ok, "bad": bad, "unpinned": unpinned, "untagged": untagged}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log")
    ap.add_argument("--root", default=".")
    ap.add_argument("--pin", help="print a src tag for this path (relative to --root)")
    ap.add_argument("--strict", action="store_true", help="untagged numbers and unpinned tags fail")
    a = ap.parse_args()
    if a.pin:
        full = os.path.join(a.root, a.pin)
        if not os.path.isfile(full):
            print(f"ERROR: {full} not found", file=sys.stderr); return 2
        print(f"<!-- src: {a.pin} sha256:{sha(full)} -->"); return 0
    if not a.log:
        ap.error("--log or --pin required")
    try:
        r = check(open(a.log, encoding="utf-8").read(), a.root)
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr); return 2
    print(f"Provenance: {r['ok']} pinned sources verified")
    for k, label in (("bad", "FAIL"), ("unpinned", "WARN"), ("untagged", "WARN")):
        for m in r[k]:
            print(f"  {label}  {m}")
    return 1 if r["bad"] or (a.strict and (r["unpinned"] or r["untagged"])) else 0


if __name__ == "__main__":
    sys.exit(main())
