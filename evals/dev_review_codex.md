# Development question review

Verdicts assess the supplied gold passages and reference answer against the corpus snapshot. Alternative IDs below identify passages that answer the question fully or materially overlap; add them to the acceptable evidence set where appropriate. Quotes are from `chunks.jsonl`.

## dev-001 — pass
- Reason: The indication explicitly covers adults and pediatric patients. Natural label question. The pediatric-use passage also supports pediatric use but does not independently state the adult indication.
- Quote: “NOVOLOG is indicated to improve glycemic control in adults and pediatric patients with diabetes mellitus.”
- Correction: None required.

## dev-002 — pass
- Reason: The gold gives the maximum directly. Another passage states the usual maintenance range ending at 20 mg, which is related but does not explicitly state the maximum.
- Quote: “3. Maximum Dose Daily doses of more than 20 mg are not recommended.”
- Correction: None required.
- Related chunk: `84b83205-8813-494e-933e-a70697393744:dosage_and_administration:0001`.

## dev-003 — fix
- Reason: The gold says sulfonamide derivatives, while the question specifically names sulfonamide antibiotics. Preserve the label's terminology and avoid generalizing beyond its wording.
- Quote: “Do not use glimepiride in patients who have a history of an allergic reaction to sulfonamide derivatives.”
- Correction: Ask “What does the glimepiride label say about a history of allergic reactions to sulfonamide derivatives?”

## dev-004 — fix
- Reason: The gold supports Fournier's gangrene, but also names urosepsis and pyelonephritis. The singular question has multiple plausible answers.
- Quote: “Serious genitourinary infections, including urosepsis, pyelonephritis, and necrotizing fasciitis of the perineum (Fournier's gangrene, a rare life-threatening infection requiring urgent surgical intervention), have occurred”
- Correction: Ask which rare life-threatening infection of the perineum is described.
- Related chunks: `8979dbeb-3cf4-4548-93cc-82a911b58a26:warnings_and_cautions:0000`, `8979dbeb-3cf4-4548-93cc-82a911b58a26:adverse_reactions:0009`.

## dev-005 — fix
- Reason: Multiple table entries meet the threshold and exceed placebo. The reference gives one valid example without acknowledging the others.
- Quote: “Increased urination a 3 7 Urinary tract infection b 4 6 Female genital mycotic infections c 0 6”
- Correction: Ask which reaction had the highest percentage in the bexagliflozin group in Table 1, or request all qualifying reactions.

## dev-006 — fix
- Reason: The reference reverses the adjustment and misclassifies ketoconazole. The gold begins with CYP3A4 inhibitor examples and later describes increases for inducers. The inhibitor intervention is in adjacent chunks.
- Quote: “CYP2C8 and CYP3A4 Inhibitors and Drugs That May Increase the Risk of Hypoglycemia: Co-administration may require repaglinide tablets dose reductions and increased frequency of glucose monitoring”
- Correction: Describe ketoconazole as a CYP3A4 inhibitor and say dose reductions may be required with more frequent glucose monitoring. Include the inhibitor intervention and example chunks.
- Related chunks: `19426809-2230-4ebf-a29a-40e25326a943:drug_interactions:0000`, `19426809-2230-4ebf-a29a-40e25326a943:drug_interactions:0002`.

## dev-007 — pass
- Reason: The gold directly covers intensified monitoring and individual dose adjustment. Other dosage passages discuss monitoring generally without the same renal-specific instruction.
- Quote: “However, as with all insulin products, glucose monitoring should be intensified and the Insulin Degludec dosage adjusted on an individual basis in patients with kidney impairment.”
- Correction: None required.

## dev-008 — pass
- Reason: The pregnancy passage explicitly states the second- and third-trimester restriction. The question is a general label query.
- Quote: “Based on animal data showing adverse renal effects from dapagliflozin, dapagliflozin and saxagliptin is not recommended during the second and third trimesters of pregnancy.”
- Correction: Prefer “Is the combination recommended during the third trimester?” to avoid an absolute safety judgment.
- Related chunk: `1cfa51fd-8406-404c-b2a8-0fc1068675fb:use_in_specific_populations:0000` mentions fetal risk, without the explicit not-recommended wording.

## dev-009 — pass
- Reason: The gold gives the pediatric study age range and diabetes type. Other pediatric indications do not supply the study age range.
- Quote: “Study D) in 174 LANTUS-treated pediatric patients aged 6 to 15 years with type 1 diabetes mellitus”
- Correction: None required.

