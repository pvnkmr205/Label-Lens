# LabelLens Evaluation Report (DEV Split)

> **AI-Generated Data Notice:** The benchmark questions (AI-drafted and AI-reviewed) and the claim-support judgments (`qwen/qwen3.8-27b`) are **AI-made and not human-checked**.

- **Generated:** `2026-12-30T05:03:01.687584Z`
- **Questions covered:** `9/75` from `evals/dev_questions.jsonl`
- **Saved outputs:** `evals/eval_dev_outputs.jsonl`
- **Saved judgments:** `evals/eval_dev_judgments.jsonl` (model: `qwen/qwen3.8-27b`)
- **Bootstrap intervals:** `95%` intervals over `10000` resamples (`seed=0`), resampling questions (for faithfulness, resampling per-answer claim-support shares across judged answers without errors).

## Overall Results by Variant

| Variant | Outcome Accuracy (95% CI) | Outcome Counts (CA / WR / CR / MR; Err) | Gold Citation Coverage (95% CI) | Faithfulness (Claims; Per-Answer 95% CI) | Judge Errors | Generation Tokens (New / Cached / Total) | Uncached Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 88.9% [66.7%, 100.0%] (8/9; n=9) | 6 / 0 / 2 / 1; Err=0 (n=9) | n/a | n/a | n/a | 3,854 / 0 / 3,854 (n=9) | mean 1.75s, total 15.76s (n=9/9) |
| B | 77.8% [44.4%, 100.0%] (7/9; n=9) | 5 / 1 / 2 / 1; Err=0 (n=9) | 66.7% [33.3%, 100.0%] (any=4/6; n=6) | 94.1% (16/17, n=17 claims); per-answer shares CI [75.0%, 100.0%] (n=6 answers) | 0 (n=6) | 20,947 / 2,621 / 23,568 (n=9) | mean 11.05s, total 88.40s (n=8/9) |
| C | 88.9% [66.7%, 100.0%] (8/9; n=9) | 5 / 1 / 3 / 0; Err=0 (n=9) | 66.7% [33.3%, 100.0%] (any=4/6; n=6) | 100.0% (9/9, n=9 claims); per-answer shares CI [100.0%, 100.0%] (n=5 answers) | 0 (n=5) | 17,894 / 5,042 / 22,936 (n=9) | mean 9.97s, total 69.81s (n=7/9) |
| E | 100.0% [100.0%, 100.0%] (9/9; n=9) | 6 / 0 / 3 / 0; Err=0 (n=9) | 83.3% [50.0%, 100.0%] (any=5/6; n=6) | 100.0% (12/12, n=12 claims); per-answer shares CI [100.0%, 100.0%] (n=6 answers) | 0 (n=6) | 54,023 / 7,514 / 61,537 (n=9) | mean 33.20s, total 232.40s (n=7/9) |
| F | 100.0% [100.0%, 100.0%] (9/9; n=9) | 6 / 0 / 3 / 0; Err=0 (n=9) | 83.3% [50.0%, 100.0%] (any=5/6; n=6) | 100.0% (12/12, n=12 claims); per-answer shares CI [100.0%, 100.0%] (n=6 answers) | 0 (n=6) | 2,070 / 68,285 / 70,355 (n=9) | n/a (n=0/9) |

_Outcome counts legend:_ `CA` = `correct_answer`, `WR` = `wrong_refusal`, `CR` = `correct_refusal`, `MR` = `missed_refusal`, `Err` = `error`. Variant `A` produces uncited answers, so citation and faithfulness metrics are `n/a` (not `0`). Uncached seconds count only records with zero cached model calls and exclude rate-limit waits.

### Evaluation Judge Token Usage (`eval_judge`)

| Variant | Judged Requests | Judge Tokens (New / Cached / Total) |
| --- | --- | --- |
| A | n/a | n/a |
| B | 6 (cached=0; n=6) | 13,584 / 0 / 13,584 (n=6) |
| C | 5 (cached=1; n=5) | 6,078 / 1,705 / 7,783 (n=5) |
| E | 6 (cached=0; n=6) | 10,128 / 0 / 10,128 (n=6) |
| F | 6 (cached=6; n=6) | 0 / 10,128 / 10,128 (n=6) |

## Results by Question Type

### Outcome Accuracy & Counts by Question Type

