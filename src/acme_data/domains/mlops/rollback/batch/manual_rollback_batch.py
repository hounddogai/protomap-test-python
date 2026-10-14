"""Manual rollback batches: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualRollbackBatchStatus(StrEnum):
    """Where a manual rollback batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualRollbackBatch:
    """A manual rollback batch as the rollback team keeps it."""

    code: str
    label: str
    capacity: int
    cost: float
    freshness_hours: int
    quantity: int
    status: ManualRollbackBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRollbackBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualRollbackBatchStatus) -> bool:
        match self.status:
            case ManualRollbackBatchStatus.PROPOSED:
                match next_:
                    case ManualRollbackBatchStatus.REJECTED:
                        return True
                return False
            case ManualRollbackBatchStatus.APPROVED:
                return next_ == ManualRollbackBatchStatus.REJECTED or next_ == ManualRollbackBatchStatus.WITHDRAWN
            case ManualRollbackBatchStatus.REJECTED:
                match next_:
                    case ManualRollbackBatchStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRollbackBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rollback batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_value(self) -> float:
        return round(float(self.capacity) + float(self.freshness_hours), 2)

    def copy(self) -> ManualRollbackBatch:
        return ManualRollbackBatch(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            cost=self.cost,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_rollback_batch(code: str, label: str) -> ManualRollbackBatch:
    """Starts a manual rollback batch in status proposed."""
    return ManualRollbackBatch(
        code=code,
        label=label,
        capacity=0,
        cost=0.0,
        freshness_hours=0,
        quantity=0,
        status=ManualRollbackBatchStatus.PROPOSED,
    )


class ManualRollbackBatchRule(Protocol):
    """A rule a manual rollback batch must pass. Check returns its problems, or none."""

    def check(self, item: ManualRollbackBatch) -> list[str]: ...


@dataclass
class ManualRollbackBatchCodeLengthRule:
    max_length: int

    def check(self, item: ManualRollbackBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualRollbackBatchCostRangeRule:
    min: float
    max: float

    def check(self, item: ManualRollbackBatch) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRollbackBatchRequiredCodeRule:
    message: str

    def check(self, item: ManualRollbackBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackBatchCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualRollbackBatch) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualRollbackBatchAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ManualRollbackBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class ManualRollbackBatchValidator:
    """Runs every rule of a manual rollback batch."""

    rules: list[ManualRollbackBatchRule]

    def validate(self, item: ManualRollbackBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRollbackBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRollbackBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rollback_batch_validator() -> ManualRollbackBatchValidator:
    return ManualRollbackBatchValidator(
        rules=[ManualRollbackBatchCodeLengthRule(max_length=32), ManualRollbackBatchCostRangeRule(min=7.3, max=4535.6), ManualRollbackBatchRequiredCodeRule(message="manual rollback batch needs this field"), ManualRollbackBatchCapacityRangeRule(min=64, max=86400), ManualRollbackBatchAllowedCodeRule(allowed=["fallback", "weighted"])],
    )


class ManualRollbackBatchStore(Protocol):
    """Keeps manual rollback batches by code."""

    def find(self, code: str) -> ManualRollbackBatch | None: ...

    def save(self, item: ManualRollbackBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRollbackBatch]: ...


@dataclass
class MemoryManualRollbackBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRollbackBatch]
    order: list[str]

    def find(self, code: str) -> ManualRollbackBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRollbackBatch) -> None:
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

    def list(self) -> list[ManualRollbackBatch]:
        out: list[ManualRollbackBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rollback_batch_store() -> ManualRollbackBatchStore:
    return MemoryManualRollbackBatchStore(items={}, order=[])


@dataclass
class CachedManualRollbackBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRollbackBatchStore
    entries: dict[str, ManualRollbackBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRollbackBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRollbackBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRollbackBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRollbackBatch]:
        return self.inner.list()


def new_cached_manual_rollback_batch_store(
    inner: MemoryManualRollbackBatchStore,
    ttl: int,
    clock: Clock,
) -> ManualRollbackBatchStore:
    return CachedManualRollbackBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRollbackBatchQuery:
    """Selects manual rollback batches. Empty fields match all."""

    label: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRollbackBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRollbackBatch]) -> list[ManualRollbackBatch]:
        matched: list[ManualRollbackBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rollback_batches(
    store: ManualRollbackBatchStore,
    query: ManualRollbackBatchQuery,
) -> list[ManualRollbackBatch]:
    return query.apply(store.list())


class ManualRollbackBatchModifier(Protocol):
    """One step of the manual rollback batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRollbackBatch, value: float) -> float: ...


@dataclass
class LabelManualRollbackBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualRollbackBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualRollbackBatchCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: ManualRollbackBatch, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class TieredManualRollbackBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRollbackBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapManualRollbackBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRollbackBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedManualRollbackBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRollbackBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualRollbackBatchEngine:
    """Runs the manual rollback batch steps in order and keeps a trace of each."""

    steps: list[ManualRollbackBatchModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualRollbackBatch) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualRollbackBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_rollback_batch_engine(flags: Registry) -> ManualRollbackBatchEngine:
    return ManualRollbackBatchEngine(
        steps=[LabelManualRollbackBatchAdjuster(factors={"retail": 1.14}), ManualRollbackBatchCostOffsetAdjuster(weight=1.05), TieredManualRollbackBatchAdjuster(bounds=[6645.0, 8884.0, 8926.0, 9646.0], rates=[0.86, 0.93, 1.13, 0.81]), CapManualRollbackBatchAdjuster(cap=1336.0), FlaggedManualRollbackBatchAdjuster(flags=flags, flag="manual-rollback-batch-scheduled", percent=-1.6)],
        trace=[],
        floor=1.5,
        ceiling=97545.9,
    )


@dataclass
class ManualRollbackBatchView:
    """How screens and exports show a manual rollback batch."""

    code: str
    label: str
    capacity: str
    cost: str
    freshness_hours: str
    quantity: str
    status_label: str


def to_manual_rollback_batch_view(item: ManualRollbackBatch) -> ManualRollbackBatchView:
    return ManualRollbackBatchView(
        code=item.code,
        label=item.label,
        capacity=str(item.capacity),
        cost=format(item.cost, ".2f"),
        freshness_hours=str(item.freshness_hours),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_manual_rollback_batch_views(items: list[ManualRollbackBatch]) -> list[ManualRollbackBatchView]:
    views: list[ManualRollbackBatchView] = []
    for item in items:
        views.append(to_manual_rollback_batch_view(item))
    return views


def sum_manual_rollback_batch_view(view: ManualRollbackBatchView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_cost = float(view.cost)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_capacity) + parsed_cost + float(parsed_freshness_hours)


@dataclass
class ManualRollbackBatchReport:
    """Totals of manual rollback batches by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_manual_rollback_batch_report(
    title: str,
    items: list[ManualRollbackBatch],
    clock: Clock,
) -> ManualRollbackBatchReport:
    groups: dict[str, list[ManualRollbackBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualRollbackBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ManualRollbackBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_rollback_batch_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_manual_rollback_batch_code(code: str) -> str:
    """Puts a manual rollback batch code in its canonical MRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRB-"):
        return clean
    return f"MRB-{clean.replace(' ', '-')}"


def classify_manual_rollback_batch(score: float) -> str:
    """Names the band a manual rollback batch score falls in."""
    if score < 17.5:
        return "medium"
    if score < 74.9:
        return "watch"
    if score < 75.1:
        return "critical"
    return "minimal"
