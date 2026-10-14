"""Capped retention batches: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.tier.purpose_record import purpose_record_bucket
from acme_data.domains.governance.purpose.tier.rolling_purpose_group import RollingPurposeGroup
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class CappedRetentionBatchStatus(StrEnum):
    """Where a capped retention batch is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedRetentionBatch:
    """A capped retention batch. Its code is unique within a tenant."""

    code: str
    title: str
    margin: float
    description: str
    dataset_id: str
    weight: float
    partition: str
    null_ratio: float
    column: str
    status: CappedRetentionBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRetentionBatchStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedRetentionBatchStatus) -> bool:
        match self.status:
            case CappedRetentionBatchStatus.IDLE:
                match next_:
                    case CappedRetentionBatchStatus.WARMING | CappedRetentionBatchStatus.READY:
                        return True
                return False
            case CappedRetentionBatchStatus.WARMING:
                return next_ == CappedRetentionBatchStatus.READY or next_ == CappedRetentionBatchStatus.STOPPED
            case CappedRetentionBatchStatus.READY:
                match next_:
                    case CappedRetentionBatchStatus.STOPPED:
                        return True
                return False
            case CappedRetentionBatchStatus.DRAINING:
                return next_ == CappedRetentionBatchStatus.STOPPED
        return False

    def move_to(self, next_: CappedRetentionBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped retention batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped retention batch'} {self.code}"

    def projected_load(self) -> float:
        return round(self.margin + self.weight, 2)

    def copy(self) -> CappedRetentionBatch:
        return CappedRetentionBatch(
            code=self.code,
            title=self.title,
            margin=self.margin,
            description=self.description,
            dataset_id=self.dataset_id,
            weight=self.weight,
            partition=self.partition,
            null_ratio=self.null_ratio,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_retention_batch(code: str, title: str) -> CappedRetentionBatch:
    """Starts a capped retention batch in status idle."""
    return CappedRetentionBatch(
        code=code,
        title=title,
        margin=0.0,
        description="",
        dataset_id="",
        weight=0.0,
        partition="",
        null_ratio=0.0,
        column="",
        status=CappedRetentionBatchStatus.IDLE,
    )


class CappedRetentionBatchRule(Protocol):
    """A rule a capped retention batch must pass. Check returns its problems, or none."""

    def check(self, item: CappedRetentionBatch) -> list[str]: ...


@dataclass
class CappedRetentionBatchCodeLengthRule:
    max_length: int

    def check(self, item: CappedRetentionBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRetentionBatchRequiredTitleRule:
    message: str

    def check(self, item: CappedRetentionBatch) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRetentionBatchAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: CappedRetentionBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is out of range"]
        return []


@dataclass
class CappedRetentionBatchDatasetIdLengthRule:
    max_length: int

    def check(self, item: CappedRetentionBatch) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRetentionBatchValidator:
    """Runs every rule of a capped retention batch."""

    rules: list[CappedRetentionBatchRule]

    def validate(self, item: CappedRetentionBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRetentionBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRetentionBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_retention_batch_validator() -> CappedRetentionBatchValidator:
    return CappedRetentionBatchValidator(
        rules=[CappedRetentionBatchCodeLengthRule(max_length=64), CappedRetentionBatchRequiredTitleRule(message="capped retention batch needs an entry"), CappedRetentionBatchAllowedPartitionRule(allowed=[]), CappedRetentionBatchDatasetIdLengthRule(max_length=32)],
    )


class CappedRetentionBatchStore(Protocol):
    """Keeps capped retention batches by code."""

    def find(self, code: str) -> CappedRetentionBatch | None: ...

    def save(self, item: CappedRetentionBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedRetentionBatch]: ...


@dataclass
class MemoryCappedRetentionBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedRetentionBatch]
    order: list[str]

    def find(self, code: str) -> CappedRetentionBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedRetentionBatch) -> None:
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

    def list(self) -> list[CappedRetentionBatch]:
        out: list[CappedRetentionBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_retention_batch_store() -> CappedRetentionBatchStore:
    return MemoryCappedRetentionBatchStore(items={}, order=[])


@dataclass
class CachedCappedRetentionBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedRetentionBatchStore
    entries: dict[str, CappedRetentionBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedRetentionBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedRetentionBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedRetentionBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedRetentionBatch]:
        return self.inner.list()


def new_cached_capped_retention_batch_store(
    inner: MemoryCappedRetentionBatchStore,
    ttl: int,
    clock: Clock,
) -> CappedRetentionBatchStore:
    return CachedCappedRetentionBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedRetentionBatchQuery:
    """Selects capped retention batches. Empty fields match all."""

    title: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedRetentionBatch) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedRetentionBatch]) -> list[CappedRetentionBatch]:
        matched: list[CappedRetentionBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_retention_batches(
    store: CappedRetentionBatchStore,
    query: CappedRetentionBatchQuery,
) -> list[CappedRetentionBatch]:
    return query.apply(store.list())


@dataclass
class CappedRetentionBatchView:
    """How screens and exports show a capped retention batch."""

    code: str
    title: str
    margin: str
    description_text: str
    dataset_id: str
    weight: str
    partition_text: str
    null_ratio_text: str
    column_text: str
    status_label: str


def to_capped_retention_batch_view(item: CappedRetentionBatch) -> CappedRetentionBatchView:
    return CappedRetentionBatchView(
        code=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        description_text=item.description,
        dataset_id=truncate(item.dataset_id, 80),
        weight=format(item.weight, ".2f"),
        partition_text=item.partition,
        null_ratio_text=format(item.null_ratio, ".2f"),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_capped_retention_batch_views(items: list[CappedRetentionBatch]) -> list[CappedRetentionBatchView]:
    views: list[CappedRetentionBatchView] = []
    for item in items:
        views.append(to_capped_retention_batch_view(item))
    return views


def sum_capped_retention_batch_view(view: CappedRetentionBatchView) -> float:
    parsed_margin = float(view.margin)
    parsed_weight = float(view.weight)
    parsed_null_ratio = float(view.null_ratio_text)
    return parsed_margin + parsed_weight + parsed_null_ratio


def capped_retention_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_capped_retention_batch_code(code: str) -> str:
    """Puts a capped retention batch code in its canonical CRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRB-"):
        return clean
    return f"CRB-{clean.replace(' ', '-')}"


def capped_retention_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rolling_purpose_groups_for_batch(items: list[RollingPurposeGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_capped_retention_batches_from_group(items: list[RollingPurposeGroup]) -> list[CappedRetentionBatch]:
    out: list[CappedRetentionBatch] = []
    for item in items:
        derived = new_capped_retention_batch(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_capped_retention_batch(item: CappedRetentionBatch) -> str:
    return purpose_record_bucket(item.projected_load())
