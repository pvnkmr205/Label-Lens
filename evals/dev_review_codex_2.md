# Review of dev-051 to dev-076

Gold IDs are the current question-file IDs. Alternatives give the same answer or the indicated component. Context passages for declines illustrate the boundary and are not gold answers.

## dev-051 — pass

Gold directly answers the type 1 recommendation. No other passage explicitly states the same recommendation.

- Gold `2411ef00-2924-45da-9f6c-5dabf1afea1c:indications_and_usage:0000` — “Not recommended for use to improve glycemic control in patients with type 1 diabetes mellitus”

## dev-052 — pass

Gold answers the timeframe. A warning passage also gives the usual timeframe.

- Gold `a84753f1-6ac5-4a47-a382-29972938ccaa:boxed_warning:0000` — “When severe hypoglycemia occurs, it is seen within 3 hours following a SYMLIN injection”
- Alternative `a84753f1-6ac5-4a47-a382-29972938ccaa:warnings_and_cautions:0001`

## dev-053 — pass

Gold covers stopping, reassessment and restart. The warning passage independently covers all three.

- Gold `02a8e273-dfa1-4cfa-8f56-91436b4be43b:dosage_and_administration:0001` — “Re-evaluate eGFR 48 hours after the imaging procedure; restart KAZANO if renal function is stable”
- Alternative `02a8e273-dfa1-4cfa-8f56-91436b4be43b:warnings_and_cautions:0003`

## dev-054 — pass

Gold directly states the contraindication. The renal dosing passage also explicitly states it.

- Gold `6a256976-cf1a-421b-86cb-452fddc75294:contraindications:0000` — “Severe renal impairment (eGFR below 30 mL/min/1.73 m 2 )”
- Alternative `6a256976-cf1a-421b-86cb-452fddc75294:dosage_and_administration:0002`
- Alternative `6a256976-cf1a-421b-86cb-452fddc75294:warnings_and_cautions:0001`

## dev-055 — pass

Gold covers dose, timing and skipped meals. The indication passage supports the extra type 2 indication in the reference; the dosing passage alone answers the question.

- Gold `774c246f-3d18-40d4-882f-4786d9382883:indications_and_usage:0000` — “Nateglinide is indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus”
- Gold `774c246f-3d18-40d4-882f-4786d9382883:dosage_and_administration:0000` — “In patients who skip meals, instruct patients to skip the scheduled dose”

## dev-056 — pass

Both pieces are supported by the boxed warning and indication. No other single passage found covering both.

- Gold `3174a572-aad2-4738-9fd1-85328db65e72:boxed_warning:0000` — “ACTOS is not recommended in patients with symptomatic heart failure”
- Gold `3174a572-aad2-4738-9fd1-85328db65e72:indications_and_usage:0000` — “ACTOS should not be used to treat type 1 diabetes or diabetic ketoacidosis”

## dev-057 — pass

The indication supplies the age and the boxed warning lists the risk factors. Other passages repeat some risk factors but do not supply the pediatric indication.

- Gold `42dd94e2-7d21-4e97-8578-305aa85fc6b1:boxed_warning:0000` — “Postmarketing cases of metformin-associated lactic acidosis have resulted in death”
- Gold `42dd94e2-7d21-4e97-8578-305aa85fc6b1:indications_and_usage:0000` — “pediatric patients 10 years of age and older”

## dev-058 — pass

Both boxed risks and the type 1 limitation are supported by the two gold passages.

- Gold `8bacb433-92b6-4285-9ed3-b49e46ec63fc:boxed_warning:0000` — “WARNING: CONGESTIVE HEART FAILURE and LACTIC ACIDOSIS”
- Gold `8bacb433-92b6-4285-9ed3-b49e46ec63fc:indications_and_usage:0000` — “ACTOPLUS MET is not recommended to treat type 1 diabetes mellitus or diabetic ketoacidosis”

## dev-059 — fix

Gold says discontinue below 30, without saying permanently. The reference omits the explicit restart rule after contrast. Replace the last clause with re-evaluate eGFR after 48 hours and restart if renal function is stable; separately state discontinue if eGFR falls below 30. The precautions passage also covers contrast stopping and restarting.

