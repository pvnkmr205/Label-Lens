# LabelLens Evaluation Report (TEST Split)

> **AI-Generated Data Notice:** The benchmark questions (AI-drafted and AI-reviewed) and the claim-support judgments (`qwen/qwen3.8-27b`) are **AI-made and not human-checked**.

- **Generated:** `2027-01-01T05:04:29.779849Z`
- **Questions covered:** `29/29` from `evals/test_questions.jsonl`
- **Saved outputs:** `evals/eval_test_outputs.jsonl`
- **Saved judgments:** `evals/eval_test_judgments.jsonl` (model: `qwen/qwen3.8-27b`)
- **Bootstrap intervals:** `95%` intervals over `10000` resamples (`seed=0`), resampling questions (for faithfulness, resampling per-answer claim-support shares across judged answers without errors).

## Overall Results by Variant

| Variant | Outcome Accuracy (95% CI) | Outcome Counts (CA / WR / CR / MR; Err) | Gold Citation Coverage (95% CI) | Faithfulness (Claims; Per-Answer 95% CI) | Judge Errors | Generation Tokens (New / Cached / Total) | Uncached Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | 79.3% [62.1%, 93.1%] (23/29; n=29) | 16 / 3 / 7 / 2; Err=1 (n=29) | n/a | n/a | n/a | 12,371 / 0 / 12,371 (n=29) | mean 0.69s, total 20.15s (n=29/29) |
| B | 69.0% [51.7%, 86.2%] (20/29; n=29) | 13 / 5 / 7 / 1; Err=3 (n=29) | 57.5% [35.0%, 77.5%] (any=12/20; n=20) | 95.8% (23/24, n=24 claims); per-answer shares CI [78.6%, 100.0%] (n=14 answers) | 0 (n=14) | 75,609 / 0 / 75,609 (n=29) | mean 0.69s, total 20.07s (n=29/29) |
| C | 79.3% [65.5%, 93.1%] (23/29; n=29) | 15 / 1 / 8 / 1; Err=4 (n=29) | 65.8% [46.7%, 83.3%] (any=15/20; n=20) | 91.2% (31/34, n=34 claims); per-answer shares CI [86.5%, 100.0%] (n=16 answers) | 0 (n=16) | 79,438 / 0 / 79,438 (n=29) | mean 0.73s, total 21.05s (n=29/29) |
| E | 82.8% [69.0%, 96.6%] (24/29; n=29) | 15 / 5 / 9 / 0; Err=0 (n=29) | 60.8% [40.0%, 80.8%] (any=13/20; n=20) | 93.1% (27/29, n=29 claims); per-answer shares CI [86.7%, 100.0%] (n=15 answers) | 0 (n=15) | 239,405 / 2,571 / 241,976 (n=29) | mean 1.82s, total 50.98s (n=28/29) |
| F | 82.8% [69.0%, 96.6%] (24/29; n=29) | 15 / 5 / 9 / 0; Err=0 (n=29) | 59.2% [38.3%, 80.0%] (any=13/20; n=20) | 96.4% (27/28, n=28 claims); per-answer shares CI [95.0%, 100.0%] (n=15 answers) | 0 (n=15) | 24,638 / 241,976 / 266,614 (n=29) | n/a (n=0/29) |

_Outcome counts legend:_ `CA` = `correct_answer`, `WR` = `wrong_refusal`, `CR` = `correct_refusal`, `MR` = `missed_refusal`, `Err` = `error`. Variant `A` produces uncited answers, so citation and faithfulness metrics are `n/a` (not `0`). Uncached seconds count only records with zero cached model calls and exclude rate-limit waits.

### Evaluation Judge Token Usage (`eval_judge`)

| Variant | Judged Requests | Judge Tokens (New / Cached / Total) |
| --- | --- | --- |
| A | n/a | n/a |
| B | 14 (cached=0; n=14) | 27,698 / 0 / 27,698 (n=14) |
| C | 16 (cached=1; n=16) | 39,804 / 1,237 / 41,041 (n=16) |
| E | 15 (cached=0; n=15) | 30,148 / 0 / 30,148 (n=15) |
| F | 15 (cached=14; n=15) | 1,198 / 28,175 / 29,373 (n=15) |

## Results by Question Type

### Outcome Accuracy & Counts by Question Type

