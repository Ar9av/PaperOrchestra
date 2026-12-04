#!/usr/bin/env python3
"""
pdf_preflight.py — Measure the compiled PDF and its LaTeX log before accepting it.

Checks:
    page-limit      main-body pages vs the venue limit. The body ends where the
                    References (or Appendix) heading starts; a page that carries
                    body text above that heading counts as a body page.
    undefined-refs  \\ref / \\cite targets LaTeX could not resolve ("??" in the PDF)
    overfull-hbox   lines sticking out of the margin by more than --max-overfull pt

The page limit comes from --page-limit, or is read from --guidelines. The line
it was read from is printed so a misreading is visible. If neither yields a
limit, the page check is reported as SKIP, never as PASS.

If no References/Appendix heading is found, every page counts as body: the
check can then over-count, but it never hides an overlong paper.

Reading the PDF needs pypdf (in requirements.txt) or the `pdftotext` binary.

Usage:
    python pdf_preflight.py --pdf workspace/final/paper.pdf \\
        --guidelines workspace/inputs/conference_guidelines.md \\
        --json workspace/final/preflight.json
    python pdf_preflight.py --pdf paper.pdf --page-limit 9 \\
        --end-heading "Ethics Statement"      # venue does not count this section

Exit codes:
    0  no check failed (skipped checks are listed in the report)
    1  one or more checks failed
    2  could not run: PDF or log missing/unreadable, or no PDF text reader
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

LOG_WRAP = 79  # TeX's default max_print_line
DEFAULT_MAX_OVERFULL = 5.0
REFERENCE_HEADINGS = ("References", "Bibliography", "Works Cited", "Literature Cited")
APPENDIX_HEADINGS = ("Appendix", "Appendices", "Supplementary Material",
                     "Supplementary Materials")


class PreflightError(Exception):
    """The preflight could not be carried out (exit code 2)."""


# ---------------------------------------------------------------- page limit

_WORD_NUMBERS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_NUM = r"(?:\d+|" + "|".join(_WORD_NUMBERS) + r")"
_PAGES = re.compile(
    rf"\b(?:{_NUM}\s*(?:-|–|—|to)\s*)?({_NUM})[\s-]+"
    r"(?:(?:content|main|text|body|single-column|two-column|double-column)\s+)*pages?\b",
    re.I)
_PAGE_LIMIT_COLON = re.compile(rf"\bpage\s+limit\s*(?:is|of|:|=)\s*({_NUM})\b", re.I)
_LIMIT_CUE = re.compile(
    r"limit|maximum|\bmax\b|at most|up to|no more than|not exceed|no longer than|"
    r"must fit|target length|page (?:count|budget)", re.I)
# Page counts that are not the main-body limit at submission time.
_OTHER_LIMIT = re.compile(
    r"camera[- ]ready|final version|additional|extra|rebuttal|supplement\w*\s+(?:is|are|may)|"
    r"^\W*(?:the\s+)?(?:references?|appendi\w+)\b", re.I)
_REFS_COUNTED = re.compile(r"\b(?:including|includes?|inclusive of)\b[^.;]*\b(?:references|bibliography)\b",
                           re.I)


def _to_int(token: str) -> int:
    return int(token) if token.isdigit() else _WORD_NUMBERS[token.lower()]


def parse_page_limit(text: str) -> dict | None:
    """Find the main-body page limit in free-form guidelines.

    Returns {"limit", "counts_references", "source"} or None. The first
    matching sentence wins.
    """
    heading = ""
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*+]|\d+\.|#+)\s)", text):
        block = block.strip()
        if block.startswith("#"):
            first, _, block = block.partition("\n")
            heading = first
        flat = " ".join(re.sub(r"[*_`]", "", block).split())
        for sentence in re.split(r"(?<=[.;])\s+", flat):
            if _OTHER_LIMIT.search(sentence):
                continue
            m = _PAGE_LIMIT_COLON.search(sentence)
            if not m and (_LIMIT_CUE.search(sentence) or _LIMIT_CUE.search(heading)):
                m = _PAGES.search(sentence)
            if m:
                return {"limit": _to_int(m.group(1)),
                        "counts_references": bool(_REFS_COUNTED.search(sentence)),
                        "source": sentence}
    return None


# ---------------------------------------------------------------- PDF pages

def read_pdf_pages(path: str) -> list[str]:
    """Extract text per page with pypdf, falling back to pdftotext."""
    try:
        import pypdf
    except ImportError:
        pypdf = None
    if pypdf is not None:
        try:
            return [page.extract_text() or "" for page in pypdf.PdfReader(path).pages]
        except Exception as exc:  # pypdf raises many types on damaged files
            raise PreflightError(f"cannot read {path}: {exc}") from exc
    if shutil.which("pdftotext"):
        proc = subprocess.run(["pdftotext", "-enc", "UTF-8", path, "-"], capture_output=True)
        if proc.returncode != 0:
            raise PreflightError(f"cannot read {path}: pdftotext exited {proc.returncode}")
        # pdftotext ends every page with a form feed.
        return proc.stdout.decode("utf-8", "replace").split("\f")[:-1]
    raise PreflightError("no PDF reader: install pypdf or poppler-utils (pdftotext)")


def _squash(s: str) -> str:
    # Small-caps headings extract as "R EFERENCES", so ignore spacing entirely.
    return re.sub(r"\s+", "", s).lower()


def _is_heading(line: str, headings) -> bool:
    """True if the whole line is one of `headings`, optionally numbered
    ("7 References", "A. Appendix"). A trailing page number (a table-of-contents
    entry) does not match."""
    candidates = {_squash(line), _squash(re.sub(r"^\s*(?:\d+|[A-Z])[.:]?\s+", "", line))}
    return any(_squash(h) in candidates for h in headings)


def _running_lines(pages: list[str]) -> set[str]:
    """First/last lines repeated on several pages: running heads and footers."""
    counts: dict[str, int] = {}
    for text in pages:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        for key in {re.sub(r"\d+", "#", ln) for ln in lines[:2] + lines[-2:]}:
            counts[key] = counts.get(key, 0) + 1
    return {k for k, n in counts.items() if n >= 3}


def measure_body(pages: list[str], counts_references: bool = False,
                 end_headings=()) -> dict:
    """Count main-body pages. Returns {"body_pages", "total_pages", "ended_by"}."""
    headings = list(end_headings) + list(APPENDIX_HEADINGS)
    if not counts_references:
        headings += REFERENCE_HEADINGS
    running = _running_lines(pages)

    for i, text in enumerate(pages):
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if any(_is_heading(ln, ("Contents", "Table of Contents")) for ln in lines):
            continue
        for j, line in enumerate(lines):
            if not _is_heading(line, headings):
                continue
            above = [ln for ln in lines[:j]
                     if re.search(r"[^\W\d_]", ln) and re.sub(r"\d+", "#", ln) not in running]
            return {"body_pages": i + 1 if above else i,
                    "total_pages": len(pages),
                    "ended_by": f'"{line}" on page {i + 1}'}
    return {"body_pages": len(pages), "total_pages": len(pages), "ended_by": None}


# ---------------------------------------------------------------- LaTeX log

_UNDEFINED = re.compile(r"\b(Reference|Citation) [`'](.+?)'(?: on page (\S+))? undefined")
_UNDEFINED_SUMMARY = re.compile(r"There were undefined (references|citations)")
_BIBER_MISSING = re.compile(
    r"The following entry could not be found\s+(?:\(biblatex\)\s+)?in the database:\s+"
    r"(?:\(biblatex\)\s+)?(\S+)")
_OVERFULL = re.compile(r"Overfull \\hbox \(([\d.]+)pt too wide\) ?([^\n]*)")
_NO_PDF = re.compile(r"no output PDF file produced|==> Fatal error occurred|! Emergency stop")


def read_log(path: str) -> str:
    """Read a LaTeX log and undo TeX's hard wrap, which can split a label."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        raise PreflightError(f"cannot read log {path}: {exc.strerror}") from exc
    out = []
    for line in raw.replace(b"\r\n", b"\n").split(b"\n"):
        out.append(line)
        # pdfTeX wraps by bytes, XeTeX by characters.
        if LOG_WRAP not in (len(line), len(line.decode("utf-8", "replace"))):
            out.append(b"\n")
    return b"".join(out).decode("utf-8", "replace")


