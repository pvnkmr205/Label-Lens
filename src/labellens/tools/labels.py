from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml
from pydantic import BaseModel, ConfigDict, Field

from labellens.index.bm25 import load_bm25_config
from labellens.index.chunk import ChunkRecord
from labellens.index.dense import SearchResult, load_index_config
from labellens.index.hybrid import load_hybrid_config, load_hybrid_index
from labellens.ingest.config import load_config as load_data_config
from labellens.ingest.parse import LabelRecord
from labellens.ingest.validate import drug_key, format_drug_name

DEFAULT_TOOLS_CONFIG_PATH = Path("configs/tools.yaml")
_IGNORED_GENERIC_ALIASES = frozenset({"water", "water injection", "diluent"})


class HybridRetrieverProtocol(Protocol):
    def search(
        self,
        question: str,
        *,
        top_k: int | None = None,
        label_id: str | None = None,
    ) -> list[SearchResult]: ...


@dataclass(frozen=True)
class ToolsConfig:
    index_config_path: str
    data_config_path: str
    corpus_path: str
    chunks_path: str
    search_top_k: int
    max_search_top_k: int
    max_section_chunks: int
    max_drugs: int


class DrugEntry(BaseModel):
    """Canonical drug identifier entry returned by list_drugs and tool matches."""

    model_config = ConfigDict(frozen=True)

    generic_name: str
    brand_name: str
    brand_names: list[str] = Field(default_factory=list)
    label_id: str


class ListDrugsResult(BaseModel):
    """Typed output of list_drugs()."""

    model_config = ConfigDict(frozen=True)

    drugs: list[DrugEntry] = Field(default_factory=list)
    total_count: int = Field(ge=0)
    truncated: bool = False
    reason: str | None = None


class SearchHit(BaseModel):
    """One ranked chunk hit returned by search_labels()."""

    model_config = ConfigDict(frozen=True)

    rank: int = Field(ge=1)
    score: float
    chunk_id: str
    label_id: str
    drug: str
    brand: str
    section: str
    chunk_index: int = Field(ge=0)
    text: str


class SearchLabelsResult(BaseModel):
    """Typed output of search_labels()."""

    model_config = ConfigDict(frozen=True)

    query: str
    drug_filter: str | None = None
    matched_drug: DrugEntry | None = None
    hits: list[SearchHit] = Field(default_factory=list)
    truncated: bool = False
    reason: str | None = None


class SectionChunk(BaseModel):
    """One ordered chunk returned by get_section()."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    label_id: str
    drug: str
    brand: str
    section: str
    chunk_index: int = Field(ge=0)
    token_count: int = Field(ge=0)
    text: str


class SectionResult(BaseModel):
    """Typed output of get_section()."""

    model_config = ConfigDict(frozen=True)

    drug: str
    section: str
    matched_drug: DrugEntry | None = None
    chunks: list[SectionChunk] = Field(default_factory=list)
    truncated: bool = False
    reason: str | None = None


def _require_mapping(data: Any, context: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise TypeError(f"Expected mapping for {context}")
    return data


def _require_str(mapping: dict[str, Any], key: str, context: str) -> str:
    value = mapping.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid string '{key}' in {context}")
    return value.strip()


def _require_positive_int(mapping: dict[str, Any], key: str, context: str) -> int:
    value = mapping.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"Expected integer >= 1 for '{key}' in {context}")
    return value


def load_tools_config(path: Path = DEFAULT_TOOLS_CONFIG_PATH) -> ToolsConfig:
    """Load tool settings and limits from configs/tools.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("tools"), "tools")

    search_top_k = _require_positive_int(cfg, "search_top_k", "tools")
    max_search_top_k = _require_positive_int(cfg, "max_search_top_k", "tools")
    max_section_chunks = _require_positive_int(cfg, "max_section_chunks", "tools")
    max_drugs = _require_positive_int(cfg, "max_drugs", "tools")

    if search_top_k > max_search_top_k:
        raise ValueError("tools.search_top_k cannot exceed tools.max_search_top_k")

    return ToolsConfig(
        index_config_path=_require_str(cfg, "index_config_path", "tools"),
        data_config_path=_require_str(cfg, "data_config_path", "tools"),
        corpus_path=_require_str(cfg, "corpus_path", "tools"),
        chunks_path=_require_str(cfg, "chunks_path", "tools"),
        search_top_k=search_top_k,
        max_search_top_k=max_search_top_k,
        max_section_chunks=max_section_chunks,
        max_drugs=max_drugs,
    )


