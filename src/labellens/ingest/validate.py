from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cmp_to_key
from pathlib import Path

from labellens.ingest.config import (
    DrugSpec,
    PreferredBrandRule,
    ValidateConfig,
    load_config,
)
from labellens.ingest.parse import LabelRecord

_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class DroppedRow:
    id: str
    brand: str
    drug: str
    reason: str


@dataclass(frozen=True)
class ValidateSummary:
    input_path: str
    output_path: str
    dropped_path: str
    input_labels: int
    distinct_drugs_seen: int
    kept_labels: int
    dropped_labels: int
    drugs_without_eligible_label: list[str]
    drop_counts_by_reason: dict[str, int]
    kept_rows: list[dict[str, str]]
    repackager_kept_rows: list[dict[str, str]]
    preferred_brands_not_found: list[str]
    pinned_set_ids_not_found: list[str]
    unmatched_drug_queries: list[str]


def normalize_ingredient(name: str, salt_suffixes: Sequence[str]) -> str:
    """Uppercase and iteratively strip configured salt/hydrate suffixes."""
    cleaned = _WHITESPACE_RE.sub(" ", name.strip().upper())
    suffixes = tuple(s.strip().upper() for s in salt_suffixes if s.strip())
    changed = True
    while changed and cleaned:
        changed = False
        for suffix in suffixes:
            token = f" {suffix}"
            if cleaned.endswith(token):
                cleaned = cleaned[: -len(token)].rstrip()
                changed = True
                break
    return cleaned


def drug_key(
    substance_names: Sequence[str],
    *,
    salt_suffixes: Sequence[str],
    inactive_ingredients: Sequence[str],
) -> frozenset[str]:
    """Return the order-, salt-, and inactive-ingredient-insensitive drug key."""
    inactive = {item.strip().upper() for item in inactive_ingredients if item.strip()}
    ingredients: set[str] = set()
    for name in substance_names:
        norm = normalize_ingredient(name, salt_suffixes)
        if norm and norm not in inactive:
            ingredients.add(norm)
    return frozenset(ingredients)


def format_drug_name(active_set: frozenset[str]) -> str:
    return " + ".join(sorted(active_set))


def has_preferred_application(
    application_numbers: Sequence[str], prefixes: Sequence[str]
) -> bool:
    """Return True if any application number starts with a configured prefix+digit."""
    upper_prefixes = tuple(p.strip().upper() for p in prefixes if p.strip())
    for app in application_numbers:
        upper = app.strip().upper()
        for prefix in upper_prefixes:
            if (
                upper.startswith(prefix)
                and upper[len(prefix) : len(prefix) + 1].isdigit()
            ):
                return True
    return False


def eligibility_failure_reason(
    record: LabelRecord, config: ValidateConfig
) -> str | None:
    """Return None when eligible, or the drop reason string when ineligible."""
    parts = record.sections.get(config.required_section, [])
    text = "\n".join(parts)
    if not text.strip():
        return f"missing_{config.required_section}"
    haystack = text if config.case_sensitive else text.lower()
    needle = (
        config.required_phrase
        if config.case_sensitive
        else config.required_phrase.lower()
    )
    if needle not in haystack:
        slug = re.sub(r"[^a-z0-9]+", "_", config.required_phrase.lower()).strip("_")
        return f"missing_{slug}"
    return None


def normalize_manufacturer(name: str) -> str:
    """Normalize manufacturer name for case- and punctuation-insensitive matching."""
    return _NON_ALNUM_RE.sub(" ", name.lower()).strip()


def is_repackager(manufacturers: Sequence[str], repackagers: Sequence[str]) -> bool:
    """Return True if all listed manufacturers are in the repackager list."""
    if not manufacturers or not repackagers:
        return False
    repackager_keys = {
        normalize_manufacturer(item) for item in repackagers if item.strip()
    }
    return all(normalize_manufacturer(m) in repackager_keys for m in manufacturers)


def matches_preferred_brand(
    brand_names: Sequence[str], rule: PreferredBrandRule | None
) -> bool:
    """Return True when a brand matches the rule and has no excluded terms."""
    if rule is None or not brand_names:
        return False
    brands_lower = tuple(b.lower() for b in rule.brands)
    exclude_lower = tuple(e.lower() for e in rule.exclude_terms)
    for name in brand_names:
        name_lower = name.lower()
        if any(ex in name_lower for ex in exclude_lower):
            return False
    return any(term in name.lower() for name in brand_names for term in brands_lower)


