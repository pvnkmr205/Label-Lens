from __future__ import annotations

import json
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

import pytest

from labellens.ingest import (
    DataConfig,
    DrugSpec,
    HttpResponse,
    OpenFDAConfig,
    build_request_url,
    build_search_query,
    ingest_all,
    load_config,
    save_raw_page,
)
from labellens.ingest.config import load_env_file
from labellens.ingest.openfda import PageMetadata


class FakeHttpClient:
    def __init__(self, handler):
        self.handler = handler
        self.urls: list[str] = []

    def get(self, url: str, timeout_seconds: float) -> HttpResponse:
        self.urls.append(url)
        return self.handler(url, timeout_seconds)


def _sample_config(
    raw_dir: Path,
    *,
    page_size: int = 2,
    max_skip: int = 100,
    max_retries: int = 2,
) -> OpenFDAConfig:
    return OpenFDAConfig(
        base_url="https://api.fda.gov/drug/label.json",
        api_key_env="OPENFDA_API_KEY",
        env_file=".env",
        product_type_field="openfda.product_type.exact",
        product_type_value="HUMAN PRESCRIPTION DRUG",
        generic_name_field="openfda.generic_name",
        page_size=page_size,
        max_skip=max_skip,
        timeout_seconds=10.0,
        request_delay_seconds=0.0,
        max_retries=max_retries,
        retry_backoff_seconds=0.0,
        raw_dir=str(raw_dir),
        source_subdir="openfda",
        manifest_filename="manifest.json",
    )


def _query_param(url: str, name: str) -> str | None:
    parsed = urllib.parse.urlparse(url)
    values = urllib.parse.parse_qs(parsed.query).get(name)
    return values[0] if values else None


def test_load_repo_data_config_covers_required_classes():
    config = load_config(Path("configs/data.yaml"))
    classes = {drug.drug_class for drug in config.drugs}
    assert {
        "biguanide",
        "sulfonylurea",
        "thiazolidinedione",
        "dpp4",
        "sglt2",
        "glp1",
        "gip_glp1",
        "meglitinide",
        "alpha_glucosidase",
        "insulin",
        "combination",
    }.issubset(classes)
    assert config.openfda.product_type_value == "HUMAN PRESCRIPTION DRUG"
    assert config.openfda.page_size > 0


def test_build_search_query_single_and_combination(tmp_path: Path):
    cfg = _sample_config(tmp_path)
    single = DrugSpec("metformin", "biguanide", ("metformin",))
    combo = DrugSpec(
        "empagliflozin_linagliptin_metformin",
        "combination",
        ("empagliflozin", "linagliptin", "metformin"),
    )

    assert build_search_query(cfg, single) == (
        'openfda.generic_name:"metformin" AND '
        'openfda.product_type.exact:"HUMAN PRESCRIPTION DRUG"'
    )
    assert build_search_query(cfg, combo) == (
        'openfda.generic_name:"empagliflozin" AND '
        'openfda.generic_name:"linagliptin" AND '
        'openfda.generic_name:"metformin" AND '
        'openfda.product_type.exact:"HUMAN PRESCRIPTION DRUG"'
    )


def test_build_request_url_redacts_api_key(tmp_path: Path):
    cfg = _sample_config(tmp_path)
    full_url, redacted_url = build_request_url(
        cfg, 'openfda.generic_name:"metformin"', limit=2, skip=4, api_key="secret-123"
    )
    assert "api_key=secret-123" in full_url
    assert "secret-123" not in redacted_url
    assert "api_key" not in redacted_url


def test_load_env_file_parses_values(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n\nOPENFDA_API_KEY=\"abc123\"\nexport OTHER='xyz'\nPLAIN=val\n",
        encoding="utf-8",
    )
    parsed = load_env_file(env_file)
    assert parsed == {
        "OPENFDA_API_KEY": "abc123",
        "OTHER": "xyz",
        "PLAIN": "val",
    }