def _norm_name(value: str) -> str:
    return " ".join(value.strip().split()).casefold()


class LabelToolkit:
    """Backing data & hybrid retriever used by list_drugs, search_labels, get_section."""

    def __init__(
        self,
        *,
        config: ToolsConfig,
        entries: Sequence[DrugEntry],
        aliases_by_label: dict[str, set[str]],
        chunks: Sequence[ChunkRecord],
        hybrid_index: HybridRetrieverProtocol,
        corpus_records: Sequence[LabelRecord] | None = None,
    ) -> None:
        self.config = config
        self._entries = sorted(
            entries, key=lambda e: (e.generic_name, e.brand_name, e.label_id)
        )
        self._exact_lookup: dict[str, DrugEntry] = {}
        for entry in self._entries:
            keys = set(aliases_by_label.get(entry.label_id, set()))
            keys.add(_norm_name(entry.generic_name))
            keys.add(_norm_name(entry.brand_name))
            for b in entry.brand_names:
                nb = _norm_name(b)
                if nb:
                    keys.add(nb)
            for k in keys:
                self._exact_lookup.setdefault(k, entry)

        self._entries_by_label: dict[str, DrugEntry] = {
            e.label_id: e for e in self._entries
        }
        self._sections_by_label: dict[str, dict[str, list[ChunkRecord]]] = defaultdict(
            lambda: defaultdict(list)
        )
        records_by_id = (
            {r.id: r for r in corpus_records} if corpus_records is not None else None
        )
        for chunk in chunks:
            entry = self._entries_by_label.get(chunk.label_id)
            if entry is not None and (
                chunk.drug != entry.generic_name or chunk.brand != entry.brand_name
            ):
                raise ValueError(
                    f"Source details disagree with chunk {chunk.chunk_id!r}: "
                    f"chunk=({chunk.drug!r}, {chunk.brand!r}) vs "
                    f"corpus=({entry.generic_name!r}, {entry.brand_name!r})"
                )
            if records_by_id is not None:
                rec = records_by_id.get(chunk.label_id)
                if rec is None:
                    raise ValueError(
                        f"Missing corpus source details for chunk {chunk.chunk_id!r} "
                        f"(label_id={chunk.label_id!r})"
                    )
                if (
                    chunk.set_id != rec.set_id
                    or chunk.effective_time != rec.effective_time
                ):
                    raise ValueError(
                        f"Source details disagree with chunk {chunk.chunk_id!r}: "
                        f"chunk=(set_id={chunk.set_id!r}, effective_time={chunk.effective_time!r}) vs "
                        f"corpus=(set_id={rec.set_id!r}, effective_time={rec.effective_time!r})"
                    )
            self._sections_by_label[chunk.label_id][chunk.section.lower()].append(chunk)
        for sec_map in self._sections_by_label.values():
            for sec_chunks in sec_map.values():
                sec_chunks.sort(key=lambda c: (c.chunk_index, c.chunk_id))

        self._chunks_by_id: dict[str, ChunkRecord] = {c.chunk_id: c for c in chunks}
        self._known_sections: frozenset[str] = frozenset(
            c.section.lower() for c in chunks
        )
        self._hybrid = hybrid_index

    def get_chunk(self, chunk_id: str) -> ChunkRecord | None:
        """Return full ChunkRecord metadata by chunk_id, if present."""
        return self._chunks_by_id.get(chunk_id)

    def has_drug(self, drug: str) -> bool:
        """Return True if drug matches an exact corpus drug or brand name."""
        return _norm_name(drug) in self._exact_lookup

    def has_section(self, section: str) -> bool:
        """Return True if section matches a section present in corpus chunks."""
        return section.strip().lower() in self._known_sections

    @classmethod
    def from_config(cls, config_path: Path = DEFAULT_TOOLS_CONFIG_PATH) -> LabelToolkit:
        config = load_tools_config(config_path)
        data_cfg = load_data_config(Path(config.data_config_path))
        if data_cfg.validate is None:
            raise ValueError(f"Missing validate section in {config.data_config_path}")
        validate_cfg = data_cfg.validate
        corpus_path = Path(config.corpus_path)
        chunks_path = Path(config.chunks_path)
        if not corpus_path.is_file():
            raise FileNotFoundError(f"Corpus file not found: {corpus_path}")
        if not chunks_path.is_file():
            raise FileNotFoundError(f"Chunks file not found: {chunks_path}")

        idx_cfg_path = Path(config.index_config_path)
        index_cfg = load_index_config(idx_cfg_path)
        if chunks_path.resolve() != Path(index_cfg.chunks_path).resolve():
            raise ValueError(
                f"tools.chunks_path ({chunks_path}) does not match index.chunks_path ({index_cfg.chunks_path})"
            )
        if (
            index_cfg.corpus_path is not None
            and corpus_path.resolve() != Path(index_cfg.corpus_path).resolve()
        ):
            raise ValueError(
                f"tools.corpus_path ({corpus_path}) does not match index.corpus_path ({index_cfg.corpus_path})"
            )
        bm25_cfg = load_bm25_config(idx_cfg_path)
        hybrid_cfg = load_hybrid_config(idx_cfg_path)
        hybrid_index = load_hybrid_index(
            index_cfg,
            bm25_cfg,
            hybrid_cfg,
            corpus_path_override=corpus_path,
        )

        records = [
            LabelRecord.model_validate_json(line)
            for line in corpus_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        entries: list[DrugEntry] = []
        aliases_by_label: dict[str, set[str]] = {}
        for rec in records:
            active = drug_key(
                rec.substance_names,
                salt_suffixes=validate_cfg.salt_suffixes,
                inactive_ingredients=validate_cfg.inactive_ingredients,
            )
            generic = format_drug_name(active) if active else "UNKNOWN"
            brand_joined = "; ".join(rec.brand_names) if rec.brand_names else ""
            entries.append(
                DrugEntry(
                    generic_name=generic,
                    brand_name=brand_joined,
                    brand_names=list(rec.brand_names),
                    label_id=rec.id,
                )
            )
            aliases = {_norm_name(generic), _norm_name(brand_joined)}
            for b in rec.brand_names:
                nb = _norm_name(b)
                if nb:
                    aliases.add(nb)
            for g in rec.generic_names:
                ng = _norm_name(g)
                if ng and ng not in _IGNORED_GENERIC_ALIASES:
                    aliases.add(ng)
            aliases.discard("")
            aliases_by_label[rec.id] = aliases

        chunks = hybrid_index.chunks

        return cls(
            config=config,
            entries=entries,
            aliases_by_label=aliases_by_label,
            chunks=chunks,
            hybrid_index=hybrid_index,
            corpus_records=records,
        )

    def resolve_drug(self, drug: str) -> DrugEntry | None:
        key = _norm_name(drug)
        if not key:
            return None
        return self._exact_lookup.get(key)

    def list_drugs(self) -> ListDrugsResult:
        total = len(self._entries)
        limit = self.config.max_drugs
        truncated = total > limit
        reason = (
            f"Truncated drug list to configured max_drugs={limit} (total={total})."
            if truncated
            else None
        )
        return ListDrugsResult(
            drugs=self._entries[:limit],
            total_count=total,
            truncated=truncated,
            reason=reason,
        )

    def search_labels(
        self, query: str, drug: str | None = None, *, top_k: int | None = None
    ) -> SearchLabelsResult:
        cleaned_query = query.strip()
        if not cleaned_query:
            return SearchLabelsResult(
                query=query,
                drug_filter=drug,
                reason="Query must not be empty.",
            )

        requested_k = self.config.search_top_k if top_k is None else top_k
        if requested_k < 1:
            return SearchLabelsResult(
                query=cleaned_query,
                drug_filter=drug,
                reason="top_k must be >= 1.",
            )
        effective_k = min(requested_k, self.config.max_search_top_k)
        capped = requested_k > self.config.max_search_top_k

        matched: DrugEntry | None = None
        if drug is not None:
            matched = self.resolve_drug(drug)
            if matched is None:
                return SearchLabelsResult(
                    query=cleaned_query,
                    drug_filter=drug,
                    reason=(
                        f"Unknown drug {drug!r}: no exact generic or brand match "
                        f"in the label corpus."
                    ),
                )

        raw_results = self._hybrid.search(
            cleaned_query,
            top_k=effective_k,
            label_id=matched.label_id if matched is not None else None,
        )
        hits = [
            SearchHit(
                rank=item.rank,
                score=item.score,
                chunk_id=item.chunk.chunk_id,
                label_id=item.chunk.label_id,
                drug=item.chunk.drug,
                brand=item.chunk.brand,
                section=item.chunk.section,
                chunk_index=item.chunk.chunk_index,
                text=item.chunk.text,
            )
            for item in raw_results
        ]

        reasons: list[str] = []
        if not hits:
            if matched is not None:
                reasons.append(
                    f"No matching indexed chunks found for {matched.generic_name} "
                    f"({matched.brand_name})."
                )
            else:
                reasons.append("No matching indexed chunks found for query.")
        if capped:
            reasons.append(
                f"Capped top_k from {requested_k} to configured "
                f"max_search_top_k={self.config.max_search_top_k}."
            )

        return SearchLabelsResult(
            query=cleaned_query,
            drug_filter=drug,
            matched_drug=matched,
            hits=hits,
            truncated=capped,
            reason=" ".join(reasons) if reasons else None,
        )

    def get_section(self, drug: str, section: str) -> SectionResult:
        if not drug.strip():
            return SectionResult(
                drug=drug, section=section, reason="Drug name must not be empty."
            )
        if not section.strip():
            return SectionResult(
                drug=drug, section=section, reason="Section name must not be empty."
            )

        matched = self.resolve_drug(drug)
        if matched is None:
            return SectionResult(
                drug=drug,
                section=section,
                reason=(
                    f"Unknown drug {drug!r}: no exact generic or brand match "
                    f"in the label corpus."
                ),
            )

        sec_key = _norm_name(section)
        label_sections = self._sections_by_label.get(matched.label_id, {})
        sec_chunks = label_sections.get(sec_key, [])
        if not sec_chunks:
            return SectionResult(
                drug=drug,
                section=section,
                matched_drug=matched,
                reason=(
                    f"Section {section!r} not found for {matched.generic_name} "
                    f"({matched.brand_name})."
                ),
            )

        limit = self.config.max_section_chunks
        truncated = len(sec_chunks) > limit
        reason = (
            f"Truncated section output to configured max_section_chunks={limit} "
            f"(total={len(sec_chunks)})."
            if truncated
            else None
        )
        typed_chunks = [
            SectionChunk(
                chunk_id=c.chunk_id,
                label_id=c.label_id,
                drug=c.drug,
                brand=c.brand,
                section=c.section,
                chunk_index=c.chunk_index,
                token_count=c.token_count,
                text=c.text,
            )
            for c in sec_chunks[:limit]
        ]
        return SectionResult(
            drug=drug,
            section=sec_chunks[0].section,
            matched_drug=matched,
            chunks=typed_chunks,
            truncated=truncated,
            reason=reason,
        )


_TOOLKIT_CACHE: dict[Path, LabelToolkit] = {}


def clear_tool_cache() -> None:
    """Clear the cached LabelToolkit instances."""
    _TOOLKIT_CACHE.clear()


def _get_toolkit(config_path: Path) -> LabelToolkit:
    resolved = config_path.resolve()
    cached = _TOOLKIT_CACHE.get(resolved)
    if cached is None:
        cached = LabelToolkit.from_config(config_path)
        _TOOLKIT_CACHE[resolved] = cached
    return cached


def list_drugs(
    config_path: Path = DEFAULT_TOOLS_CONFIG_PATH,
    *,
    toolkit: LabelToolkit | None = None,
) -> ListDrugsResult:
    """Return every label's generic name, brand name, and label_id."""
    resolved = toolkit if toolkit is not None else _get_toolkit(config_path)
    return resolved.list_drugs()


def search_labels(
    query: str,
    drug: str | None = None,
    *,
    top_k: int | None = None,
    config_path: Path = DEFAULT_TOOLS_CONFIG_PATH,
    toolkit: LabelToolkit | None = None,
) -> SearchLabelsResult:
    """Run hybrid search, optionally filtered to one exact generic or brand drug."""
    resolved = toolkit if toolkit is not None else _get_toolkit(config_path)
    return resolved.search_labels(query, drug=drug, top_k=top_k)


def get_section(
    drug: str,
    section: str,
    *,
    config_path: Path = DEFAULT_TOOLS_CONFIG_PATH,
    toolkit: LabelToolkit | None = None,
) -> SectionResult:
    """Return one label section's chunks in order, or empty with a reason."""
    resolved = toolkit if toolkit is not None else _get_toolkit(config_path)
    return resolved.get_section(drug, section)