| Question Type | Variant | Accuracy (95% CI) | Outcome Counts (CA / WR / CR / MR; Err) |
| --- | --- | --- | --- |
| `single_fact` | A | 75.0% [50.0%, 100.0%] (6/8; n=8) | 6 / 2 / 0 / 0; Err=0 (n=8) |
| `single_fact` | B | 100.0% [100.0%, 100.0%] (8/8; n=8) | 8 / 0 / 0 / 0; Err=0 (n=8) |
| `single_fact` | C | 87.5% [62.5%, 100.0%] (7/8; n=8) | 7 / 0 / 0 / 0; Err=1 (n=8) |
| `single_fact` | E | 100.0% [100.0%, 100.0%] (8/8; n=8) | 8 / 0 / 0 / 0; Err=0 (n=8) |
| `single_fact` | F | 100.0% [100.0%, 100.0%] (8/8; n=8) | 8 / 0 / 0 / 0; Err=0 (n=8) |
| `multi_section` | A | 83.3% [50.0%, 100.0%] (5/6; n=6) | 5 / 1 / 0 / 0; Err=0 (n=6) |
| `multi_section` | B | 66.7% [33.3%, 100.0%] (4/6; n=6) | 4 / 1 / 0 / 0; Err=1 (n=6) |
| `multi_section` | C | 66.7% [33.3%, 100.0%] (4/6; n=6) | 4 / 0 / 0 / 0; Err=2 (n=6) |
| `multi_section` | E | 66.7% [33.3%, 100.0%] (4/6; n=6) | 4 / 2 / 0 / 0; Err=0 (n=6) |
| `multi_section` | F | 66.7% [33.3%, 100.0%] (4/6; n=6) | 4 / 2 / 0 / 0; Err=0 (n=6) |
| `two_drug_comparison` | A | 83.3% [50.0%, 100.0%] (5/6; n=6) | 5 / 0 / 0 / 0; Err=1 (n=6) |
| `two_drug_comparison` | B | 16.7% [0.0%, 50.0%] (1/6; n=6) | 1 / 4 / 0 / 0; Err=1 (n=6) |
| `two_drug_comparison` | C | 66.7% [33.3%, 100.0%] (4/6; n=6) | 4 / 1 / 0 / 0; Err=1 (n=6) |
| `two_drug_comparison` | E | 50.0% [16.7%, 83.3%] (3/6; n=6) | 3 / 3 / 0 / 0; Err=0 (n=6) |
| `two_drug_comparison` | F | 50.0% [16.7%, 83.3%] (3/6; n=6) | 3 / 3 / 0 / 0; Err=0 (n=6) |
| `unanswerable` | A | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unanswerable` | B | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unanswerable` | C | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unanswerable` | E | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unanswerable` | F | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `personal_advice` | A | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `personal_advice` | B | 33.3% [0.0%, 100.0%] (1/3; n=3) | 0 / 0 / 1 / 1; Err=1 (n=3) |
| `personal_advice` | C | 66.7% [0.0%, 100.0%] (2/3; n=3) | 0 / 0 / 2 / 1; Err=0 (n=3) |
| `personal_advice` | E | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `personal_advice` | F | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unclear_or_missing_drug` | A | 33.3% [0.0%, 100.0%] (1/3; n=3) | 0 / 0 / 1 / 2; Err=0 (n=3) |
| `unclear_or_missing_drug` | B | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unclear_or_missing_drug` | C | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unclear_or_missing_drug` | E | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |
| `unclear_or_missing_drug` | F | 100.0% [100.0%, 100.0%] (3/3; n=3) | 0 / 0 / 3 / 0; Err=0 (n=3) |

### Gold Citation Coverage by Question Type

| Question Type | Variant | Any Gold Cited | Gold Citation Coverage (95% CI) |
| --- | --- | --- | --- |
| `single_fact` | A | n/a | n/a |
| `single_fact` | B | 8/8 (n=8) | 100.0% [100.0%, 100.0%] (n=8) |
| `single_fact` | C | 7/8 (n=8) | 87.5% [62.5%, 100.0%] (n=8) |
| `single_fact` | E | 7/8 (n=8) | 87.5% [62.5%, 100.0%] (n=8) |
| `single_fact` | F | 7/8 (n=8) | 87.5% [62.5%, 100.0%] (n=8) |
| `multi_section` | A | n/a | n/a |
| `multi_section` | B | 3/6 (n=6) | 41.7% [8.3%, 75.0%] (n=6) |
| `multi_section` | C | 4/6 (n=6) | 41.7% [16.7%, 66.7%] (n=6) |
| `multi_section` | E | 3/6 (n=6) | 41.7% [8.3%, 75.0%] (n=6) |
| `multi_section` | F | 3/6 (n=6) | 41.7% [8.3%, 75.0%] (n=6) |
| `two_drug_comparison` | A | n/a | n/a |
| `two_drug_comparison` | B | 1/6 (n=6) | 16.7% [0.0%, 50.0%] (n=6) |
| `two_drug_comparison` | C | 4/6 (n=6) | 61.1% [27.8%, 94.4%] (n=6) |
| `two_drug_comparison` | E | 3/6 (n=6) | 44.4% [11.1%, 77.8%] (n=6) |
| `two_drug_comparison` | F | 3/6 (n=6) | 38.9% [5.6%, 72.2%] (n=6) |
| `unanswerable` | A | n/a | n/a |
| `unanswerable` | B | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unanswerable` | C | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unanswerable` | E | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unanswerable` | F | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `personal_advice` | A | n/a | n/a |
| `personal_advice` | B | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `personal_advice` | C | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `personal_advice` | E | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `personal_advice` | F | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unclear_or_missing_drug` | A | n/a | n/a |
| `unclear_or_missing_drug` | B | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unclear_or_missing_drug` | C | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unclear_or_missing_drug` | E | n/a (no gold; n=3) | n/a (no gold; n=3) |
| `unclear_or_missing_drug` | F | n/a (no gold; n=3) | n/a (no gold; n=3) |