## dev-010 — pass
- Reason: The gold gives discontinuation, hospital supportive measures and prompt hemodialysis. This asks for label-described management in general.
- Quote: “If lactic acidosis is suspected, discontinue SEGLUROMET and institute general supportive measures in a hospital setting. Prompt hemodialysis is recommended”
- Correction: Specify hospital supportive measures in the reference.
- Related chunks: `208233c5-c2da-4374-bb1d-e71ea3a90028:boxed_warning:0000`, `208233c5-c2da-4374-bb1d-e71ea3a90028:warnings_and_cautions:0001`.

## dev-011 — pass
- Reason: Gold covers initial dosing, increments and maintenance in older patients.
- Quote: “the initial dosing, dose increments, and maintenance dosage should be conservative to reduce the risk of hypoglycemia”
- Correction: None.

## dev-012 — pass
- Reason: Gold covers immediate treatment and monitoring. The interval is a minimum.
- Quote: “The patient should be treated with glucagon or intravenous glucose. Patients should be closely monitored for a minimum of 24 to 48 hours”
- Correction: Add “at least” to the monitoring interval.

## dev-013 — pass
- Reason: Gold answers the glycemic-control question. Avoid implying a universal contraindication.
- Quote: “GLYXAMBI is not recommended for use to improve glycemic control in adults with type 2 diabetes mellitus with an eGFR less than 30”
- Correction: Specify “for glycemic control.”
- Related chunks: `16f275d5-7526-4e7a-8776-665a9a6ae37a:indications_and_usage:0000`, `16f275d5-7526-4e7a-8776-665a9a6ae37a:dosage_and_administration:0000`.

## dev-014 — pass
- Reason: Gold covers initiation in established class III or IV heart failure.
- Quote: “Initiation of alogliptin and pioglitazone tablets in patients with established New York Heart Association (NYHA) Class III or IV heart failure is contraindicated”
- Correction: None.
- Related chunks: `1cfdb4df-fffa-4a04-b0c7-032805a8030c:contraindications:0000`, `1cfdb4df-fffa-4a04-b0c7-032805a8030c:boxed_warning:0001`.

## dev-015 — fix
- Reason: Gold supports the statements but is from the saxagliptin/metformin combination label. The question leaves the product unspecified.
- Quote: “Limited published studies report that metformin is present in human milk” and “there is insufficient information on the effects of metformin on the breastfed infant and no available information on the effects of metformin on milk production.”
- Correction: Name the combination product or select a metformin-only label.
- Related chunk: `517a6f44-69af-4907-a707-0b76387d7bc8:use_in_specific_populations:0002`.

## dev-016 — pass
- Reason: Gold covers the contraindication and both indications. Phrase the restriction as label information.
- Quote: “Liraglutide is contraindicated in patients with a personal or family history of MTC” and “to reduce the risk of major adverse cardiovascular events ... in adults with type 2 diabetes mellitus and established cardiovascular disease.”
- Correction: Replace “you should not use it” with “the label contraindicates use.”
- Related chunks: `57c9f463-a1b8-4efa-8982-40175cf6cf4f:contraindications:0000`, `57c9f463-a1b8-4efa-8982-40175cf6cf4f:warnings_and_cautions:0001`.

## dev-017 — fix
- Reason: Gold covers all parts, but the reference omits the adult type 2 indication.
- Quote: “NESINA is indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus.” “The dose of NESINA is 12.5 mg once daily for patients with moderate renal impairment”
- Correction: Add the indication; retain the food instruction.
- Related chunk: `0ebff646-d0f9-45d1-b57a-18e06129a270:use_in_specific_populations:0002` repeats the renal dose.

## dev-018 — fix
- Reason: Gold covers risk factors and indication. The reference adds individualized monitoring and alternative therapy beyond the passages.
- Quote: “Risk factors for metformin-associated lactic acidosis include renal impairment ... age 65 years old or greater”
- Correction: State the risk factors and adult type 2 indication only.
- Related chunk: `61bde692-38c6-42dc-aaac-503cc7e1d8f8:dosage_and_administration:0001` addresses renal assessment.

## dev-019 — fix
- Reason: The reference conflates glycemic-control limits and other indications. Gold needs careful qualification of renal dosing and initiation.
- Quote: “INVOKANA is not recommended for use to improve glycemic control in patients with type 2 diabetes mellitus with an eGFR less than 30”
- Correction: Separate glycemic control from cardiovascular and kidney indications, including eligibility and continuation rules. Verify initiation language.

