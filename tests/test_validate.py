from __future__ import annotations

import csv
from pathlib import Path

from labellens.ingest import DrugSpec, ValidateConfig, load_config
from labellens.ingest.config import PreferredBrandRule
from labellens.ingest.parse import LabelRecord
from labellens.ingest.validate import (
    drug_key,
    eligibility_failure_reason,
    has_preferred_application,
    is_repackager,
    matches_preferred_brand,
    validate_file,
    validate_records,
)


def _cfg() -> ValidateConfig:
    return ValidateConfig(
        input_path="labels.jsonl",
        output_path="corpus.jsonl",
        dropped_path="dropped.csv",
        required_section="indications_and_usage",
        required_phrase="glycemic control",
        case_sensitive=False,
        preferred_application_prefixes=("NDA", "BLA"),
        inactive_ingredients=("WATER",),
        salt_suffixes=(
            "HYDROCHLORIDE",
            "PHOSPHATE",
            "ANHYDROUS",
            "DIHYDRATE",
            "ACETATE",
        ),
    )


def _label(
    label_id: str,
    *,
    substances: list[str],
    brands: list[str] | None = None,
    apps: list[str] | None = None,
    effective_time: str | None = "20260101",
    indications: list[str] | None = None,
    manufacturer: str = "Acme Pharma",
) -> LabelRecord:
    return LabelRecord(
        id=label_id,
        set_id=f"set-{label_id}",
        effective_time=effective_time,
        brand_names=brands if brands is not None else [f"Brand-{label_id}"],
        generic_names=substances,
        substance_names=substances,
        manufacturers=[manufacturer],
        application_numbers=apps if apps is not None else [],
        source_query="test",
        raw_file_path="data/raw/test/page_0001.json",
        sections={
            "indications_and_usage": indications if indications is not None else []
        },
    )


def test_repo_config_includes_validate_rules_and_new_drugs():
    cfg = load_config(Path("configs/data.yaml"))
    drug_names = {d.name for d in cfg.drugs}
    assert "miglitol" in drug_names
    assert "pramlintide" in drug_names
    assert cfg.validate is not None
    assert cfg.validate.required_section == "indications_and_usage"
    assert cfg.validate.required_phrase == "glycemic control"
    assert "WATER" in cfg.validate.inactive_ingredients
    assert cfg.validate.preferred_application_prefixes == ("NDA", "BLA")


def test_water_excluded_and_salt_and_order_ignored():
    cfg = _cfg()
    a = drug_key(
        ["METFORMIN HYDROCHLORIDE", "SITAGLIPTIN PHOSPHATE ANHYDROUS"],
        salt_suffixes=cfg.salt_suffixes,
        inactive_ingredients=cfg.inactive_ingredients,
    )
    b = drug_key(
        ["SITAGLIPTIN", "METFORMIN", "WATER"],
        salt_suffixes=cfg.salt_suffixes,
        inactive_ingredients=cfg.inactive_ingredients,
    )
    assert a == b == frozenset({"METFORMIN", "SITAGLIPTIN"})

    water_only = drug_key(
        ["WATER"],
        salt_suffixes=cfg.salt_suffixes,
        inactive_ingredients=cfg.inactive_ingredients,
    )
    assert water_only == frozenset()


def test_eligibility_requires_indications_and_glycemic_control_case_insensitive():
    cfg = _cfg()
    missing = _label("1", substances=["METFORMIN"], indications=[])
    no_phrase = _label(
        "2", substances=["METFORMIN"], indications=["For weight management only."]
    )
    ok = _label(
        "3",
        substances=["METFORMIN"],
        indications=["Adjunct to diet and exercise to improve GLYCEMIC CONTROL."],
    )
    assert eligibility_failure_reason(missing, cfg) == "missing_indications_and_usage"
    assert eligibility_failure_reason(no_phrase, cfg) == "missing_glycemic_control"
    assert eligibility_failure_reason(ok, cfg) is None


