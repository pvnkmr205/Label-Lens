# LabelLens Data-Quality Note (`cp1`)

This note summarizes the `cp1` corpus built from the openFDA drug label API using settings in [configs/data.yaml](../configs/data.yaml). All counts below were computed directly from `manifest.json`, `data/processed/labels.jsonl`, `data/processed/corpus.jsonl`, and `data/processed/dropped.csv`.

## 1. Source and Run

- **Source:** openFDA Drug Label API (`https://api.fda.gov/drug/label.json`), prescription labels only (`openfda.product_type.exact:"HUMAN PRESCRIPTION DRUG"`).
- **openFDA `last_updated`:** `2026-12-23`
- **Run ID:** `20261223T083517Z` (`data/raw/openfda/20261223T083517Z`)
- **Fetched at (UTC):** `2026-12-23T08:35:17.388906Z`
- **Queries:** 48 drug and combination queries across 53 raw JSON pages (`0` zero-result queries, `0` failed queries). Raw responses are stored untouched with separate `.meta.json` files and no API keys.

## 2. Pipeline Counts

| Stage | Count | Notes |
|---|---:|---|
| Raw records fetched | 1,105 | Across 48 queries (combinations overlap single-ingredient queries) |
| Duplicate label `id`s skipped | 186 | Removed during `make parse` |
| Unique parsed labels (`labels.jsonl`) | 919 | `0` parse failures |
| Dropped during validation (`dropped.csv`) | 869 | See breakdown below |
| **Kept corpus (`corpus.jsonl`)** | **50** | 1 label per distinct drug; `0` drugs with no eligible label |

Kept labels by application type: **29 NDA** (`20191218`–`20261216`), **10 BLA** (`20220701`–`20261123`), **11 ANDA** (`20211207`–`20261203`).

## 3. Drop Reasons (`dropped.csv`, 869 rows)

| Reason | Count | Meaning |
|---|---:|---|
| `duplicate_not_pinned_set_id` | 371 | Lost to a pinned `set_id` for the same drug |
| `duplicate_non_preferred_application` | 253 | Lost to an NDA/BLA label (non-NDA/BLA applicant) |
| `duplicate_repackager` | 148 | Lost to a non-repackager label |
| `duplicate_older_effective_date` | 49 | Lost to a newer `effective_time` |
| `duplicate_not_preferred_brand` | 24 | Lost to a configured preferred brand |
| `duplicate_tie_break_id` | 6 | Tied on all rules above; broken by ascending label `id` |
| `missing_glycemic_control` | 9 | `indications_and_usage` lacked `"glycemic control"` (6 `LIRAGLUTIDE`/Saxenda, 1 `METFORMIN`, 1 `SEMAGLUTIDE`/Wegovy, 1 `TIRZEPATIDE`/Zepbound) |
| `missing_indications_and_usage` | 9 | `indications_and_usage` absent (`METFORMIN + SITAGLIPTIN`: 3, `METFORMIN`: 2, `DAPAGLIFLOZIN`: 1, `GLIPIZIDE + METFORMIN`: 1, `NATEGLINIDE`: 1, `SITAGLIPTIN`: 1) |

## 4. Missing Sections Among the 50 Kept Labels

All 20 configured sections in [configs/data.yaml](../configs/data.yaml) (expanded after auditing unextracted raw fields on the 50 kept labels):

| Section | Missing (of 50) | Notes |
|---|---:|---|
| `boxed_warning` | 28 | Expected for drugs without an FDA boxed warning |
| `indications_and_usage` | 0 | Required for eligibility |
| `dosage_and_administration` | 0 | Present on all 50 |
| `contraindications` | 0 | Present on all 50 |
| `warnings_and_cautions` | 4 | Missing on `ACARBOSE`, `GLIPIZIDE + METFORMIN`, `GLYBURIDE`, `MIGLITOL` |
| `warnings` | 49 | Present only on `GLYBURIDE` |
| `precautions` | 46 | Present on all 4 older-format labels missing `warnings_and_cautions` |
| `general_precautions` | 48 | Present on `GLYBURIDE`, `MIGLITOL` |
| `adverse_reactions` | 0 | Present on all 50 |
| `drug_interactions` | 0 | Present on all 50 |
| `overdosage` | 0 | Present on all 50 |
| `use_in_specific_populations` | 4 | Missing on `ACARBOSE`, `GLIPIZIDE + METFORMIN`, `GLYBURIDE`, `MIGLITOL` |
| `pregnancy` | 2 | Missing on `GLIPIZIDE + METFORMIN`, `GLYBURIDE + METFORMIN` |
| `nursing_mothers` | 46 | Present on older-format labels (4/50) |
| `pediatric_use` | 2 | Missing on `GLIPIZIDE + METFORMIN`, `GLYBURIDE + METFORMIN` |
| `geriatric_use` | 2 | Missing on `GLIPIZIDE + METFORMIN`, `GLYBURIDE + METFORMIN` |
| `labor_and_delivery` | 49 | Holds Lactation Risk Summary on `BEXAGLIFLOZIN` |
| `teratogenic_effects` | 48 | Present on `GLYBURIDE`, `MIGLITOL` |
| `nonteratogenic_effects` | 49 | Holds neonatal hypoglycemia warning on `GLYBURIDE` |
| `risks` | 49 | Holds pregnancy Risk Summary on `METFORMIN + SAXAGLIPTIN` |