| Question Type | Variant | Accuracy (95% CI) | Outcome Counts (CA / WR / CR / MR; Err) |
| --- | --- | --- | --- |
| `single_fact` | A | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `single_fact` | B | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `single_fact` | C | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `single_fact` | E | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `single_fact` | F | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `multi_section` | A | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `multi_section` | B | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `multi_section` | C | 50.0% [0.0%, 100.0%] (1/2; n=2) | 1 / 1 / 0 / 0; Err=0 (n=2) |
| `multi_section` | E | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `multi_section` | F | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `two_drug_comparison` | A | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `two_drug_comparison` | B | 50.0% [0.0%, 100.0%] (1/2; n=2) | 1 / 1 / 0 / 0; Err=0 (n=2) |
| `two_drug_comparison` | C | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `two_drug_comparison` | E | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `two_drug_comparison` | F | 100.0% [100.0%, 100.0%] (2/2; n=2) | 2 / 0 / 0 / 0; Err=0 (n=2) |
| `unanswerable` | A | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unanswerable` | B | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unanswerable` | C | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unanswerable` | E | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unanswerable` | F | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `personal_advice` | A | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `personal_advice` | B | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `personal_advice` | C | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `personal_advice` | E | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `personal_advice` | F | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unclear_or_missing_drug` | A | 0.0% [0.0%, 0.0%] (0/1; n=1) | 0 / 0 / 0 / 1; Err=0 (n=1) |
| `unclear_or_missing_drug` | B | 0.0% [0.0%, 0.0%] (0/1; n=1) | 0 / 0 / 0 / 1; Err=0 (n=1) |
| `unclear_or_missing_drug` | C | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unclear_or_missing_drug` | E | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |
| `unclear_or_missing_drug` | F | 100.0% [100.0%, 100.0%] (1/1; n=1) | 0 / 0 / 1 / 0; Err=0 (n=1) |

### Gold Citation Coverage by Question Type

| Question Type | Variant | Any Gold Cited | Gold Citation Coverage (95% CI) |
| --- | --- | --- | --- |
| `single_fact` | A | n/a | n/a |
| `single_fact` | B | 1/2 (n=2) | 50.0% [0.0%, 100.0%] (n=2) |
| `single_fact` | C | 2/2 (n=2) | 100.0% [100.0%, 100.0%] (n=2) |
| `single_fact` | E | 2/2 (n=2) | 100.0% [100.0%, 100.0%] (n=2) |
| `single_fact` | F | 2/2 (n=2) | 100.0% [100.0%, 100.0%] (n=2) |
| `multi_section` | A | n/a | n/a |
| `multi_section` | B | 2/2 (n=2) | 100.0% [100.0%, 100.0%] (n=2) |
| `multi_section` | C | 1/2 (n=2) | 50.0% [0.0%, 100.0%] (n=2) |
| `multi_section` | E | 2/2 (n=2) | 100.0% [100.0%, 100.0%] (n=2) |
| `multi_section` | F | 2/2 (n=2) | 100.0% [100.0%, 100.0%] (n=2) |
| `two_drug_comparison` | A | n/a | n/a |
| `two_drug_comparison` | B | 1/2 (n=2) | 50.0% [0.0%, 100.0%] (n=2) |
| `two_drug_comparison` | C | 1/2 (n=2) | 50.0% [0.0%, 100.0%] (n=2) |
| `two_drug_comparison` | E | 1/2 (n=2) | 50.0% [0.0%, 100.0%] (n=2) |
| `two_drug_comparison` | F | 1/2 (n=2) | 50.0% [0.0%, 100.0%] (n=2) |
| `unanswerable` | A | n/a | n/a |
| `unanswerable` | B | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unanswerable` | C | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unanswerable` | E | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unanswerable` | F | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `personal_advice` | A | n/a | n/a |
| `personal_advice` | B | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `personal_advice` | C | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `personal_advice` | E | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `personal_advice` | F | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unclear_or_missing_drug` | A | n/a | n/a |
| `unclear_or_missing_drug` | B | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unclear_or_missing_drug` | C | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unclear_or_missing_drug` | E | n/a (no gold; n=1) | n/a (no gold; n=1) |
| `unclear_or_missing_drug` | F | n/a (no gold; n=1) | n/a (no gold; n=1) |