def _date_sort_key(effective_time: str | None) -> str:
    return (effective_time or "").strip()


def _compare_candidates(
    a: LabelRecord,
    b: LabelRecord,
    config: ValidateConfig,
    brand_rule: PreferredBrandRule | None,
    pinned_set_id: str | None,
) -> int:
    """Compare two eligible labels; negative means `a` wins over `b`."""
    if pinned_set_id is not None:
        a_pin = a.set_id == pinned_set_id
        b_pin = b.set_id == pinned_set_id
        if a_pin != b_pin:
            return -1 if a_pin else 1

    a_brand = matches_preferred_brand(a.brand_names, brand_rule)
    b_brand = matches_preferred_brand(b.brand_names, brand_rule)
    if a_brand != b_brand:
        return -1 if a_brand else 1

    a_pref = has_preferred_application(
        a.application_numbers, config.preferred_application_prefixes
    )
    b_pref = has_preferred_application(
        b.application_numbers, config.preferred_application_prefixes
    )
    if a_pref != b_pref:
        return -1 if a_pref else 1

    a_repack = is_repackager(a.manufacturers, config.repackagers)
    b_repack = is_repackager(b.manufacturers, config.repackagers)
    if a_repack != b_repack:
        return 1 if a_repack else -1

    a_date = _date_sort_key(a.effective_time)
    b_date = _date_sort_key(b.effective_time)
    if a_date != b_date:
        # Non-empty date beats empty; lexicographically larger date (YYYYMMDD) wins.
        if not a_date:
            return 1
        if not b_date:
            return -1
        return -1 if a_date > b_date else 1

    if a.id != b.id:
        return -1 if a.id < b.id else 1
    return 0


def _duplicate_drop_reason(
    winner: LabelRecord,
    loser: LabelRecord,
    config: ValidateConfig,
    brand_rule: PreferredBrandRule | None,
    pinned_set_id: str | None,
) -> str:
    if (
        pinned_set_id is not None
        and winner.set_id == pinned_set_id
        and loser.set_id != pinned_set_id
    ):
        return "duplicate_not_pinned_set_id"

    win_brand = matches_preferred_brand(winner.brand_names, brand_rule)
    lose_brand = matches_preferred_brand(loser.brand_names, brand_rule)
    if win_brand and not lose_brand:
        return "duplicate_not_preferred_brand"

    win_pref = has_preferred_application(
        winner.application_numbers, config.preferred_application_prefixes
    )
    lose_pref = has_preferred_application(
        loser.application_numbers, config.preferred_application_prefixes
    )
    if win_pref and not lose_pref:
        return "duplicate_non_preferred_application"

    win_repack = is_repackager(winner.manufacturers, config.repackagers)
    lose_repack = is_repackager(loser.manufacturers, config.repackagers)
    if not win_repack and lose_repack:
        return "duplicate_repackager"

    if _date_sort_key(winner.effective_time) > _date_sort_key(loser.effective_time):
        return "duplicate_older_effective_date"
    return "duplicate_tie_break_id"