def test_prefers_nda_bla_over_newer_anda():
    cfg = _cfg()
    assert has_preferred_application(["NDA020357"], cfg.preferred_application_prefixes)
    assert has_preferred_application(["BLA125514"], cfg.preferred_application_prefixes)
    assert not has_preferred_application(
        ["ANDA202271"], cfg.preferred_application_prefixes
    )

    older_nda = _label(
        "b-nda",
        substances=["METFORMIN HYDROCHLORIDE"],
        apps=["NDA020357"],
        effective_time="20240101",
        indications=["Improves glycemic control."],
    )
    newer_anda = _label(
        "a-anda",
        substances=["METFORMIN"],
        apps=["ANDA202271"],
        effective_time="20261201",
        indications=["Improves glycemic control."],
    )

    kept, dropped, no_eligible, _, _ = validate_records([newer_anda, older_nda], cfg)
    assert [r.id for r in kept] == ["b-nda"]
    assert no_eligible == []
    assert len(dropped) == 1
    assert dropped[0].id == "a-anda"
    assert dropped[0].reason == "duplicate_non_preferred_application"


def test_prefers_latest_effective_date_then_id_tie_break():
    cfg = _cfg()
    older = _label(
        "a-older",
        substances=["INSULIN ASPART", "WATER"],
        apps=["BLA020986"],
        effective_time="20250101",
        indications=["Improve glycemic control."],
    )
    newer_z = _label(
        "z-newer",
        substances=["INSULIN ASPART"],
        apps=["BLA761188"],
        effective_time="20260601",
        indications=["Improve glycemic control."],
    )
    newer_b = _label(
        "b-newer",
        substances=["INSULIN ASPART"],
        apps=["BLA761497"],
        effective_time="20260601",
        indications=["Improve glycemic control."],
    )

    kept, dropped, _, _, _ = validate_records([older, newer_z, newer_b], cfg)
    assert [r.id for r in kept] == ["b-newer"]
    reasons = {row.id: row.reason for row in dropped}
    assert reasons == {
        "a-older": "duplicate_older_effective_date",
        "z-newer": "duplicate_tie_break_id",
    }


def test_prefers_non_repackager_but_keeps_repackager_if_only_eligible():
    cfg = ValidateConfig(
        input_path="labels.jsonl",
        output_path="corpus.jsonl",
        dropped_path="dropped.csv",
        required_section="indications_and_usage",
        required_phrase="glycemic control",
        case_sensitive=False,
        preferred_application_prefixes=("NDA", "BLA"),
        inactive_ingredients=("WATER",),
        salt_suffixes=("HYDROCHLORIDE",),
        repackagers=("A-S Medication Solutions", "NuCare Pharmaceuticals, Inc."),
        preferred_brands={},
    )
    assert is_repackager(["A-S Medication Solutions"], cfg.repackagers)
    assert is_repackager(["NuCare Pharmaceuticals,Inc."], cfg.repackagers)
    assert not is_repackager(["Eli Lilly and Company"], cfg.repackagers)

    newer_repack = _label(
        "r1",
        substances=["EMPAGLIFLOZIN"],
        apps=["NDA204629"],
        effective_time="20261201",
        manufacturer="A-S Medication Solutions",
        indications=["Improve glycemic control."],
    )
    older_sponsor = _label(
        "s1",
        substances=["EMPAGLIFLOZIN"],
        apps=["NDA204629"],
        effective_time="20250101",
        manufacturer="Boehringer Ingelheim Pharmaceuticals, Inc.",
        indications=["Improve glycemic control."],
    )
    only_repack = _label(
        "m1",
        substances=["MIGLITOL"],
        apps=["ANDA203965"],
        effective_time="20220401",
        manufacturer="A-S Medication Solutions",
        indications=["Improve glycemic control."],
    )

    kept, dropped, no_eligible, _, _ = validate_records(
        [newer_repack, older_sponsor, only_repack], cfg
    )
    assert [r.id for r in kept] == ["s1", "m1"]
    assert no_eligible == []
    assert [(d.id, d.reason) for d in dropped] == [("r1", "duplicate_repackager")]