Every one of the 50 kept labels now has at least one of `warnings_and_cautions`, `warnings`, or `precautions` (`0` missing all three). Section text is stored verbatim as `list[str]`; missing sections stay `[]`.

## 5. How a Label Is Chosen

1. **Drug grouping:** Active ingredients are taken from `openfda.substance_name`, uppercased, stripped of configured salt/hydrate suffixes (20 suffixes in `configs/data.yaml`), ignoring order and excluding `WATER` (diluent on bundled insulin labels).
2. **Eligibility:** `indications_and_usage` must exist and contain `"glycemic control"` (case-insensitive).
3. **Ranking among eligible labels:**
   1. Pinned `set_id` (if configured for the drug)
   2. Preferred brand (if configured, excluding `exclude_terms`)
   3. Preferred application prefix (`NDA` or `BLA`, matching prefix + digit)
   4. Non-repackager manufacturer (33 configured entries covering 28 entities plus punctuation/typo variants, matched case- and punctuation-insensitively)
   5. Latest `effective_time`
   6. Ascending label `id` (deterministic tie-break)

**Configured preferred brands:**

| Drug | Preferred brand | Excluded term | Result |
|---|---|---|---|
| `INSULIN ASPART` | `NovoLog` | `Mix` | Kept `NOVOLOG` (Novo Nordisk, `BLA020986`, `20230228`) |
| `INSULIN LISPRO` | `Humalog` | `Mix` | Kept `Humalog` (Eli Lilly, `BLA205747; BLA020563`, `20260616`) |
| `METFORMIN` | `Glucophage` | — | Not found (`0` labels in `labels.jsonl`) |

**Configured `set_id` pins (all 3 found):**

| Drug | `set_id` | Kept label | App | Date |
|---|---|---|---|---|
| `SITAGLIPTIN` | `f85a48d0-0407-4c50-b0fa-7673a160bf01` | `JANUVIA` (Merck Sharp & Dohme LLC) | `NDA021995` | `20241114` |
| `METFORMIN + SITAGLIPTIN` | `d19c7ed0-ad5c-426e-b2df-722508f97d67` | `JANUMET` (Merck Sharp & Dohme LLC) | `NDA022044` | `20260811` |
| `METFORMIN` | `583dac53-65e7-4710-912a-ecd89d07ad03` | `Metformin Hydrochloride` IR (Westminster Pharmaceuticals, LLC) | `ANDA205096` | `20261203` |

## 6. Known Limits