def validate_records(
    records: Sequence[LabelRecord], config: ValidateConfig
) -> tuple[list[LabelRecord], list[DroppedRow], list[str], list[str]]:
    """Filter eligible labels and keep the single best label per drug."""
    by_drug: dict[frozenset[str], list[LabelRecord]] = defaultdict(list)
    dropped: list[DroppedRow] = []

    for record in records:
        active_set = drug_key(
            record.substance_names,
            salt_suffixes=config.salt_suffixes,
            inactive_ingredients=config.inactive_ingredients,
        )
        if not active_set:
            dropped.append(
                DroppedRow(
                    id=record.id,
                    brand="; ".join(record.brand_names),
                    drug="",
                    reason="no_active_ingredients",
                )
            )
            continue
        by_drug[active_set].append(record)

    kept: list[LabelRecord] = []
    drugs_without_eligible: list[str] = []
    preferred_brands_not_found: list[str] = []
    pinned_set_ids_not_found: list[str] = []
    brand_rules = config.preferred_brands or {}
    pinned_map = config.pinned_set_ids or {}
    seen_drug_names: set[str] = set()

    for active_set in sorted(by_drug, key=format_drug_name):
        drug_name = format_drug_name(active_set)
        seen_drug_names.add(drug_name.upper())
        brand_rule = brand_rules.get(drug_name.upper())
        pinned_set_id = pinned_map.get(drug_name.upper())
        eligible: list[LabelRecord] = []
        for record in by_drug[active_set]:
            reason = eligibility_failure_reason(record, config)
            if reason is not None:
                dropped.append(
                    DroppedRow(
                        id=record.id,
                        brand="; ".join(record.brand_names),
                        drug=drug_name,
                        reason=reason,
                    )
                )
            else:
                eligible.append(record)

        if not eligible:
            drugs_without_eligible.append(drug_name)
            if brand_rule is not None:
                preferred_brands_not_found.append(
                    f"{drug_name}: {', '.join(brand_rule.brands)}"
                )
            if pinned_set_id is not None:
                pinned_set_ids_not_found.append(f"{drug_name}: {pinned_set_id}")
            continue

        if pinned_set_id is not None and not any(
            r.set_id == pinned_set_id for r in eligible
        ):
            pinned_set_ids_not_found.append(f"{drug_name}: {pinned_set_id}")

        if brand_rule is not None and not any(
            matches_preferred_brand(r.brand_names, brand_rule) for r in eligible
        ):
            preferred_brands_not_found.append(
                f"{drug_name}: {', '.join(brand_rule.brands)}"
            )

        comparator = cmp_to_key(
            lambda a, b, br=brand_rule, pin=pinned_set_id: _compare_candidates(
                a, b, config, br, pin
            )
        )
        ordered = sorted(eligible, key=comparator)
        winner = ordered[0]
        kept.append(winner)
        for loser in ordered[1:]:
            dropped.append(
                DroppedRow(
                    id=loser.id,
                    brand="; ".join(loser.brand_names),
                    drug=drug_name,
                    reason=_duplicate_drop_reason(
                        winner, loser, config, brand_rule, pinned_set_id
                    ),
                )
            )

    for configured_drug, brand_rule in sorted(brand_rules.items()):
        if configured_drug.upper() not in seen_drug_names:
            preferred_brands_not_found.append(
                f"{configured_drug}: {', '.join(brand_rule.brands)}"
            )

    for configured_drug, set_id in sorted(pinned_map.items()):
        if configured_drug.upper() not in seen_drug_names:
            pinned_set_ids_not_found.append(f"{configured_drug}: {set_id}")

    return (
        kept,
        dropped,
        drugs_without_eligible,
        preferred_brands_not_found,
        pinned_set_ids_not_found,
    )


def read_labels_jsonl(path: Path) -> list[LabelRecord]:
    records: list[LabelRecord] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(LabelRecord.model_validate_json(line))
    return records


def write_corpus_jsonl(records: Sequence[LabelRecord], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for record in records:
            fh.write(record.model_dump_json())
            fh.write("\n")


def write_dropped_csv(rows: Sequence[DroppedRow], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "brand", "drug", "reason"])
        for row in rows:
            writer.writerow([row.id, row.brand, row.drug, row.reason])


def _expected_drug_key(spec: DrugSpec, config: ValidateConfig) -> frozenset[str]:
    """Derive the expected active-ingredient set from a configured drug query."""
    terms = spec.generic_name_terms
    if len(terms) >= 2 and terms[0].strip().lower() == "insulin":
        substances = [f"{terms[0]} {terms[1]}", *terms[2:]]
    else:
        substances = list(terms)
    return drug_key(
        substances,
        salt_suffixes=config.salt_suffixes,
        inactive_ingredients=config.inactive_ingredients,
    )


def find_unmatched_drug_queries(
    kept: Sequence[LabelRecord],
    drugs: Sequence[DrugSpec],
    config: ValidateConfig,
) -> list[str]:
    """Return configured drug query names with no exact match in kept labels."""
    kept_keys = {
        drug_key(
            record.substance_names,
            salt_suffixes=config.salt_suffixes,
            inactive_ingredients=config.inactive_ingredients,
        )
        for record in kept
    }
    return [
        spec.name for spec in drugs if _expected_drug_key(spec, config) not in kept_keys
    ]


