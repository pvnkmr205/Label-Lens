from __future__ import annotations

import json
from pathlib import Path

from labellens.ingest import ParseConfig, load_config
from labellens.ingest.parse import (
    LabelRecord,
    active_ingredient_set,
    has_nda_or_bla,
    normalize_active_ingredient,
    parse_raw_label,
    parse_run,
)
from labellens.ingest.parse import main as parse_main

SECTIONS = (
    "boxed_warning",
    "indications_and_usage",
    "dosage_and_administration",
    "contraindications",
    "warnings_and_cautions",
    "warnings",
    "precautions",
    "general_precautions",
    "adverse_reactions",
    "drug_interactions",
    "overdosage",
    "use_in_specific_populations",
    "pregnancy",
    "nursing_mothers",
    "pediatric_use",
    "geriatric_use",
    "labor_and_delivery",
    "teratogenic_effects",
    "nonteratogenic_effects",
    "risks",
)


def _write_fake_page(
    drug_dir: Path,
    page: int,
    *,
    query: str,
    status_code: int,
    payload: object,
) -> Path:
    drug_dir.mkdir(parents=True, exist_ok=True)
    raw_name = f"page_{page:04d}.json"
    raw_path = drug_dir / raw_name
    raw_path.write_text(json.dumps(payload), encoding="utf-8")
    meta_path = drug_dir / f"page_{page:04d}.meta.json"
    meta_path.write_text(
        json.dumps(
            {
                "drug_name": drug_dir.name,
                "search_query": query,
                "status_code": status_code,
                "raw_file": raw_name,
            }
        ),
        encoding="utf-8",
    )
    return raw_path


def test_load_repo_config_includes_parse_section():
    cfg = load_config(Path("configs/data.yaml"))
    assert cfg.parse is not None
    assert cfg.parse.output_path == "data/processed/labels.jsonl"
    assert cfg.parse.sections == SECTIONS


def test_parse_raw_label_keeps_text_unchanged_and_missing_empty():
    raw_text = "  Line 1\n\tLine 2  (unchanged)  "
    raw = {
        "id": "lbl-1",
        "set_id": "set-1",
        "effective_time": "20260716",
        "openfda": {
            "brand_name": ["BrandA"],
            "generic_name": ["METFORMIN HYDROCHLORIDE"],
            "substance_name": ["METFORMIN HYDROCHLORIDE"],
            "manufacturer_name": ["Acme Pharma"],
            "application_number": ["NDA020357"],
        },
        "indications_and_usage": [raw_text],
        "warnings_and_cautions": ["Part 1", "Part 2"],
    }

    record = parse_raw_label(
        raw,
        section_names=SECTIONS,
        source_query='openfda.generic_name:"metformin"',
        raw_file_path="data/raw/sample/page_0001.json",
    )

    assert record.id == "lbl-1"
    assert record.set_id == "set-1"
    assert record.effective_time == "20260716"
    assert record.brand_names == ["BrandA"]
    assert record.generic_names == ["METFORMIN HYDROCHLORIDE"]
    assert record.substance_names == ["METFORMIN HYDROCHLORIDE"]
    assert record.manufacturers == ["Acme Pharma"]
    assert record.application_numbers == ["NDA020357"]
    assert record.sections["indications_and_usage"] == [raw_text]
    assert record.sections["warnings_and_cautions"] == ["Part 1", "Part 2"]
    assert record.sections["boxed_warning"] == []
    assert record.sections["warnings"] == []


def test_active_ingredient_normalization_and_nda_bla_check():
    assert (
        normalize_active_ingredient("sitagliptin phosphate anhydrous") == "SITAGLIPTIN"
    )
    assert normalize_active_ingredient("dapagliflozin 2,3-butanediol monohydrate") == (
        "DAPAGLIFLOZIN"
    )
    assert normalize_active_ingredient("saxagliptin hydrochloride dihydrate") == (
        "SAXAGLIPTIN"
    )
    assert active_ingredient_set(
        ["METFORMIN HYDROCHLORIDE", "SITAGLIPTIN PHOSPHATE"]
    ) == active_ingredient_set(["SITAGLIPTIN", "METFORMIN"])
    assert active_ingredient_set(
        ["INSULIN ASPART", "WATER"], exclude_diluents=True
    ) == frozenset({"INSULIN ASPART"})

    assert has_nda_or_bla(["NDA020357"]) is True
    assert has_nda_or_bla(["BLA125514"]) is True
    assert has_nda_or_bla(["ANDA202271"]) is False
    assert has_nda_or_bla([]) is False