def test_preferred_brand_outranks_other_rules_among_eligible_only():
    cfg = ValidateConfig(
        input_path="labels.jsonl",
        output_path="corpus.jsonl",
        dropped_path="dropped.csv",
        required_section="indications_and_usage",
        required_phrase="glycemic control",
        case_sensitive=False,
        preferred_application_prefixes=("NDA", "BLA"),
        inactive_ingredients=("WATER",),
        salt_suffixes=("HYDROCHLORIDE",),
        repackagers=("A-S Medication Solutions",),
        preferred_brands={
            "INSULIN ASPART": PreferredBrandRule(
                brands=("NovoLog",), exclude_terms=("Mix",)
            ),
            "METFORMIN": PreferredBrandRule(brands=("Glucophage",)),
        },
    )
    rule = cfg.preferred_brands["INSULIN ASPART"]
    assert matches_preferred_brand(["NOVOLOG"], rule)
    assert matches_preferred_brand(["Insulin Diluting Medium", "NOVOLOG"], rule)
    assert not matches_preferred_brand(["NovoLog Mix 70/30"], rule)

    novolog_mix = _label(
        "mix",
        substances=["INSULIN ASPART"],
        brands=["NovoLog Mix 70/30"],
        apps=["BLA021172"],
        effective_time="20261204",
        manufacturer="Novo Nordisk",
        indications=["Improve glycemic control."],
    )
    novolog_repack = _label(
        "nl-repack",
        substances=["INSULIN ASPART"],
        brands=["NOVOLOG"],
        apps=["BLA020986"],
        effective_time="20261124",
        manufacturer="A-S Medication Solutions",
        indications=["Improve glycemic control."],
    )
    novolog_sponsor = _label(
        "nl-sponsor",
        substances=["INSULIN ASPART"],
        brands=["NOVOLOG"],
        apps=["BLA020986"],
        effective_time="20230228",
        manufacturer="Novo Nordisk",
        indications=["Improve glycemic control."],
    )
    # Ineligible preferred brand must not win.
    glucophage_ineligible = _label(
        "gp-bad",
        substances=["METFORMIN"],
        brands=["Glucophage"],
        apps=["NDA020357"],
        indications=["No qualifying phrase."],
    )
    metformin_ok = _label(
        "met-ok",
        substances=["METFORMIN"],
        brands=["Glumetza"],
        apps=["NDA021748"],
        indications=["Improve glycemic control."],
    )

    kept, dropped, _, not_found, _ = validate_records(
        [
            novolog_mix,
            novolog_repack,
            novolog_sponsor,
            glucophage_ineligible,
            metformin_ok,
        ],
        cfg,
    )
    assert [r.id for r in kept] == ["nl-sponsor", "met-ok"]
    assert not_found == ["METFORMIN: Glucophage"]
    reasons = {d.id: d.reason for d in dropped}
    assert reasons["mix"] == "duplicate_not_preferred_brand"
    assert reasons["nl-repack"] == "duplicate_repackager"
    assert reasons["gp-bad"] == "missing_glycemic_control"


def test_pinned_set_id_outranks_all_rules_among_eligible_only():
    cfg = ValidateConfig(
        input_path="labels.jsonl",
        output_path="corpus.jsonl",
        dropped_path="dropped.csv",
        required_section="indications_and_usage",
        required_phrase="glycemic control",
        case_sensitive=False,
        preferred_application_prefixes=("NDA", "BLA"),
        inactive_ingredients=("WATER",),
        salt_suffixes=("HYDROCHLORIDE",),
        repackagers=("A-S Medication Solutions",),
        preferred_brands={
            "INSULIN LISPRO": PreferredBrandRule(
                brands=("Humalog",), exclude_terms=("Mix",)
            ),
        },
        pinned_set_ids={
            "INSULIN LISPRO": "set-pinned-anda",
            "METFORMIN": "set-ineligible-pin",
        },
    )
    humalog_best = _label(
        "hl-best",
        substances=["INSULIN LISPRO"],
        brands=["Humalog"],
        apps=["BLA020563"],
        effective_time="20260616",
        manufacturer="Eli Lilly and Company",
        indications=["Improve glycemic control."],
    )
    pinned_anda = _label(
        "pin-anda",
        substances=["INSULIN LISPRO"],
        brands=["Generic Lispro"],
        apps=["ANDA999999"],
        effective_time="20200101",
        manufacturer="A-S Medication Solutions",
        indications=["Improve glycemic control."],
    ).model_copy(update={"set_id": "set-pinned-anda"})

    ineligible_pin = _label(
        "bad-pin",
        substances=["METFORMIN"],
        brands=["Generic Metformin"],
        apps=["NDA000001"],
        indications=["No qualifying phrase."],
    ).model_copy(update={"set_id": "set-ineligible-pin"})
    fallback_met = _label(
        "met-fb",
        substances=["METFORMIN"],
        brands=["Fallback Metformin"],
        apps=["ANDA000002"],
        indications=["Improve glycemic control."],
    )

    kept, dropped, _, _, pinned_not_found = validate_records(
        [humalog_best, pinned_anda, ineligible_pin, fallback_met], cfg
    )
    assert [r.id for r in kept] == ["pin-anda", "met-fb"]
    assert pinned_not_found == ["METFORMIN: set-ineligible-pin"]
    reasons = {d.id: d.reason for d in dropped}
    assert reasons["hl-best"] == "duplicate_not_pinned_set_id"
    assert reasons["bad-pin"] == "missing_glycemic_control"