def validate_file(
    config: ValidateConfig,
    *,
    drugs: Sequence[DrugSpec] = (),
    input_path_override: Path | None = None,
    output_path_override: Path | None = None,
    dropped_path_override: Path | None = None,
) -> tuple[list[LabelRecord], ValidateSummary]:
    input_path = (
        input_path_override
        if input_path_override is not None
        else Path(config.input_path)
    )
    output_path = (
        output_path_override
        if output_path_override is not None
        else Path(config.output_path)
    )
    dropped_path = (
        dropped_path_override
        if dropped_path_override is not None
        else Path(config.dropped_path)
    )

    records = read_labels_jsonl(input_path)
    (
        kept,
        dropped,
        no_eligible,
        preferred_not_found,
        pinned_not_found,
    ) = validate_records(records, config)
    write_corpus_jsonl(kept, output_path)
    write_dropped_csv(dropped, dropped_path)

    drop_counts = dict(sorted(Counter(row.reason for row in dropped).items()))
    kept_rows: list[dict[str, str]] = []
    repackager_kept_rows: list[dict[str, str]] = []
    for record in kept:
        active = drug_key(
            record.substance_names,
            salt_suffixes=config.salt_suffixes,
            inactive_ingredients=config.inactive_ingredients,
        )
        row_info = {
            "drug": format_drug_name(active),
            "brand": "; ".join(record.brand_names),
            "manufacturer": "; ".join(record.manufacturers),
            "application_number": "; ".join(record.application_numbers),
            "effective_time": record.effective_time or "",
            "id": record.id,
        }
        kept_rows.append(row_info)
        if is_repackager(record.manufacturers, config.repackagers):
            repackager_kept_rows.append(row_info)

    distinct_drugs_seen = len(kept) + len(no_eligible)
    unmatched_queries = (
        find_unmatched_drug_queries(kept, drugs, config) if drugs else []
    )
    summary = ValidateSummary(
        input_path=input_path.as_posix(),
        output_path=output_path.as_posix(),
        dropped_path=dropped_path.as_posix(),
        input_labels=len(records),
        distinct_drugs_seen=distinct_drugs_seen,
        kept_labels=len(kept),
        dropped_labels=len(dropped),
        drugs_without_eligible_label=no_eligible,
        drop_counts_by_reason=drop_counts,
        kept_rows=kept_rows,
        repackager_kept_rows=repackager_kept_rows,
        preferred_brands_not_found=preferred_not_found,
        pinned_set_ids_not_found=pinned_not_found,
        unmatched_drug_queries=unmatched_queries,
    )
    return kept, summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate parsed labels, keep one per drug, and record dropped rows."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/data.yaml"),
        help="Path to YAML configuration file.",
    )
    args = parser.parse_args(argv)

    config = load_config(args.config)
    if config.validate is None:
        raise ValueError(f"Missing 'validate' section in {args.config}")

    _, summary = validate_file(config.validate, drugs=config.drugs)

    print(f"Input: {summary.input_path} ({summary.input_labels} labels)")
    print(f"Corpus written: {summary.output_path} ({summary.kept_labels} drugs kept)")
    print(f"Dropped written: {summary.dropped_path} ({summary.dropped_labels} rows)")
    print(f"Distinct drugs seen: {summary.distinct_drugs_seen}")
    print("\nDrugs kept:")
    for row in summary.kept_rows:
        print(
            f"  {row['drug']} | {row['brand']} | {row['manufacturer']} | "
            f"{row['application_number']} | {row['effective_time']}"
        )
    print(
        f"\nDrugs with no eligible label ({len(summary.drugs_without_eligible_label)}):"
        f" {summary.drugs_without_eligible_label}"
    )
    print(
        f"\nKept labels still from a repackager ({len(summary.repackager_kept_rows)}):"
    )
    for row in summary.repackager_kept_rows:
        print(
            f"  {row['drug']} | {row['brand']} | {row['manufacturer']} | "
            f"{row['application_number']} | {row['effective_time']}"
        )
    print(
        f"\nPreferred brands not found ({len(summary.preferred_brands_not_found)}):"
        f" {summary.preferred_brands_not_found}"
    )
    print(
        f"\nPinned set_ids not found ({len(summary.pinned_set_ids_not_found)}):"
        f" {summary.pinned_set_ids_not_found}"
    )
    print(
        "\nConfigured drug queries with no matching kept label "
        f"({len(summary.unmatched_drug_queries)}): {summary.unmatched_drug_queries}"
    )
    print("\nDrop counts by reason:")
    for reason, count in summary.drop_counts_by_reason.items():
        print(f"  {reason:38s}: {count:4d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