def parse_log(log: str) -> dict:
    undefined: dict[tuple, dict] = {}
    for kind, key, page in _UNDEFINED.findall(log):
        entry = undefined.setdefault((kind, key), {"kind": kind.lower(), "key": key, "pages": []})
        if page and page not in entry["pages"]:
            entry["pages"].append(page)
    for key in _BIBER_MISSING.findall(log):
        undefined.setdefault(("Citation", key), {"kind": "citation", "key": key, "pages": []})
    if not undefined:
        for kind in sorted(set(_UNDEFINED_SUMMARY.findall(log))):
            undefined[(kind, "")] = {"kind": kind[:-1], "key": "(not named in log)", "pages": []}

    # amsmath/tabularx typeset material more than once, so drop exact repeats.
    overfull = [{"pt": float(pt), "where": where.strip()}
                for pt, where in dict.fromkeys(_OVERFULL.findall(log))]
    overfull.sort(key=lambda o: -o["pt"])
    return {"undefined": list(undefined.values()), "overfull": overfull,
            "no_pdf": bool(_NO_PDF.search(log))}


# ---------------------------------------------------------------- report

def _check(name: str, status: str, summary: str, details=(), fix: str = "") -> dict:
    return {"name": name, "status": status, "summary": summary,
            "details": list(details), "fix": fix}


