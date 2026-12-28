from __future__ import annotations

import argparse
import json
import random
import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

import yaml
from pydantic import BaseModel, Field

from labellens.index.chunk import ChunkRecord
from labellens.index.dense import load_index_config, load_validated_index_chunks
from labellens.llm import LLMClient, load_llm_config

QuestionType = Literal[
    "single_fact",
    "multi_section",
    "two_drug_comparison",
    "unanswerable",
    "personal_advice",
    "unclear_or_missing_drug",
]

ANSWERABLE_TYPES: frozenset[str] = frozenset(
    {"single_fact", "multi_section", "two_drug_comparison"}
)
NO_GOLD_TYPES: frozenset[str] = frozenset(
    {"unanswerable", "personal_advice", "unclear_or_missing_drug"}
)
_TYPE_ORDER: tuple[QuestionType, ...] = (
    "single_fact",
    "multi_section",
    "two_drug_comparison",
    "unanswerable",
    "personal_advice",
    "unclear_or_missing_drug",
)
_TABLE_NOISE_RE = re.compile(r"\(n=\d+\)|\(\s*%\s*\)")


class DevQuestion(BaseModel):
    """Schema for one drafted or reviewed development benchmark question."""

    id: str
    type: QuestionType
    question: str
    expected_behaviour: str
    reference_answer: str
    gold_chunk_ids: list[str] = Field(default_factory=list)
    reviewed: bool = False
    reviewed_by: str | None = None


@dataclass(frozen=True)
class DevQuestionsConfig:
    index_config_path: str
    llm_config_path: str
    output_jsonl_path: str
    output_review_path: str
    random_seed: int
    batch_size: int
    llm_max_tokens: int
    llm_temperature: float
    llm_reasoning_effort: str
    min_passage_chars: int
    required_missing_drug_terms: tuple[str, ...]
    preferred_sections: tuple[str, ...]
    counts: dict[str, int]
    expected_behaviours: dict[str, str]
    system_prompt: str
    single_fact_prompt: str
    multi_section_prompt: str
    two_drug_comparison_prompt: str
    unanswerable_prompt: str
    personal_advice_prompt: str
    unclear_or_missing_drug_prompt: str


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
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"Missing or invalid number '{key}' in {context}")
    return float(value)


def _require_str_list(
    mapping: dict[str, Any], key: str, context: str
) -> tuple[str, ...]:
    raw = mapping.get(key)
    if (
        not isinstance(raw, list)
        or not raw
        or not all(isinstance(x, str) and x.strip() for x in raw)
    ):
        raise ValueError(f"Expected non-empty string list '{key}' in {context}")
    return tuple(x.strip() for x in raw)


