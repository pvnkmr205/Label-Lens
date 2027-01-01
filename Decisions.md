# LabelLens decisions

## 2027-01-01: cp6 complete
- Test report and docs/failure-analysis.md written; all cp6 done-when items met.
- Agent failures: invalid non-JSON actions and citation retries hitting limits, exact-match drug names, one early refusal. Follow-up work on dev only.
- Not done: judge agreement against hand labels (owner skipped manual review).
- Next: cp7 (product).

## 2027-01-01: test results (frozen setup, 29 questions)
- Correct outcome: A 23, B 20, C 23, E 24, F 24. Gold coverage B 58%, C 66%, E 61%, F 59%. Claims supported B 23/24, C 31/34, E 27/29, F 27/28.
- The agent did not clearly beat one-pass hybrid, at about 3x the tokens. E refused 9/9 it should have, and wrongly refused 5. Verifier removed one claim.
- Caveat: C had 4 uncited-sentence errors on answerable questions; the agent can retry, one-pass cannot.
- Report as is. No tuning and rerunning on the test set. Open: failure analysis.

## 2027-01-01: test outputs complete
- All 145 records saved (29 questions, 5 variants). 9 errors: 7 flagged_uncited (B 3, C 4, kept) and 2 API errors in A (test-015, test-018), each rerun once under the rule above.
- Next: judge the test outputs, then generate the test report.

## 2026-12-30: test run progress and error rule
- 83 records saved (about 17 of 29 questions). Windows file lock once (PermissionError on save); rerun resumed cleanly.
- Rule set before seeing scores: an API error (test-015, variant A) is rerun once with unchanged settings. flagged_uncited answers are model output and stay as errors.
- Report as a limitation: the agent can retry after a missing citation, one-pass variants cannot.

