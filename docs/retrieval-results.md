# Retrieval Evaluation Results (Dev Split)

## Scope and Notes

- **Dataset:** Original `30` answerable development questions (`dev-001`..`dev-031`, excluding dropped `dev-026`; `single_fact`: 16, `multi_section`: 8, `two_drug_comparison`: 6). Note: this report covers only those original 30 answerable questions (not the later unreviewed expansion questions added in `cp4`).
- **Review status:** 30/30 evaluated questions marked `reviewed=true` (`reviewed_by`: `codex`).
- **Scoring rules:** Top-5 retrieval without LLM calls (same `dense`, `bm25`, `hybrid` search paths as `make search`). `Hit Rate@5` and `MRR` treat **any one gold chunk ID in top 5 as a hit** (scored by the first matching rank; `miss` when absent from top 5). `All Groups Found@5` (`covers_all_groups`) requires at least one hit per distinct section (`multi_section`) or label (`two_drug_comparison`), and one hit overall (`single_fact`).
- **Test split:** Untouched (not used).

## Decision Note

- **Chosen method for `make ask`:** `hybrid` (configured via `retrieval_method: "hybrid"` in `configs/ask.yaml`).
- **Why / trade-offs:** `hybrid` tied with `dense` on overall Hit Rate@5 (`0.9000`, `27/30` hits; MRR `0.7111` vs. `0.7011`) and reached `16/16` (`1.0000`) on `single_fact`, but was weaker than `dense` on `two_drug_comparison` (`4/6` vs. `5/6`) and `multi_section` (`7/8` vs. `8/8`).
- **Sample caveat:** Small sample (`N = 30` answerable dev questions, including only `6` comparison questions; AI-reviewed, not human-checked).

## Overall Metrics (`N = 30`, `top_k = 5`)

| Method | Hits | Misses | Hit Rate@5 | MRR | All Groups | All Groups Found@5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `dense` | 27 | 3 | 0.9000 | 0.7011 | 19/30 | 0.6333 |
| `bm25` | 25 | 5 | 0.8333 | 0.5800 | 15/30 | 0.5000 |
| `hybrid` | 27 | 3 | 0.9000 | 0.7111 | 21/30 | 0.7000 |

## Metrics by Question Type (`top_k = 5`)

| Question Type | Count | Method | Hits | Hit Rate@5 | MRR | All Groups | All Groups Found@5 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `single_fact` | 16 | `dense` | 14 | 0.8750 | 0.8125 | 14/16 | 0.8750 |
| `single_fact` | 16 | `bm25` | 14 | 0.8750 | 0.7188 | 14/16 | 0.8750 |
| `single_fact` | 16 | `hybrid` | 16 | 1.0000 | 0.8281 | 16/16 | 1.0000 |
| `multi_section` | 8 | `dense` | 8 | 1.0000 | 0.5042 | 3/8 | 0.3750 |
| `multi_section` | 8 | `bm25` | 8 | 1.0000 | 0.5917 | 0/8 | 0.0000 |
| `multi_section` | 8 | `hybrid` | 7 | 0.8750 | 0.6354 | 3/8 | 0.3750 |
| `two_drug_comparison` | 6 | `dense` | 5 | 0.8333 | 0.6667 | 2/6 | 0.3333 |
| `two_drug_comparison` | 6 | `bm25` | 3 | 0.5000 | 0.1944 | 1/6 | 0.1667 |
| `two_drug_comparison` | 6 | `hybrid` | 4 | 0.6667 | 0.5000 | 2/6 | 0.3333 |

## Per-Question First-Hit Positions (`top_k = 5`)

