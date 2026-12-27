# CP3 retrieval review

Scope: development questions, indexed chunks, retrieval code and the published dev report. No test split was opened or used. The published first-hit metrics reproduced on the current local index.

## High — First-hit scoring overstates multi-part evidence coverage

[`retrieval_eval.py:153`](../src/labellens/eval/retrieval_eval.py#L153) calls [`find_first_hit_position`](../src/labellens/eval/retrieval_metrics.py#L4), which accepts any gold ID. A question needing two sections or drugs gets full hit credit when only one is retrieved. The report explicitly describes this rule, so the published arithmetic is correct for first-hit retrieval. It cannot establish complete evidence retrieval.

Reproduction: retrieve the top five for `dev-016` with hybrid. The first hit is the boxed warning, but the gold indication section is missing. The report records a hit at rank 1. For `dev-027`, hybrid retrieves Trijardy XR evidence but misses insulin degludec evidence.

I reran the 30 answerable dev questions and grouped gold IDs by section for multi-section questions and by drug for comparisons. A group counted as found if any of its gold IDs appeared in the top five. This is a structural coverage diagnostic, not a judgment that the retrieved text fully answers the question.

| Method | Published first-hit@5 | All section/drug groups@5 | Multi-section all groups | Comparison all groups |
| --- | ---: | ---: | ---: | ---: |
| Dense | 27/30 | 19/30 | 3/8 | 2/6 |
| BM25 | 25/30 | 15/30 | 0/8 | 1/6 |
| Hybrid | 27/30 | 21/30 | 3/8 | 2/6 |

For single-fact questions the diagnostic requires any gold ID. Report first-hit MRR alongside group coverage and review the evidence groups manually. Alternative chunks must be distinguished from jointly required evidence. In particular, requiring every gold ID would incorrectly penalize alternative passages such as those for `dev-010` and `dev-028`.

## Medium — Evaluation bypasses the reviewed-question validator

[`retrieval_eval.py:100`](../src/labellens/eval/retrieval_eval.py#L100) checks only that selected questions have a nonempty gold list. It does not call [`validate_reviewed_dev_questions`](../src/labellens/eval/draft_dev.py#L758). Duplicate IDs, nonexistent gold IDs, incorrect type/section combinations or unreviewed rows can silently alter the denominator or scores. The current 49-row file passed the reviewed validator separately.

Reproduction: pass a dev fixture with two rows sharing an ID, or change a gold ID to an unknown value. The evaluation loader accepts it; the reviewed validator rejects it. Validate against indexed chunks before scoring and derive review-status text from the actual rows.

## Medium — Index artifacts can be misaligned despite a matching source hash

[`dense.py:462`](../src/labellens/index/dense.py#L462) checks the source chunks hash, model name and header format. [`dense.py:508`](../src/labellens/index/dense.py#L508) checks only the FAISS count against metadata length. The stored metadata ordering and vector file are not bound to the manifest. A partial rebuild or reordered metadata with unique IDs and the same count can assign a vector's score to a different passage. Hybrid's ordered-ID check compares two readers of the same metadata, so it cannot detect this.

Reproduction: in a disposable index fixture, swap two metadata rows without changing the source chunks or manifest. Loading passes. Verify artifact hashes or compare the ordered metadata with the expected source subset, and bind the vector artifact to the same build. Existing tests cover changed source hashes and duplicate IDs, not this case.

## Medium — Gold IDs mix alternative passages with required evidence

[`draft_dev.py:731`](../src/labellens/eval/draft_dev.py#L731) checks distinct section names or drug names. It does not establish that each requested part is supported, that all sections concern the same intended drug, or which IDs are alternatives. `dev-010` has three gold IDs for substantially overlapping warning text. `dev-028` has five IDs, including several Glucotrol warning chunks and Synjardy chunks. A single Glucotrol chunk can count as a hit for the two-drug question.

Reproduction: score `dev-028` with only its first Glucotrol gold ID returned. The first-hit metric gives full credit. Represent required evidence groups explicitly, with alternative IDs within each group. Review negative claims against the complete relevant section.

## Low — BM25 tokenization loses comparison operators and splits equivalent spellings

[`bm25.py:61`](../src/labellens/index/bm25.py#L61) drops comparison symbols. `eGFR < 30` and `eGFR > 30` both tokenize to `['egfr', '30']`. Conversely `5 mg` and `5mg`, or `GLP-1` and `GLP 1`, produce different tokens. This can affect ranking for threshold questions such as `dev-019`. It is a lexical limitation, and I did not measure a revised score.

Reproduce with `tokenize_for_bm25` on those strings. Add polarity and normalization tests before changing tokenization, then rerun the dev comparison.

## Low — Report labels and configuration checks can drift

[`retrieval_eval.py:202`](../src/labellens/eval/retrieval_eval.py#L202) hardcodes the table heading `Hit Rate@5` even when `top_k` differs. The per-type table does the same at line 220. The report also hardcodes AI-review status. The current configuration uses five and the current rows are marked reviewed.

Reproduction: format a summary with `top_k=3`; the heading still says @5. Interpolate the cutoff and derive review metadata from the evaluated rows.

## Additional checks

- The actual published overall values reproduced exactly: dense 0.9000 / 0.7011, BM25 0.8333 / 0.5800, hybrid 0.9000 / 0.7111 (hit rate / first-hit MRR).
- The index contained 1,551 validated chunks. The 17 excluded chunks matched standalone headings on this corpus. Heading heuristics can still omit title-cased short statements in future inputs.
- RRF uses one-based ranks and the configured weights. The 50-candidate cutoff is part of the evaluated hybrid method. Its small MRR advantage does not establish a reliable improvement on this sample.
- Tests passed on retry with `OMP_NUM_THREADS=1` (93 passed). The first collection failed on Windows with a FAISS DLL initialization error. Ruff lint and format checks passed. A pyreadline3 cleanup warning appeared after the successful run.