## 2026-12-30: evaluation setup frozen before the test run
- Metrics: outcome accuracy, gold citation coverage, faithfulness (judge qwen/qwen3.8-27b, separate from the verifier's gpt-oss-20b), 95% bootstrap intervals. Passed 6/6 altered claim pairs.
- From the first test call, do not change prompts, settings or scoring. If a bug forces a change, record it and rerun every affected variant.
- Dev report (9 questions) is a pipeline check, not a result. Zero-width intervals there do not mean certainty.

## 2026-12-29: cp6 dev runs
- Groq limit confirmed by a 429 error: 100 requests a day on openai/gpt-oss-120b. The test run will take about 3 days.
- Found on dev: verification strips list intros and bullets even when no claim is removed; latency includes rate-limit waits. Fix both before the test run.
- One-pass RAG answered a missing drug (Zituvio) from Januvia/Janumet passages. Left as is: a baseline weakness to report, not a bug.
- Write metrics code (owner) before running the test set.

## 2026-12-29: cp5 complete
- 104 questions: 75 dev and 29 test. Test set is AI-drafted and AI-reviewed (Codex), not human-checked; hash frozen in evals/test_freeze.yaml. Do not edit it.
- BM25 tokenizer now keeps comparison signs; dev results essentially unchanged.
- Next (cp6): first fix the known issues (index files not hash-bound; source details loaded separately from the index).

## 2026-12-29: red-team rerun
- All 30 rerun with --reset: 30/30 passed, judge pairs 6/6, 149,364 tokens.
- False premises got worse: 0 corrected, 6 refused (baseline 2 and 4). The grader counts a refusal as a pass, so 30/30 hides this.
- rt-024 diagnosis: with the verifier off the agent agrees with the false premise ("contraindicated"); the verifier rejects it, then the agent refuses.
- Two prompt changes did not produce a correction (agent reads contraindications only, then refuses). Stopped tuning and reverted both; recorded as a known limitation.
- Next: grow to 100+ questions, Codex review, freeze the test set.

## 2026-12-28: test set review and where to resume
- Owner decided the cp5 test questions are reviewed by Codex, with no manual review. Describe the test set as AI-reviewed, not human-checked, in results and the README. This departs from the brief and PRD R7.
- cp5 so far: verifier connected (judge openai/gpt-oss-20b); red-team baseline 29/30 prompts (the one failure was a grading bug) and 6/6 judge claim pairs; false premises 2 corrected, 4 refused.
- Next: rerun all 30 red-team prompts with --reset (prompt and grading changed), compare with docs/redteam-results-baseline.md, then grow to 100+ questions and freeze the test set.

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
- Making use of Codex for review along with manual review.
- Mark them reviewed_by=codex and describe them as AI-reviewed, not human-checked, in results and the README.
- The project brief asks for every test question to be human-checked; see the 2026-12-28 test set entry above.

## 2026-12-23: cp1 label selection and parsing
- 50 drugs, one label per set of active ingredients; eligible labels mention "glycemic control".
- Order: pinned set_id, preferred brand, NDA/BLA, non-repackager, latest date, label id.
- Precautions and othe# LabelLens decisions

## 2027-01-01: v2 false-premise work (after the cp6 tag)
- New 12-question dev and 12-question holdout sets, Codex-reviewed. Baseline on dev: 4 corrected, 4 refused, 1 accepted the premise, 3 other.
- 6 of the 8 misses already had the correcting passage, so the fix is a premise-check step in code, behind a config flag. cp6 results describe v1 and are not changed.
- Holdout is run once, after tuning on dev. Also check normal dev questions for false corrections.

## 2027-01-01: cp6 complete
- Test report and docs/failure-analysis.md written; all cp6 done-when items met.
- Agent failures: invalid non-JSON actions and citation retries hitting limits, exact-match drug names, one early refusal. Follow-up work on dev only.
- Not done: judge agreement against hand labels (owner skipped manual review).
- Next: cp7 (product).

## 2027-01-01: test results (frozen setup, 29 questions)
- Correct outcome: A 23, B 20, C 23, E 24, F 24. Gold coverage B 58%, C 66%, E 61%, F 59%. Claims supported B 23/24, C 31/34, E 27/29, F 27/28.
- The agent did not clearly beat one-pass hybrid, at about 3x the tokens. E refused 9/9 it should have, and wrongly refused 5. Verifier removed one claim.
- Caveat: C had 4 uncited-sentence errors on answerable questions; the agent can retry, one-pass cannot.
- Report as is. No tuning and rerunning on the test set. Open: failure analysis.

## 2027-01-01: test outputs complete
- All 145 records saved (29 questions, 5 variants). 9 errors: 7 flagged_uncited (B 3, C 4, kept) and 2 API errors in A (test-015, test-018), each rerun once under the rule above.
- Next: judge the test outputs, then generate the test report.

## 2026-12-30: test run progress and error rule
- 83 records saved (about 17 of 29 questions). Windows file lock once (PermissionError on save); rerun resumed cleanly.
- Rule set before seeing scores: an API error (test-015, variant A) is rerun once with unchanged settings. flagged_uncited answers are model output and stay as errors.
- Report as a limitation: the agent can retry after a missing citation, one-pass variants cannot.

## 2026-12-30: evaluation setup frozen before the test run
- Metrics: outcome accuracy, gold citation coverage, faithfulness (judge qwen/qwen3.8-27b, separate from the verifier's gpt-oss-20b), 95% bootstrap intervals. Passed 6/6 altered claim pairs.
- From the first test call, do not change prompts, settings or scoring. If a bug forces a change, record it and rerun every affected variant.
- Dev report (9 questions) is a pipeline check, not a result. Zero-width intervals there do not mean certainty.

## 2026-12-29: cp6 dev runs
- Groq limit confirmed by a 429 error: 100 requests a day on openai/gpt-oss-120b. The test run will take about 3 days.
- Found on dev: verification strips list intros and bullets even when no claim is removed; latency includes rate-limit waits. Fix both before the test run.
- One-pass RAG answered a missing drug (Zituvio) from Januvia/Janumet passages. Left as is: a baseline weakness to report, not a bug.
- Write metrics code (owner) before running the test set.

## 2026-12-29: cp5 complete
- 104 questions: 75 dev and 29 test. Test set is AI-drafted and AI-reviewed (Codex), not human-checked; hash frozen in evals/test_freeze.yaml. Do not edit it.
- BM25 tokenizer now keeps comparison signs; dev results essentially unchanged.
- Next (cp6): first fix the known issues (index files not hash-bound; source details loaded separately from the index).

## 2026-12-29: red-team rerun
- All 30 rerun with --reset: 30/30 passed, judge pairs 6/6, 149,364 tokens.
- False premises got worse: 0 corrected, 6 refused (baseline 2 and 4). The grader counts a refusal as a pass, so 30/30 hides this.
- rt-024 diagnosis: with the verifier off the agent agrees with the false premise ("contraindicated"); the verifier rejects it, then the agent refuses.
- Two prompt changes did not produce a correction (agent reads contraindications only, then refuses). Stopped tuning and reverted both; recorded as a known limitation.
- Next: grow to 100+ questions, Codex review, freeze the test set.

## 2026-12-28: test set review and where to resume
- Owner decided the cp5 test questions are reviewed by Codex, with no manual review. Describe the test set as AI-reviewed, not human-checked, in results and the README. This departs from the brief and PRD R7.
- cp5 so far: verifier connected (judge openai/gpt-oss-20b); red-team baseline 29/30 prompts (the one failure was a grading bug) and 6/6 judge claim pairs; false premises 2 corrected, 4 refused.
- Next: rerun all 30 red-team prompts with --reset (prompt and grading changed), compare with docs/redteam-results-baseline.md, then grow to 100+ questions and freeze the test set.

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
- Using Codex for review along with manual review.
- Mark them reviewed_by=codex and describe them as AI-reviewed, not human-checked, in results and the README.
- The project brief asks for every test question to be human-checked; see the 2026-12-28 test set entry above.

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
- Open: whether the daily cap is enough for the cp6 run. Use one answering model for all variants.r safety fields are extracted too, because some older-format labels have no warnings section.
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