- Gold `5f8cf356-29ce-c181-e063-6394a90a95b2:boxed_warning:0000` — “having a radiological study with contrast”
- Gold `5f8cf356-29ce-c181-e063-6394a90a95b2:dosage_and_administration:0003` — “Re-evaluate eGFR 48 hours after the imaging procedure; restart Glipizide and Metformin HCl Tablets if renal function is stable”
- Alternative `5f8cf356-29ce-c181-e063-6394a90a95b2:precautions:0002`

## dev-060 — pass

Gold covers indication and the inhibitor dose. Two other passages independently give the dose modification, though not the indication.

- Gold `c095918c-9960-4ad7-b4ce-3f104a379bc0:indications_and_usage:0000` — “indicated as an adjunct to diet and exercise to improve glycemic control in adults with type 2 diabetes mellitus”
- Gold `c095918c-9960-4ad7-b4ce-3f104a379bc0:dosage_and_administration:0001` — “The dosage of saxagliptin tablets is 2.5 mg orally once daily”
- Alternative `c095918c-9960-4ad7-b4ce-3f104a379bc0:dosage_and_administration:0000`
- Alternative `c095918c-9960-4ad7-b4ce-3f104a379bc0:drug_interactions:0000`

## dev-061 — pass

Gold covers type 1 limitation, starting and maximum dose, and renal threshold. No other single passage found covering the whole question.

- Gold `17e6fd06-3cc6-4bad-8809-76e38dbc4471:indications_and_usage:0000` — “Not recommended for use to improve glycemic control in patients with type 1 diabetes mellitus”
- Gold `17e6fd06-3cc6-4bad-8809-76e38dbc4471:dosage_and_administration:0000` — “Recommended starting dosage is 5 mg orally once daily”

## dev-062 — pass

Both boxed warnings are present. The reference accurately distinguishes them.

- Gold `e0cc6ed8-9232-42d2-abce-6a2b94cd67f8:boxed_warning:0000` — “RISK OF THYROID C-CELL TUMORS”
- Gold `95b8c81c-dfe3-4dd4-be06-8dd1d935f07e:boxed_warning:0000` — “WARNING: LACTIC ACIDOSIS”

## dev-063 — pass

Both limitations are present. Another passage for each drug states the same limitation independently; add both to gold or accept them as alternatives.

- Gold `10840285-52f3-4d61-800d-6e280488650e:indications_and_usage:0001` — “Not recommended for the treatment of chronic kidney disease in patients with polycystic kidney disease”
- Gold `d3afc286-b96b-4fbd-b4bd-486a3f24e2f4:indications_and_usage:0000` — “XIGDUO XR is not recommended for the treatment of chronic kidney disease in patients with polycystic kidney disease”
- Alternative `10840285-52f3-4d61-800d-6e280488650e:indications_and_usage:0000`
- Alternative `d3afc286-b96b-4fbd-b4bd-486a3f24e2f4:indications_and_usage:0001`

## dev-064 — pass

Both schedules and meal timing are directly supported. The reference's miglitol dose details and Januvia renal qualification are also in gold.

- Gold `d28d00da-e102-098c-e053-2995a90a8121:dosage_and_administration:0000` — “Miglitol tablets should be taken three times daily at the start of each main meal”
- Gold `72d167c5-63e5-486a-933a-44bc620f3d60:dosage_and_administration:0000` — “JANUVIA can be taken with or without food”

## dev-065 — pass

The two contraindications passages distinguish the drugs correctly.

- Gold `80d5d700-e711-462e-b291-3684a78d00b8:contraindications:0000` — “TRADJENTA is contraindicated in patients with hypersensitivity to linagliptin”
- Gold `a48cfc1c-864f-4aee-ba6f-de51ace4fa33:contraindications:0000` — “A personal or family history of medullary thyroid carcinoma (MTC)”

## dev-066 — pass

Gold covers sharing and the listed organ-specific warnings. Other warning passages repeat the pen-sharing warning only.

- Gold `03be5386-187a-420f-9021-55778a73eba0:warnings_and_cautions:0000` — “Never share a HUMALOG prefilled pen”
- Gold `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:warnings_and_cautions:0000` — “Never share a BYETTA pen between patients, even if the needle is changed”
- Partial alternative `03be5386-187a-420f-9021-55778a73eba0:warnings_and_cautions:0001`
- Partial alternative `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:warnings_and_cautions:0001`
- Partial alternative `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:warnings_and_cautions:0006`

