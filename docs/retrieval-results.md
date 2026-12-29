# Retrieval Evaluation Results (Dev Split)

## Scope and Notes

- **Dataset:** `48` answerable development questions (single_fact: 20, multi_section: 15, two_drug_comparison: 13).
- **Review status:** 48/48 evaluated questions marked `reviewed=true` (`reviewed_by`: `codex`).
- **Scoring rules:** Top-5 retrieval without LLM calls (same `dense`, `bm25`, `hybrid` search paths as `make search`). `Hit Rate@5` and `MRR` treat **any one gold chunk ID in top 5 as a hit** (scored by the first matching rank; `miss` when absent from top 5). `All Groups Found@5` (`covers_all_groups`) requires at least one hit per distinct section (`multi_section`) or label (`two_drug_comparison`), and one hit overall (`single_fact`).
- **Test split:** Untouched (not used).

## Decision Note

- **Chosen method for `make ask` (set in `cp3`):** `hybrid` (configured via `retrieval_method: "hybrid"` in `configs/ask.yaml`).
- **`cp3` baseline (`N = 30` original answerable questions: `16 single_fact`, `8 multi_section`, `6 two_drug_comparison`; AI-reviewed, not human-checked):**
  - `dense`: Hit Rate@5 `0.9000` (`27/30`), MRR `0.7011`, All Groups Found@5 `0.6333` (`19/30`) — `single_fact` `0.8750`/`0.8125`/`0.8750` (`14/16`), `multi_section` `1.0000`/`0.5042`/`0.3750` (`8/8`, `3/8` all groups), `two_drug_comparison` `0.8333`/`0.6667`/`0.3333` (`5/6`, `2/6` all groups).
  - `bm25`: Hit Rate@5 `0.8333` (`25/30`), MRR `0.5800`, All Groups Found@5 `0.5000` (`15/30`) — `single_fact` `0.8750`/`0.7188`/`0.8750` (`14/16`), `multi_section` `1.0000`/`0.5917`/`0.0000` (`8/8`, `0/8` all groups), `two_drug_comparison` `0.5000`/`0.1944`/`0.1667` (`3/6`, `1/6` all groups).
  - `hybrid`: Hit Rate@5 `0.9000` (`27/30`), MRR `0.7111`, All Groups Found@5 `0.7000` (`21/30`) — `single_fact` `1.0000`/`0.8281`/`1.0000` (`16/16`), `multi_section` `0.8750`/`0.6354`/`0.3750` (`7/8`, `3/8` all groups), `two_drug_comparison` `0.6667`/`0.5000`/`0.3333` (`4/6`, `2/6` all groups).
- **Trade-offs & sample caveat:** In `cp3` (`N = 30`), `hybrid` tied with `dense` on overall Hit Rate@5 (`0.9000`) and led on MRR (`0.7111`) and `All Groups Found@5` (`0.7000`), reaching `16/16` on `single_fact`, though it trailed `dense` on `two_drug_comparison` (`4/6` vs. `5/6`) and `multi_section` (`7/8` vs. `8/8`). Below are the updated `cp4` figures across all `48` reviewed answerable questions.

## Overall Metrics (`N = 48`, `top_k = 5`)

| Method | Hits | Misses | Hit Rate@5 | MRR | All Groups | All Groups Found@5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `dense` | 43 | 5 | 0.8958 | 0.7212 | 29/48 | 0.6042 |
| `bm25` | 41 | 7 | 0.8542 | 0.6420 | 23/48 | 0.4792 |
| `hybrid` | 43 | 5 | 0.8958 | 0.7299 | 32/48 | 0.6667 |

## Metrics by Question Type (`top_k = 5`)

