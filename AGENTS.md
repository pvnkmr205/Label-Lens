# Rules for any AI agent working on LabelLens

LabelLens answers questions about FDA drug labels, cites the exact passage behind
every claim, and declines when the label does not say.

## Before you do anything
1. Read PROGRESS.md.
2. State the current checkpoint and the one task you will do.
3. Do only that task.

## Rules
- Python. Dependencies managed with uv. Tests with pytest, style with ruff.
- Settings go in configs/*.yaml, not in code.
- Never edit files in data/raw.
- Never commit API keys. Keys live in .env, which git ignores.
- All model calls go through the one client in src/labellens/llm, with disk cache.
- Do not add an agent framework. The loop is written by hand.
- Do not open or use the test split in evals/ before checkpoint cp6.
- No employer data. No medical advice features.
- For agent/, verify/ and eval/ metrics: explain and review; the owner writes the code.

## Before you finish
- Run the tests and report the real result, including failures.
- Update PROGRESS.md: what changed, what is next, anything broken.
- Do not mark a checkpoint done unless every "done when" item is true.