def test_ingest_all_paginates_saves_untouched_bytes_and_hides_key(tmp_path: Path):
    secret = "SUPER-SECRET-TEST-KEY"
    raw_pages = {
        "0": b'{  "meta": {"results": {"skip": 0, "limit": 2, "total": 5}}, "results": [{"id": "a"}, {"id": "b"}] }\n',
        "2": b'{"meta":{"results":{"skip":2,"limit":2,"total":5}},"results":[{"id":"c"},{"id":"d"}]}',
        "4": b'{"meta":{"results":{"skip":4,"limit":2,"total":5}},"results":[{"id":"e"}]}',
    }

    def handler(url: str, timeout: float) -> HttpResponse:
        assert _query_param(url, "api_key") == secret
        skip = _query_param(url, "skip") or "0"
        return HttpResponse(status_code=200, body=raw_pages[skip])

    client = FakeHttpClient(handler)
    data_cfg = DataConfig(
        openfda=_sample_config(tmp_path, page_size=2),
        drugs=(DrugSpec("metformin", "biguanide", ("metformin",)),),
    )

    fixed_now = datetime(2026, 12, 22, 9, 0, 0, tzinfo=UTC)
    report = ingest_all(
        data_cfg,
        client=client,
        api_key=secret,
        raw_dir_override=tmp_path / "raw",
        run_id="run_test",
        sleep_fn=lambda _: None,
        now_fn=lambda: fixed_now,
    )

    assert len(client.urls) == 3
    assert report.total_records_fetched == 5
    assert report.no_results_drugs == []
    assert report.failed_drugs == []
    assert report.used_api_key is True

    run_dir = Path(report.run_dir)
    for page_idx, skip in enumerate(("0", "2", "4"), start=1):
        raw_file = run_dir / "metformin" / f"page_{page_idx:04d}.json"
        meta_file = run_dir / "metformin" / f"page_{page_idx:04d}.meta.json"
        assert raw_file.read_bytes() == raw_pages[skip]
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        assert meta["fetched_at"] == "2026-12-22T09:00:00Z"
        assert meta["skip"] == int(skip)
        assert meta["total_reported"] == 5
        assert meta["drug_name"] == "metformin"
        assert secret not in meta_file.read_text(encoding="utf-8")

    manifest_text = (run_dir / "manifest.json").read_text(encoding="utf-8")
    assert secret not in manifest_text


def test_never_overwrites_existing_raw_file(tmp_path: Path):
    drug_dir = tmp_path / "metformin"
    meta = PageMetadata(
        drug_name="metformin",
        drug_class="biguanide",
        search_query='openfda.generic_name:"metformin"',
        request_url="https://api.fda.gov/drug/label.json?search=test",
        page=1,
        skip=0,
        limit=100,
        status_code=200,
        fetched_at="2026-12-22T09:00:00Z",
        raw_file="page_0001.json",
        content_type="application/json",
        byte_count=2,
        sha256="abc",
        records_returned=0,
        total_reported=0,
    )
    save_raw_page(drug_dir, 1, b"{}", meta)
    with pytest.raises(FileExistsError):
        save_raw_page(drug_dir, 1, b'{"new":true}', meta)
    assert (drug_dir / "page_0001.json").read_bytes() == b"{}"


def test_second_run_uses_new_run_dir_without_overwriting(tmp_path: Path):
    body = b'{"meta":{"results":{"skip":0,"limit":2,"total":1}},"results":[{"id":"x"}]}'
    client = FakeHttpClient(lambda url, timeout: HttpResponse(200, body))
    data_cfg = DataConfig(
        openfda=_sample_config(tmp_path, page_size=2),
        drugs=(DrugSpec("acarbose", "alpha_glucosidase", ("acarbose",)),),
    )

    first = ingest_all(
        data_cfg,
        client=client,
        api_key="",
        raw_dir_override=tmp_path / "raw",
        run_id="same_id",
    )
    second = ingest_all(
        data_cfg,
        client=client,
        api_key="",
        raw_dir_override=tmp_path / "raw",
        run_id="same_id",
    )
    assert first.run_dir != second.run_dir
    assert (Path(first.run_dir) / "acarbose" / "page_0001.json").read_bytes() == body
    assert (Path(second.run_dir) / "acarbose" / "page_0001.json").read_bytes() == body


