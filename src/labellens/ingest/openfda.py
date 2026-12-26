from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from labellens.ingest.config import DataConfig, DrugSpec, OpenFDAConfig, load_env_file

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_SAFE_SLUG_RE = re.compile(r"[^a-zA-Z0-9._-]+")


@dataclass(frozen=True)
class HttpResponse:
    status_code: int
    body: bytes
    content_type: str = "application/json"


class HttpClient(Protocol):
    def get(self, url: str, timeout_seconds: float) -> HttpResponse: ...


class UrllibHttpClient:
    """Minimal stdlib HTTP client that returns HTTP error bodies intact."""

    def get(self, url: str, timeout_seconds: float) -> HttpResponse:
        request = urllib.request.Request(
            url, headers={"Accept": "application/json"}, method="GET"
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as resp:
                return HttpResponse(
                    status_code=int(resp.status),
                    body=resp.read(),
                    content_type=resp.headers.get("Content-Type", "application/json"),
                )
        except urllib.error.HTTPError as exc:
            body = exc.read() if exc.fp is not None else b""
            return HttpResponse(
                status_code=int(exc.code),
                body=body,
                content_type=(
                    exc.headers.get("Content-Type", "application/json")
                    if exc.headers is not None
                    else "application/json"
                ),
            )


@dataclass(frozen=True)
class PageMetadata:
    drug_name: str
    drug_class: str
    search_query: str
    request_url: str
    page: int
    skip: int
    limit: int
    status_code: int
    fetched_at: str
    raw_file: str
    content_type: str
    byte_count: int
    sha256: str
    records_returned: int
    total_reported: int | None


@dataclass(frozen=True)
class DrugIngestResult:
    drug_name: str
    drug_class: str
    search_query: str
    status: str  # "ok", "no_results", or "error"
    records_fetched: int
    total_reported: int | None
    pages_saved: int
    truncated: bool
    raw_files: list[str]
    metadata_files: list[str]
    error: str | None = None


@dataclass(frozen=True)
class IngestReport:
    run_id: str
    run_dir: str
    fetched_at: str
    used_api_key: bool
    total_records_fetched: int
    results: list[DrugIngestResult]
    no_results_drugs: list[str]
    failed_drugs: list[str]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_iso(now: datetime | None = None) -> str:
    ts = now if now is not None else _utc_now()
    return ts.isoformat().replace("+00:00", "Z")


def _sanitize_slug(name: str) -> str:
    slug = _SAFE_SLUG_RE.sub("_", name.strip()).strip("._-")
    if not slug:
        raise ValueError(f"Invalid drug slug derived from {name!r}")
    return slug


def _redact_secret(text: str, secret: str | None) -> str:
    if not secret:
        return text
    redacted = text.replace(secret, "[REDACTED]")
    encoded = urllib.parse.quote(secret, safe="")
    if encoded and encoded != secret:
        redacted = redacted.replace(encoded, "[REDACTED]")
    return redacted


def read_api_key(config: OpenFDAConfig, env_path: Path | None = None) -> str | None:
    """Read OPENFDA_API_KEY from .env (preferred) or process environment."""
    dotenv_path = env_path if env_path is not None else Path(config.env_file)
    dotenv_values = load_env_file(dotenv_path)
    value = dotenv_values.get(config.api_key_env) or os.environ.get(config.api_key_env)
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def build_search_query(config: OpenFDAConfig, drug: DrugSpec) -> str:
    """Build a prescription-only openFDA search expression for a drug."""
    clauses = [
        f'{config.generic_name_field}:"{term}"' for term in drug.generic_name_terms
    ]
    clauses.append(f'{config.product_type_field}:"{config.product_type_value}"')
    return " AND ".join(clauses)


def build_request_url(
    config: OpenFDAConfig,
    search_query: str,
    limit: int,
    skip: int,
    api_key: str | None = None,
) -> tuple[str, str]:
    """Return (request_url_with_key_if_present, redacted_url_without_key)."""
    public_params = {
        "search": search_query,
        "limit": str(limit),
        "skip": str(skip),
    }
    redacted_url = f"{config.base_url}?{urllib.parse.urlencode(public_params)}"
    if not api_key:
        return redacted_url, redacted_url
    full_params = {**public_params, "api_key": api_key}
    full_url = f"{config.base_url}?{urllib.parse.urlencode(full_params)}"
    return full_url, redacted_url


def make_run_dir(raw_root: Path, source_subdir: str, run_id: str | None = None) -> Path:
    """Create a unique run directory so raw files are never overwritten."""
    base_id = run_id or _utc_now().strftime("%Y%m%dT%H%M%SZ")
    parent = raw_root / source_subdir
    parent.mkdir(parents=True, exist_ok=True)
    candidate = parent / base_id
    suffix = 1
    while candidate.exists():
        candidate = parent / f"{base_id}_{suffix:02d}"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def _write_exclusive(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as fh:
        fh.write(data)


def save_raw_page(
    drug_dir: Path,
    page: int,
    body: bytes,
    metadata: PageMetadata,
) -> tuple[Path, Path]:
    """Save untouched response bytes and a separate metadata JSON file.

    Uses exclusive creation ('xb') so an existing raw or metadata file can
    never be overwritten.
    """
    raw_path = drug_dir / f"page_{page:04d}.json"
    meta_path = drug_dir / f"page_{page:04d}.meta.json"
    _write_exclusive(raw_path, body)
    meta_bytes = (json.dumps(asdict(metadata), indent=2) + "\n").encode("utf-8")
    _write_exclusive(meta_path, meta_bytes)
    return raw_path, meta_path


def _extract_pagination_counts(body: bytes) -> tuple[int, int | None]:
    """Inspect only meta.results.total and len(results) for pagination."""
    payload = json.loads(body.decode("utf-8"))
    results = payload.get("results")
    records_returned = len(results) if isinstance(results, list) else 0
    total_raw = payload.get("meta", {}).get("results", {}).get("total")
    total_reported = total_raw if isinstance(total_raw, int) else None
    return records_returned, total_reported


def _fetch_with_retries(
    client: HttpClient,
    url: str,
    config: OpenFDAConfig,
    api_key: str | None,
    sleep_fn: Callable[[float], None],
) -> HttpResponse:
    last_error: str | None = None
    for attempt in range(config.max_retries + 1):
        try:
            response = client.get(url, config.timeout_seconds)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = _redact_secret(str(exc), api_key)
            if attempt < config.max_retries:
                sleep_fn(config.retry_backoff_seconds * (2**attempt))
                continue
            raise RuntimeError(f"Request failed: {last_error}") from None

        if response.status_code in _RETRYABLE_STATUS_CODES:
            last_error = f"HTTP {response.status_code}"
            if attempt < config.max_retries:
                sleep_fn(config.retry_backoff_seconds * (2**attempt))
                continue
        return response

    raise RuntimeError(f"Request failed: {last_error or 'unknown error'}")


def _relative_or_str(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def fetch_drug_pages(
    config: OpenFDAConfig,
    drug: DrugSpec,
    run_dir: Path,
    client: HttpClient,
    api_key: str | None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], datetime] = _utc_now,
) -> DrugIngestResult:
    """Fetch and persist every raw page for a single drug query."""
    search_query = build_search_query(config, drug)
    drug_dir = run_dir / _sanitize_slug(drug.name)
    raw_files: list[str] = []
    metadata_files: list[str] = []

    skip = 0
    page = 1
    total_fetched = 0
    total_reported: int | None = None
    truncated = False

    while True:
        full_url, redacted_url = build_request_url(
            config=config,
            search_query=search_query,
            limit=config.page_size,
            skip=skip,
            api_key=api_key,
        )
        try:
            response = _fetch_with_retries(
                client=client,
                url=full_url,
                config=config,
                api_key=api_key,
                sleep_fn=sleep_fn,
            )
        except RuntimeError as exc:
            return DrugIngestResult(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                status="error",
                records_fetched=total_fetched,
                total_reported=total_reported,
                pages_saved=len(raw_files),
                truncated=truncated,
                raw_files=raw_files,
                metadata_files=metadata_files,
                error=_redact_secret(str(exc), api_key),
            )

        fetched_at = _utc_iso(now_fn())
        raw_filename = f"page_{page:04d}.json"
        sha256 = hashlib.sha256(response.body).hexdigest()

        if response.status_code == 404:
            # openFDA returns HTTP 404 when a search has zero matches.
            meta = PageMetadata(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                request_url=redacted_url,
                page=page,
                skip=skip,
                limit=config.page_size,
                status_code=response.status_code,
                fetched_at=fetched_at,
                raw_file=raw_filename,
                content_type=response.content_type,
                byte_count=len(response.body),
                sha256=sha256,
                records_returned=0,
                total_reported=0,
            )
            raw_path, meta_path = save_raw_page(drug_dir, page, response.body, meta)
            raw_files.append(_relative_or_str(raw_path, run_dir))
            metadata_files.append(_relative_or_str(meta_path, run_dir))
            if page > 1:
                return DrugIngestResult(
                    drug_name=drug.name,
                    drug_class=drug.drug_class,
                    search_query=search_query,
                    status="error",
                    records_fetched=total_fetched,
                    total_reported=total_reported,
                    pages_saved=len(raw_files),
                    truncated=truncated,
                    raw_files=raw_files,
                    metadata_files=metadata_files,
                    error=(
                        f"HTTP 404 on page {page} (skip={skip}) after previous "
                        f"page(s) for {redacted_url}"
                    ),
                )
            return DrugIngestResult(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                status="no_results",
                records_fetched=0,
                total_reported=0,
                pages_saved=len(raw_files),
                truncated=truncated,
                raw_files=raw_files,
                metadata_files=metadata_files,
            )

        if response.status_code != 200:
            meta = PageMetadata(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                request_url=redacted_url,
                page=page,
                skip=skip,
                limit=config.page_size,
                status_code=response.status_code,
                fetched_at=fetched_at,
                raw_file=raw_filename,
                content_type=response.content_type,
                byte_count=len(response.body),
                sha256=sha256,
                records_returned=0,
                total_reported=total_reported,
            )
            raw_path, meta_path = save_raw_page(drug_dir, page, response.body, meta)
            raw_files.append(_relative_or_str(raw_path, run_dir))
            metadata_files.append(_relative_or_str(meta_path, run_dir))
            return DrugIngestResult(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                status="error",
                records_fetched=total_fetched,
                total_reported=total_reported,
                pages_saved=len(raw_files),
                truncated=truncated,
                raw_files=raw_files,
                metadata_files=metadata_files,
                error=f"HTTP {response.status_code} for {redacted_url}",
            )

        try:
            records_returned, page_total = _extract_pagination_counts(response.body)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            meta = PageMetadata(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                request_url=redacted_url,
                page=page,
                skip=skip,
                limit=config.page_size,
                status_code=response.status_code,
                fetched_at=fetched_at,
                raw_file=raw_filename,
                content_type=response.content_type,
                byte_count=len(response.body),
                sha256=sha256,
                records_returned=0,
                total_reported=total_reported,
            )
            raw_path, meta_path = save_raw_page(drug_dir, page, response.body, meta)
            raw_files.append(_relative_or_str(raw_path, run_dir))
            metadata_files.append(_relative_or_str(meta_path, run_dir))
            return DrugIngestResult(
                drug_name=drug.name,
                drug_class=drug.drug_class,
                search_query=search_query,
                status="error",
                records_fetched=total_fetched,
                total_reported=total_reported,
                pages_saved=len(raw_files),
                truncated=truncated,
                raw_files=raw_files,
                metadata_files=metadata_files,
                error=f"Invalid JSON response: {_redact_secret(str(exc), api_key)}",
            )

        if page_total is not None:
            total_reported = page_total

        meta = PageMetadata(
            drug_name=drug.name,
            drug_class=drug.drug_class,
            search_query=search_query,
            request_url=redacted_url,
            page=page,
            skip=skip,
            limit=config.page_size,
            status_code=response.status_code,
            fetched_at=fetched_at,
            raw_file=raw_filename,
            content_type=response.content_type,
            byte_count=len(response.body),
            sha256=sha256,
            records_returned=records_returned,
            total_reported=total_reported,
        )
        raw_path, meta_path = save_raw_page(drug_dir, page, response.body, meta)
        raw_files.append(_relative_or_str(raw_path, run_dir))
        metadata_files.append(_relative_or_str(meta_path, run_dir))

        total_fetched += records_returned

        if records_returned == 0:
            break
        if total_reported is not None and skip + records_returned >= total_reported:
            break
        if total_reported is None and records_returned < config.page_size:
            break

        next_skip = skip + config.page_size
        if next_skip > config.max_skip:
            truncated = True
            break

        skip = next_skip
        page += 1
        if config.request_delay_seconds > 0:
            sleep_fn(config.request_delay_seconds)

    if total_reported is not None and total_fetched < total_reported:
        return DrugIngestResult(
            drug_name=drug.name,
            drug_class=drug.drug_class,
            search_query=search_query,
            status="error",
            records_fetched=total_fetched,
            total_reported=total_reported,
            pages_saved=len(raw_files),
            truncated=truncated,
            raw_files=raw_files,
            metadata_files=metadata_files,
            error=(
                f"Fetched {total_fetched} records, fewer than reported total "
                f"{total_reported}"
            ),
        )

    status = "no_results" if total_fetched == 0 else "ok"
    return DrugIngestResult(
        drug_name=drug.name,
        drug_class=drug.drug_class,
        search_query=search_query,
        status=status,
        records_fetched=total_fetched,
        total_reported=total_reported,
        pages_saved=len(raw_files),
        truncated=truncated,
        raw_files=raw_files,
        metadata_files=metadata_files,
    )


def ingest_all(
    data_config: DataConfig,
    client: HttpClient | None = None,
    api_key: str | None = None,
    env_path: Path | None = None,
    raw_dir_override: Path | None = None,
    run_id: str | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], datetime] = _utc_now,
) -> IngestReport:
    """Pull raw openFDA drug labels for every drug listed in DataConfig."""
    openfda = data_config.openfda
    http_client = client if client is not None else UrllibHttpClient()
    resolved_key = (
        api_key if api_key is not None else read_api_key(openfda, env_path=env_path)
    )

    raw_root = (
        raw_dir_override if raw_dir_override is not None else Path(openfda.raw_dir)
    )
    run_dir = make_run_dir(raw_root, openfda.source_subdir, run_id=run_id)
    started_at = _utc_iso(now_fn())

    results: list[DrugIngestResult] = []
    for index, drug in enumerate(data_config.drugs):
        if index > 0 and openfda.request_delay_seconds > 0:
            sleep_fn(openfda.request_delay_seconds)
        result = fetch_drug_pages(
            config=openfda,
            drug=drug,
            run_dir=run_dir,
            client=http_client,
            api_key=resolved_key,
            sleep_fn=sleep_fn,
            now_fn=now_fn,
        )
        results.append(result)

    no_results_drugs = [r.drug_name for r in results if r.status == "no_results"]
    failed_drugs = [r.drug_name for r in results if r.status == "error"]
    total_records = sum(r.records_fetched for r in results)

    report = IngestReport(
        run_id=run_dir.name,
        run_dir=run_dir.as_posix(),
        fetched_at=started_at,
        used_api_key=bool(resolved_key),
        total_records_fetched=total_records,
        results=results,
        no_results_drugs=no_results_drugs,
        failed_drugs=failed_drugs,
    )

    manifest_path = run_dir / openfda.manifest_filename
    manifest_bytes = (json.dumps(asdict(report), indent=2) + "\n").encode("utf-8")
    _write_exclusive(manifest_path, manifest_bytes)
    return report
