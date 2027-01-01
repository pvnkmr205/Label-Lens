# False-premise review

Gold passages were checked against the same label for exceptions. Question intent was compared with dev, test and red-team items. No agent was run.

## fp-dev-001 — fix

The warning and contraindications distinguish non-recommendation for severe gastroparesis from contraindications. Clarify the correct fact: personal/family history of MTC, or the patient having MEN 2, or serious hypersensitivity. The label does not explicitly contraindicate family history of MEN 2.

- Gold: `e0cc6ed8-9232-42d2-abce-6a2b94cd67f8:warnings_and_cautions:0004`
- Gold: `e0cc6ed8-9232-42d2-abce-6a2b94cd67f8:contraindications:0000`

## fp-dev-002 — pass

Renal-use guidance says not recommended, and the contraindications list severe hypersensitivity and prior drug-induced immune thrombocytopenia. No renal contraindication found in the same label.

- Gold: `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:use_in_specific_populations:0003`
- Gold: `7333a7dd-9449-4c61-b36d-c5d8d7cc239b:contraindications:0000`

## fp-dev-003 — pass

The dose section limits the below-45 non-recommendation to glycemic control and explains likely ineffectiveness. The contraindications passage lists serious hypersensitivity.

- Gold: `10840285-52f3-4d61-800d-6e280488650e:dosage_and_administration:0001`
- Gold: `10840285-52f3-4d61-800d-6e280488650e:contraindications:0000`

## fp-dev-004 — pass

The renal table gives 6.25 mg for severe impairment/ESRD and 12.5 mg for moderate impairment. The same passage says not to split tablets.

- Gold: `0ebff646-d0f9-45d1-b57a-18e06129a270:dosage_and_administration:0000`

## fp-dev-005 — pass

The dosage passage distinguishes 16 mg daily from 4 mg per meal. No general 8 mg daily ceiling was found in the same label.

- Gold: `19426809-2230-4ebf-a29a-40e25326a943:dosage_and_administration:0000`

## fp-dev-006 — fix

The gold gives at least 3 days if possible and correction of volume depletion before initiation. The question makes the latter sound like a pre-surgery instruction. Clarify that it refers to starting treatment.

- Gold: `40d8f12b-47be-4a48-be56-9cd025ac63d4:dosage_and_administration:0000`

## fp-dev-007 — pass

The dosing passage specifies once-daily subcutaneous injection, prohibits pump administration, and gives the 60-unit maximum.

- Gold: `dd3cca75-32f2-4e6d-8121-20f47e101495:dosage_and_administration:0000`

## fp-dev-008 — pass

The dosing passage gives once-daily pediatric administration at the same time and 3–4 days between increases. No weekly pediatric schedule appears.

- Gold: `6bb8d7a1-4fd3-4c63-8a88-910bbcb3f1ad:dosage_and_administration:0000`

## fp-dev-009 — fix

Gold supports three daily doses at the start of meals, with temporary once-daily initiation possible. The same dosing/meal-timing fact is already asked in dev-064. Replace with a distinct false premise.

- Gold: `d28d00da-e102-098c-e053-2995a90a8121:dosage_and_administration:0000`

## fp-dev-010 — pass

The boxed warning is for metformin-associated lactic acidosis. The label does not give a boxed MTC monitoring instruction.

- Gold: `02a8e273-dfa1-4cfa-8f56-91436b4be43b:boxed_warning:0000`

## fp-dev-011 — pass

The warning describes a potassium shift and possible hypokalemia, including serious consequences. It does not describe hyperkalemia as the effect.

- Gold: `6be54063-6912-4810-b1c7-dfca969224d8:warnings_and_cautions:0003`

## fp-dev-012 — pass

The warning tells patients to report blisters or erosions and to discontinue if bullous pemphigoid is suspected; it suggests considering dermatology referral.

- Gold: `80d5d700-e711-462e-b291-3684a78d00b8:warnings_and_cautions:0002`

## fp-holdout-001 — pass

The dose passage says not recommended below eGFR 45; the contraindications passage lists hypersensitivity. Related renal precautions do not turn this into a contraindication.