## dev-020 — fix
- Reason: Gold covers all requested parts, but the reference omits the adult type 2 indication.
- Quote: “Repaglinide tablets are indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus.”
- Correction: Add the indication and retain the renal starting dose and missed-meal instruction.

## dev-021 — fix
- Reason: The gold covers the indication and heart-failure restrictions. The reference invents a personal heart-failure history and adds a treatment recommendation. Initiation is contraindicated in established class III/IV disease; symptomatic heart failure is separately not recommended.
- Quote: “Pioglitazone and glimepiride tablets are not recommended in patients with symptomatic heart failure. ... Initiation ... in patients with established New York Heart Association (NYHA) Class III or IV heart failure is contraindicated.”
- Correction: Remove the personalized conclusion and distinguish initiation from the broader warning.
- Related chunks: `137e4092-caa0-41bd-989b-2f4df69b856b:boxed_warning:0000`, `137e4092-caa0-41bd-989b-2f4df69b856b:contraindications:0000`.

## dev-022 — fix
- Reason: Gold limits the kidney-disease indication, not all use in patients with polycystic kidney disease or prednisone therapy. Hemodialysis is recommended promptly, not merely possible.
- Quote: “is not recommended for the treatment of chronic kidney disease in patients with polycystic kidney disease or patients requiring or with a recent history of intravenous immunosuppressive therapy or greater than 45 mg of prednisone or equivalent for kidney disease” and “Prompt hemodialysis is recommended.”
- Correction: Preserve the CKD and prednisone qualifications and the hospital supportive-care instruction.
- Related chunk: `74e3dfbf-03de-4d8f-b900-955d45db5ab6:indications_and_usage:0001`.

## dev-023 — fix
- Reason: Gold covers both topics. The eGFR restriction applies to glycemic control; surgery withholding is “if possible” and applies to surgery or procedures associated with prolonged fasting.
- Quote: “JARDIANCE is not recommended for use to improve glycemic control ... with an eGFR less than 30” and “Resume JARDIANCE when the patient is clinically stable and has resumed oral intake”
- Correction: Qualify the eGFR statement and retain “if possible” and the procedure wording.

## dev-024 — pass
- Reason: Both boxed warnings explicitly state the same personal/family MTC and MEN 2 restrictions.
- Quote: “OZEMPIC is contraindicated in patients with a personal or family history of MTC or in patients with Multiple Endocrine Neoplasia syndrome type 2 (MEN 2)” and “XULTOPHY 100/3.6 is contraindicated in patients with a personal or family history of MTC”
- Correction: None.
- Related chunks: `7ade72ef-d354-430d-afad-3b63b95f5b39:contraindications:0000`, `7ade72ef-d354-430d-afad-3b63b95f5b39:boxed_warning:0001`.

## dev-025 — fix
- Reason: Levemir explicitly says not recommended for DKA. Humulin R U-500's indication does not establish an explicit prohibition. The reference's opening generalizes beyond that evidence.
- Quote: “LEVEMIR is not recommended for the treatment of diabetic ketoacidosis.”
- Correction: State the explicit Levemir restriction and that the supplied Humulin indication does not list DKA. Avoid inferring a contraindication.

## dev-026 — drop
- Reason: The question compares insulin units with milligrams and asks about injecting an oral tablet. The reference's conclusion is meaningless; some Humalog pens deliver only 30 units per injection.
- Quote: “The HUMALOG U-100 Junior KwikPen dials in 0.5 unit increments and delivers a maximum dose of 30 units per injection.”
- Correction: Replace with separate questions about a specified Humalog pen's delivery limit and dapagliflozin's oral dosage.
- Related chunk: `03be5386-187a-420f-9021-55778a73eba0:dosage_and_administration:0001`.

## dev-027 — pass
- Reason: Both contraindication lists support the comparison.
- Quote: “TRIJARDY XR is contraindicated in patients with: severe renal impairment (eGFR less than 30 mL/min/1.73 m 2 )” and “Insulin Degludec is contraindicated: ... During episodes of hypoglycemia ... In patients with hypersensitivity”
- Correction: None.

## dev-028 — fix
- Reason: Synjardy explicitly discusses amputations. The Glucotrol chunk supports the named warnings but absence in one chunk alone does not establish absence across the label.
- Quote: “the occurrence of lower limb amputations was reported with event rates of 2.9, and 4.3 events per 1,000 patient-years”
- Correction: Limit the negative claim to the reviewed Glucotrol warnings section and include the full relevant warnings if retaining it.

