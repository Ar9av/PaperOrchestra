#!/usr/bin/env python3
"""
cross_verify.py — Cross-index corroboration for a verified citation pool.

Semantic Scholar verification (Levenshtein title match + cutoff + dedup) is the
pipeline's first gate. This script adds a second: every paper that S2 accepted
is re-checked against two *independent* scholarly indices — Crossref and
OpenAlex. A genuine paper turns up in all three with matching metadata; a
hallucinated or mis-attributed record typically does not. This is the practical
defense against the well-documented problem of fabricated citations leaking
into AI-assisted writing.

The script is a WARN gate, not a hard gate (mirrors validate_consistency.py):
it annotates the pool and writes a report, but exits non-zero only to draw the
host agent's attention to flagged entries — it does not block the pipeline.
The host agent reviews flagged citations and decides whether to drop them.

Confidence tiers written onto each paper's `cross_verification` field:
    high      corroborated by >=1 external index, no metadata conflicts
    medium    corroborated, but publication year disagrees beyond tolerance
    low       NOT found in any index — phantom/hallucination risk
    conflict  a DOI present in the pool disagrees with the external index's DOI

"Corroborated" needs a real match: the pool DOI resolves to a fitting title, or a
title search hit reaches --strong-threshold. A DOI an index does not have falls
through to the title search. arXiv papers found in neither index are confirmed
live in Semantic Scholar by arXiv id and title.

Retraction is reported separately from confidence, because a retracted paper is
usually well corroborated. `retracted` is true when a confidently matched record
has OpenAlex's is_retracted flag or a retraction/withdrawal/removal notice in
Crossref. Retracted papers are always flagged.

Network etiquette: queries are throttled (--sleep, default 1.0s between papers)
and identify via a polite-pool email if PAPER_ORCHESTRA_MAILTO (or the
per-service CROSSREF_MAILTO / OPENALEX_MAILTO) is set. If an index is
unreachable the script degrades gracefully — it disables that index, notes it
in the report, and continues with whatever indices remain.

Usage:
    python cross_verify.py --pool workspace/citation_pool.json
    python cross_verify.py --pool workspace/citation_pool.json --inplace
    python cross_verify.py --pool workspace/citation_pool.json \\
        --out workspace/cross_verification_report.json \\
        --indices crossref,openalex --threshold 70 --year-tolerance 1 --sleep 1.0

Exit codes:
    0  every paper corroborated (all high/medium), no flags
    1  one or more papers flagged low/conflict/retracted, OR an index was unavailable (WARN)
    2  usage error / pool unreadable
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crossref_client  # noqa: E402
import openalex_client  # noqa: E402
import s2_search  # noqa: E402

ARXIV_DOI = "10.48550/arxiv."
S2 = "semanticscholar"

try:
    import Levenshtein  # noqa: E402

    def _ratio(a: str, b: str) -> int:
        return int(round(Levenshtein.ratio(a, b) * 100))
except ImportError:  # graceful fallback — stdlib only
    from difflib import SequenceMatcher

    def _ratio(a: str, b: str) -> int:
        return int(round(SequenceMatcher(None, a, b).ratio() * 100))


def _normalize(s: str) -> str:
    s = (s or "").lower().strip()
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _strip_retraction_label(title: str) -> str:
    """Indices rename retracted works to "RETRACTED: <title>"; drop the label so
    the record still matches the title it was cited under."""
    return re.sub(r"^\s*\[?(?:retracted|withdrawn)(?:\s+(?:article|paper))?(?:\]\s*:?|\s*:)\s*",
                  "", title or "", flags=re.I)


def title_ratio(a: str, b: str) -> int:
    return _ratio(_normalize(_strip_retraction_label(a)),
                  _normalize(_strip_retraction_label(b)))


def _bare_doi(doi: str | None) -> str:
    if not doi:
        return ""
    d = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if d.startswith(prefix):
            d = d[len(prefix):]
    return d


def pool_doi(paper: dict) -> str:
    """Extract a DOI from a pool record, tolerating several shapes. An arXiv paper
    without one gets its arXiv DOI, which OpenAlex can look up exactly."""
    ext = paper.get("externalIds") or {}
    for k in ("DOI", "doi", "Doi"):
        if ext.get(k):
            return _bare_doi(ext[k])
    if paper.get("doi"):
        return _bare_doi(paper["doi"])
    arxiv = _listed_arxiv_id(paper)
    return ARXIV_DOI + arxiv if arxiv else ""


def _listed_arxiv_id(paper: dict) -> str:
    ext = paper.get("externalIds") or {}
    raw = str(ext.get("ArXiv") or ext.get("arXiv") or ext.get("arxiv") or "").strip().lower()
    return re.sub(r"^arxiv:|v\d+$", "", raw)


def arxiv_id(paper: dict) -> str:
    """arXiv id without version, from externalIds or an arXiv DOI."""
    listed = _listed_arxiv_id(paper)
    if listed:
        return listed
    doi = pool_doi(paper)
    return re.sub(r"v\d+$", "", doi[len(ARXIV_DOI):]) if doi.startswith(ARXIV_DOI) else ""


def best_match(title: str, hits: list[dict]) -> dict | None:
    """Pick the external hit whose title best matches `title`."""
    best, best_r = None, -1
    for h in hits:
        r = title_ratio(title, h.get("title", ""))
        if r > best_r:
            best, best_r = h, r
    if best is None:
        return None
    out = dict(best)
    out["title_ratio"] = best_r
    return out


def _safe(fn, *args):
    """Call a client function, converting its SystemExit (network/HTTP error)
    into a None so cross_verify can degrade instead of dying."""
    try:
        return fn(*args)
    except SystemExit:
        return None


def _fits_cited_title(cited: str, indexed: str, threshold: int) -> bool:
    """Is the record behind an exact identifier the paper that was cited? Lenient,
    because indices often store the title without its subtitle."""
    if title_ratio(cited, indexed) > threshold:
        return True
    a, b = (_strip_retraction_label(t) for t in (cited, indexed))
    main_a, main_b = (_normalize(t.split(":")[0]) for t in (a, b))
    return bool(main_a) and main_a == main_b and (":" in a) != (":" in b)


def check_index(module, paper: dict, threshold: int, strong_threshold: int, limit: int) -> dict:
    """Look one paper up in a single external index. Returns a per-index dict,
    or {"available": False} if the index could not be reached.

    `found` means "this index has this paper", established in one of two ways:
      via doi    the pool DOI resolves and its title fits the cited one
      via title  title_ratio >= strong_threshold. Title search always returns the
                 nearest papers it has, and invented titles routinely score 70-88
                 against real ones, so a lenient match proves nothing here.
    A DOI the index does not have, or that belongs to another paper, falls
    through to the title search.
    """
    title = paper.get("title", "")
    doi = pool_doi(paper)

    result = None
    via = "title"
    if doi:
        r = _safe(module.lookup_doi, doi)
        if r is None:
            return {"available": False}
        if r["data"] and _fits_cited_title(title, r["data"][0].get("title", ""), threshold):
            result = r["data"][0]
            result["title_ratio"] = title_ratio(title, result.get("title", ""))
            via = "doi"
    if result is None:
        r = _safe(module.search, title, limit)
        if r is None:
            return {"available": False}
        result = best_match(title, r["data"])

    if result is None:
        return {"available": True, "found": False}

    tr = result["title_ratio"]
    ext_doi = _bare_doi(result.get("doi"))
    doi_state = "n/a"
    if doi and ext_doi:
        if doi == ext_doi:
            doi_state = "agree"
        elif doi.startswith(ARXIV_DOI) != ext_doi.startswith(ARXIV_DOI):
            doi_state = "preprint"  # arXiv and published versions have different DOIs
        else:
            doi_state = "conflict"
    return {
        "available": True,
        "found": via == "doi" or tr >= strong_threshold,
        "via": via,
        "matched_title": result.get("title", ""),
        "title_ratio": tr,
        "matched_year": result.get("year"),
        "matched_doi": ext_doi,
        "doi_state": doi_state,
        "is_retracted": bool(result.get("is_retracted") or result.get("retraction_notices")),
        "retraction_notices": result.get("retraction_notices") or [],
    }


def check_semantic_scholar(paper: dict, threshold: int, limit: int) -> dict:
    """Confirm an arXiv paper live in Semantic Scholar: the arXiv id and the title
    must both match. A paperId stored in the pool is not evidence by itself."""
    title = paper.get("title", "")
    resp = _safe(s2_search.search, title, limit, "title,year,externalIds")
    if resp is None:
        return {"available": False}
    for hit in resp.get("data") or []:
        if (arxiv_id(hit) == arxiv_id(paper)
                and _fits_cited_title(title, hit.get("title") or "", threshold)):
            return {"available": True, "found": True, "via": "arxiv",
                    "matched_title": hit["title"],
                    "title_ratio": title_ratio(title, hit["title"]),
                    "matched_year": hit.get("year")}
    return {"available": True, "found": False}


def retraction_notes(per_index: dict) -> list[str]:
    """One note per index that reports the paper as retracted. Only real matches
    count, so a similarly titled paper cannot taint this one."""
    notes = []
    for name, r in per_index.items():
        if not (r.get("found") and r.get("is_retracted")):
            continue
        what = "; ".join(
            " ".join(filter(None, [n["type"], n["date"], n["doi"] and f"(notice {n['doi']})"]))
            for n in r["retraction_notices"]) or "marked as retracted"
        hint = "" if r["via"] == "doi" else " — matched by title, confirm it is the same paper"
        notes.append(f"RETRACTED per {name}: {what}{hint}")
    return notes


def classify(paper: dict, per_index: dict, year_tolerance: int) -> dict:
    found = {name: r for name, r in per_index.items() if r.get("found")}
    # A record reached through the pool's own DOI outranks title matches, which
    # may be a reprint or another edition with its own DOI and year.
    trusted = [r for r in found.values() if r["via"] == "doi"] or list(found.values())
    doi_conflict = any(r.get("doi_state") == "conflict" for r in trusted)

    year = paper.get("year")
    year_conflict = False
    if year is not None:
        for r in trusted:
            my = r.get("matched_year")
            if my is not None and abs(int(my) - int(year)) > year_tolerance:
                year_conflict = True

    notes = []
    if doi_conflict:
        confidence = "conflict"
        notes.append("DOI in pool disagrees with external index — verify this record")
    elif not found:
        confidence = "low"
        notes.append(f"not found in {', '.join(per_index) or 'any index (none reachable)'} "
                     "— possible phantom citation")
    elif year_conflict:
        confidence = "medium"
        notes.append("corroborated, but publication year disagrees beyond tolerance")
    else:
        confidence = "high"

    retracted = retraction_notes(per_index)
    notes.extend(retracted)

    return {
        "confidence": confidence,
        "retracted": bool(retracted),
        "indices_found": list(found),
        "doi_conflict": doi_conflict,
        "year_conflict": year_conflict,
        "per_index": per_index,
        "notes": notes,
    }


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--pool", required=True, help="citation_pool.json path")
    p.add_argument("--out", default=None,
                   help="Report path (default: <pool dir>/cross_verification_report.json)")
    p.add_argument("--inplace", action="store_true",
                   help="Annotate each paper in the pool with its cross_verification result")
    p.add_argument("--indices", default="crossref,openalex",
                   help="Comma-separated external indices to check (default both)")
    p.add_argument("--threshold", type=int, default=70,
                   help="Title-match threshold for a record found by DOI or arXiv id "
                        "(default 70, matches S2 gate)")
    p.add_argument("--strong-threshold", type=int, default=90,
                   help="Title-match threshold for a record found by title search "
                        "alone (default 90)")
    p.add_argument("--year-tolerance", type=int, default=1,
                   help="Allowed |year| difference before flagging (default 1)")
    p.add_argument("--limit", type=int, default=5, help="Max hits per title search")
    p.add_argument("--sleep", type=float, default=1.0,
                   help="Seconds to pause between papers (politeness, default 1.0)")
    args = p.parse_args()

    try:
        with open(args.pool) as f:
            pool = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read pool: {exc}", file=sys.stderr)
        return 2

    papers = pool.get("papers", [])
    if not papers:
        print("ERROR: pool['papers'] is empty or missing", file=sys.stderr)
        return 2

    modules = {"crossref": crossref_client, "openalex": openalex_client}
    requested = [x.strip() for x in args.indices.split(",") if x.strip()]
    unknown = [x for x in requested if x not in modules]
    if unknown:
        print(f"ERROR: unknown index/indices: {', '.join(unknown)}", file=sys.stderr)
        return 2

    disabled: set[str] = set()
    s2_used = False
    summary = {"high": 0, "medium": 0, "low": 0, "conflict": 0}
    flagged = []

    for i, paper in enumerate(papers):
        per_index = {}
        for name in requested:
            if name in disabled:
                continue
            res = check_index(modules[name], paper, args.threshold,
                              args.strong_threshold, args.limit)
            if res.get("available") is False:
                disabled.add(name)
                print(f"WARN: index '{name}' unreachable — disabling for the rest of this run.",
                      file=sys.stderr)
                continue
            per_index[name] = res

        # Crossref does not register arXiv papers and OpenAlex can miss them.
        if (arxiv_id(paper) and S2 not in disabled
                and not any(r["found"] for r in per_index.values())):
            res = check_semantic_scholar(paper, args.threshold, args.limit)
            if res["available"]:
                per_index[S2] = res
                s2_used = True
            else:
                disabled.add(S2)
                print("WARN: Semantic Scholar unreachable — arXiv papers missing from the other "
                      "indices stay unconfirmed.", file=sys.stderr)

        verdict = classify(paper, per_index, args.year_tolerance)
        summary[verdict["confidence"]] += 1
        if verdict["retracted"] or verdict["confidence"] in ("low", "conflict"):
            flagged.append({
                "bibtex_key": paper.get("bibtex_key") or paper.get("key"),
                "title": paper.get("title"),
                "confidence": verdict["confidence"],
                "retracted": verdict["retracted"],
                "notes": verdict["notes"],
            })
        if args.inplace:
            paper["cross_verification"] = verdict

        # Throttle between papers (skip after the last one).
        if i < len(papers) - 1 and args.sleep > 0 and requested != list(disabled):
            time.sleep(args.sleep)

    retracted_count = sum(f_["retracted"] for f_ in flagged)
    report = {
        "total_papers": len(papers),
        "indices_checked": [x for x in requested + [S2] * s2_used if x not in disabled],
        "indices_unavailable": sorted(disabled),
        "summary": summary,
        "retracted_count": retracted_count,
        "flagged": flagged,
    }

    out_path = args.out or os.path.join(os.path.dirname(os.path.abspath(args.pool)),
                                        "cross_verification_report.json")
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)

    if args.inplace:
        with open(args.pool, "w") as f:
            json.dump(pool, f, indent=2, ensure_ascii=False)

    # Human-readable summary to stdout.
    print(f"Cross-index verification ({', '.join(report['indices_checked']) or 'none'}):")
    print(f"  {len(papers)} papers  |  high={summary['high']} "
          f"medium={summary['medium']} low={summary['low']} conflict={summary['conflict']}  |  "
          f"retracted={retracted_count}")
    print(f"  report → {out_path}")
    if flagged:
        print(f"\nWARN: {len(flagged)} citation(s) need review:")
        for f_ in flagged:
            label = "RETRACTED" if f_["retracted"] else f_["confidence"].upper()
            print(f"  [{label}] {f_['bibtex_key']}: {f_['title']}")
            for note in f_["notes"]:
                print(f"      → {note}")
        print("\nReview these before building refs.bib. Drop any you cannot corroborate, "
              "and do not cite retracted work as evidence.")

    if disabled:
        print(f"\nNote: {', '.join(sorted(disabled))} unavailable this run — "
              "corroboration is partial.", file=sys.stderr)

    return 1 if (flagged or disabled) else 0


if __name__ == "__main__":
    sys.exit(main())
