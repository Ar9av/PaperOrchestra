#!/usr/bin/env python3
"""
redaction_scan.py: scan a paper (or any text file) built from private logs for things that should not ship.

Flags: home-directory paths, IPv4 addresses, email addresses, key-shaped strings (well-known prefixes,
long hex/base64 runs), and hostnames not on the allowlist. Allowlist: example.com/.org/.net, localhost,
/Users/dev, arxiv.org, doi.org, github.com, anthropic.com. Add more with --allow.

    python redaction_scan.py workspace/final/paper.tex [--allow mycorp.dev]

Exit: 0 clean, 1 findings, 2 input error.
"""
import argparse, re, sys

ALLOW = ["example.com", "example.org", "example.net", "localhost", "arxiv.org", "doi.org", "github.com", "anthropic.com"]
RULES = [
    ("home path", re.compile(r"(?:/Users/|/home/|C:\\Users\\)(?!dev\b)[A-Za-z0-9._-]+")),
    ("ipv4", re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("key prefix", re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[bp]-[A-Za-z0-9-]{10,}|hf_[A-Za-z0-9]{20,})")),
    ("long hex/base64", re.compile(r"\b(?:[0-9a-fA-F]{40,}|[A-Za-z0-9+/]{48,}={0,2})\b")),
    ("hostname", re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|ai|co|cloud|app)\b", re.I)),
]


def scan(text, allow=ALLOW):
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("%"):
            continue
        for name, rx in RULES:
            for m in rx.finditer(line):
                s = m.group(0)
                if name == "hostname" and any(s.lower().endswith(a) for a in allow):
                    continue
                if name == "email" and any(s.lower().endswith(a) for a in allow):
                    continue
                if name == "ipv4" and (s.startswith(("0.", "127.")) or any(int(p) > 255 for p in s.split("."))):
                    continue
                out.append((i, name, s[:60]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--allow", action="append", default=[])
    a = ap.parse_args()
    try:
        text = open(a.file, encoding="utf-8").read()
    except OSError as e:
        print(f"ERROR: {e}", file=sys.stderr); return 2
    f = scan(text, ALLOW + a.allow)
    print(f"Redaction scan: {len(f)} findings")
    for i, n, s in f:
        print(f"  line {i}  {n}: {s}")
    return 1 if f else 0


if __name__ == "__main__":
    sys.exit(main())