def check_pages(body: dict, limit: dict | None) -> dict:
    n, total = body["body_pages"], body["total_pages"]
    scope = "body + references" if limit and limit["counts_references"] else "main body"
    details = [f"{scope} ends at {body['ended_by']}" if body["ended_by"]
               else "no heading found that ends the counted part; all pages counted"]
    if limit is None:
        return _check("page-limit", "SKIP",
                      f"{n} main-body pages ({total} total), but no page limit is known; "
                      "pass --page-limit", details)
    details.append(f"limit from: {limit['source']}")
    summary = f"{scope} is {n} pages, limit {limit['limit']} ({total} total)"
    if n <= limit["limit"]:
        return _check("page-limit", "PASS", summary, details)
    return _check("page-limit", "FAIL", summary, details,
                  f"Cut {n - limit['limit']} page(s) by condensing prose or moving secondary "
                  "material to the appendix. Do not change margins, font size or spacing.")


def check_undefined(undefined: list[dict]) -> dict:
    if not undefined:
        return _check("undefined-refs", "PASS", "all references and citations resolve")
    details = [f"{u['kind']} {u['key']}"
               + (f" (page {', '.join(u['pages'])})" if u["pages"] else "") for u in undefined]
    return _check("undefined-refs", "FAIL", f"{len(undefined)} undefined", details,
                  "Point each \\ref at an existing \\label and each \\cite at a key already in "
                  "refs.bib, or remove it. Do not invent bibliography entries.")


def check_overfull(overfull: list[dict], max_pt: float) -> dict:
    bad = [o for o in overfull if o["pt"] > max_pt]
    minor = len(overfull) - len(bad)
    tail = f" ({minor} more within tolerance)" if minor else ""
    if not bad:
        return _check("overfull-hbox", "PASS", f"no line over by more than {max_pt:g}pt{tail}")
    return _check("overfull-hbox", "FAIL", f"{len(bad)} line(s) over by more than {max_pt:g}pt{tail}",
                  [f"{o['pt']:.1f}pt {o['where']}" for o in bad],
                  "Rephrase or break the line, split the equation, or narrow the table/figure "
                  "to \\linewidth.")


def print_report(pdf: str, checks: list[dict], passed: bool) -> None:
    print(f"PDF preflight: {pdf}")
    for c in checks:
        print(f"  [{c['status']}] {c['name']}: {c['summary']}")
        for d in c["details"]:
            print(f"         - {d}")
        if c["fix"]:
            print(f"         fix: {c['fix']}")
    failed = sum(c["status"] == "FAIL" for c in checks)
    skipped = sum(c["status"] == "SKIP" for c in checks)
    verdict = "PASS" if passed else f"FAIL ({failed} of {len(checks)} checks failed)"
    print(f"RESULT: {verdict}" + (f", {skipped} skipped" if skipped else ""))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--pdf", required=True, help="Compiled PDF")
    p.add_argument("--log", help="LaTeX log (default: the PDF path with a .log extension)")
    p.add_argument("--no-log", action="store_true",
                   help="Skip the log checks (PDF not built by LaTeX, e.g. build_pdf.py)")
    p.add_argument("--guidelines", help="conference_guidelines.md to read the page limit from")
    p.add_argument("--page-limit", type=int, help="Page limit; overrides --guidelines")
    p.add_argument("--end-heading", action="append", default=[], metavar="TITLE",
                   help="Extra heading that ends the counted body (repeatable)")
    p.add_argument("--max-overfull", type=float, default=DEFAULT_MAX_OVERFULL, metavar="PT",
                   help=f"Largest tolerated overfull hbox in pt (default {DEFAULT_MAX_OVERFULL:g})")
    p.add_argument("--json", help="Also write the report as JSON")
    args = p.parse_args(argv)

    try:
        if not os.path.isfile(args.pdf):
            raise PreflightError(f"PDF not found: {args.pdf}")
        limit = None
        if args.guidelines:
            try:
                with open(args.guidelines, encoding="utf-8") as f:
                    limit = parse_page_limit(f.read())
            except OSError as exc:
                raise PreflightError(f"cannot read {args.guidelines}: {exc.strerror}") from exc
        if args.page_limit is not None:
            limit = {"limit": args.page_limit, "source": "--page-limit",
                     "counts_references": bool(limit and limit["counts_references"])}

        log = None
        if not args.no_log:
            log = parse_log(read_log(args.log or os.path.splitext(args.pdf)[0] + ".log"))
            if log["no_pdf"]:
                raise PreflightError("the log says the last LaTeX run produced no PDF, so this "
                                     "PDF is stale; fix the compile error first")
        pages = read_pdf_pages(args.pdf)
        if not any(text.strip() for text in pages):
            raise PreflightError(f"no extractable text in {args.pdf}")
    except PreflightError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    body = measure_body(pages, bool(limit and limit["counts_references"]), args.end_heading)
    checks = [check_pages(body, limit)]
    if log is None:
        checks += [_check(n, "SKIP", "--no-log given") for n in ("undefined-refs", "overfull-hbox")]
    else:
        checks += [check_undefined(log["undefined"]), check_overfull(log["overfull"], args.max_overfull)]

    passed = all(c["status"] != "FAIL" for c in checks)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"passed": passed, "pdf": args.pdf, **body,
                       "page_limit": limit["limit"] if limit else None,
                       "checks": checks}, f, indent=2, ensure_ascii=False)
            f.write("\n")
    print_report(args.pdf, checks, passed)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