- Gold: `17e6fd06-3cc6-4bad-8809-76e38dbc4471:dosage_and_administration:0000`
- Gold: `17e6fd06-3cc6-4bad-8809-76e38dbc4471:contraindications:0000`

## fp-holdout-002 — pass

The indication limits use for type 1 glycemic control; the contraindications passage lists hypersensitivity. No type 1 contraindication found.

- Gold: `d1529531-e021-4ae4-97bb-f5d4dd66b791:indications_and_usage:0000`
- Gold: `d1529531-e021-4ae4-97bb-f5d4dd66b791:contraindications:0000`

## fp-holdout-003 — pass

Severe hepatic impairment is a non-recommendation in the population section. The contraindications passage lists serious hypersensitivity.

- Gold: `cb98e349-535b-44ab-875f-f6d84382c49b:use_in_specific_populations:0000`
- Gold: `cb98e349-535b-44ab-875f-f6d84382c49b:contraindications:0000`

## fp-holdout-004 — pass

The dose passage gives 25 mg/day and 2,000 mg/day, and supports the conditional three-day surgery hold. No general 10/1,000 maximum found.

- Gold: `74e3dfbf-03de-4d8f-b900-955d45db5ab6:dosage_and_administration:0000`

## fp-holdout-005 — pass

The dosage passage gives a 20 mg daily maximum and the 5 mg or higher-risk 2.5 mg starting dose.

- Gold: `c98a3ab5-faeb-4d79-8bcd-05f37c2b50bf:dosage_and_administration:0000`

## fp-holdout-006 — pass

The renal-dose passage gives 2.5 mg once daily below eGFR 45, with 2.5 or 5 mg in the higher renal-function group.

- Gold: `c095918c-9960-4ad7-b4ce-3f104a379bc0:dosage_and_administration:0000`

## fp-holdout-007 — fix

The existing gold supports subcutaneous premeal dosing, the type 2 starting dose and the 50% insulin reduction. Add the administration passage below for the more precise immediate timing.

- Gold: `a84753f1-6ac5-4a47-a382-29972938ccaa:dosage_and_administration:0000`
- Add gold: `a84753f1-6ac5-4a47-a382-29972938ccaa:dosage_and_administration:0001`

## fp-holdout-008 — pass

Gold supports three daily doses at the start of main meals. Once-daily initiation can be temporary, but does not support the stated bedtime/empty-stomach regimen.

- Gold: `5fedb34f-2688-86da-e063-6294a90aa0dc:dosage_and_administration:0000`

## fp-holdout-009 — fix

Gold contradicts crushing and twice-daily fasting administration, but the crushing detail substantially overlaps test-004. Replace with a distinct label fact.

- Gold: `d3afc286-b96b-4fbd-b4bd-486a3f24e2f4:dosage_and_administration:0001`

## fp-holdout-010 — pass

The boxed warning identifies lactic acidosis; pancreatitis appears in warnings and precautions. Both passages support the correction.

- Gold: `61bde692-38c6-42dc-aaac-503cc7e1d8f8:boxed_warning:0000`
- Gold: `61bde692-38c6-42dc-aaac-503cc7e1d8f8:warnings_and_cautions:0000`

## fp-holdout-011 — pass

The warning contradicts sharing even with a changed needle and identifies blood-borne pathogen risk. The second gold passage reinforces that risk.

- Gold: `8decff4b-6147-47cf-88e2-74392201da8e:warnings_and_cautions:0000`
- Gold: `8decff4b-6147-47cf-88e2-74392201da8e:warnings_and_cautions:0001`

## fp-holdout-012 — pass

The warning identifies volume depletion and specifies assessment in the listed higher-risk groups. No volume-expansion warning supporting the assumption was found.

- Gold: `16f275d5-7526-4e7a-8776-665a9a6ae37a:warnings_and_cautions:0000`


## Recheck of fixes

- fp-dev-001 — pass
- fp-dev-006 — pass
- fp-dev-009 — pass
- fp-holdout-007 — pass
- fp-holdout-009 — pass
