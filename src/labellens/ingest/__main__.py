from __future__ import annotations

import argparse
import sys
from pathlib import Path

from labellens.ingest.config import load_config
from labellens.ingest.openfda import ingest_all


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pull raw FDA drug labels from openFDA into data/raw."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/data.yaml"),
        help="Path to YAML configuration file.",
    )
    args = parser.parse_args(argv)

    config = load_config(args.config)
    report = ingest_all(config)

    print(f"Run ID: {report.run_id}")
    print(f"Output directory: {report.run_dir}")
    print(f"API key loaded: {report.used_api_key}")
    print(
        f"Total records fetched (across queries, un-deduplicated): {report.total_records_fetched}"
    )
    print("\nRecords per drug:")
    for result in report.results:
        extra = ""
        if result.truncated:
            extra = " [TRUNCATED at max_skip]"
        elif result.status == "error":
            extra = f" [ERROR: {result.error}]"
        elif result.status == "no_results":
            extra = " [no results]"
        print(
            f"  {result.drug_name:36s} ({result.drug_class:17s}): "
            f"{result.records_fetched:4d} records ({result.pages_saved} page(s)){extra}"
        )

    print(
        f"\nDrugs with no results ({len(report.no_results_drugs)}): {report.no_results_drugs}"
    )
    print(f"Failed drugs ({len(report.failed_drugs)}): {report.failed_drugs}")
    return 1 if report.failed_drugs else 0


if __name__ == "__main__":
    sys.exit(main())
