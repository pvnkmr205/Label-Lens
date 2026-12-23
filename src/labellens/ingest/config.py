from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class OpenFDAConfig:
    base_url: str
    api_key_env: str
    env_file: str
    product_type_field: str
    product_type_value: str
    generic_name_field: str
    page_size: int
    max_skip: int
    timeout_seconds: float
    request_delay_seconds: float
    max_retries: int
    retry_backoff_seconds: float
    raw_dir: str
    source_subdir: str
    manifest_filename: str


@dataclass(frozen=True)
class ParseConfig:
    run_dir: str
    output_path: str
    metadata_glob: str
    sections: tuple[str, ...]


@dataclass(frozen=True)
class PreferredBrandRule:
    brands: tuple[str, ...]
    exclude_terms: tuple[str, ...] = ()


@dataclass(frozen=True)
class ValidateConfig:
    input_path: str
    output_path: str
    dropped_path: str
    required_section: str
    required_phrase: str
    case_sensitive: bool
    preferred_application_prefixes: tuple[str, ...]
    inactive_ingredients: tuple[str, ...]
    salt_suffixes: tuple[str, ...]
    repackagers: tuple[str, ...] = ()
    preferred_brands: dict[str, PreferredBrandRule] | None = None
    pinned_set_ids: dict[str, str] | None = None


@dataclass(frozen=True)
class DrugSpec:
    name: str
    drug_class: str
    generic_name_terms: tuple[str, ...]


@dataclass(frozen=True)
class DataConfig:
    openfda: OpenFDAConfig
    drugs: tuple[DrugSpec, ...]
    parse: ParseConfig | None = None
    validate: ValidateConfig | None = None


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid string '{key}' in {context}")
    return value.strip()


def _require_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"Missing or invalid integer '{key}' in {context}")
    return value


def _require_float(mapping: dict[str, Any], key: str, context: str) -> float:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    return float(value)


