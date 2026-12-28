# LabelLens decisions

## 2026-12-28: cp4 agent
- Hand-written loop; the model replies with one JSON action per turn. Limits: 6 lookups, 2 empty searches, 16,000 tokens per question. An empty search means no chunk not already seen.
- Agent reasoning_effort is "low", the same as `make ask`.
- Traces are saved in git-ignored traces/; personal-advice question text is not stored.
- Dev set is 75 questions, all AI-reviewed (Codex). 48 are answerable.
- Retrieval on the 48, "all sections or drugs found@5": dense 29, BM25 23, hybrid 32. Hit rate@5: 43, 41, 43.
- Not yet measured: agent against one-search RAG on the dev set.

## 2026-12-27: retrieval method (cp3)
- `make ask` uses hybrid retrieval, set in configs/ask.yaml. cp3 is complete.
- 30 answerable dev questions (AI-reviewed), hit rate@5 / MRR: dense 0.90 / 0.70, BM25 0.83 / 0.58, hybrid 0.90 / 0.71.
- Hit rate@5 counts any one gold chunk. Stricter "all sections or drugs found@5" (added after Codex review): dense 19/30, BM25 15/30, hybrid 21/30.
- Hybrid ties dense on hit rate@5 and leads on the stricter measure. On two-drug comparisons both find everything in only 2/6. Small sample.
- Known issues: index files not hash-bound to the manifest (fix before cp6); BM25 drops < and > (fix before the test set is frozen).
- The PRD target "hybrid beats BM25-only and dense-only" is not clearly met against dense. Report it that way.
- Keep dense available: cp6 variant B (naive RAG) is vector search only.

## 2026-12-27: dev question review
- Owner decided the development questions are reviewed by Codex only, with no manual review.
- Mark them reviewed_by=codex and describe them as AI-reviewed, not human-checked, in results and the README.
- The project brief asks for every test question to be human-checked; not yet revisited for the cp5 test set.

## 2026-12-23: cp1 label selection and parsing
- 50 drugs, one label per set of active ingredients; eligible labels mention "glycemic control".
- Order: pinned set_id, preferred brand, NDA/BLA, non-repackager, latest date, label id.
- Precautions and other safety fields are extracted too, because some older-format labels have no warnings section.
- Details and known limits: docs/data-quality.md in the repo.

## 2026-12-22: therapeutic area and checkpoint
- Therapeutic area confirmed: type 2 diabetes.
- cp0 (Setup) complete; cp1 (Data) starts.

## 2026-12-22: answering model
- NVIDIA hosted endpoints are replaced by the Groq API free tier. Judge and backup stay on Gemini.
- This overrides the NVIDIA mentions in "LabelLens project brief.pdf" in this project.
- Groq free limits (third-party page, checked 2026-12-22): 10 requests a minute, 100 a day, 200,000 tokens a day per model on GPT-OSS and Qwen. https://luciqa.com/blog/groq-free-tier-rate-limits/
- Answering model ID: openai/gpt-oss-120b (listed by the owner's Groq key on 2026-12-22).
- Open: whether the daily cap is enough for the cp6 run. Use one answering model for all variants.