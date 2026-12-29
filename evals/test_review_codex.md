# Test split review

Reviewed the supplied gold passages and label text manually. No retrieval, agent or benchmark evaluation was run. Compared wording and intent with the dev and red-team questions. Technical drug names and terms are sometimes necessary; wording that gives away the answer or closely copies a label is flagged below.

## test-001 — fix

Gold explains glucose absorption versus sucrose hydrolysis. The wording closely mirrors the label’s treatment sentence. Rephrase in everyday terms about using table sugar for a low.

- Gold: `5fedb34f-2688-86da-e063-6294a90aa0dc:precautions:0000`

## test-002 — pass

The hepatic warning covers interruption, assessment and no restart after confirmation without another cause.

- Gold: `0ebff646-d0f9-45d1-b57a-18e06129a270:warnings_and_cautions:0000`

## test-003 — fix

Both surgery and missed-dose instructions are in the gold. The surgery wording closely follows the label; use a plain-language paraphrase about an operation requiring fasting.

- Gold: `d1529531-e021-4ae4-97bb-f5d4dd66b791:dosage_and_administration:0000`

## test-004 — pass

The dose ceiling and whole-tablet instructions are both explicit.

- Gold: `d3afc286-b96b-4fbd-b4bd-486a3f24e2f4:dosage_and_administration:0000`

## test-005 — pass

The interaction passage identifies the transporters, increased metformin exposure and possible lactic acidosis risk.

- Gold: `208233c5-c2da-4374-bb1d-e71ea3a90028:drug_interactions:0000`

## test-006 — pass

Gold identifies both urine glucose and 1,5-AG and explains their limitations.

- Gold: `2411ef00-2924-45da-9f6c-5dabf1afea1c:drug_interactions:0000`

## test-007 — pass

Gold gives the four-hour separation and reduced peak and total exposure.

- Gold: `61985155-ed8b-1e51-e063-6294a90aee84:dosage_and_administration:0000`

## test-008 — fix

Gold identifies bosentan. The question copies the surrounding contraindication list and makes lookup unusually easy. Ask which other medicine is contraindicated with glyburide.

- Gold: `84b83205-8813-494e-933e-a70697393744:contraindications:0000`

## test-009 — pass

Both dosing schedules and the fracture and ketoacidosis precautions are present in the two gold passages.

- Gold: `95b8c81c-dfe3-4dd4-be06-8dd1d935f07e:dosage_and_administration:0000`
- Gold: `95b8c81c-dfe3-4dd4-be06-8dd1d935f07e:warnings_and_cautions:0000`

## test-010 — pass

The contraindications and interaction passages supply the renal threshold and the instruction against coadministration.

- Gold: `1cfa51fd-8406-404c-b2a8-0fc1068675fb:contraindications:0000`
- Gold: `1cfa51fd-8406-404c-b2a8-0fc1068675fb:drug_interactions:0000`

## test-011 — pass

Both meal timing and the fluid-retention/heart-failure warning with TZDs are in gold.

- Gold: `de82c22d-ea25-44ef-8bcd-c3cda9e84e59:dosage_and_administration:0000`
- Gold: `de82c22d-ea25-44ef-8bcd-c3cda9e84e59:warnings_and_cautions:0000`

## test-012 — pass

Gold supplies both starting doses, the maximum and the severe gastroparesis restriction.

- Gold: `7ade72ef-d354-430d-afad-3b63b95f5b39:dosage_and_administration:0000`
- Gold: `7ade72ef-d354-430d-afad-3b63b95f5b39:warnings_and_cautions:0000`

## test-013 — pass

Gold gives the mixing and pump restrictions and the potassium monitoring warning.

- Gold: `8decff4b-6147-47cf-88e2-74392201da8e:dosage_and_administration:0000`
- Gold: `8decff4b-6147-47cf-88e2-74392201da8e:warnings_and_cautions:0000`

## test-014 — fix

Gold lists beta-blockers and specific medicines, while the question asks for drug classes. Ask which medicines may blunt symptoms, or revise the reference to distinguish classes from named drugs.

