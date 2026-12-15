# Changelog

All notable changes to PaperOrchestra are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [Unreleased]

### Changed

- **Diagram fallback rebuilt** (plotting-agent, #40, #41) — `render_diagram.py` places nodes on a grid (`col`, `row`, `colspan`, `rowspan`), routes arrows horizontally and vertically between named sides (`"from": "sealer.right"`) with spread ports, Z routes and loop-backs, puts edge labels in gutters wrapped to the gutter width, and measures all text against its box. It exits 1 without saving when text would leave its box or an arrow would cross a box or label. The default style is now black on white (thin outline, sans-serif, bold `title` over grey `detail`, black open-head arrows, at most one `"accent": true` node); the per-kind tints are opt-in via `"style": "palette"`. **Breaking:** nodes need `col`/`row`; the old `x`/`y`/`w`/`h` coordinates are rejected with a clear error. `diagram-patterns.md` now carries the style convention, a worked spec (`example-diagram.json`/`.png`) and anti-patterns for multiple accents, meaningless tints and diagonal arrows.

### Added

- **Diagram layout checks in `figure_lint.py`** (#42) — `render_diagram.py` writes `<figure>.layout.json` (pixel boxes of every box, text item and arrow segment); when present the lint reports `text-overflows-box`, `arrow-crosses-box`, `arrow-crosses-text`, `labels-overlap`, `label-overlaps-box` (ERROR), `diagonal-arrow`, `text-too-small` (under 6 pt at the width `--paper` or `include_width_in` gives), `multiple-accents` (WARN). Each finding names the two items involved.

- **Figure inspection step** (plotting-agent, #43) — required look-at-the-render step on the matplotlib fallback path with a checklist in `references/figure-inspection.md`, at most three rounds, recorded in `figures/inspection.json`. `figure_lint.py` raises `not-inspected` for a figure with no entry or `"inspected": false`, and `inspection-rounds-exceeded` past three rounds. `paper-orchestra` Step 2 notes that figures are not done until viewed.

- **Tests** — `test_figure_lint.py` grows to 42 tests (one clean layout and one fixture per code, inspection cases); new `test_render_diagram.py` (13 tests, needs matplotlib).

### Added

- **`keenable_search.py --objective`** (literature-review-agent) — optional goal text forwarded to the Keenable Search API (`objective`), sent only when non-blank and cut to 1,000 characters; the request is unchanged without it. Covered by `test_keenable_search.py`.

- **`pdf_preflight.py`** (paper-orchestra) — measures the compiled PDF: main-body pages against the venue limit (read from `conference_guidelines.md` or `--page-limit`), undefined references and citations, and overfull hboxes. Exits 1 on failure. Runs in Step 6 and after every compile in content refinement, where failures become weaknesses for the next revision and hold off the plateau/target-met halts.

- **Retraction check** (literature-review-agent) — `openalex_client.py` keeps `is_retracted`, `crossref_client.py` keeps retraction/withdrawal/removal notices from `updated-by`, and `cross_verify.py` flags retracted citations (`retracted`, `retracted_count`) independently of the confidence tier.

- **`cross_verify.py` no longer verifies citations without a real match** — a DOI missing from Crossref was counted as found, hiding fabricated citations and skipping the title search and its retraction data. It now falls through to title search, which must score `>= 90` (was `> 70`, a bar invented titles often clear), and a DOI must resolve to a fitting title. arXiv papers found in neither index are confirmed live in Semantic Scholar by arXiv id and title; an arXiv DOI against the published DOI is no longer a conflict.

- **Evidence gates for `claim-evidence-audit`** (#30-#37): `log_provenance.py` (log sections pinned to source files by sha256), `metric_sanity.py` (Wilson intervals, label balance, trivial-baseline line), `redaction_scan.py`, `\jscore{}` skip in `numeric_consistency.py`, `references/fresh-check.md`, offline/non-paper citation fallback, `paper-orchestra/references/profiles.md` (short-report, audit-report), and `evidence_source: summary` handling in `agent-research-aggregator`.

- **`skills/claim-evidence-audit/`** — optional claim-level audit gate after Step 5 (content refinement) and before final output. Deterministic, stdlib-only scripts: `extract_claims.py` (candidate claims with section and line), `build_evidence_map.py` (map claims to experimental-log numbers/table rows, figures, tables, and citation keys present in the verified `.bib`; flags unmapped claims), `numeric_consistency.py` (paper numbers vs log, handling `%`, decimals, thousands separators, and rounding), `validate_schema.py`, `coverage_gate.py` (default threshold 80%), `audit_report.py`. An opt-in pass lets the host agent fetch cited sources and record supported / partially_supported / not_supported / cannot_verify verdicts with locators (`references/citation-audit.md`). Ships 40 stdlib-only tests with fixtures.

---

## [v0.3.0] — 2026-09-21

Four new deterministic gates and a rhetorical reference layer for the drafting
agents. Every gate ships with stdlib-only regression tests (72 in total) and
adds no dependencies.

### Added

- **`skills/shared/section_rhetoric.md`** — per-section structural templates (three Abstract variants, the Introduction logic chain, the Related Work paragraph template, the Method module triad, the three Experiments questions, Conclusion scope-vs-defect limitations) plus per-section checklists. The App. F.1 prompts specify what each section must contain but not how its paragraphs should be shaped; this supplies that layer. Wired into Step 3 (Intro + Related Work), Step 4 (Abstract/Method/Experiments/Conclusion), and the Step 5 reviewer's Logical Flow axis. Templates adapted from [Master-cai/Research-Paper-Writing-Skills](https://github.com/Master-cai/Research-Paper-Writing-Skills) (MIT).
- **`--out-md` claim-evidence map** — `Value | Section | Claim | Evidence | Status` table ordered needs-evidence first, for direct use as a revision agenda. Claims are now tagged with the section they appear in (including `Abstract`).
- **`skills/paper-orchestra/scripts/test_claim_evidence_gate.py`** — 18 stdlib-only regression tests, one per bug above. Run: `python3 skills/paper-orchestra/scripts/test_claim_evidence_gate.py`.
- **`skills/content-refinement-agent/references/claim-evidence-map.md`** — the three claim statuses, what the gate does not check, and how Step 0 feeds findings into the revision agenda.
- **`reverse_outline.py`** (content-refinement-agent) — strips a draft to one topic sentence per paragraph and flags `no-topic-sentence` (opens on a connective, or too short to carry a message), `overlong`, `multi-pivot`, `orphan`, and `citation-dump`. Run-in bold headings are merged forward so the convention does not register as a missing topic sentence. Advisory by default; `--strict` exits 1 on any flag.
- **`references/reverse-outline.md`** — flag semantics and the four questions to ask of a topic-sentence sequence.
- **`test_reverse_outline.py`** — 16 stdlib-only tests covering preamble/float stripping, run-in heading merges, and each flag.
- **`table_lint.py`** (section-writing-agent) — checks generated tables against the booktabs conventions. ERRORs: vertical rules, `\hline`/`\cline`, missing `\toprule`/`\bottomrule`, caption below the tabular, missing caption, `table` environment with no tabular. WARNs: no `\label`, six-word captions, numeric columns with no `↑`/`↓` direction marker, mixed decimal precision within a numeric column, tables placed after the Conclusion. Runs as a Step 4 gate alongside `orphan_cite_gate.py` and `latex_sanity.py`.
- **`test_table_lint.py`** — 19 stdlib-only tests, one per rule.
- **Readability rules section in `references/latex-table-patterns.md`** — metric direction in headers, units in headers rather than cells, constant decimal precision per column, one-table-one-message, `\multicolumn` + `\cmidrule` grouping instead of vertical separators, restrained highlighting, and what a caption is for.
- **`figure_lint.py`** (plotting-agent) — makes the Step 2 hard rules checkable. ERRORs: rendered figure with no caption, caption with no file, empty caption, raster too small to print. WARNs: under ~300 DPI at single-column width, aspect ratio past 4:1, self-numbering captions (`Figure 3: ...`), captions under eight words, and a figure set containing no architecture/pipeline figure. `--paper` cross-checks that the draft uses every rendered figure and references no missing file. PNG geometry is read from the IHDR/pHYs chunks directly, so no imaging dependency is added.
- **`test_figure_lint.py`** — 19 stdlib-only tests; PNG fixtures are synthesized in a temp directory rather than committed as binaries.

### Fixed

- **`claim_evidence_gate.py` extracted almost nothing from real LaTeX.** Three compounding bugs: `\%` was treated as a comment start (deleting the rest of every line containing a percentage), percentages/multipliers/bounds were matched against plain-text forms that never occur in LaTeX (`3.2\%`, `2.13$\times$`, `${>}85\%$`), and `\cite{...}` was deleted before attribution detection ran, so the citation cues in `PRIOR_WORK_CONTEXT` could never fire. On the bundled `agentic-security-report` example the gate found **1 claim**; it now finds **52**, and a fabricated uncited result injected into that paper is now caught (exit 1) where it previously passed.
- **Global value dedup let match order decide classification.** A number first seen in Related Work suppressed the identical number claimed in Experiments. Claims are now deduped on `(value, sentence)`.
- **`baseline` / `compared to` were attribution cues**, which reclassified our own comparative results ("improves over the strongest baseline by 3.2%") as someone else's numbers. Cues narrowed to citation markers and explicit ascriptions.
- **Removed the unreachable weak-support branch** and the `build_number_index()` helper that only fed it.
- **`examples/agentic-security-report`: `fig_attack_success_rates` had no entry in `captions.json`** while being referenced by the paper — found by the new linter on its first run. Caption added from the figure's own `\caption` text.

### Changed

- **The reverse-outline gate is wired in as Gate C** of the pre-refinement sequence (the research-brief gate becomes Gate D) and into every reviewer call, where the topic-sentence sequence is the input for the rubric's Logical Flow axis.
- **`claim_evidence_gate.py` now reports findings on drafts that previously passed vacuously.** It remains a WARN gate — nothing halts — but Step 0 worklog entries will start carrying `claim_evidence: WARN` where they never did.

---

## [v0.2.0] — 2026-04-25

### Added

- **`agent-research-aggregator` skill** — new multi-agent skill that orchestrates parallel sub-agents to aggregate and synthesise research findings across multiple papers (#3).
- **Auto-detection for `agent-research-aggregator`** — the skill is now opt-in and activates only when the host environment supports multi-agent spawning, so single-agent setups are unaffected.
- **`setup.sh`** — one-shot setup script that wires the multi-agent skills integration into the host environment (#2).
- **`build_pdf.py`** — reportlab-based fallback PDF builder for environments where LaTeX is unavailable; the plotting-agent can now produce a PDF without a full TeX installation.
- **PaperBanana backbone for plotting-agent** — optional integration that routes figure-generation through PaperBanana's hosted rendering service.
- **OpenRouter / Google key support for PaperBanana** — the PaperBanana integration now accepts an OpenRouter key or a Google (Gemini) key in addition to the original Gemini-only path.
- **Semantic Scholar API key integration** — optional `SEMANTIC_SCHOLAR_API_KEY` support raises the literature-review-agent's rate limit from the anonymous tier.
- **Exa search backend for `literature-review-agent`** — alternative search path using the Exa semantic-search API; activated by setting `EXA_API_KEY`.

### Fixed

- **Pipeline bottlenecks in CitationRL end-to-end run** — resolved several performance issues identified during a full CitationRL benchmark pass: redundant re-fetch loops, blocking I/O in the citation-gate helper, and a slow-path in the refinement halt logic.

### Changed

- Simplified PaperBanana integration surface; added upstream citation in `CITATION.cff`.
- Project renamed to **PaperOrchestra** in all README headings (was previously referred to by its earlier working name).

### Documentation

- Added paper preview thumbnail, performance metrics table, skills explanation section, and OOS-metrics achievement badge to `README.md`.
- General README refactoring for clarity and formatting.

---

## [v0.1.0] — 2026-04-09

Initial public release.

Seven composable skills mirroring the PaperOrchestra five-agent pipeline
(Song et al. 2026, arXiv:2604.05018) plus a benchmark harness and four
autoraters. Verbatim reproductions of all 13 prompts from the paper's
appendices with per-page citations. Deterministic Python helpers only —
no embedded LLM clients, no API keys required at the skill layer.

[v0.2.0]: https://github.com/Ar9av/PaperOrchestra/compare/v0.1.0...v0.2.0
[v0.1.0]: https://github.com/Ar9av/PaperOrchestra/releases/tag/v0.1.0
