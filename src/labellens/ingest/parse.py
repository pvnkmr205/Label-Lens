from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from labellens.ingest.config import ParseConfig, load_config

_WHITESPACE_RE = re.compile(r"\s+")
# Common salt / hydrate / solvate suffixes verified against raw openFDA substance names.
_SALT_SUFFIXES: tuple[str, ...] = (
    "2,3-BUTANEDIOL MONOHYDRATE",
    "HYDROCHLORIDE",
    "BENZOATE",
    "PHOSPHATE",
    "PIDOLATE",
    "PROPANEDIOL",
    "MONOHYDRATE",
    "DIHYDRATE",
    "ANHYDROUS",
    "SULFATE",
    "SODIUM",
    "POTASSIUM",
    "TARTRATE",
    "MALEATE",
    "FUMARATE",
    "MESYLATE",
    "BESYLATE",
    "ACETATE",
    "CITRATE",
    "SUCCINATE",
)
_INACTIVE_DILUENTS = frozenset({"WATER"})


class LabelRecord(BaseModel):
    """Structured representation of a single raw openFDA drug label."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    set_id: str | None = None
    effective_time: str | None = None
    brand_names: list[str] = Field(default_factory=list)
    generic_names: list[str] = Field(default_factory=list)
    substance_names: list[str] = Field(default_factory=list)
    manufacturers: list[str] = Field(default_factory=list)
    application_numbers: list[str] = Field(default_factory=list)
    source_query: str
    raw_file_path: str
    sections: dict[str, list[str]]


@dataclass(frozen=True)
class ParseFailure:
    raw_file_path: str
    record_index: int | None
    label_id: str | None
    error: str


@dataclass(frozen=True)
class ParseSummary:
    run_dir: str
    output_path: str
    pages_read: int
    pages_skipped_non_200: int
    total_raw_records: int
    unique_labels: int
    duplicates_skipped: int
    distinct_active_ingredient_sets: int
    active_sets_with_nda_or_bla: int
    distinct_active_ingredient_sets_excluding_water: int
    active_sets_with_nda_or_bla_excluding_water: int
    missing_section_counts: dict[str, int]
    failures: list[ParseFailure]


def _extract_str_list(mapping: dict[str, Any], key: str) -> list[str]:
    value = mapping.get(key)
    if value is None:
        return []
    if not isinstance(value, list):
        raise TypeError(f"Expected list for '{key}', got {type(value).__name__}")
    for idx, item in enumerate(value):
        if not isinstance(item, str):
            raise TypeError(
                f"Expected str at '{key}[{idx}]', got {type(item).__name__}"
            )
    return list(value)


def _extract_optional_str(mapping: dict[str, Any], key: str) -> str | None:
    value = mapping.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError(f"Expected str for '{key}', got {type(value).__name__}")
    return value


def _extract_sections(
    raw: dict[str, Any], section_names: Sequence[str]
) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    for name in section_names:
        sections[name] = _extract_str_list(raw, name)
    return sections


def parse_raw_label(
    raw: Any,
    *,
    section_names: Sequence[str],
    source_query: str,
    raw_file_path: str,
) -> LabelRecord:
    """Validate and convert one raw openFDA label dict into a LabelRecord."""
    if not isinstance(raw, dict):
        raise TypeError(f"Expected label object dict, got {type(raw).__name__}")

    label_id = raw.get("id")
    if not isinstance(label_id, str) or not label_id.strip():
        raise ValueError("Missing or empty 'id'")

    openfda = raw.get("openfda")
    if openfda is None:
        openfda_map: dict[str, Any] = {}
    elif isinstance(openfda, dict):
        openfda_map = openfda
    else:
        raise TypeError(f"Expected dict for 'openfda', got {type(openfda).__name__}")

    sections = _extract_sections(raw, section_names)

    return LabelRecord(
        id=label_id,
        set_id=_extract_optional_str(raw, "set_id"),
        effective_time=_extract_optional_str(raw, "effective_time"),
        brand_names=_extract_str_list(openfda_map, "brand_name"),
        generic_names=_extract_str_list(openfda_map, "generic_name"),
        substance_names=_extract_str_list(openfda_map, "substance_name"),
        manufacturers=_extract_str_list(openfda_map, "manufacturer_name"),
        application_numbers=_extract_str_list(openfda_map, "application_number"),
        source_query=source_query,
        raw_file_path=raw_file_path,
        sections=sections,
    )


def normalize_active_ingredient(name: str) -> str:
    """Normalize one substance name by uppercasing and stripping salt suffixes."""
    cleaned = _WHITESPACE_RE.sub(" ", name.strip().upper())
    changed = True
    while changed and cleaned:
        changed = False
        for suffix in _SALT_SUFFIXES:
            token = f" {suffix}"
            if cleaned.endswith(token):
                cleaned = cleaned[: -len(token)].rstrip()
                changed = True
                break
    return cleaned


def active_ingredient_set(
    substance_names: Sequence[str], *, exclude_diluents: bool = False
) -> frozenset[str]:
    """Return the order- and salt-insensitive active ingredient set."""
    items: set[str] = set()
    for name in substance_names:
        normalized = normalize_active_ingredient(name)
        if not normalized:
            continue
        if exclude_diluents and normalized in _INACTIVE_DILUENTS:
            continue
        items.add(normalized)
    return frozenset(items)


def has_nda_or_bla(application_numbers: Sequence[str]) -> bool:
    """Return True if any application number is an NDA or BLA (not ANDA)."""
    for app in application_numbers:
        upper = app.strip().upper()
        if (upper.startswith("NDA") and upper[3:4].isdigit()) or (
            upper.startswith("BLA") and upper[3:4].isdigit()
        ):
            return True
    return False


def _count_active_sets(
    records: Sequence[LabelRecord], *, exclude_diluents: bool
) -> tuple[int, int]:
    all_sets: set[frozenset[str]] = set()
    nda_bla_sets: set[frozenset[str]] = set()
    for record in records:
        ing_set = active_ingredient_set(
            record.substance_names, exclude_diluents=exclude_diluents
        )
        if not ing_set:
            continue
        all_sets.add(ing_set)
        if has_nda_or_bla(record.application_numbers):
            nda_bla_sets.add(ing_set)
    return len(all_sets), len(nda_bla_sets)


def _display_path(path: Path, base_dir: Path | None) -> str:
    if base_dir is not None:
        try:
            return path.relative_to(base_dir).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def parse_run(
    parse_config: ParseConfig,
    *,
    run_dir_override: Path | None = None,
    output_path_override: Path | None = None,
    base_dir: Path | None = None,
) -> tuple[list[LabelRecord], ParseSummary]:
    """Parse all raw openFDA pages from one run into unique LabelRecords."""
    run_dir = (
        run_dir_override if run_dir_override is not None else Path(parse_config.run_dir)
    )
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    output_path = (
        output_path_override
        if output_path_override is not None
        else Path(parse_config.output_path)
    )

    meta_paths = sorted(run_dir.rglob(parse_config.metadata_glob))
    if not meta_paths:
        raise ValueError(
            f"No metadata files matching '{parse_config.metadata_glob}' "
            f"found in {run_dir}"
        )
    records: list[LabelRecord] = []
    seen_ids: set[str] = set()
    failures: list[ParseFailure] = []

    pages_read = 0
    pages_skipped_non_200 = 0
    total_raw_records = 0
    duplicates_skipped = 0

    for meta_path in meta_paths:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        status_code = meta.get("status_code")
        raw_filename = meta.get("raw_file")
        source_query = meta.get("search_query", "")
        if not isinstance(raw_filename, str) or not raw_filename:
            failures.append(
                ParseFailure(
                    raw_file_path=_display_path(meta_path, base_dir),
                    record_index=None,
                    label_id=None,
                    error="Metadata missing 'raw_file'",
                )
            )
            continue

        raw_path = meta_path.parent / raw_filename
        display_raw_path = _display_path(raw_path, base_dir)

        if status_code != 200:
            pages_skipped_non_200 += 1
            continue

        pages_read += 1
        try:
            payload = json.loads(raw_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            failures.append(
                ParseFailure(
                    raw_file_path=display_raw_path,
                    record_index=None,
                    label_id=None,
                    error=f"Failed to read JSON page: {exc}",
                )
            )
            continue

        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list):
            failures.append(
                ParseFailure(
                    raw_file_path=display_raw_path,
                    record_index=None,
                    label_id=None,
                    error="Raw page missing 'results' list",
                )
            )
            continue

        for idx, raw_label in enumerate(results):
            total_raw_records += 1
            raw_id = raw_label.get("id") if isinstance(raw_label, dict) else None
            label_id_for_log = raw_id if isinstance(raw_id, str) else None

            if label_id_for_log is not None and label_id_for_log in seen_ids:
                duplicates_skipped += 1
                continue

            try:
                record = parse_raw_label(
                    raw_label,
                    section_names=parse_config.sections,
                    source_query=str(source_query),
                    raw_file_path=display_raw_path,
                )
            except (TypeError, ValueError, ValidationError) as exc:
                failures.append(
                    ParseFailure(
                        raw_file_path=display_raw_path,
                        record_index=idx,
                        label_id=label_id_for_log,
                        error=str(exc),
                    )
                )
                continue

            seen_ids.add(record.id)
            records.append(record)

    if not records:
        raise ValueError(
            f"No labels parsed from {run_dir} "
            f"({len(failures)} failure(s), {pages_skipped_non_200} non-200 page(s))"
        )

    write_labels_jsonl(records, output_path)

    missing_section_counts = {
        name: sum(1 for r in records if not r.sections.get(name))
        for name in parse_config.sections
    }
    distinct_sets, nda_bla_sets = _count_active_sets(records, exclude_diluents=False)
    distinct_no_water, nda_bla_no_water = _count_active_sets(
        records, exclude_diluents=True
    )

    summary = ParseSummary(
        run_dir=_display_path(run_dir, base_dir),
        output_path=_display_path(output_path, base_dir),
        pages_read=pages_read,
        pages_skipped_non_200=pages_skipped_non_200,
        total_raw_records=total_raw_records,
        unique_labels=len(records),
        duplicates_skipped=duplicates_skipped,
        distinct_active_ingredient_sets=distinct_sets,
        active_sets_with_nda_or_bla=nda_bla_sets,
        distinct_active_ingredient_sets_excluding_water=distinct_no_water,
        active_sets_with_nda_or_bla_excluding_water=nda_bla_no_water,
        missing_section_counts=missing_section_counts,
        failures=failures,
    )
    return records, summary


def write_labels_jsonl(records: Sequence[LabelRecord], output_path: Path) -> None:
    """Write Pydantic label records as UTF-8 JSONL."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fh:
        for record in records:
            fh.write(record.model_dump_json())
            fh.write("\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse raw openFDA responses from one run into labels.jsonl."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/data.yaml"),
        help="Path to YAML configuration file.",
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help="Optional override for the raw run directory.",
    )
    args = parser.parse_args(argv)

    config = load_config(args.config)
    if config.parse is None:
        raise ValueError(f"Missing 'parse' section in {args.config}")

    try:
        _, summary = parse_run(
            config.parse,
            run_dir_override=args.run_dir,
            base_dir=Path.cwd(),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"Run directory: {summary.run_dir}")
    print(f"Output written: {summary.output_path}")
    print(
        f"Pages read: {summary.pages_read} (skipped non-200: {summary.pages_skipped_non_200})"
    )
    print(f"Total raw records seen: {summary.total_raw_records}")
    print(f"Unique labels written: {summary.unique_labels}")
    print(f"Duplicate repeats skipped (by id): {summary.duplicates_skipped}")
    print(
        "Distinct active-ingredient sets (salt/order-insensitive): "
        f"{summary.distinct_active_ingredient_sets}"
    )
    print(f"  With an NDA or BLA label: {summary.active_sets_with_nda_or_bla}")
    print(
        "Distinct active-ingredient sets (also excluding WATER diluent): "
        f"{summary.distinct_active_ingredient_sets_excluding_water}"
    )
    print(
        "  With an NDA or BLA label: "
        f"{summary.active_sets_with_nda_or_bla_excluding_water}"
    )
    print("\nMissing counts per section:")
    for section, count in summary.missing_section_counts.items():
        print(f"  {section:28s}: {count:4d}")
    print(f"\nFailed to parse: {len(summary.failures)}")
    for failure in summary.failures:
        print(
            f"  {failure.raw_file_path} idx={failure.record_index} "
            f"id={failure.label_id}: {failure.error}"
        )
    return 1 if summary.failures else 0


if __name__ == "__main__":
    sys.exit(main())