| ID | Type | Gold Chunks | `dense` | `bm25` | `hybrid` | Question |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| `dev-001` | `single_fact` | 1 | 2 (all) | 3 (all) | 2 (all) | Is NovoLog approved for use in children as well as adults with diabetes? |
| `dev-002` | `single_fact` | 1 | 1 (all) | 2 (all) | 2 (all) | What is the maximum daily dose of Glyburide that is recommended? |
| `dev-003` | `single_fact` | 1 | 1 (all) | 1 (all) | 1 (all) | Can a patient with a history of allergic reactions to sulfonamide derivatives take glimepiride? |
| `dev-004` | `single_fact` | 1 | miss | 1 (all) | 1 (all) | Which rare life-threatening infection of the perineum is warned about for Jardiance? |
| `dev-005` | `single_fact` | 1 | 1 (all) | 1 (all) | 1 (all) | Which adverse reaction had the highest percentage in the bexagliflozin group in Table 1 of the placebo-controlled trials? |
| `dev-006` | `single_fact` | 1 | miss | 1 (all) | 4 (all) | How should repaglinide dosing and glucose monitoring be handled when taken with ketoconazole? |
| `dev-007` | `single_fact` | 1 | 1 (all) | 3 (all) | 1 (all) | What does the Insulin Degludec label say about glucose monitoring and dosage adjustments in patients with kidney impairment? |
| `dev-008` | `single_fact` | 1 | 2 (all) | 1 (all) | 1 (all) | Is the dapagliflozin and saxagliptin combination recommended during the third trimester of pregnancy? |
| `dev-009` | `single_fact` | 1 | 1 (all) | 1 (all) | 1 (all) | What ages of children were included in the study that supported Lantus use for pediatric diabetes? |
| `dev-010` | `single_fact` | 3 | 1 (all) | 3 (all) | 1 (all) | What should be done immediately if a patient on Segluromet shows signs of lactic acidosis? |
| `dev-011` | `single_fact` | 1 | 1 (all) | 1 (all) | 1 (all) | When giving Apidra to an older adult, how should the starting and maintenance doses be handled? |
| `dev-012` | `single_fact` | 1 | 1 (all) | miss | 2 (all) | If someone overdoses on Glucotrol XL and becomes severely hypoglycemic, what emergency treatment is recommended? |
| `dev-013` | `single_fact` | 2 | 1 (all) | 1 (all) | 1 (all) | Is Glyxambi recommended to improve glycemic control in adults with type 2 diabetes whose eGFR is below 30 mL/min/1.73 m²? |
| `dev-014` | `single_fact` | 3 | 1 (all) | 1 (all) | 1 (all) | Is it allowed to start alogliptin and pioglitazone tablets in a patient who already has NYHA class III heart failure? |
| `dev-015` | `single_fact` | 1 | 1 (all) | miss | 2 (all) | What is known about metformin appearing in breast milk and its safety for a nursing infant when using Saxagliptin and Metformin? |
| `dev-016` | `multi_section` | 2 | 1 (all) | 3 (partial) | 1 (partial) | Can liraglutide be used in patients with a family history of medullary thyroid carcinoma, and what are its approved uses for type 2 diabetes and cardiovascular risk? |
| `dev-017` | `multi_section` | 2 | 2 (all) | 1 (partial) | 1 (all) | Which adults is Nesina indicated for, what dose is recommended in moderate kidney impairment, and can it be taken with or without food? |
| `dev-018` | `multi_section` | 2 | 3 (partial) | 2 (partial) | 3 (partial) | Who is Janumet indicated for, and how do age 65 or older and kidney impairment relate to its lactic acidosis warning? |
| `dev-019` | `multi_section` | 2 | 2 (partial) | 2 (partial) | 1 (all) | How do Invokana's dosing limits and eligibility differ for glycemic control versus cardiovascular and kidney indications when eGFR is 30 to <60 compared with below 30 mL/min/1.73 m²? |
| `dev-020` | `multi_section` | 2 | 5 (partial) | 5 (partial) | miss | Which diabetes patients is repaglinide indicated for, how is it started in severe kidney impairment, and what should happen when a meal is skipped? |
| `dev-021` | `multi_section` | 2 | 4 (partial) | 1 (partial) | 2 (partial) | Who is the pioglitazone and glimepiride combination indicated for, and how do its boxed-warning restrictions differ for symptomatic heart failure versus established NYHA Class III or IV heart failure? |
| `dev-022` | `multi_section` | 2 | 1 (all) | 1 (partial) | 1 (all) | When is empagliflozin in Synjardy not recommended for chronic kidney disease involving polycystic kidney disease or prednisone, and how is suspected metformin-associated lactic acidosis managed? |
| `dev-023` | `multi_section` | 2 | 4 (partial) | 5 (partial) | 4 (partial) | When is Jardiance not recommended for patients with an eGFR below 30 mL/min/1.73 m², and how should dosing be withheld and resumed around surgery? |
| `dev-024` | `two_drug_comparison` | 2 | 2 (all) | 2 (all) | 2 (all) | Do Ozempic and Xultophy have the same restrictions regarding patients with a personal or family history of medullary thyroid carcinoma? |
| `dev-025` | `two_drug_comparison` | 2 | 1 (all) | miss | 2 (partial) | Can Humulin R U‑500 or Levemir be used to treat diabetic ketoacidosis? |
| `dev-027` | `two_drug_comparison` | 2 | 1 (partial) | 3 (partial) | 1 (partial) | Which product lists severe renal impairment as a contraindication, Trijardy XR or insulin degludec? |
| `dev-028` | `two_drug_comparison` | 5 | 1 (partial) | 3 (partial) | 1 (all) | In their warnings and precautions sections, do Glucotrol XL and Synjardy both mention a risk of lower-limb amputation? |
| `dev-029` | `single_fact` | 1 | 1 (all) | 1 (all) | 1 (all) | What does acarbose report about liver enzyme (serum transaminase) elevations? |
| `dev-030` | `two_drug_comparison` | 2 | 2 (partial) | miss | miss | Do Soliqua (insulin glargine + lixisenatide) and Jentadueto (linagliptin + metformin) share any common adverse reactions that occur in at least 5% of patients? |
| `dev-031` | `two_drug_comparison` | 2 | miss | miss | miss | When alogliptin + pioglitazone and empagliflozin + linagliptin are given with other medications, do the labels advise any dose adjustments or monitoring? |