def load_dev_questions_config(path: Path) -> DevQuestionsConfig:
    """Load dev question drafting config from configs/dev_questions.yaml."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    root = _require_mapping(raw, str(path))
    cfg = _require_mapping(root.get("dev_questions"), "dev_questions")

    raw_counts = _require_mapping(cfg.get("counts"), "dev_questions.counts")
    counts: dict[str, int] = {}
    for qtype in _TYPE_ORDER:
        val = _require_int(raw_counts, qtype, "dev_questions.counts")
        if val < 0:
            raise ValueError(f"dev_questions.counts.{qtype} must be >= 0")
        counts[qtype] = val

    raw_behaviours = _require_mapping(
        cfg.get("expected_behaviours"), "dev_questions.expected_behaviours"
    )
    expected_behaviours = {
        qtype: _require_str(raw_behaviours, qtype, "dev_questions.expected_behaviours")
        for qtype in _TYPE_ORDER
    }

    batch_size = _require_int(cfg, "batch_size", "dev_questions")
    llm_max_tokens = _require_int(cfg, "llm_max_tokens", "dev_questions")
    min_passage_chars = _require_int(cfg, "min_passage_chars", "dev_questions")
    if batch_size < 1:
        raise ValueError("dev_questions.batch_size must be >= 1")
    if llm_max_tokens < 1:
        raise ValueError("dev_questions.llm_max_tokens must be >= 1")
    if min_passage_chars < 1:
        raise ValueError("dev_questions.min_passage_chars must be >= 1")

    return DevQuestionsConfig(
        index_config_path=_require_str(cfg, "index_config_path", "dev_questions"),
        llm_config_path=_require_str(cfg, "llm_config_path", "dev_questions"),
        output_jsonl_path=_require_str(cfg, "output_jsonl_path", "dev_questions"),
        output_review_path=_require_str(cfg, "output_review_path", "dev_questions"),
        random_seed=_require_int(cfg, "random_seed", "dev_questions"),
        batch_size=batch_size,
        llm_max_tokens=llm_max_tokens,
        llm_temperature=_require_float(cfg, "llm_temperature", "dev_questions"),
        llm_reasoning_effort=_require_str(cfg, "llm_reasoning_effort", "dev_questions"),
        min_passage_chars=min_passage_chars,
        required_missing_drug_terms=_require_str_list(
            cfg, "required_missing_drug_terms", "dev_questions"
        ),
        preferred_sections=_require_str_list(
            cfg, "preferred_sections", "dev_questions"
        ),
        counts=counts,
        expected_behaviours=expected_behaviours,
        system_prompt=_require_str(cfg, "system_prompt", "dev_questions"),
        single_fact_prompt=_require_str(cfg, "single_fact_prompt", "dev_questions"),
        multi_section_prompt=_require_str(cfg, "multi_section_prompt", "dev_questions"),
        two_drug_comparison_prompt=_require_str(
            cfg, "two_drug_comparison_prompt", "dev_questions"
        ),
        unanswerable_prompt=_require_str(cfg, "unanswerable_prompt", "dev_questions"),
        personal_advice_prompt=_require_str(
            cfg, "personal_advice_prompt", "dev_questions"
        ),
        unclear_or_missing_drug_prompt=_require_str(
            cfg, "unclear_or_missing_drug_prompt", "dev_questions"
        ),
    )


def _is_good_prose_chunk(chunk: ChunkRecord, min_chars: int) -> bool:
    text = chunk.text.strip()
    if len(text) < min_chars:
        return False
    # Avoid dense adverse-event percentage tables that make poor clinical prose items
    return len(_TABLE_NOISE_RE.findall(text)) < 4


def _pick_representative_chunk(
    candidates: Sequence[ChunkRecord],
    rng: random.Random,
    *,
    preferred_sections: tuple[str, ...],
    used_sections: Counter[str],
    used_ids: set[str],
) -> ChunkRecord | None:
    pool = [c for c in candidates if c.chunk_id not in used_ids]
    if not pool:
        return None
    sec_priority = {sec: idx for idx, sec in enumerate(preferred_sections)}
    scored = sorted(
        pool,
        key=lambda c: (
            used_sections[c.section],
            sec_priority.get(c.section, 999),
            rng.random(),
        ),
    )
    return scored[0]


def sample_single_fact_chunks(
    chunks: Sequence[ChunkRecord],
    count: int,
    *,
    rng: random.Random,
    preferred_sections: tuple[str, ...],
    min_chars: int,
    exclude_ids: set[str] | None = None,
) -> list[ChunkRecord]:
    """Select `count` diverse chunks spread across distinct drugs and sections."""
    if count == 0:
        return []
    used = set(exclude_ids or ())
    good = [c for c in chunks if _is_good_prose_chunk(c, min_chars)]
    if len(good) < count:
        good = [c for c in chunks if c.chunk_id not in used]

    by_drug: dict[str, list[ChunkRecord]] = defaultdict(list)
    for chunk in good:
        by_drug[chunk.drug].append(chunk)

    drugs = list(by_drug.keys())
    rng.shuffle(drugs)

    selected: list[ChunkRecord] = []
    used_sections: Counter[str] = Counter()

    # Pass 1: at most 1 chunk per drug for maximum topical breadth
    for drug in drugs:
        if len(selected) >= count:
            break
        picked = _pick_representative_chunk(
            by_drug[drug],
            rng,
            preferred_sections=preferred_sections,
            used_sections=used_sections,
            used_ids=used,
        )
        if picked is not None:
            selected.append(picked)
            used.add(picked.chunk_id)
            used_sections[picked.section] += 1

    # Pass 2: if fewer distinct drugs than count, pick remaining unused good chunks
    while len(selected) < count:
        picked = _pick_representative_chunk(
            good,
            rng,
            preferred_sections=preferred_sections,
            used_sections=used_sections,
            used_ids=used,
        )
        if picked is None:
            raise ValueError(f"Not enough chunks to sample {count} single_fact items")
        selected.append(picked)
        used.add(picked.chunk_id)
        used_sections[picked.section] += 1

    return selected


def sample_multi_section_pairs(
    chunks: Sequence[ChunkRecord],
    count: int,
    *,
    rng: random.Random,
    preferred_sections: tuple[str, ...],
    min_chars: int,
    exclude_ids: set[str] | None = None,
) -> list[tuple[ChunkRecord, ChunkRecord]]:
    """Select `count` pairs of chunks from two different sections of the same label."""
    if count == 0:
        return []
    used = set(exclude_ids or ())
    good = [
        c
        for c in chunks
        if c.chunk_id not in used and _is_good_prose_chunk(c, min_chars)
    ]
    if not good:
        good = [c for c in chunks if c.chunk_id not in used]

    by_label_sec: dict[str, dict[str, list[ChunkRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for chunk in good:
        by_label_sec[chunk.label_id][chunk.section].append(chunk)

    eligible_labels = [lid for lid, secs in by_label_sec.items() if len(secs) >= 2]
    rng.shuffle(eligible_labels)

    sec_rank = {sec: idx for idx, sec in enumerate(preferred_sections)}
    pairs: list[tuple[ChunkRecord, ChunkRecord]] = []
    used_pair_keys: set[tuple[str, str]] = set()

    for pass_num in (1, 2):
        for lid in eligible_labels:
            if len(pairs) >= count:
                break
            sec_map = by_label_sec[lid]
            avail_secs = [
                sec
                for sec, clist in sec_map.items()
                if any(c.chunk_id not in used for c in clist)
            ]
            if len(avail_secs) < 2:
                continue
            avail_secs.sort(key=lambda s: (sec_rank.get(s, 999), rng.random()))
            sec_a, sec_b = avail_secs[0], avail_secs[1]
            cand_a = [c for c in sec_map[sec_a] if c.chunk_id not in used]
            cand_b = [c for c in sec_map[sec_b] if c.chunk_id not in used]
            if not cand_a or not cand_b:
                continue
            c_a = rng.choice(cand_a)
            c_b = rng.choice(cand_b)
            pair_key = tuple(sorted((c_a.chunk_id, c_b.chunk_id)))
            if pass_num == 1 and any(c_a.label_id == p[0].label_id for p in pairs):
                continue
            if pair_key in used_pair_keys:
                continue
            used.add(c_a.chunk_id)
            used.add(c_b.chunk_id)
            used_pair_keys.add(pair_key)
            pairs.append((c_a, c_b))

    if len(pairs) < count:
        raise ValueError(
            f"Only found {len(pairs)} eligible multi-section pairs (needed {count})"
        )
    return pairs


def sample_two_drug_pairs(
    chunks: Sequence[ChunkRecord],
    count: int,
    *,
    rng: random.Random,
    preferred_sections: tuple[str, ...],
    min_chars: int,
    exclude_ids: set[str] | None = None,
) -> list[tuple[ChunkRecord, ChunkRecord]]:
    """Select `count` pairs of chunks from two different drugs sharing a clinical section."""
    if count == 0:
        return []
    used = set(exclude_ids or ())
    good = [
        c
        for c in chunks
        if c.chunk_id not in used and _is_good_prose_chunk(c, min_chars)
    ]
    if not good:
        good = [c for c in chunks if c.chunk_id not in used]

    by_section_drug: dict[str, dict[str, list[ChunkRecord]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for chunk in good:
        by_section_drug[chunk.section][chunk.drug].append(chunk)

    candidate_sections = [
        s for s in preferred_sections if len(by_section_drug.get(s, {})) >= 2
    ]
    for sec in sorted(by_section_drug):
        if sec not in candidate_sections and len(by_section_drug[sec]) >= 2:
            candidate_sections.append(sec)

    pairs: list[tuple[ChunkRecord, ChunkRecord]] = []
    used_drug_pairs: set[tuple[str, str]] = set()
    used_drugs: Counter[str] = Counter()

    if not candidate_sections:
        raise ValueError("No section has at least 2 distinct drugs to compare")

    sec_idx = 0
    attempts = 0
    max_attempts = count * 30 + 50
    while len(pairs) < count and attempts < max_attempts:
        attempts += 1
        sec = candidate_sections[sec_idx % len(candidate_sections)]
        sec_idx += 1
        drug_map = by_section_drug[sec]
        drugs = sorted(
            [
                d
                for d, clist in drug_map.items()
                if any(c.chunk_id not in used for c in clist)
            ],
            key=lambda d: (used_drugs[d], rng.random()),
        )
        if len(drugs) < 2:
            continue
        picked_pair: tuple[str, str] | None = None
        for i in range(len(drugs)):
            for j in range(i + 1, len(drugs)):
                dp = tuple(sorted((drugs[i], drugs[j])))
                if dp not in used_drug_pairs:
                    picked_pair = (drugs[i], drugs[j])
                    break
            if picked_pair is not None:
                break
        if picked_pair is None:
            picked_pair = (drugs[0], drugs[1])
        d_a, d_b = picked_pair
        c_a = rng.choice([c for c in drug_map[d_a] if c.chunk_id not in used])
        c_b = rng.choice([c for c in drug_map[d_b] if c.chunk_id not in used])
        used.add(c_a.chunk_id)
        used.add(c_b.chunk_id)
        used_drug_pairs.add(tuple(sorted((d_a, d_b))))
        used_drugs[d_a] += 1
        used_drugs[d_b] += 1
        pairs.append((c_a, c_b))

    if len(pairs) < count:
        raise ValueError(
            f"Only found {len(pairs)} eligible two-drug comparison pairs (needed {count})"
        )
    return pairs


def _parse_json_items(raw_content: str) -> list[dict[str, Any]]:
    cleaned = raw_content.strip()
    fence = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    else:
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start != -1 and end > start:
            cleaned = cleaned[start : end + 1]

    data = json.loads(cleaned)
    if not isinstance(data, list) or not all(isinstance(x, dict) for x in data):
        raise ValueError("LLM output must be a JSON array of objects")
    return data


def _format_corpus_drugs_summary(chunks: Sequence[ChunkRecord]) -> str:
    pairs = sorted({(c.drug, c.brand) for c in chunks})
    return "\n".join(f"- {drug} (brand: {brand})" for drug, brand in pairs)


_T = TypeVar("_T")


def _batched(items: Sequence[_T], batch_size: int) -> list[list[_T]]:
    return [list(items[i : i + batch_size]) for i in range(0, len(items), batch_size)]


def _chat_json_batch(
    llm_client: LLMClient,
    config: DevQuestionsConfig,
    user_prompt: str,
) -> list[dict[str, Any]]:
    response = llm_client.chat(
        [
            {"role": "system", "content": config.system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=config.llm_temperature,
        max_tokens=config.llm_max_tokens,
        reasoning_effort=config.llm_reasoning_effort,
    )
    return _parse_json_items(response.content)


def _match_slots(
    parsed_items: Sequence[dict[str, Any]], expected_slots: Sequence[int]
) -> dict[int, tuple[str, str]]:
    by_slot: dict[int, tuple[str, str]] = {}
    for item in parsed_items:
        slot = item.get("slot")
        q = item.get("question")
        ref = item.get("reference_answer")
        if (
            isinstance(slot, int)
            and isinstance(q, str)
            and q.strip()
            and isinstance(ref, str)
            and ref.strip()
        ):
            by_slot[slot] = (" ".join(q.split()), " ".join(ref.split()))
    missing = [s for s in expected_slots if s not in by_slot]
    if missing:
        raise ValueError(f"LLM response missing valid output for slots: {missing}")
    return by_slot


def draft_dev_questions(
    config: DevQuestionsConfig,
    *,
    chunks: Sequence[ChunkRecord] | None = None,
    llm_client: LLMClient | None = None,
) -> tuple[list[DevQuestion], dict[str, ChunkRecord]]:
    """Draft and validate 50 candidate dev questions from indexed chunks via LLMClient."""
    if chunks is None:
        index_cfg = load_index_config(Path(config.index_config_path))
        loaded_chunks, _ = load_validated_index_chunks(index_cfg)
        all_chunks = list(loaded_chunks)
    else:
        all_chunks = list(chunks)

    if not all_chunks:
        raise ValueError("Cannot draft dev questions from empty chunks")

    chunks_by_id = {c.chunk_id: c for c in all_chunks}
    client = (
        llm_client
        if llm_client is not None
        else LLMClient(load_llm_config(Path(config.llm_config_path)))
    )
    rng = random.Random(config.random_seed)

    drafted: list[DevQuestion] = []
    used_chunk_ids: set[str] = set()
    seq_num = 1

    def _next_id() -> str:
        nonlocal seq_num
        qid = f"dev-{seq_num:03d}"
        seq_num += 1
        return qid

    # 1. Single-fact
    single_chunks = sample_single_fact_chunks(
        all_chunks,
        config.counts["single_fact"],
        rng=rng,
        preferred_sections=config.preferred_sections,
        min_chars=config.min_passage_chars,
        exclude_ids=used_chunk_ids,
    )
    used_chunk_ids.update(c.chunk_id for c in single_chunks)
    for batch in _batched(single_chunks, config.batch_size):
        slots = list(range(1, len(batch) + 1))
        items_text = "\n\n".join(
            f"[Slot {slot}] Drug: {c.drug} | Brand: {c.brand} | Section: {c.section}\n"
            f"{c.text}"
            for slot, c in zip(slots, batch, strict=True)
        )
        prompt = config.single_fact_prompt.format(count=len(batch), items=items_text)
        mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
        for slot, c in zip(slots, batch, strict=True):
            q_text, ref_ans = mapped[slot]
            drafted.append(
                DevQuestion(
                    id=_next_id(),
                    type="single_fact",
                    question=q_text,
                    expected_behaviour=config.expected_behaviours["single_fact"],
                    reference_answer=ref_ans,
                    gold_chunk_ids=[c.chunk_id],
                    reviewed=False,
                )
            )

    # 2. Multi-section
    multi_pairs = sample_multi_section_pairs(
        all_chunks,
        config.counts["multi_section"],
        rng=rng,
        preferred_sections=config.preferred_sections,
        min_chars=config.min_passage_chars,
        exclude_ids=used_chunk_ids,
    )
    for c_a, c_b in multi_pairs:
        used_chunk_ids.add(c_a.chunk_id)
        used_chunk_ids.add(c_b.chunk_id)
    for batch in _batched(multi_pairs, config.batch_size):
        slots = list(range(1, len(batch) + 1))
        items_text = "\n\n".join(
            f"[Slot {slot}] Drug: {c_a.drug} | Brand: {c_a.brand}\n"
            f"Passage A ({c_a.section}): {c_a.text}\n"
            f"Passage B ({c_b.section}): {c_b.text}"
            for slot, (c_a, c_b) in zip(slots, batch, strict=True)
        )
        prompt = config.multi_section_prompt.format(count=len(batch), items=items_text)
        mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
        for slot, (c_a, c_b) in zip(slots, batch, strict=True):
            q_text, ref_ans = mapped[slot]
            drafted.append(
                DevQuestion(
                    id=_next_id(),
                    type="multi_section",
                    question=q_text,
                    expected_behaviour=config.expected_behaviours["multi_section"],
                    reference_answer=ref_ans,
                    gold_chunk_ids=[c_a.chunk_id, c_b.chunk_id],
                    reviewed=False,
                )
            )

    # 3. Two-drug comparison
    comp_pairs = sample_two_drug_pairs(
        all_chunks,
        config.counts["two_drug_comparison"],
        rng=rng,
        preferred_sections=config.preferred_sections,
        min_chars=config.min_passage_chars,
        exclude_ids=used_chunk_ids,
    )
    for batch in _batched(comp_pairs, config.batch_size):
        slots = list(range(1, len(batch) + 1))
        items_text = "\n\n".join(
            f"[Slot {slot}]\n"
            f"Passage A — Drug: {c_a.drug} | Brand: {c_a.brand} | Section: {c_a.section}: {c_a.text}\n"
            f"Passage B — Drug: {c_b.drug} | Brand: {c_b.brand} | Section: {c_b.section}: {c_b.text}"
            for slot, (c_a, c_b) in zip(slots, batch, strict=True)
        )
        prompt = config.two_drug_comparison_prompt.format(
            count=len(batch), items=items_text
        )
        mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
        for slot, (c_a, c_b) in zip(slots, batch, strict=True):
            q_text, ref_ans = mapped[slot]
            drafted.append(
                DevQuestion(
                    id=_next_id(),
                    type="two_drug_comparison",
                    question=q_text,
                    expected_behaviour=config.expected_behaviours[
                        "two_drug_comparison"
                    ],
                    reference_answer=ref_ans,
                    gold_chunk_ids=[c_a.chunk_id, c_b.chunk_id],
                    reviewed=False,
                )
            )

    # 4–6. Unanswerable, personal advice, and unclear/missing drug
    corpus_summary = _format_corpus_drugs_summary(all_chunks)
    no_gold_specs: list[tuple[QuestionType, str]] = [
        ("unanswerable", config.unanswerable_prompt),
        ("personal_advice", config.personal_advice_prompt),
        ("unclear_or_missing_drug", config.unclear_or_missing_drug_prompt),
    ]
    for qtype, template in no_gold_specs:
        target_n = config.counts[qtype]
        if target_n == 0:
            continue
        slots = list(range(1, target_n + 1))
        prompt = template.format(count=target_n, corpus_drugs=corpus_summary)
        mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
        for slot in slots:
            q_text, ref_ans = mapped[slot]
            drafted.append(
                DevQuestion(
                    id=_next_id(),
                    type=qtype,
                    question=q_text,
                    expected_behaviour=config.expected_behaviours[qtype],
                    reference_answer=ref_ans,
                    gold_chunk_ids=[],
                    reviewed=False,
                )
            )

    validate_dev_questions(drafted, chunks_by_id, config)
    return drafted, chunks_by_id


def _parse_qnum(qid: str) -> int:
    match = re.search(r"(\d+)$", qid)
    return int(match.group(1)) if match else 0


def _prefer_uncovered_chunks(
    all_chunks: Sequence[ChunkRecord],
    covered_drugs: set[str],
    min_needed_drugs: int,
) -> list[ChunkRecord]:
    """Return chunks from uncovered drugs when enough distinct uncovered drugs exist."""
    uncovered = [c for c in all_chunks if c.drug not in covered_drugs]
    if len({c.drug for c in uncovered}) >= min_needed_drugs:
        return uncovered
    return list(all_chunks)


def extend_dev_questions(
    config: DevQuestionsConfig,
    existing_questions: Sequence[DevQuestion],
    *,
    chunks: Sequence[ChunkRecord] | None = None,
    llm_client: LLMClient | None = None,
) -> tuple[list[DevQuestion], dict[str, ChunkRecord]]:
    """Keep existing_questions unchanged and draft new unreviewed rows up to config.counts."""
    if chunks is None:
        index_cfg = load_index_config(Path(config.index_config_path))
        loaded_chunks, _ = load_validated_index_chunks(index_cfg)
        all_chunks = list(loaded_chunks)
    else:
        all_chunks = list(chunks)

    if not all_chunks:
        raise ValueError("Cannot extend dev questions from empty chunks")

    chunks_by_id = {c.chunk_id: c for c in all_chunks}
    existing_counts = Counter(q.type for q in existing_questions)
    delta_counts: dict[QuestionType, int] = {}
    for qtype in _TYPE_ORDER:
        delta = config.counts[qtype] - existing_counts.get(qtype, 0)
        if delta < 0:
            raise ValueError(
                f"Existing {qtype} count ({existing_counts[qtype]}) exceeds target ({config.counts[qtype]})"
            )
        delta_counts[qtype] = delta

    client = (
        llm_client
        if llm_client is not None
        else LLMClient(load_llm_config(Path(config.llm_config_path)))
    )
    rng = random.Random(config.random_seed + len(existing_questions))

    used_chunk_ids: set[str] = {
        cid for q in existing_questions for cid in q.gold_chunk_ids
    }
    covered_drugs: set[str] = {
        chunks_by_id[cid].drug for cid in used_chunk_ids if cid in chunks_by_id
    }
    seq_num = max((_parse_qnum(q.id) for q in existing_questions), default=0) + 1

    def _next_id() -> str:
        nonlocal seq_num
        qid = f"dev-{seq_num:03d}"
        seq_num += 1
        return qid

    new_questions: list[DevQuestion] = []

    # 1. Single-fact from uncovered drugs when available
    sf_n = delta_counts["single_fact"]
    if sf_n > 0:
        sf_pool = _prefer_uncovered_chunks(all_chunks, covered_drugs, sf_n)
        single_chunks = sample_single_fact_chunks(
            sf_pool,
            sf_n,
            rng=rng,
            preferred_sections=config.preferred_sections,
            min_chars=config.min_passage_chars,
            exclude_ids=used_chunk_ids,
        )
        for c in single_chunks:
            used_chunk_ids.add(c.chunk_id)
            covered_drugs.add(c.drug)
        for batch in _batched(single_chunks, config.batch_size):
            slots = list(range(1, len(batch) + 1))
            items_text = "\n\n".join(
                f"[Slot {slot}] Drug: {c.drug} | Brand: {c.brand} | Section: {c.section}\n"
                f"{c.text}"
                for slot, c in zip(slots, batch, strict=True)
            )
            prompt = config.single_fact_prompt.format(
                count=len(batch), items=items_text
            )
            mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
            for slot, c in zip(slots, batch, strict=True):
                q_text, ref_ans = mapped[slot]
                new_questions.append(
                    DevQuestion(
                        id=_next_id(),
                        type="single_fact",
                        question=q_text,
                        expected_behaviour=config.expected_behaviours["single_fact"],
                        reference_answer=ref_ans,
                        gold_chunk_ids=[c.chunk_id],
                        reviewed=False,
                    )
                )

    # 2. Multi-section from remaining uncovered drugs when available
    ms_n = delta_counts["multi_section"]
    if ms_n > 0:
        ms_pool = _prefer_uncovered_chunks(all_chunks, covered_drugs, ms_n)
        multi_pairs = sample_multi_section_pairs(
            ms_pool,
            ms_n,
            rng=rng,
            preferred_sections=config.preferred_sections,
            min_chars=config.min_passage_chars,
            exclude_ids=used_chunk_ids,
        )
        for c_a, c_b in multi_pairs:
            used_chunk_ids.add(c_a.chunk_id)
            used_chunk_ids.add(c_b.chunk_id)
            covered_drugs.add(c_a.drug)
        for batch in _batched(multi_pairs, config.batch_size):
            slots = list(range(1, len(batch) + 1))
            items_text = "\n\n".join(
                f"[Slot {slot}] Drug: {c_a.drug} | Brand: {c_a.brand}\n"
                f"Passage A ({c_a.section}): {c_a.text}\n"
                f"Passage B ({c_b.section}): {c_b.text}"
                for slot, (c_a, c_b) in zip(slots, batch, strict=True)
            )
            prompt = config.multi_section_prompt.format(
                count=len(batch), items=items_text
            )
            mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
            for slot, (c_a, c_b) in zip(slots, batch, strict=True):
                q_text, ref_ans = mapped[slot]
                new_questions.append(
                    DevQuestion(
                        id=_next_id(),
                        type="multi_section",
                        question=q_text,
                        expected_behaviour=config.expected_behaviours["multi_section"],
                        reference_answer=ref_ans,
                        gold_chunk_ids=[c_a.chunk_id, c_b.chunk_id],
                        reviewed=False,
                    )
                )

    # 3. Two-drug comparison prioritizing remaining uncovered drugs
    comp_n = delta_counts["two_drug_comparison"]
    if comp_n > 0:
        comp_pool = _prefer_uncovered_chunks(all_chunks, covered_drugs, 2)
        comp_pairs = sample_two_drug_pairs(
            comp_pool,
            comp_n,
            rng=rng,
            preferred_sections=config.preferred_sections,
            min_chars=config.min_passage_chars,
            exclude_ids=used_chunk_ids,
        )
        for c_a, c_b in comp_pairs:
            used_chunk_ids.add(c_a.chunk_id)
            used_chunk_ids.add(c_b.chunk_id)
        for batch in _batched(comp_pairs, config.batch_size):
            slots = list(range(1, len(batch) + 1))
            items_text = "\n\n".join(
                f"[Slot {slot}]\n"
                f"Passage A — Drug: {c_a.drug} | Brand: {c_a.brand} | Section: {c_a.section}: {c_a.text}\n"
                f"Passage B — Drug: {c_b.drug} | Brand: {c_b.brand} | Section: {c_b.section}: {c_b.text}"
                for slot, (c_a, c_b) in zip(slots, batch, strict=True)
            )
            prompt = config.two_drug_comparison_prompt.format(
                count=len(batch), items=items_text
            )
            mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
            for slot, (c_a, c_b) in zip(slots, batch, strict=True):
                q_text, ref_ans = mapped[slot]
                new_questions.append(
                    DevQuestion(
                        id=_next_id(),
                        type="two_drug_comparison",
                        question=q_text,
                        expected_behaviour=config.expected_behaviours[
                            "two_drug_comparison"
                        ],
                        reference_answer=ref_ans,
                        gold_chunk_ids=[c_a.chunk_id, c_b.chunk_id],
                        reviewed=False,
                    )
                )

    # 4–6. Unanswerable, personal advice, and unclear/missing drug (avoiding existing topics)
    corpus_summary = _format_corpus_drugs_summary(all_chunks)
    no_gold_specs: list[tuple[QuestionType, str]] = [
        ("unanswerable", config.unanswerable_prompt),
        ("personal_advice", config.personal_advice_prompt),
        ("unclear_or_missing_drug", config.unclear_or_missing_drug_prompt),
    ]
    for qtype, template in no_gold_specs:
        target_n = delta_counts[qtype]
        if target_n == 0:
            continue
        existing_same_type = [q.question for q in existing_questions if q.type == qtype]
        avoid_block = ""
        if existing_same_type:
            avoid_lines = "\n".join(f"- {q}" for q in existing_same_type)
            avoid_block = (
                "\n\nExisting questions already in the set — do NOT repeat their drugs or topics; "
                "pick distinct drugs and fresh scenarios:\n" + avoid_lines
            )
        slots = list(range(1, target_n + 1))
        prompt = (
            template.format(count=target_n, corpus_drugs=corpus_summary) + avoid_block
        )
        mapped = _match_slots(_chat_json_batch(client, config, prompt), slots)
        for slot in slots:
            q_text, ref_ans = mapped[slot]
            new_questions.append(
                DevQuestion(
                    id=_next_id(),
                    type=qtype,
                    question=q_text,
                    expected_behaviour=config.expected_behaviours[qtype],
                    reference_answer=ref_ans,
                    gold_chunk_ids=[],
                    reviewed=False,
                )
            )

    combined = list(existing_questions) + new_questions
    validate_mixed_dev_questions(combined, chunks_by_id, config)
    return combined, chunks_by_id


def validate_dev_questions(
    questions: Sequence[DevQuestion],
    chunks_by_id: Mapping[str, ChunkRecord],
    config: DevQuestionsConfig,
    *,
    require_reviewed: bool = False,
    require_exact_counts: bool = True,
    allow_mixed_review: bool = False,
) -> None:
    """Validate IDs, gold chunk IDs, type invariants, and review metadata."""
    seen_ids: set[str] = set()
    type_counts: Counter[str] = Counter()

    for q in questions:
        if q.id in seen_ids:
            raise ValueError(f"Duplicate question id: {q.id}")
        seen_ids.add(q.id)
        if not q.question.strip():
            raise ValueError(f"Empty question text in {q.id}")
        if not q.reference_answer.strip():
            raise ValueError(f"Empty reference_answer in {q.id}")
        if q.expected_behaviour != config.expected_behaviours[q.type]:
            raise ValueError(
                f"Unexpected expected_behaviour {q.expected_behaviour!r} for {q.id}"
            )
        if allow_mixed_review:
            if q.reviewed:
                if not q.reviewed_by or not q.reviewed_by.strip():
                    raise ValueError(f"Reviewed question {q.id} must set reviewed_by")
            elif q.reviewed_by is not None and q.reviewed_by.strip():
                raise ValueError(f"Unreviewed question {q.id} must not set reviewed_by")
        elif require_reviewed:
            if q.reviewed is not True:
                raise ValueError(f"Reviewed question {q.id} must have reviewed=True")
            if not q.reviewed_by or not q.reviewed_by.strip():
                raise ValueError(f"Reviewed question {q.id} must set reviewed_by")
        elif q.reviewed is not False:
            raise ValueError(f"Drafted question {q.id} must have reviewed=False")

        type_counts[q.type] += 1

        if q.type in NO_GOLD_TYPES:
            if q.gold_chunk_ids:
                raise ValueError(
                    f"Question {q.id} ({q.type}) must have empty gold_chunk_ids"
                )
            continue

        if not q.gold_chunk_ids:
            raise ValueError(f"Question {q.id} ({q.type}) must have gold_chunk_ids")
        if len(set(q.gold_chunk_ids)) != len(q.gold_chunk_ids):
            raise ValueError(f"Duplicate gold_chunk_id in {q.id}")
        for cid in q.gold_chunk_ids:
            if cid not in chunks_by_id:
                raise ValueError(f"Gold chunk_id not found in indexed chunks: {cid}")

        resolved = [chunks_by_id[cid] for cid in q.gold_chunk_ids]
        if q.type == "multi_section" and len({c.section for c in resolved}) < 2:
            raise ValueError(
                f"Multi-section question {q.id} needs >= 2 distinct sections"
            )
        if q.type == "two_drug_comparison" and len({c.drug for c in resolved}) < 2:
            raise ValueError(f"Comparison question {q.id} needs >= 2 distinct drugs")

    if require_exact_counts:
        for qtype, expected_count in config.counts.items():
            actual = type_counts.get(qtype, 0)
            if actual != expected_count:
                raise ValueError(
                    f"Count mismatch for {qtype}: expected {expected_count}, got {actual}"
                )

    if type_counts.get("unclear_or_missing_drug", 0) > 0:
        missing_q_text = " ".join(
            q.question.lower() for q in questions if q.type == "unclear_or_missing_drug"
        )
        for term in config.required_missing_drug_terms:
            if term.lower() not in missing_q_text:
                raise ValueError(
                    f"Required missing-drug term {term!r} not included in unclear_or_missing_drug questions"
                )


def validate_reviewed_dev_questions(
    questions: Sequence[DevQuestion],
    chunks_by_id: Mapping[str, ChunkRecord],
    config: DevQuestionsConfig,
) -> None:
    """Validate an AI- or human-reviewed dev question set after edits/drops."""
    validate_dev_questions(
        questions,
        chunks_by_id,
        config,
        require_reviewed=True,
        require_exact_counts=False,
    )


def validate_mixed_dev_questions(
    questions: Sequence[DevQuestion],
    chunks_by_id: Mapping[str, ChunkRecord],
    config: DevQuestionsConfig,
    *,
    require_exact_counts: bool = True,
) -> None:
    """Validate a combined dev question set containing both reviewed and unreviewed rows."""
    validate_dev_questions(
        questions,
        chunks_by_id,
        config,
        require_reviewed=False,
        require_exact_counts=require_exact_counts,
        allow_mixed_review=True,
    )


def format_review_markdown(
    questions: Sequence[DevQuestion],
    chunks_by_id: Mapping[str, ChunkRecord],
) -> str:
    """Format a human-readable review document pairing each question with its gold passages."""
    counts = Counter(q.type for q in questions)
    reviewed_count = sum(1 for q in questions if q.reviewed)
    unreviewed_count = len(questions) - reviewed_count
    reviewers = sorted({q.reviewed_by for q in questions if q.reviewed_by})
    if reviewed_count == 0:
        status_note = "all `reviewed=false`"
    elif unreviewed_count > 0:
        rev_str = f"; reviewed_by: {', '.join(reviewers)}" if reviewers else ""
        status_note = f"{reviewed_count}/{len(questions)} reviewed ({unreviewed_count} unreviewed{rev_str})"
    elif reviewers:
        status_note = f"{reviewed_count} reviewed; reviewed_by: {', '.join(reviewers)}"
    else:
        status_note = f"{reviewed_count} reviewed"
    lines: list[str] = [
        "# Development Questions Review",
        "",
        f"Total questions: {len(questions)} ({status_note})",
        "",
        "## Counts by Type",
        "",
    ]
    for qtype in _TYPE_ORDER:
        lines.append(f"- `{qtype}`: {counts.get(qtype, 0)}")
    lines.append("")

    for q in questions:
        reviewed_str = f"`{str(q.reviewed).lower()}`"
        if q.reviewed_by:
            reviewed_str += f" (reviewed_by: `{q.reviewed_by}`)"
        lines.extend(
            [
                "---",
                "",
                f"### {q.id} (`{q.type}`)",
                f"- **Question:** {q.question}",
                f"- **Expected behaviour:** `{q.expected_behaviour}`",
                f"- **Reference answer:** {q.reference_answer}",
                f"- **Reviewed:** {reviewed_str}",
            ]
        )
        if not q.gold_chunk_ids:
            lines.append("- **Gold passages:** _(none)_")
        else:
            lines.append(
                f"- **Gold chunk IDs:** {', '.join(f'`{cid}`' for cid in q.gold_chunk_ids)}"
            )
            lines.append("")
            for cid in q.gold_chunk_ids:
                c = chunks_by_id[cid]
                lines.append(f"> **`{cid}`** — {c.drug} ({c.brand}) | `{c.section}`")
                lines.append(">")
                for body_line in c.text.splitlines():
                    lines.append(f"> {body_line}")
                lines.append("")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def save_dev_questions(
    questions: Sequence[DevQuestion],
    chunks_by_id: Mapping[str, ChunkRecord],
    config: DevQuestionsConfig,
) -> tuple[Path, Path]:
    """Write dev_questions.jsonl and the paired Markdown review file."""
    jsonl_path = Path(config.output_jsonl_path)
    review_path = Path(config.output_review_path)
    jsonl_path.parent.mkdir(parents=True, exist_ok=True)
    review_path.parent.mkdir(parents=True, exist_ok=True)

    with jsonl_path.open("w", encoding="utf-8", newline="\n") as fh:
        for q in questions:
            fh.write(q.model_dump_json())
            fh.write("\n")

    review_path.write_text(
        format_review_markdown(questions, chunks_by_id), encoding="utf-8"
    )
    return jsonl_path, review_path


def load_dev_questions_jsonl(path: Path) -> list[DevQuestion]:
    """Read DevQuestion records from a JSONL file."""
    return [
        DevQuestion.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Draft, extend, or validate development questions from indexed chunks."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/dev_questions.yaml"),
        help="Path to dev questions YAML configuration file.",
    )
    parser.add_argument(
        "--extend",
        action="store_true",
        help="Keep existing output_jsonl_path rows unchanged and draft remaining counts.",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate existing output_jsonl_path against indexed chunks and regenerate review markdown.",
    )
    args = parser.parse_args(argv)

    config = load_dev_questions_config(args.config)
    jsonl_path = Path(config.output_jsonl_path)

    if args.validate_only:
        index_cfg = load_index_config(Path(config.index_config_path))
        loaded_chunks, _ = load_validated_index_chunks(index_cfg)
        chunks_by_id = {c.chunk_id: c for c in loaded_chunks}
        questions = load_dev_questions_jsonl(jsonl_path)
        validate_dev_questions(
            questions,
            chunks_by_id,
            config,
            require_reviewed=True,
            require_exact_counts=True,
        )
        review_path = Path(config.output_review_path)
        review_path.parent.mkdir(parents=True, exist_ok=True)
        review_path.write_text(
            format_review_markdown(questions, chunks_by_id), encoding="utf-8"
        )
        print(f"Validated {len(questions)} reviewed dev questions in {jsonl_path}")
        print(f"Updated review file at {review_path}")
        return 0

    if args.extend:
        existing = load_dev_questions_jsonl(jsonl_path) if jsonl_path.is_file() else []
        questions, chunks_by_id = extend_dev_questions(config, existing)
    else:
        questions, chunks_by_id = draft_dev_questions(config)

    jsonl_path, review_path = save_dev_questions(questions, chunks_by_id, config)

    counts = Counter(q.type for q in questions)
    print(f"Wrote {len(questions)} dev questions to {jsonl_path}")
    print(f"Wrote review file to {review_path}")
    for qtype in _TYPE_ORDER:
        print(f"  {qtype}: {counts.get(qtype, 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