def test_404_recorded_as_no_results_and_retries_and_errors_isolated(tmp_path: Path):
    secret = "SECRET-ERR-KEY"
    attempts = {"flaky": 0}

    def handler(url: str, timeout: float) -> HttpResponse:
        search = _query_param(url, "search") or ""
        if '"missing"' in search:
            return HttpResponse(404, b'{"error":{"code":"NOT_FOUND"}}')
        if '"flaky"' in search:
            attempts["flaky"] += 1
            if attempts["flaky"] == 1:
                return HttpResponse(429, b'{"error":{"code":"TOO_MANY_REQUESTS"}}')
            return HttpResponse(
                200,
                b'{"meta":{"results":{"total":1}},"results":[{"id":"ok"}]}',
            )
        if '"boom"' in search:
            raise OSError(f"boom while calling {url}")
        raise AssertionError(f"Unexpected URL: {url}")

    client = FakeHttpClient(handler)
    data_cfg = DataConfig(
        openfda=_sample_config(tmp_path, page_size=2, max_retries=1),
        drugs=(
            DrugSpec("missing", "dpp4", ("missing",)),
            DrugSpec("flaky", "sglt2", ("flaky",)),
            DrugSpec("boom", "glp1", ("boom",)),
        ),
    )

    report = ingest_all(
        data_cfg,
        client=client,
        api_key=secret,
        raw_dir_override=tmp_path / "raw",
        run_id="mixed",
        sleep_fn=lambda _: None,
    )

    assert report.no_results_drugs == ["missing"]
    assert report.failed_drugs == ["boom"]
    assert report.total_records_fetched == 1
    assert attempts["flaky"] == 2

    manifest_text = (Path(report.run_dir) / "manifest.json").read_text(encoding="utf-8")
    assert secret not in manifest_text
    assert (
        Path(report.run_dir) / "missing" / "page_0001.json"
    ).read_bytes() == b'{"error":{"code":"NOT_FOUND"}}'


def test_max_skip_sets_truncated_flag(tmp_path: Path):
    def handler(url: str, timeout: float) -> HttpResponse:
        skip = int(_query_param(url, "skip") or "0")
        body = json.dumps(
            {
                "meta": {"results": {"skip": skip, "limit": 2, "total": 10}},
                "results": [{"id": f"{skip}-1"}, {"id": f"{skip}-2"}],
            }
        ).encode("utf-8")
        return HttpResponse(200, body)

    client = FakeHttpClient(handler)
    data_cfg = DataConfig(
        openfda=_sample_config(tmp_path, page_size=2, max_skip=2),
        drugs=(DrugSpec("metformin", "biguanide", ("metformin",)),),
    )

    report = ingest_all(
        data_cfg,
        client=client,
        api_key="",
        raw_dir_override=tmp_path / "raw",
        run_id="trunc",
        sleep_fn=lambda _: None,
    )

    result = report.results[0]
    assert result.records_fetched == 4
    assert result.pages_saved == 2
    assert result.truncated is True
    assert result.status == "error"
    assert report.failed_drugs == ["metformin"]


def test_404_after_first_page_marks_query_failed(tmp_path: Path):
    def handler(url: str, timeout: float) -> HttpResponse:
        skip = int(_query_param(url, "skip") or "0")
        if skip == 0:
            return HttpResponse(
                200,
                b'{"meta":{"results":{"skip":0,"limit":2,"total":5}},'
                b'"results":[{"id":"a"},{"id":"b"}]}',
            )
        return HttpResponse(404, b'{"error":{"code":"NOT_FOUND"}}')

    client = FakeHttpClient(handler)
    data_cfg = DataConfig(
        openfda=_sample_config(tmp_path, page_size=2),
        drugs=(DrugSpec("metformin", "biguanide", ("metformin",)),),
    )

    report = ingest_all(
        data_cfg,
        client=client,
        api_key="",
        raw_dir_override=tmp_path / "raw",
        run_id="late404",
        sleep_fn=lambda _: None,
    )

    result = report.results[0]
    assert result.status == "error"
    assert result.records_fetched == 2
    assert result.total_reported == 5
    assert "404" in (result.error or "")
    assert report.no_results_drugs == []
    assert report.failed_drugs == ["metformin"]


def test_fewer_records_than_reported_total_marks_query_failed(tmp_path: Path):
    def handler(url: str, timeout: float) -> HttpResponse:
        skip = int(_query_param(url, "skip") or "0")
        if skip == 0:
            return HttpResponse(
                200,
                b'{"meta":{"results":{"skip":0,"limit":2,"total":5}},'
                b'"results":[{"id":"a"},{"id":"b"}]}',
            )
        return HttpResponse(
            200,
            b'{"meta":{"results":{"skip":2,"limit":2,"total":5}},"results":[]}',
        )

    client = FakeHttpClient(handler)
    data_cfg = DataConfig(
        openfda=_sample_config(tmp_path, page_size=2),
        drugs=(DrugSpec("metformin", "biguanide", ("metformin",)),),
    )

    report = ingest_all(
        data_cfg,
        client=client,
        api_key="",
        raw_dir_override=tmp_path / "raw",
        run_id="short_total",
        sleep_fn=lambda _: None,
    )

    result = report.results[0]
    assert result.status == "error"
    assert result.records_fetched == 2
    assert result.total_reported == 5
    assert "fewer than reported total" in (result.error or "")
    assert report.failed_drugs == ["metformin"]