def test_parse_run_dedupes_by_id_keeps_duplicate_drugs_and_logs_failures(
    tmp_path: Path,
):
    run_dir = tmp_path / "run"
    output_path = tmp_path / "processed" / "labels.jsonl"

    label_a = {
        "id": "id-a",
        "set_id": "set-a",
        "effective_time": "20260101",
        "openfda": {
            "brand_name": ["BrandA"],
            "generic_name": ["METFORMIN HYDROCHLORIDE"],
            "substance_name": ["METFORMIN HYDROCHLORIDE"],
            "manufacturer_name": ["Mfg A"],
            "application_number": ["NDA000001"],
        },
        "indications_and_usage": ["Use A"],
    }
    label_a_older_same_drug = {
        "id": "id-a-dup-drug",
        "set_id": "set-a2",
        "effective_time": "20250101",
        "openfda": {
            "brand_name": ["GenericA"],
            "generic_name": ["METFORMIN HYDROCHLORIDE"],
            "substance_name": ["METFORMIN"],
            "manufacturer_name": ["Mfg B"],
            "application_number": ["ANDA000002"],
        },
        "indications_and_usage": ["Use A generic"],
    }
    label_combo = {
        "id": "id-combo",
        "set_id": "set-c",
        "effective_time": "20260201",
        "openfda": {
            "brand_name": ["Combo"],
            "generic_name": ["SITAGLIPTIN AND METFORMIN HYDROCHLORIDE"],
            "substance_name": ["SITAGLIPTIN PHOSPHATE", "METFORMIN HYDROCHLORIDE"],
            "manufacturer_name": ["Mfg C"],
            "application_number": ["ANDA000003"],
        },
        "warnings": ["Warning text"],
    }
    bad_label = {"set_id": "no-id"}

    _write_fake_page(
        run_dir / "drug1",
        1,
        query="q1",
        status_code=200,
        payload={"results": [label_a, label_a_older_same_drug, bad_label]},
    )
    _write_fake_page(
        run_dir / "drug2",
        1,
        query="q2",
        status_code=200,
        payload={"results": [label_a, label_combo]},
    )
    _write_fake_page(
        run_dir / "empty_404",
        1,
        query="q3",
        status_code=404,
        payload={"error": {"code": "NOT_FOUND"}},
    )

    parse_cfg = ParseConfig(
        run_dir=str(run_dir),
        output_path=str(output_path),
        metadata_glob="*.meta.json",
        sections=SECTIONS,
    )
    records, summary = parse_run(parse_cfg, base_dir=tmp_path)

    assert summary.pages_read == 2
    assert summary.pages_skipped_non_200 == 1
    assert summary.total_raw_records == 5
    assert summary.unique_labels == 3
    assert summary.duplicates_skipped == 1
    assert len(summary.failures) == 1
    assert summary.distinct_active_ingredient_sets == 2
    assert summary.active_sets_with_nda_or_bla == 1
    assert summary.missing_section_counts["boxed_warning"] == 3
    assert summary.missing_section_counts["indications_and_usage"] == 1
    assert summary.missing_section_counts["warnings"] == 2

    # Verify JSONL round-trips cleanly through Pydantic
    lines = output_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    parsed_back = [LabelRecord.model_validate_json(line) for line in lines]
    assert [r.id for r in parsed_back] == ["id-a", "id-a-dup-drug", "id-combo"]
    assert all(r.raw_file_path.startswith("run/") for r in records)


def test_parse_errors_and_preserves_output_when_no_metadata_or_no_labels(
    tmp_path: Path,
):
    sentinel = '{"id":"existing"}\n'
    output_path = tmp_path / "labels.jsonl"
    output_path.write_text(sentinel, encoding="utf-8")

    empty_run = tmp_path / "empty_run"
    empty_run.mkdir()
    cfg_path = tmp_path / "data.yaml"
    cfg_path.write_text(
        "\n".join(
            [
                "openfda:",
                '  base_url: "https://api.fda.gov/drug/label.json"',
                '  api_key_env: "OPENFDA_API_KEY"',
                '  env_file: ".env"',
                '  product_type_field: "openfda.product_type.exact"',
                '  product_type_value: "HUMAN PRESCRIPTION DRUG"',
                '  generic_name_field: "openfda.generic_name"',
                "  page_size: 10",
                "  max_skip: 100",
                "  timeout_seconds: 10",
                "  request_delay_seconds: 0",
                "  max_retries: 0",
                "  retry_backoff_seconds: 0",
                f'  raw_dir: "{tmp_path.as_posix()}"',
                '  source_subdir: "openfda"',
                '  manifest_filename: "manifest.json"',
                "parse:",
                f'  run_dir: "{empty_run.as_posix()}"',
                f'  output_path: "{output_path.as_posix()}"',
                '  metadata_glob: "*.meta.json"',
                "  sections:",
                '    - "indications_and_usage"',
                "drugs:",
                '  - name: "metformin"',
                '    class: "biguanide"',
                '    generic_name_terms: ["metformin"]',
            ]
        ),
        encoding="utf-8",
    )

    assert parse_main(["--config", str(cfg_path)]) == 1
    assert output_path.read_text(encoding="utf-8") == sentinel

    no_labels_run = tmp_path / "no_labels_run"
    _write_fake_page(
        no_labels_run / "only_404",
        1,
        query="q1",
        status_code=404,
        payload={"error": {"code": "NOT_FOUND"}},
    )
    assert parse_main(["--config", str(cfg_path), "--run-dir", str(no_labels_run)]) == 1
    assert output_path.read_text(encoding="utf-8") == sentinel