def test_repo_config_has_repackagers_and_preferred_brands():
    cfg = load_config(Path("configs/data.yaml"))
    assert cfg.validate is not None
    assert len(cfg.validate.repackagers) >= 20
    assert cfg.validate.preferred_brands is not None
    assert "INSULIN ASPART" in cfg.validate.preferred_brands
    assert "Mix" in cfg.validate.preferred_brands["INSULIN ASPART"].exclude_terms
    assert "INSULIN LISPRO" in cfg.validate.preferred_brands
    assert "Mix" in cfg.validate.preferred_brands["INSULIN LISPRO"].exclude_terms
    assert "METFORMIN" in cfg.validate.preferred_brands
    assert cfg.validate.pinned_set_ids == {
        "SITAGLIPTIN": "f85a48d0-0407-4c50-b0fa-7673a160bf01",
        "METFORMIN + SITAGLIPTIN": "d19c7ed0-ad5c-426e-b2df-722508f97d67",
        "METFORMIN": "583dac53-65e7-4710-912a-ecd89d07ad03",
    }


def test_validate_file_reports_unmatched_drug_queries(tmp_path: Path):
    cfg = _cfg()
    inp = tmp_path / "labels.jsonl"
    out = tmp_path / "corpus.jsonl"
    drop = tmp_path / "dropped.csv"

    soliqua = _label(
        "sol1",
        substances=["INSULIN GLARGINE", "LIXISENATIDE"],
        brands=["Soliqua 100/33"],
        apps=["BLA208673"],
        indications=["Improve glycemic control."],
    )
    inp.write_text(soliqua.model_dump_json() + "\n", encoding="utf-8")

    drugs = (
        DrugSpec(
            "insulin_glargine_lixisenatide",
            "combination",
            ("insulin", "glargine", "lixisenatide"),
        ),
        DrugSpec("lixisenatide", "glp1", ("lixisenatide",)),
    )
    _, summary = validate_file(
        cfg,
        drugs=drugs,
        input_path_override=inp,
        output_path_override=out,
        dropped_path_override=drop,
    )
    assert summary.unmatched_drug_queries == ["lixisenatide"]


def test_no_eligible_label_and_water_only_and_output_files(tmp_path: Path):
    cfg = _cfg()
    inp = tmp_path / "labels.jsonl"
    out = tmp_path / "corpus.jsonl"
    drop = tmp_path / "dropped.csv"

    records = [
        _label(
            "w1",
            substances=["WATER"],
            indications=["Improve glycemic control."],
        ),
        _label(
            "sem1",
            substances=["SEMAGLUTIDE"],
            brands=["WEGOVY"],
            apps=["NDA215256"],
            indications=["Reduce body weight."],
        ),
        _label(
            "mig1",
            substances=["MIGLITOL"],
            brands=["GLYSET"],
            apps=["ANDA099999"],
            indications=["Improve glycemic control."],
        ),
    ]
    inp.write_text(
        "\n".join(r.model_dump_json() for r in records) + "\n", encoding="utf-8"
    )

    kept, summary = validate_file(
        cfg,
        input_path_override=inp,
        output_path_override=out,
        dropped_path_override=drop,
    )
    assert [r.id for r in kept] == ["mig1"]
    assert summary.drugs_without_eligible_label == ["SEMAGLUTIDE"]
    assert summary.drop_counts_by_reason == {
        "missing_glycemic_control": 1,
        "no_active_ingredients": 1,
    }

    with drop.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert list(rows[0].keys()) == ["id", "brand", "drug", "reason"]
    assert {r["id"]: r["reason"] for r in rows} == {
        "w1": "no_active_ingredients",
        "sem1": "missing_glycemic_control",
    }
    assert len(out.read_text(encoding="utf-8").splitlines()) == 1