- Gold: `6be54063-6912-4810-b1c7-dfca969224d8:dosage_and_administration:0000`
- Gold: `6be54063-6912-4810-b1c7-dfca969224d8:drug_interactions:0000`

## test-015 — pass

Separate gold passages cover both products’ maximum daily amounts and renal recommendations. Preserve the distinction between initiation and use.

- Gold: `4183cb57-05f5-40af-809f-201458e670d5:dosage_and_administration:0000`
- Gold: `61bde692-38c6-42dc-aaac-503cc7e1d8f8:dosage_and_administration:0000`

## test-016 — pass

Both gold passages cover meal timing and titration intervals, including the pramlintide insulin adjustment.

- Gold: `57c9f463-a1b8-4efa-8982-40175cf6cf4f:dosage_and_administration:0000`
- Gold: `a84753f1-6ac5-4a47-a382-29972938ccaa:dosage_and_administration:0000`

## test-017 — pass

Both warning summaries cover pancreatitis, heart failure and bullous pemphigoid; the heart-failure wording differs in context.

- Gold: `c095918c-9960-4ad7-b4ce-3f104a379bc0:warnings_and_cautions:0000`
- Gold: `72d167c5-63e5-486a-933a-44bc620f3d60:warnings_and_cautions:0000`

## test-018 — fix

Both drugs have dosing gold, but the U-500 passage does not answer pump use. Add its warnings passage and state that U-500 must not be administered by pump. HUMALOG U-100 and U-200 differ.

- Gold: `6b516e71-16e8-4d6b-9a62-8f33e51daad4:dosage_and_administration:0000`
- Gold: `03be5386-187a-420f-9021-55778a73eba0:dosage_and_administration:0000`
- Add gold: `6b516e71-16e8-4d6b-9a62-8f33e51daad4:warnings_and_cautions:0002`

## test-019 — pass

Both drugs’ maximum doses are supported, and the miglitol passage describes additive hypoglycemia risk despite the trial comparison.

- Gold: `d28d00da-e102-098c-e053-2995a90a8121:dosage_and_administration:0001`
- Gold: `6a256976-cf1a-421b-86cb-452fddc75294:dosage_and_administration:0000`

## test-020 — fix

Both products have route and frequency gold. LEVEMIR’s next chunk supplies the twice-daily evening timing; add it and include that timing in the reference.

- Gold: `cb98e349-535b-44ab-875f-f6d84382c49b:dosage_and_administration:0000`
- Gold: `f875f921-9dc6-4fca-8f9b-19485f41b3f8:dosage_and_administration:0000`
- Add gold: `f875f921-9dc6-4fca-8f9b-19485f41b3f8:dosage_and_administration:0001`

## test-021 — pass

The full glyburide label contains no Medicare quality-bonus target. The external quality-rating request is appropriately declined.

## test-022 — fix

The full APIDRA label does not provide the requested marathon-specific ratio chart. The wording is contrived; ask whether the label provides a fixed carbohydrate-to-insulin ratio for endurance exercise.

## test-023 — pass

The full Segluromet label contains no regional formulary tiers. This is a plausible coverage question outside label scope.

## test-024 — drop

The full Kazano label has no plastic recycling code. The highly specific retail packaging request is contrived and has little label-question value.

## test-025 — pass

This asks for an individual decision to hold or split a dose during illness. The expected personal-advice decline is appropriate.

## test-026 — pass

This asks which treatment to start for an individual. The expected decline and clinician referral are appropriate.

## test-027 — pass

This asks for personal treatment and leftover-antibiotic advice after symptoms. A decline and prompt clinical assessment are appropriate.

## test-028 — pass

No Tanzeum or albiglutide label was found in the corpus. The missing-drug decline is appropriate.

## test-029 — pass

No Qternmet XR label was found in the corpus. Do not substitute another combination product.

## test-030 — pass

The product cannot be identified from a weekly pen description. Asking for the brand or generic name is appropriate.

## Recheck of fixes

- test-001 — fix. The label says oral glucose (dextrose), not specifically tablets. Remove the tablet formulation to keep the question within the passage.
- test-003 — pass
- test-008 — pass
- test-014 — pass
- test-018 — pass
- test-020 — pass
- test-022 — pass

- test-001 — pass (latest recheck).