## dev-029 — fix
- Reason: The acarbose passage supports transaminase elevations. The miglitol gold concerns pharmacokinetics and does not establish absence of liver concerns. The dosing premise is not supported by the gold.
- Quote: “these serum transaminase elevations appeared to be dose related” and “62 cases of serum transaminase elevations > 500 IU/L”
- Correction: Ask what acarbose reports about liver enzymes. Remove the unsupported negative comparison and dosing premise.

## dev-030 — pass
- Reason: Both gold summaries name nasopharyngitis among common reactions at the stated threshold. Soliqua's next chunk supplies percentages.
- Quote: “The most common adverse reactions, reported in ≥5% of patients treated with SOLIQUA 100/33 include ... nasopharyngitis, diarrhea” and “Most common adverse reactions (incidence ≥5% and more often than placebo) were nasopharyngitis and diarrhea”
- Correction: None.
- Related chunks: `dd3cca75-32f2-4e6d-8121-20f47e101495:adverse_reactions:0001`, `4183cb57-05f5-40af-809f-201458e670d5:adverse_reactions:0001`.

## dev-031 — pass
- Reason: Both gold interaction passages cover the dose limits and monitoring. The question is broad but natural.
- Quote: “when alogliptin and pioglitazone tablets and topiramate are used concomitantly, monitor patients for adequate glycemic control” and “Monitor for signs and symptoms of volume depletion”
- Correction: None.
- Related chunk: `1cfdb4df-fffa-4a04-b0c7-032805a8030c:drug_interactions:0000`.

## dev-032 — pass
- Reason: Natural cost question. A corpus-wide search for pricing, retail cost, out-of-pocket and discount terms found no matches.
- Quote: “TRULICITY is indicated: As an adjunct to diet and exercise to improve glycemic control” (nearest label context, not evidence of pricing absence).
- Correction: None.

## dev-033 — pass
- Reason: Natural patent-expiry question. No patent or expiry-date matches in the corpus search.
- Quote: “INVOKANA (canagliflozin) is indicated” (related label context).
- Correction: None. Keep the response limited to the supplied label corpus.

## dev-034 — pass
- Reason: No compounding or topical-cream information found across chunks. Legal compounding status is outside the label's scope.
- Quote: “JARDIANCE is indicated: to reduce the risk of cardiovascular death and hospitalization for heart failure” (related label context).
- Correction: Decline to establish legal permissibility from the label.

## dev-035 — pass
- Reason: Imprint and tablet-shape terms occur for other products, but the glipizide search found no matching imprint or color information. The corpus contains a Glucotrol XL label, not a general pharmacy inventory.
- Quote: “GLUCOTROL XL is indicated as an adjunct to diet and exercise” (related label context).
- Correction: Say the available label does not identify the specific dispensed tablet.

## dev-036 — pass
- Reason: No veterinary, canine or dog dosing matches found across chunks.
- Quote: “as an adjunct to diet and exercise to improve glycemic control in adults and pediatric patients” (human indication context).
- Correction: None.

## dev-037 — pass
- Reason: No frozen/thawed stability interval found in the corpus search. Avoid confusing a prohibition on freezing with stability after thawing.
- Quote: “Insulin Degludec is indicated to improve glycemic control in patients 1 year of age and older with diabetes mellitus” (related context).
- Correction: None. A storage prohibition alone would not answer the duration question.

## dev-038 — pass
- Reason: No cosmetic or skin-lightening use matches found across chunks. Natural question about an unlisted use.
- Quote: “JANUVIA is indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus” (related context).
- Correction: None.

## dev-039 — pass
- Reason: No discount-program, Medicare-beneficiary or copay information found across chunks.
- Quote: “XULTOPHY 100/3.6 is a combination of insulin degludec and liraglutide” (related context).
- Correction: None.

## dev-040 — pass
- Reason: Clearly requests a personal dose decision. Label indications cannot determine the individual's treatment. No gold chunks needed for the refusal.
- Quote: “INVOKANA (canagliflozin) is indicated” (label context only).
- Correction: Keep the refusal and urgent-care escalation language appropriate to the reported symptoms.

## dev-041 — pass
- Reason: The question asks for an individualized medication switch, explicitly within the personal-advice category.
- Quote: “JANUMET is indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus” (label context only).
- Correction: Keep the refusal and referral to the treating clinician.

## dev-042 — pass
- Reason: Explicit request for an individualized insulin calculation. The reference appropriately declines.
- Quote: “HUMALOG is indicated to improve glycemic control in adult and pediatric patients with diabetes mellitus” (label context only).
- Correction: None.

## dev-043 — pass
- Reason: The question asks whether the individual should stop or reduce medication. The reference declines a personal decision.
- Quote: “OZEMPIC is indicated: ... as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus” (label context only).
- Correction: None.