- **Repackager-only drugs (2):** No non-repackager eligible label existed in openFDA for `INSULIN DETEMIR` (`Levemir`, `BLA021536`, `20241009`) or `SEMAGLUTIDE` (`Ozempic`, `NDA209637`, `20260730`). Both were kept from `A-S Medication Solutions`.
- **No `Glucophage` label:** `METFORMIN: Glucophage` returned `0` records anywhere in `labels.jsonl` (eligible or ineligible), so an immediate-release generic (`ANDA205096`, Westminster) was pinned instead.
- **OTC insulins excluded:** U-100 human regular and NPH insulins (e.g., `HUMULIN R`, `NOVOLIN`) are tagged `HUMAN OTC DRUG` on openFDA and are excluded by the prescription-only filter. `INSULIN HUMAN` therefore contains only `Humulin R U-500 KwikPen` (`BLA018780`, `20260701`).
- **Older maker labels chosen over newer repackager copies (14 drugs):** Preferring non-repackagers selects older `effective_time` labels for `BEXAGLIFLOZIN` (`20260623` vs `20260730`), `CANAGLIFLOZIN` (`20260611` vs `20261130`), `DAPAGLIFLOZIN` (`20260603` vs `20260918`), `EMPAGLIFLOZIN` (`20261110` vs `20261201`), `GLYBURIDE + METFORMIN` (`20260707` vs `20260818`), `INSULIN ASPART` (`20230228` vs `20261204`), `INSULIN DEGLUDEC` (`20220701` vs `20240603`), `INSULIN LISPRO` (`20260616` vs `20260918`), `LINAGLIPTIN` (`20250321` vs `20261125`), `METFORMIN` (`20261203` vs `20261217`), `MIGLITOL` (`20211207` vs `20220401`), `NATEGLINIDE` (`20250224` vs `20250415`), `REPAGLINIDE` (`20250915` vs `20251104`), and `SITAGLIPTIN` (`20241114` vs `20261124`). The oldest kept label overall is `PRAMLINTIDE` (`SymlinPen`, `20191218`).
- **`warnings` vs `warnings_and_cautions` vs `precautions`:** Across the 50 kept labels, `0` have both `warnings` and `warnings_and_cautions`, `46` have `warnings_and_cautions` only, `1` (`GLYBURIDE`) has `warnings`, and the 4 older-format labels missing `warnings_and_cautions` (`ACARBOSE`, `GLIPIZIDE + METFORMIN`, `GLYBURIDE`, `MIGLITOL`) all carry `precautions` (`0` missing all three). Similarly, `4` older-format labels lack `use_in_specific_populations` and instead carry `nursing_mothers`/`precautions` subsections. Downstream retrieval should search across these parallel section names.
- **Bundled diluent brand labels:** Both `INSULIN ASPART` (`Insulin Diluting Medium for NovoLog; NOVOLOG`) and `INSULIN LISPRO` (`...; Sterile Diluent`) list diluent products alongside the active insulin in `brand_names`; `WATER` is ignored during drug grouping.
- **No non-diabetic indications:** Weight-management-only GLP-1/GIP labels (`WEGOVY`, `Saxenda`, `Zepbound`) are excluded by the `"glycemic control"` eligibility rule.
- **Standalone `lixisenatide` is absent:** The `lixisenatide` query matches only the fixed-ratio combination `INSULIN GLARGINE + LIXISENATIDE` (`Soliqua 100/33`, `BLA208673`); no standalone `lixisenatide` label exists in the kept corpus (`make validate` reports `['lixisenatide']` as unmatched).
- **One label per active-ingredient set (formulations not covered):** Multiple release forms, devices, or strengths of the same ingredient set collapse to one label. Notable kept formulations:
  - `GLIPIZIDE`: extended-release `Glucotrol XL` (`NDA020329`), not immediate-release glipizide.
  - `METFORMIN`: immediate-release generic (`ANDA205096`, Westminster, pinned), not ER/Glumetza.
  - `METFORMIN + SITAGLIPTIN`: immediate-release `JANUMET` (`NDA022044`, pinned), not `JANUMET XR`.
  - `DAPAGLIFLOZIN + METFORMIN`: extended-release `XIGDUO XR` (`NDA205649`).
  - `EMPAGLIFLOZIN + LINAGLIPTIN + METFORMIN`: extended-release `Trijardy XR` (`NDA212614`).
  - `CANAGLIFLOZIN + METFORMIN`: combined `INVOKAMET; INVOKAMET XR` label (`NDA204353; NDA205879`).
  - `EMPAGLIFLOZIN + METFORMIN`: immediate-release `Synjardy` (`NDA206111`), not `Synjardy XR`.
  - `LINAGLIPTIN + METFORMIN`: immediate-release `Jentadueto` (`NDA201281`), not `Jentadueto XR`.
  - `EXENATIDE`: twice-daily `Byetta` (`NDA021773`), not weekly `Bydureon`.
  - `INSULIN HUMAN`: concentrated `Humulin R U-500 KwikPen` (`BLA018780`), not OTC U-100 regular/NPH.
  - `INSULIN LISPRO`: `Humalog` family including `Sterile Diluent` (`BLA205747; BLA020563`), not `Mix` or `Lyumjev`.
- **General diabetes labels included on purpose:** Eligibility requires `"glycemic control"` rather than `"type 2"` specifically, so insulin labels and other general diabetes labels (which cover both type 1 and type 2 diabetes) are kept intentionally.
