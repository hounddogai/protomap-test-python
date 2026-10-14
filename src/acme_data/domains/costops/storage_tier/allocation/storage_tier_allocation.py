"""Storage tier allocations: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierAllocationStatus(StrEnum):
    """Where a storage tier allocation is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StorageTierAllocation:
    """A storage tier allocation as the storage tier team keeps it."""

    code: str
    name: str
    watermark: int
    summary: str
    column: str
    dataset_id: str
    feature_name: str
    status: StorageTierAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierAllocationStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StorageTierAllocationStatus) -> bool:
        match self.status:
            case StorageTierAllocationStatus.OPEN:
                return next_ == StorageTierAllocationStatus.IN_REVIEW or next_ == StorageTierAllocationStatus.REOPENED
            case StorageTierAllocationStatus.IN_REVIEW:
                return next_ == StorageTierAllocationStatus.REOPENED
            case StorageTierAllocationStatus.RESOLVED:
                match next_:
                    case StorageTierAllocationStatus.REOPENED | StorageTierAllocationStatus.ARCHIVED:
                        return True
                return False
            case StorageTierAllocationStatus.REOPENED:
                match next_:
                    case StorageTierAllocationStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'storage tier allocation'} {self.code}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> StorageTierAllocation:
        return StorageTierAllocation(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            summary=self.summary,
            column=self.column,
            dataset_id=self.dataset_id,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_storage_tier_allocation(code: str, name: str) -> StorageTierAllocation:
    """Starts a storage tier allocation in status open."""
    return StorageTierAllocation(
        code=code,
        name=name,
        watermark=0,
        summary="",
        column="",
        dataset_id="",
        feature_name="",
        status=StorageTierAllocationStatus.OPEN,
    )


class StorageTierAllocationRule(Protocol):
    """A rule a storage tier allocation must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierAllocation) -> list[str]: ...


@dataclass
class StorageTierAllocationRequiredColumnRule:
    message: str

    def check(self, item: StorageTierAllocation) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class StorageTierAllocationWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierAllocation) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class StorageTierAllocationNameLengthRule:
    max_length: int

    def check(self, item: StorageTierAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAllocationSummaryLengthRule:
    max_length: int

    def check(self, item: StorageTierAllocation) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAllocationCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierAllocationValidator:
    """Runs every rule of a storage tier allocation."""

    rules: list[StorageTierAllocationRule]

    def validate(self, item: StorageTierAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StorageTierAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_allocation_validator() -> StorageTierAllocationValidator:
    return StorageTierAllocationValidator(
        rules=[StorageTierAllocationRequiredColumnRule(message="storage tier allocation needs an entry"), StorageTierAllocationWatermarkRangeRule(min=16, max=255), StorageTierAllocationNameLengthRule(max_length=1000), StorageTierAllocationSummaryLengthRule(max_length=64), StorageTierAllocationCodePrefixRule(prefix="X")],
    )


class StorageTierAllocationStore(Protocol):
    """Keeps storage tier allocations by code."""

    def find(self, code: str) -> StorageTierAllocation | None: ...

    def save(self, item: StorageTierAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierAllocation]: ...


@dataclass
class MemoryStorageTierAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierAllocation]
    order: list[str]

    def find(self, code: str) -> StorageTierAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierAllocation) -> None:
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

    def list(self) -> list[StorageTierAllocation]:
        out: list[StorageTierAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_allocation_store() -> StorageTierAllocationStore:
    return MemoryStorageTierAllocationStore(items={}, order=[])


@dataclass
class CachedStorageTierAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierAllocationStore
    entries: dict[str, StorageTierAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierAllocation]:
        return self.inner.list()


def new_cached_storage_tier_allocation_store(
    inner: MemoryStorageTierAllocationStore,
    ttl: int,
    clock: Clock,
) -> StorageTierAllocationStore:
    return CachedStorageTierAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierAllocationQuery:
    """Selects storage tier allocations. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierAllocation) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierAllocation]) -> list[StorageTierAllocation]:
        matched: list[StorageTierAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_allocations(
    store: StorageTierAllocationStore,
    query: StorageTierAllocationQuery,
) -> list[StorageTierAllocation]:
    return query.apply(store.list())


class StorageTierAllocationStep(Protocol):
    """One step of the storage tier allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierAllocation, value: float) -> float: ...


@dataclass
class NameStorageTierAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StorageTierAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStorageTierAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStorageTierAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StorageTierAllocationWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: StorageTierAllocation, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class StorageTierAllocationEngine:
    """Runs the storage tier allocation steps in order and keeps a trace of each."""

    steps: list[StorageTierAllocationStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StorageTierAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StorageTierAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_storage_tier_allocation_engine() -> StorageTierAllocationEngine:
    return StorageTierAllocationEngine(
        steps=[NameStorageTierAllocationAdjuster(factors={"south": 1.28, "retail": 1.29}), TieredStorageTierAllocationAdjuster(bounds=[3508.0, 8356.0], rates=[1.19, 1.17]), PercentStorageTierAllocationAdjuster(percent=2.4), StorageTierAllocationWatermarkOffsetAdjuster(weight=0.56)],
        trace=[],
        floor=1.6,
        ceiling=64241.1,
    )


@dataclass
class StorageTierAllocationView:
    """How screens and exports show a storage tier allocation."""

    code_text: str
    name_text: str
    watermark: str
    summary_text: str
    column_text: str
    dataset_id: str
    feature_name: str
    status_label: str


def to_storage_tier_allocation_view(item: StorageTierAllocation) -> StorageTierAllocationView:
    return StorageTierAllocationView(
        code_text=item.code,
        name_text=item.name,
        watermark=str(item.watermark),
        summary_text=item.summary,
        column_text=truncate(item.column, 40),
        dataset_id=truncate(item.dataset_id, 80),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_allocation_views(items: list[StorageTierAllocation]) -> list[StorageTierAllocationView]:
    views: list[StorageTierAllocationView] = []
    for item in items:
        views.append(to_storage_tier_allocation_view(item))
    return views


def sum_storage_tier_allocation_view(view: StorageTierAllocationView) -> float:
    parsed_watermark = int(view.watermark)
    return float(parsed_watermark)


@dataclass
class StorageTierAllocationReport:
    """Totals of storage tier allocations by name."""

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


def build_storage_tier_allocation_report(
    title: str,
    items: list[StorageTierAllocation],
    clock: Clock,
) -> StorageTierAllocationReport:
    groups: dict[str, list[StorageTierAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return StorageTierAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_storage_tier_allocation(score: float) -> str:
    """Names the band a storage tier allocation score falls in."""
    if score < 34.8:
        return "watch"
    if score < 70.3:
        return "high"
    return "low"


def merge_storage_tier_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_storage_tier_allocation_code(code: str) -> str:
    """Puts a storage tier allocation code in its canonical STA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STA-"):
        return clean
    return f"STA-{clean.replace(' ', '-')}"


def storage_tier_allocation_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
