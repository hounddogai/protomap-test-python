"""Batched partition plan preferences: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedPartitionPlanPreferenceStatus(StrEnum):
    """Where a batched partition plan preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedPartitionPlanPreference:
    """A batched partition plan preference as the partition plan team keeps it."""

    code: str
    name: str
    checksum: str
    summary: str
    tags: list[str]
    job_id: str
    quantity: int
    ceiling: float
    pinned: bool
    status: BatchedPartitionPlanPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPartitionPlanPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPartitionPlanPreferenceStatus) -> bool:
        match self.status:
            case BatchedPartitionPlanPreferenceStatus.CREATED:
                match next_:
                    case BatchedPartitionPlanPreferenceStatus.VALIDATED:
                        return True
                return False
            case BatchedPartitionPlanPreferenceStatus.VALIDATED:
                return next_ == BatchedPartitionPlanPreferenceStatus.PUBLISHED
            case BatchedPartitionPlanPreferenceStatus.PUBLISHED:
                return next_ == BatchedPartitionPlanPreferenceStatus.RETIRED
        return False

    def move_to(self, next_: BatchedPartitionPlanPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched partition plan preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'batched partition plan preference'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(float(self.quantity) * self.ceiling, 2)

    def copy(self) -> BatchedPartitionPlanPreference:
        return BatchedPartitionPlanPreference(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            summary=self.summary,
            tags=self.tags,
            job_id=self.job_id,
            quantity=self.quantity,
            ceiling=self.ceiling,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_partition_plan_preference(code: str, name: str) -> BatchedPartitionPlanPreference:
    """Starts a batched partition plan preference in status created."""
    return BatchedPartitionPlanPreference(
        code=code,
        name=name,
        checksum="",
        summary="",
        tags=[],
        job_id="",
        quantity=0,
        ceiling=0.0,
        pinned=False,
        status=BatchedPartitionPlanPreferenceStatus.CREATED,
    )


class BatchedPartitionPlanPreferenceRule(Protocol):
    """A rule a batched partition plan preference must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPartitionPlanPreference) -> list[str]: ...


@dataclass
class BatchedPartitionPlanPreferenceSummaryLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanPreference) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanPreferenceTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedPartitionPlanPreference) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedPartitionPlanPreferenceChecksumLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanPreference) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanPreferenceNameLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanPreference) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: BatchedPartitionPlanPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPartitionPlanPreferenceValidator:
    """Runs every rule of a batched partition plan preference."""

    rules: list[BatchedPartitionPlanPreferenceRule]

    def validate(self, item: BatchedPartitionPlanPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPartitionPlanPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPartitionPlanPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_partition_plan_preference_validator() -> BatchedPartitionPlanPreferenceValidator:
    return BatchedPartitionPlanPreferenceValidator(
        rules=[BatchedPartitionPlanPreferenceSummaryLengthRule(max_length=64), BatchedPartitionPlanPreferenceTagsLimitRule(max_count=80, banned=["batched", "regional", "default"]), BatchedPartitionPlanPreferenceChecksumLengthRule(max_length=32), BatchedPartitionPlanPreferenceNameLengthRule(max_length=3600), BatchedPartitionPlanPreferenceCodeLengthRule(max_length=80)],
    )


class BatchedPartitionPlanPreferenceStore(Protocol):
    """Keeps batched partition plan preferences by code."""

    def find(self, code: str) -> BatchedPartitionPlanPreference | None: ...

    def save(self, item: BatchedPartitionPlanPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPartitionPlanPreference]: ...


@dataclass
class MemoryBatchedPartitionPlanPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPartitionPlanPreference]
    order: list[str]

    def find(self, code: str) -> BatchedPartitionPlanPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPartitionPlanPreference) -> None:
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

    def list(self) -> list[BatchedPartitionPlanPreference]:
        out: list[BatchedPartitionPlanPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_partition_plan_preference_store() -> BatchedPartitionPlanPreferenceStore:
    return MemoryBatchedPartitionPlanPreferenceStore(items={}, order=[])


@dataclass
class CachedBatchedPartitionPlanPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPartitionPlanPreferenceStore
    entries: dict[str, BatchedPartitionPlanPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPartitionPlanPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPartitionPlanPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPartitionPlanPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPartitionPlanPreference]:
        return self.inner.list()


def new_cached_batched_partition_plan_preference_store(
    inner: MemoryBatchedPartitionPlanPreferenceStore,
    ttl: int,
    clock: Clock,
) -> BatchedPartitionPlanPreferenceStore:
    return CachedBatchedPartitionPlanPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPartitionPlanPreferenceQuery:
    """Selects batched partition plan preferences. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPartitionPlanPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPartitionPlanPreference]) -> list[BatchedPartitionPlanPreference]:
        matched: list[BatchedPartitionPlanPreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_partition_plan_preferences(
    store: BatchedPartitionPlanPreferenceStore,
    query: BatchedPartitionPlanPreferenceQuery,
) -> list[BatchedPartitionPlanPreference]:
    return query.apply(store.list())


class BatchedPartitionPlanPreferenceFactor(Protocol):
    """One step of the batched partition plan preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedPartitionPlanPreference, value: float) -> float: ...


@dataclass
class CapBatchedPartitionPlanPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedPartitionPlanPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedPartitionPlanPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedPartitionPlanPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class BatchedPartitionPlanPreferenceQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: BatchedPartitionPlanPreference, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class BatchedPartitionPlanPreferenceEngine:
    """Runs the batched partition plan preference steps in order and keeps a trace of each."""

    steps: list[BatchedPartitionPlanPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedPartitionPlanPreference) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BatchedPartitionPlanPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_partition_plan_preference_engine() -> BatchedPartitionPlanPreferenceEngine:
    return BatchedPartitionPlanPreferenceEngine(
        steps=[CapBatchedPartitionPlanPreferenceAdjuster(cap=26434.0), TieredBatchedPartitionPlanPreferenceAdjuster(bounds=[333.0, 2289.0, 6955.0], rates=[1.06, 0.99, 0.96]), BatchedPartitionPlanPreferenceQuantityOffsetAdjuster(weight=0.85)],
        trace=[],
        floor=3.2,
        ceiling=26336.0,
    )


@dataclass
class BatchedPartitionPlanPreferenceView:
    """How screens and exports show a batched partition plan preference."""

    code: str
    name: str
    checksum: str
    summary: str
    job_id_text: str
    quantity: str
    ceiling: str
    pinned_text: str
    status_label: str


def to_batched_partition_plan_preference_view(
    item: BatchedPartitionPlanPreference,
) -> BatchedPartitionPlanPreferenceView:
    return BatchedPartitionPlanPreferenceView(
        code=item.code,
        name=item.name,
        checksum=item.checksum,
        summary=item.summary,
        job_id_text=item.job_id,
        quantity=str(item.quantity),
        ceiling=format(item.ceiling, ".2f"),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_partition_plan_preference_views(
    items: list[BatchedPartitionPlanPreference],
) -> list[BatchedPartitionPlanPreferenceView]:
    views: list[BatchedPartitionPlanPreferenceView] = []
    for item in items:
        views.append(to_batched_partition_plan_preference_view(item))
    return views


def sum_batched_partition_plan_preference_view(view: BatchedPartitionPlanPreferenceView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_quantity) + parsed_ceiling


@dataclass
class BatchedPartitionPlanPreferenceReport:
    """Totals of batched partition plan preferences by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_partition_plan_preference_report(
    title: str,
    items: list[BatchedPartitionPlanPreference],
    clock: Clock,
) -> BatchedPartitionPlanPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return BatchedPartitionPlanPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def batched_partition_plan_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_batched_partition_plan_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_partition_plan_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4907.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4907.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_batched_partition_plan_preference(score: float) -> str:
    """Names the band a batched partition plan preference score falls in."""
    if score < 42.5:
        return "low"
    if score < 94.3:
        return "ok"
    return "medium"