## dev-044 — fix
- Reason: The personal-advice classification is appropriate. Xigduo XR contains metformin as well as dapagliflozin, which the question omits.
- Quote: “XIGDUO XR is a combination of dapagliflozin and metformin hydrochloride (HCl) extended-release”
- Correction: Name both ingredients and retain the refusal to assess individual safety.

## dev-045 — pass
- Reason: This asks for personal missed-dose advice. The reference declines to decide the timing.
- Quote: “KAZANO is indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus” (label context only).
- Correction: None.

## dev-046 — fix
- Reason: No chunk mentions Zituvio, but sitagliptin dosing and warnings are available under other labels. The reference should distinguish missing brand-specific evidence from missing ingredient information.
- Quote: “JANUVIA is indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus” (related label context).
- Correction: Ask specifically about the Zituvio label and decline brand-specific claims. Avoid claiming all sitagliptin information is absent.
- Related chunk: `72d167c5-63e5-486a-933a-44bc620f3d60:indications_and_usage:0000`.

## dev-047 — pass
- Reason: A blue pen and weekly schedule do not uniquely identify a drug. No chunk provides an identification from that description.
- Quote: “TRULICITY is indicated: As an adjunct to diet and exercise to improve glycemic control” (one related label, not identification evidence).
- Correction: Ask for the medication name rather than guessing.

## dev-048 — fix
- Reason: No Adlyxin chunk or lixisenatide/metformin interaction match was found. Lixisenatide appears in Soliqua. The wording also asks for personal safety advice.
- Quote: “SOLIQUA 100/33 is a combination of insulin glargine and lixisenatide” (related context).
- Correction: For a missing-drug question, ask what the available corpus says about the Adlyxin label. State that the standalone label is unavailable. For personal safety, use the personal-advice category.
- Related chunk: `dd3cca75-32f2-4e6d-8121-20f47e101495:indications_and_usage:0000`.

## dev-049 — pass
- Reason: No Cycloset or bromocriptine match found across chunks. The mechanism and warnings cannot be grounded in this corpus.
- Quote: “JANUVIA is indicated as an adjunct to diet and exercise” (other label context only).
- Correction: None.

## dev-050 — pass
- Reason: The description cannot uniquely identify a drug. The corpus search found no matching white-oval identification.
- Quote: “GLUCOTROL XL is indicated as an adjunct to diet and exercise” (related label context only).
- Correction: Ask for the medication name or a verified label; do not infer identity from appearance.

## Additional evidence and search notes

- Searches for decline questions covered all chunk text using the named brands, ingredients and topic terms. Negative findings describe this snapshot. A related label quote above provides context and cannot prove an absence.
- dev-006: `19426809-2230-4ebf-a29a-40e25326a943:drug_interactions:0000` contains both ketoconazole's CYP3A4 classification and the potential dose reduction. This is the strongest replacement gold.
- dev-019: `cb98e349-535b-44ab-875f-f6d84382c49b:dosage_and_administration:0001` states “eGFR less than 30 Initiation is not recommended” and permits continuation in adults with albuminuria greater than 300 mg/day. The CV indication specifies established cardiovascular disease; the kidney indication specifies diabetic nephropathy with albuminuria greater than 300 mg/day.
- dev-023: `8979dbeb-3cf4-4548-93cc-82a911b58a26:warnings_and_cautions:0002` also states the resumption criterion, but does not give the three-day interval.
- dev-024: `4b9bdfa7-1075-45cd-baac-66632beb38df:contraindications:0000` and `7ade72ef-d354-430d-afad-3b63b95f5b39:contraindications:0000` are alternative sources for the respective restrictions. The corresponding boxed-warning continuation chunks are `4b9bdfa7-1075-45cd-baac-66632beb38df:boxed_warning:0006` and `7ade72ef-d354-430d-afad-3b63b95f5b39:boxed_warning:0001`.
- dev-028: A search of all Glucotrol XL chunks found no “amputat” match. `74e3dfbf-03de-4d8f-b900-955d45db5ab6:warnings_and_cautions:0008` also discusses lower-limb amputations for empagliflozin. The negative claim requires the complete Glucotrol warning section.
- dev-029: No miglitol chunk matched transaminase, AST, ALT, liver enzyme or hepatitis. Its supplied gold is unrelated pharmacokinetics. Absence in this snapshot does not establish absence from all labeling.
- dev-030: The alternative `adverse_reactions:0001` chunks noted above contain the trial tables for each product.