| Question Type | Count | Method | Hits | Hit Rate@5 | MRR | All Groups | All Groups Found@5 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `single_fact` | 20 | `dense` | 18 | 0.9000 | 0.8250 | 18/20 | 0.9000 |
| `single_fact` | 20 | `bm25` | 18 | 0.9000 | 0.7708 | 18/20 | 0.9000 |
| `single_fact` | 20 | `hybrid` | 20 | 1.0000 | 0.8375 | 20/20 | 1.0000 |
| `multi_section` | 15 | `dense` | 15 | 1.0000 | 0.6411 | 6/15 | 0.4000 |
| `multi_section` | 15 | `bm25` | 15 | 1.0000 | 0.6156 | 1/15 | 0.0667 |
| `multi_section` | 15 | `hybrid` | 14 | 0.9333 | 0.7389 | 7/15 | 0.4667 |
| `two_drug_comparison` | 13 | `dense` | 10 | 0.7692 | 0.6538 | 5/13 | 0.3846 |
| `two_drug_comparison` | 13 | `bm25` | 8 | 0.6154 | 0.4744 | 4/13 | 0.3077 |
| `two_drug_comparison` | 13 | `hybrid` | 9 | 0.6923 | 0.5538 | 5/13 | 0.3846 |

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
| `dev-010` | `single_fact` | 3 | 1 (all) | 4 (all) | 1 (all) | What should be done immediately if a patient on Segluromet shows signs of lactic acidosis? |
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
| `dev-051` | `single_fact` | 1 | 1 (all) | 1 (all) | 1 (all) | Is STEGLUJAN recommended to improve blood sugar control in patients with type 1 diabetes? |
| `dev-052` | `single_fact` | 2 | 1 (all) | 1 (all) | 1 (all) | After a SymlinPen (pramlintide) injection, within what timeframe does severe hypoglycemia typically occur when it happens? |
| `dev-053` | `single_fact` | 2 | 1 (all) | 1 (all) | 1 (all) | How does the Kazano label say to handle dosing around an iodinated contrast imaging procedure when eGFR is between 30 and 60 mL/min/1.73 m²? |
| `dev-054` | `single_fact` | 3 | 2 (all) | 1 (all) | 2 (all) | Is the combination of glyburide and metformin allowed for someone whose eGFR is below 30 mL/min/1.73 m²? |
| `dev-055` | `multi_section` | 2 | 1 (all) | 1 (partial) | 1 (all) | For adults with type 2 diabetes near their glycemic goal, what starting dose of nateglinide is recommended, when before meals is it taken, and what does the label say if a meal is skipped? |
| `dev-056` | `multi_section` | 2 | 1 (all) | 2 (all) | 2 (all) | Is Actos recommended for patients with symptomatic heart failure, and can it be used to treat type 1 diabetes? |
| `dev-057` | `multi_section` | 2 | 3 (partial) | 2 (partial) | 1 (all) | At what age are metformin hydrochloride tablets indicated in pediatric patients, and what serious risk and triggers are highlighted in the boxed warning? |
| `dev-058` | `multi_section` | 2 | 1 (partial) | 2 (partial) | 1 (partial) | What heart failure and lactic acidosis warnings appear in the Actoplus Met boxed warning, and is the drug recommended for type 1 diabetes? |
| `dev-059` | `multi_section` | 2 | 1 (partial) | 2 (partial) | 1 (partial) | Why are iodinated contrast studies flagged in the glipizide and metformin boxed warning, and what eGFR-based stopping and restarting rules apply around those procedures? |
| `dev-060` | `multi_section` | 2 | 4 (partial) | 1 (partial) | 2 (partial) | Which diabetes patients is saxagliptin indicated for, and how should its dosage be modified when taken alongside strong CYP3A4/5 inhibitors like ketoconazole? |
| `dev-061` | `multi_section` | 2 | 1 (all) | 2 (partial) | 1 (all) | Is ertugliflozin (STEGLATRO) recommended for type 1 diabetes, and what starting and maximum daily doses apply to an adult with type 2 diabetes and an eGFR of 50 mL/min/1.73 m²? |
| `dev-062` | `two_drug_comparison` | 2 | miss | 1 (partial) | miss | How do the boxed warnings for Trulicity (dulaglutide) and Invokamet (canagliflozin + metformin) differ? |
| `dev-063` | `two_drug_comparison` | 4 | 1 (partial) | 1 (all) | 1 (partial) | Do dapagliflozin and Xigduo XR (dapagliflozin + metformin) share the same limitations of use for chronic kidney disease involving polycystic kidney disease or immunosuppressive therapy? |
| `dev-064` | `two_drug_comparison` | 2 | 1 (partial) | 1 (all) | 1 (all) | How do the standard daily dosing schedule and meal timing of miglitol compare with Januvia (sitagliptin)? |
| `dev-065` | `two_drug_comparison` | 2 | 1 (all) | 1 (partial) | 1 (all) | Which label lists medullary thyroid carcinoma and MEN 2 as contraindications, Tradjenta (linagliptin) or Mounjaro (tirzepatide)? |
| `dev-066` | `two_drug_comparison` | 2 | 2 (all) | miss | 5 (partial) | Comparing the warnings summaries of Humalog (insulin lispro) and Byetta (exenatide), do both warn against sharing pens, and what organ-specific warnings distinguish the two labels? |
| `dev-067` | `two_drug_comparison` | 2 | miss | miss | miss | According to their postmarketing adverse reactions reports, what distinct serious events appear for Byetta (exenatide) versus dapagliflozin? |
| `dev-068` | `two_drug_comparison` | 2 | 1 (all) | 1 (all) | 1 (all) | When delaying gastric emptying affects oral medications, how do Mounjaro (tirzepatide) and Trulicity (dulaglutide) compare regarding dose-dependent attenuation and oral hormonal contraceptives? |
