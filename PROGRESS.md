# LabelLens progress

Current checkpoint: cp0 (Setup)
Next task: install the tools and get the API keys (owner)
Last updated: 2026-12-22

## Checkpoints
Tick a box only when everything under "done when" is true, then run:
`git tag cpN && git push && git push --tags`

- [ ] cp0 Setup (due 2026-12-23): repo, tools, API keys, AGENTS.md and PROGRESS.md in place; contract checked; `make test` runs
- [ ] cp1 Data (due 2026-12-27): 50 to 100 labels parsed and validated; data-quality note
- [ ] cp2 Naive RAG (due 2027-01-03): command line returns cited answers; model cache works
- [ ] cp3 Retrieval and golden set (due 2027-01-10): about 50 reviewed questions; dense, BM25 and hybrid compared
- [ ] cp4 Agent (due 2027-01-17): five tools, budgets, traces; about 75 questions
- [ ] cp5 Verifier and safety (due 2027-01-24): claim verdicts; red-team run; 100+ questions, test set frozen
- [ ] cp6 Full evaluation (due 2027-01-31): all variants on test set, intervals, ten worst answers
- [ ] cp7 Product (due 2027-02-07): API, interface, Docker, CI, live link or recorded demo
- [ ] cp8 Polish (due 2027-02-14): README, DECISIONS.md, diagram, write-up

## Current tasks (cp0)
- [ ] Check the apprenticeship contract or ask HR about outside projects
- [ ] Install VS Code, Git, Python, uv, Docker
- [ ] Set up Antigravity, Copilot Free and Codex with personal accounts
- [ ] Get openFDA, NVIDIA and Google AI Studio keys; put them in .env
- [x] Create the repo with .gitignore (.env, data/raw, model cache)
- [x] Add one passing test and a `make test` target

## Session log
Newest first: date, what was done, what is next, what is broken.

- 2026-12-22: Added tests/test_package.py, Makefile (`make test`), pytest and ruff. Owner reported
  the repo step done. Next: tools, API keys, contract check. cp0 stays open.
- 2026-12-22: Folder structure, .gitignore, README and pyproject.toml drafted. Next: push to
  GitHub (private), then the first test and `make test`. No tests exist yet; contract not checked.
- 2026-12-21: PRD and checkpoint plan written. Nothing built yet.

## Decisions and open questions
- Therapeutic area: proposed type 2 diabetes, not yet confirmed.
