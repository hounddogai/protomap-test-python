"""Batched partition plan mappings: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.assignment.fallback_dead_letter_tier import (
    FallbackDeadLetterTier,
    fallback_dead_letter_tier_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedPartitionPlanMappingStatus(StrEnum):
    """Where a batched partition plan mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedPartitionPlanMapping:
    """A batched partition plan mapping. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    sample_rate: float
    dataset_id: str
    attributes: dict[str, str]
    source: str
    status: BatchedPartitionPlanMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPartitionPlanMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPartitionPlanMappingStatus) -> bool:
        match self.status:
            case BatchedPartitionPlanMappingStatus.CREATED:
                match next_:
                    case BatchedPartitionPlanMappingStatus.VALIDATED | BatchedPartitionPlanMappingStatus.RETIRED:
                        return True
                return False
            case BatchedPartitionPlanMappingStatus.VALIDATED:
                return next_ == BatchedPartitionPlanMappingStatus.PUBLISHED or next_ == BatchedPartitionPlanMappingStatus.RETIRED
            case BatchedPartitionPlanMappingStatus.PUBLISHED:
                return next_ == BatchedPartitionPlanMappingStatus.RETIRED
        return False

    def move_to(self, next_: BatchedPartitionPlanMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched partition plan mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_load(self) -> float:
        return round(self.minimum + self.sample_rate, 2)

    def copy(self) -> BatchedPartitionPlanMapping:
        return BatchedPartitionPlanMapping(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            sample_rate=self.sample_rate,
            dataset_id=self.dataset_id,
            attributes=self.attributes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_partition_plan_mapping(code: str, label: str) -> BatchedPartitionPlanMapping:
    """Starts a batched partition plan mapping in status created."""
    return BatchedPartitionPlanMapping(
        code=code,
        label=label,
        minimum=0.0,
        sample_rate=0.0,
        dataset_id="",
        attributes={},
        source="",
        status=BatchedPartitionPlanMappingStatus.CREATED,
    )


class BatchedPartitionPlanMappingRule(Protocol):
    """A rule a batched partition plan mapping must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPartitionPlanMapping) -> list[str]: ...


@dataclass
class BatchedPartitionPlanMappingCodePrefixRule:
    prefix: str

    def check(self, item: BatchedPartitionPlanMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedPartitionPlanMappingRequiredDatasetIdRule:
    message: str

    def check(self, item: BatchedPartitionPlanMapping) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanMappingRequiredSourceRule:
    message: str

    def check(self, item: BatchedPartitionPlanMapping) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPartitionPlanMappingValidator:
    """Runs every rule of a batched partition plan mapping."""

    rules: list[BatchedPartitionPlanMappingRule]

    def validate(self, item: BatchedPartitionPlanMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPartitionPlanMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPartitionPlanMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_partition_plan_mapping_validator() -> BatchedPartitionPlanMappingValidator:
    return BatchedPartitionPlanMappingValidator(
        rules=[BatchedPartitionPlanMappingCodePrefixRule(prefix="ACM"), BatchedPartitionPlanMappingRequiredDatasetIdRule(message="batched partition plan mapping needs this field"), BatchedPartitionPlanMappingRequiredSourceRule(message="batched partition plan mapping needs an entry")],
    )


class BatchedPartitionPlanMappingStore(Protocol):
    """Keeps batched partition plan mappings by code."""

    def find(self, code: str) -> BatchedPartitionPlanMapping | None: ...

    def save(self, item: BatchedPartitionPlanMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPartitionPlanMapping]: ...


@dataclass
class MemoryBatchedPartitionPlanMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPartitionPlanMapping]
    order: list[str]

    def find(self, code: str) -> BatchedPartitionPlanMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPartitionPlanMapping) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[BatchedPartitionPlanMapping]:
        out: list[BatchedPartitionPlanMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_partition_plan_mapping_store() -> BatchedPartitionPlanMappingStore:
    return MemoryBatchedPartitionPlanMappingStore(items={}, order=[])


@dataclass
class CachedBatchedPartitionPlanMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPartitionPlanMappingStore
    entries: dict[str, BatchedPartitionPlanMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPartitionPlanMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPartitionPlanMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPartitionPlanMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPartitionPlanMapping]:
        return self.inner.list()


def new_cached_batched_partition_plan_mapping_store(
    inner: MemoryBatchedPartitionPlanMappingStore,
    ttl: int,
    clock: Clock,
) -> BatchedPartitionPlanMappingStore:
    return CachedBatchedPartitionPlanMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPartitionPlanMappingQuery:
    """Selects batched partition plan mappings. Empty fields match all."""

    source: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPartitionPlanMapping) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPartitionPlanMapping]) -> list[BatchedPartitionPlanMapping]:
        matched: list[BatchedPartitionPlanMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_partition_plan_mappings(
    store: BatchedPartitionPlanMappingStore,
    query: BatchedPartitionPlanMappingQuery,
) -> list[BatchedPartitionPlanMapping]:
    return query.apply(store.list())


@dataclass
class BatchedPartitionPlanMappingView:
    """How screens and exports show a batched partition plan mapping."""

    code_text: str
    label_text: str
    minimum_text: str
    sample_rate_text: str
    dataset_id: str
    source: str
    status_label: str


def to_batched_partition_plan_mapping_view(item: BatchedPartitionPlanMapping) -> BatchedPartitionPlanMappingView:
    return BatchedPartitionPlanMappingView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 64),
        minimum_text=format(item.minimum, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        dataset_id=item.dataset_id,
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_batched_partition_plan_mapping_views(
    items: list[BatchedPartitionPlanMapping],
) -> list[BatchedPartitionPlanMappingView]:
    views: list[BatchedPartitionPlanMappingView] = []
    for item in items:
        views.append(to_batched_partition_plan_mapping_view(item))
    return views


def sum_batched_partition_plan_mapping_view(view: BatchedPartitionPlanMappingView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_minimum + parsed_sample_rate


def probe_batched_partition_plan_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-partition-plan-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_partition_plan_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def batched_partition_plan_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 70048.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 70048.0:
            break
        spent += amount
        accepted += 1
    return accepted


def batched_partition_plan_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_fallback_dead_letter_tiers_for_mapping(items: list[FallbackDeadLetterTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_batched_partition_plan_mappings_from_tier(
    items: list[FallbackDeadLetterTier],
) -> list[BatchedPartitionPlanMapping]:
    out: list[BatchedPartitionPlanMapping] = []
    for item in items:
        derived = new_batched_partition_plan_mapping(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def apply_batched_partition_plan_mapping(item: BatchedPartitionPlanMapping) -> float:
    return fallback_dead_letter_tier_weight(5, True)