def load_config(path: Path) -> DataConfig:
    """Load openFDA query settings and drug list from a YAML config file."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))

    openfda_raw = _require_mapping(root.get("openfda"), "openfda")
    page_size = _require_int(openfda_raw, "page_size", "openfda")
    if page_size <= 0 or page_size > 1000:
        raise ValueError("openfda.page_size must be between 1 and 1000")

    max_skip = _require_int(openfda_raw, "max_skip", "openfda")
    if max_skip < 0:
        raise ValueError("openfda.max_skip must be >= 0")

    max_retries = _require_int(openfda_raw, "max_retries", "openfda")
    if max_retries < 0:
        raise ValueError("openfda.max_retries must be >= 0")

    openfda = OpenFDAConfig(
        base_url=_require_str(openfda_raw, "base_url", "openfda"),
        api_key_env=_require_str(openfda_raw, "api_key_env", "openfda"),
        env_file=_require_str(openfda_raw, "env_file", "openfda"),
        product_type_field=_require_str(openfda_raw, "product_type_field", "openfda"),
        product_type_value=_require_str(openfda_raw, "product_type_value", "openfda"),
        generic_name_field=_require_str(openfda_raw, "generic_name_field", "openfda"),
        page_size=page_size,
        max_skip=max_skip,
        timeout_seconds=_require_float(openfda_raw, "timeout_seconds", "openfda"),
        request_delay_seconds=_require_float(
            openfda_raw, "request_delay_seconds", "openfda"
        ),
        max_retries=max_retries,
        retry_backoff_seconds=_require_float(
            openfda_raw, "retry_backoff_seconds", "openfda"
        ),
        raw_dir=_require_str(openfda_raw, "raw_dir", "openfda"),
        source_subdir=_require_str(openfda_raw, "source_subdir", "openfda"),
        manifest_filename=_require_str(openfda_raw, "manifest_filename", "openfda"),
    )

    drugs_raw = root.get("drugs")
    if not isinstance(drugs_raw, list) or not drugs_raw:
        raise ValueError("Expected non-empty list for 'drugs'")

    seen_names: set[str] = set()
    drugs: list[DrugSpec] = []
    for idx, item in enumerate(drugs_raw):
        entry = _require_mapping(item, f"drugs[{idx}]")
        name = _require_str(entry, "name", f"drugs[{idx}]")
        if name in seen_names:
            raise ValueError(f"Duplicate drug name in config: {name}")
        seen_names.add(name)

        drug_class = _require_str(entry, "class", f"drugs[{idx}]")
        terms_raw = entry.get("generic_name_terms")
        if (
            not isinstance(terms_raw, list)
            or not terms_raw
            or not all(isinstance(t, str) and t.strip() for t in terms_raw)
        ):
            raise ValueError(
                f"Expected non-empty string list 'generic_name_terms' in drugs[{idx}]"
            )
        terms = tuple(t.strip() for t in terms_raw)
        drugs.append(
            DrugSpec(name=name, drug_class=drug_class, generic_name_terms=terms)
        )

    parse_config: ParseConfig | None = None
    if "parse" in root:
        parse_raw = _require_mapping(root.get("parse"), "parse")
        sections_raw = parse_raw.get("sections")
        if (
            not isinstance(sections_raw, list)
            or not sections_raw
            or not all(isinstance(s, str) and s.strip() for s in sections_raw)
        ):
            raise ValueError("Expected non-empty string list 'sections' in parse")
        parse_config = ParseConfig(
            run_dir=_require_str(parse_raw, "run_dir", "parse"),
            output_path=_require_str(parse_raw, "output_path", "parse"),
            metadata_glob=_require_str(parse_raw, "metadata_glob", "parse"),
            sections=tuple(s.strip() for s in sections_raw),
        )

    validate_config: ValidateConfig | None = None
    if "validate" in root:
        val_raw = _require_mapping(root.get("validate"), "validate")
        case_sensitive = val_raw.get("case_sensitive")
        if not isinstance(case_sensitive, bool):
            raise TypeError("Missing or invalid boolean 'case_sensitive' in validate")

        def _str_list(key: str, *, allow_empty: bool = False) -> tuple[str, ...]:
            items = val_raw.get(key)
            if not isinstance(items, list) or (not allow_empty and not items):
                raise ValueError(f"Expected string list '{key}' in validate")
            if not all(isinstance(x, str) and x.strip() for x in items):
                raise ValueError(f"All items in 'validate.{key}' must be non-empty str")
            return tuple(x.strip() for x in items)

        repackagers: tuple[str, ...] = ()
        if "repackagers" in val_raw:
            repackagers = _str_list("repackagers", allow_empty=True)

        preferred_brands: dict[str, PreferredBrandRule] = {}
        if "preferred_brands" in val_raw and val_raw["preferred_brands"] is not None:
            pb_raw = _require_mapping(
                val_raw["preferred_brands"], "validate.preferred_brands"
            )
            for drug_key_raw, rule_raw in pb_raw.items():
                if not isinstance(drug_key_raw, str) or not drug_key_raw.strip():
                    raise ValueError(
                        "Keys in 'validate.preferred_brands' must be non-empty str"
                    )
                rule_map = _require_mapping(
                    rule_raw, f"validate.preferred_brands.{drug_key_raw}"
                )
                brands_raw = rule_map.get("brands")
                if (
                    not isinstance(brands_raw, list)
                    or not brands_raw
                    or not all(isinstance(x, str) and x.strip() for x in brands_raw)
                ):
                    raise ValueError(
                        f"Expected non-empty string list 'brands' for {drug_key_raw}"
                    )
                exclude_raw = rule_map.get("exclude_terms", [])
                if not isinstance(exclude_raw, list) or not all(
                    isinstance(x, str) and x.strip() for x in exclude_raw
                ):
                    raise ValueError(
                        f"Expected string list 'exclude_terms' for {drug_key_raw}"
                    )
                preferred_brands[drug_key_raw.strip().upper()] = PreferredBrandRule(
                    brands=tuple(x.strip() for x in brands_raw),
                    exclude_terms=tuple(x.strip() for x in exclude_raw),
                )

        pinned_set_ids: dict[str, str] = {}
        if "pinned_set_ids" in val_raw and val_raw["pinned_set_ids"] is not None:
            pin_raw = _require_mapping(
                val_raw["pinned_set_ids"], "validate.pinned_set_ids"
            )
            for drug_key_raw, set_id_raw in pin_raw.items():
                if not isinstance(drug_key_raw, str) or not drug_key_raw.strip():
                    raise ValueError(
                        "Keys in 'validate.pinned_set_ids' must be non-empty str"
                    )
                if not isinstance(set_id_raw, str) or not set_id_raw.strip():
                    raise ValueError(
                        f"Expected non-empty set_id string for {drug_key_raw}"
                    )
                pinned_set_ids[drug_key_raw.strip().upper()] = set_id_raw.strip()

        validate_config = ValidateConfig(
            input_path=_require_str(val_raw, "input_path", "validate"),
            output_path=_require_str(val_raw, "output_path", "validate"),
            dropped_path=_require_str(val_raw, "dropped_path", "validate"),
            required_section=_require_str(val_raw, "required_section", "validate"),
            required_phrase=_require_str(val_raw, "required_phrase", "validate"),
            case_sensitive=case_sensitive,
            preferred_application_prefixes=_str_list("preferred_application_prefixes"),
            inactive_ingredients=_str_list("inactive_ingredients", allow_empty=True),
            salt_suffixes=_str_list("salt_suffixes", allow_empty=True),
            repackagers=repackagers,
            preferred_brands=preferred_brands,
            pinned_set_ids=pinned_set_ids,
        )

    return DataConfig(
        openfda=openfda,
        drugs=tuple(drugs),
        parse=parse_config,
        validate=validate_config,
    )


def load_env_file(path: Path) -> dict[str, str]:
    """Read key=value pairs from a .env file without modifying os.environ."""
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            values[key] = value
    return values