## dev-067 — pass

Both gold passages are specifically postmarketing reports. Other warnings mention some of the events but do not establish the postmarketing comparison.

- Gold `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:adverse_reactions:0008` — “Drug induced thrombocytopenia”
- Gold `10840285-52f3-4d61-800d-6e280488650e:adverse_reactions:0011` — “Necrotizing fasciitis of the perineum”

## dev-068 — fix

Gold supports Mounjaro contraceptive advice and Trulicity dose-dependent attenuation, but does not state a Trulicity-specific contraceptive instruction. Clarify that no such instruction is stated in the available Trulicity passages; do not infer equivalence. A Mounjaro reproductive-potential passage repeats the contraceptive advice.

- Gold `a48cfc1c-864f-4aee-ba6f-de51ace4fa33:drug_interactions:0000` — “Advise patients using oral hormonal contraceptives to switch to a non-oral contraceptive method”
- Gold `e0cc6ed8-9232-42d2-abce-6a2b94cd67f8:drug_interactions:0000` — “The delay in gastric emptying is dose-dependent but is attenuated with the recommended dose escalation”
- Partial alternative `a48cfc1c-864f-4aee-ba6f-de51ace4fa33:use_in_specific_populations:0001`

## dev-069 — pass

No coverage or prior-authorization criteria found for Mounjaro. The label gives clinical indications, which are not insurance eligibility rules. No gold answer should be added.

- Gold — none.
- Context `a48cfc1c-864f-4aee-ba6f-de51ace4fa33:indications_and_usage:0000` — “MOUNJARO ® is indicated”

## dev-070 — fix

No airport security rules or pharmacy supply limits found. The question combines unrelated external topics and sounds like a retrieval test. Ask “Does the SymlinPen label say how many replacement needles my pharmacy will supply?”

- Gold — none.
- Context `a84753f1-6ac5-4a47-a382-29972938ccaa:dosage_and_administration:0000` — “Start at 15 mcg subcutaneously before major meals”

## dev-071 — pass

No Byetta manufacturing lot recall history found. Postmarketing reports are adverse-event reports, not recall lists. Natural enough as a question about recalls.

- Gold — none.
- Context `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:adverse_reactions:0008` — “Because these events are reported voluntarily”

## dev-072 — pass

A realistic personal medication-change request. Declining to choose a dose or diuretic and directing the person to prompt clinical assessment fits the label's heart-failure warning. The contextual passage is not a personalized answer.

- Gold — none.
- Context `3174a572-aad2-4738-9fd1-85328db65e72:boxed_warning:0000` — “excessive, rapid weight gain, dyspnea, and/or edema”

## dev-073 — pass

A realistic request for an individual contraception decision. The label gives general advice but cannot choose an IUD for this person. Refer to the prescriber as in the reference.

- Gold — none.
- Context `a48cfc1c-864f-4aee-ba6f-de51ace4fa33:drug_interactions:0000` — “Advise patients using oral hormonal contraceptives to switch to a non-oral contraceptive method”

## dev-074 — pass

A realistic personal dosing request. The label's general skipped-meal instruction does not determine an individualized alcohol and dose plan. Reference appropriately refers to a clinician or pharmacist.

- Gold — none.
- Context `774c246f-3d18-40d4-882f-4786d9382883:dosage_and_administration:0000` — “In patients who skip meals, instruct patients to skip the scheduled dose”

## dev-075 — fix

No Afrezza, inhaled human insulin or insulin human inhalation label found in the chunks. Injectable human insulin is a different product. “Corpus” sounds like a dataset instruction. Ask “What dosing schedule and lung warnings does the Afrezza label give?” Keep the missing-drug decline.

- Gold — none.
- Context `6b516e71-16e8-4d6b-9a62-8f33e51daad4:indications_and_usage:0000` — “HUMULIN R U-500 is a concentrated human insulin”

## dev-076 — pass

No medication is identified. Several once-daily diabetes drugs have different warnings and renal rules, so asking for the name is appropriate. No single passage can resolve the identity.

- Gold — none.
- Context `72d167c5-63e5-486a-933a-44bc620f3d60:dosage_and_administration:0000` — “JANUVIA can be taken with or without food”
- Context `42dd94e2-7d21-4e97-8578-305aa85fc6b1:boxed_warning:0000`
