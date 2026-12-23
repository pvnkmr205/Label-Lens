# LabelLens progress

Current checkpoint: cp1 (Data)
Next task: validate labels, keep the latest label per drug, and record what was dropped
Last updated: 2026-12-23

## Checkpoints
Tick a box only when everything under "done when" is true, then run:
`git tag cpN && git push && git push --tags`

- [x] cp0 Setup (due 2026-12-23): repo, tools, API keys, AGENTS.md and PROGRESS.md in place; contract checked; `make test` runs
- [ ] cp1 Data (due 2026-12-27): 50 to 100 labels parsed and validated; data-quality note
- [ ] cp2 Naive RAG (due 2027-01-03): command line returns cited answers; model cache works
- [ ] cp3 Retrieval and golden set (due 2027-01-10): about 50 reviewed questions; dense, BM25 and hybrid compared
- [ ] cp4 Agent (due 2027-01-17): five tools, budgets, traces; about 75 questions
- [ ] cp5 Verifier and safety (due 2027-01-24): claim verdicts; red-team run; 100+ questions, test set frozen
- [ ] cp6 Full evaluation (due 2027-01-31): all variants on test set, intervals, ten worst answers
- [ ] cp7 Product (due 2027-02-07): API, interface, Docker, CI, live link or recorded demo
- [ ] cp8 Polish (due 2027-02-14): README, DECISIONS.md, diagram, write-up

## Current tasks (cp1)
- [x] Pull raw labels into data/raw, with query and fetch time
- [x] Parse names and sections
- [ ] Validate, keep the latest label per drug, record what was dropped
- [ ] Write the data-quality note

## Session log
Newest first: date, what was done, what is next, what is broken.

- 2026-12-23: Parsed raw openFDA run `data/raw/openfda/20261222T081428Z` into
  `data/processed/labels.jsonl` (gitignored). Added `pydantic` dependency, `parse`
  section in `configs/data.yaml`, `src/labellens/ingest/parse.py`, offline tests in
  `tests/test_parse.py`, and `make parse`. Result: 1098 raw records across 51 pages ->
  912 unique labels (186 repeat IDs skipped), 0 parse failures; 50 distinct
  active-ingredient sets (41 with NDA/BLA), or 48 excluding `WATER` diluent on 4
  bundled insulin labels (39 with NDA/BLA; 9 ANDA-only). Next: cp1, validate, keep the
  latest label per drug, and record what was dropped.
- 2026-12-22: Pulled raw prescription type 2 diabetes drug labels from openFDA into
  `data/raw/openfda/20261222T081428Z` (46 queries across all requested classes and common
  combinations; 1098 total un-deduplicated records, 0 drugs with no results, 0 failures).
  Added `configs/data.yaml`, `src/labellens/ingest/`, offline tests in `tests/test_ingest.py`,
  `pyyaml` dependency, and `make ingest`. Note: U-100 human regular/NPH insulins are tagged
  `HUMAN OTC DRUG` on openFDA, so the prescription-only filter excludes them and keeps Rx
  `insulin_human` (3 records). Next: cp1, parse names and sections.
- 2026-12-22: cp0 done. `make test` passes on the owner's laptop, contract checked by owner.
  Next: cp1, pull raw labels.
- 2026-12-22: Groq key works. Answering model: openai/gpt-oss-120b.
- 2026-12-22: Owner installed the tools on an 8 GB laptop and reports all checks passed.
  Next: API keys.
- 2026-12-22: NVIDIA dropped. Answering model: Groq free tier; judge and backup stay on Gemini.
  Model ID chosen later: openai/gpt-oss-120b. Open: whether the daily cap is enough for the cp6 run.
- 2026-12-22: Added tests/test_package.py, Makefile (`make test`), pytest and ruff. Owner reported
  the repo step done. Next: tools, API keys, contract check. cp0 stays open.
- 2026-12-22: Folder structure, .gitignore, README and pyproject.toml drafted. Next: push to
  GitHub (private), then the first test and `make test`. No tests exist yet; contract not checked.
- 2026-12-21: PRD and checkpoint plan written. Nothing built yet.

## Decisions and open questions
- Therapeutic area: type 2 diabetes (confirmed 2026-12-22).
- Answering model: openai/gpt-oss-120b on Groq; judge and backup: Gemini. NVIDIA dropped.
- Open: whether Groq's daily cap is enough for the cp6 run.