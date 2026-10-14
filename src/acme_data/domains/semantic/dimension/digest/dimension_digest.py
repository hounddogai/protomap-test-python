"""Dimension digests: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionDigestStatus(StrEnum):
    """Where a dimension digest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DimensionDigest:
    """The record of a dimension digest and its current status."""

    code: str
    name: str
    source: str
    unit: str
    freshness_hours: int
    description: str
    version: int
    visible: bool
    row_count: int
    schema_version: int
    status: DimensionDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionDigestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DimensionDigestStatus) -> bool:
        match self.status:
            case DimensionDigestStatus.NEW:
                match next_:
                    case DimensionDigestStatus.QUEUED | DimensionDigestStatus.FAILED:
                        return True
                return False
            case DimensionDigestStatus.QUEUED:
                return next_ == DimensionDigestStatus.RUNNING
            case DimensionDigestStatus.RUNNING:
                match next_:
                    case DimensionDigestStatus.FAILED:
                        return True
                return False
            case DimensionDigestStatus.DONE:
                return next_ == DimensionDigestStatus.FAILED
        return False

    def move_to(self, next_: DimensionDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'dimension digest'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.schema_version) - float(self.version), 2)

    def copy(self) -> DimensionDigest:
        return DimensionDigest(
            code=self.code,
            name=self.name,
            source=self.source,
            unit=self.unit,
            freshness_hours=self.freshness_hours,
            description=self.description,
            version=self.version,
            visible=self.visible,
            row_count=self.row_count,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_dimension_digest(code: str, name: str) -> DimensionDigest:
    """Starts a dimension digest in status new."""
    return DimensionDigest(
        code=code,
        name=name,
        source="",
        unit="",
        freshness_hours=0,
        description="",
        version=0,
        visible=False,
        row_count=0,
        schema_version=0,
        status=DimensionDigestStatus.NEW,
    )


class DimensionDigestRule(Protocol):
    """A rule a dimension digest must pass. Check returns its problems, or none."""

    def check(self, item: DimensionDigest) -> list[str]: ...


@dataclass
class DimensionDigestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: DimensionDigest) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class DimensionDigestSourceLengthRule:
    max_length: int

    def check(self, item: DimensionDigest) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionDigestRequiredSourceRule:
    message: str

    def check(self, item: DimensionDigest) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionDigestRequiredCodeRule:
    message: str

    def check(self, item: DimensionDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionDigestRequiredNameRule:
    message: str

    def check(self, item: DimensionDigest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionDigestValidator:
    """Runs every rule of a dimension digest."""

    rules: list[DimensionDigestRule]

    def validate(self, item: DimensionDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_digest_validator() -> DimensionDigestValidator:
    return DimensionDigestValidator(
        rules=[DimensionDigestRowCountRangeRule(min=80, max=255), DimensionDigestSourceLengthRule(max_length=64), DimensionDigestRequiredSourceRule(message="dimension digest needs a value"), DimensionDigestRequiredCodeRule(message="dimension digest needs an entry"), DimensionDigestRequiredNameRule(message="dimension digest needs a value")],
    )


class DimensionDigestStore(Protocol):
    """Keeps dimension digests by code."""

    def find(self, code: str) -> DimensionDigest | None: ...

    def save(self, item: DimensionDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionDigest]: ...


@dataclass
class MemoryDimensionDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionDigest]
    order: list[str]

    def find(self, code: str) -> DimensionDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionDigest) -> None:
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

    def list(self) -> list[DimensionDigest]:
        out: list[DimensionDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_digest_store() -> DimensionDigestStore:
    return MemoryDimensionDigestStore(items={}, order=[])


@dataclass
class CachedDimensionDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionDigestStore
    entries: dict[str, DimensionDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionDigest]:
        return self.inner.list()


def new_cached_dimension_digest_store(
    inner: MemoryDimensionDigestStore,
    ttl: int,
    clock: Clock,
) -> DimensionDigestStore:
    return CachedDimensionDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionDigestQuery:
    """Selects dimension digests. Empty fields match all."""

    source: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionDigest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionDigest]) -> list[DimensionDigest]:
        matched: list[DimensionDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_digests(store: DimensionDigestStore, query: DimensionDigestQuery) -> list[DimensionDigest]:
    return query.apply(store.list())


class DimensionDigestStep(Protocol):
    """One step of the dimension digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionDigest, value: float) -> float: ...


@dataclass
class MinimumDimensionDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DimensionDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingDimensionDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DimensionDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredDimensionDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DimensionDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDimensionDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DimensionDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionDigestRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DimensionDigest, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class DimensionDigestEngine:
    """Runs the dimension digest steps in order and keeps a trace of each."""

    steps: list[DimensionDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DimensionDigest) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DimensionDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_dimension_digest_engine() -> DimensionDigestEngine:
    return DimensionDigestEngine(
        steps=[MinimumDimensionDigestAdjuster(minimum=24.5), RoundingDimensionDigestAdjuster(step=5.0), TieredDimensionDigestAdjuster(bounds=[1426.0, 5003.0, 6242.0, 8907.0], rates=[1.05, 0.93, 0.9, 1.02]), PercentDimensionDigestAdjuster(percent=-22.8), DimensionDigestRowCountOffsetAdjuster(weight=0.36)],
        trace=[],
        floor=0.5,
        ceiling=93650.6,
    )


@dataclass
class DimensionDigestView:
    """How screens and exports show a dimension digest."""

    code_text: str
    name: str
    source_text: str
    unit: str
    freshness_hours: str
    description: str
    version: str
    visible: str
    row_count: str
    schema_version_text: str
    status_label: str


def to_dimension_digest_view(item: DimensionDigest) -> DimensionDigestView:
    return DimensionDigestView(
        code_text=item.code,
        name=truncate(item.name, 120),
        source_text=item.source,
        unit=truncate(item.unit, 40),
        freshness_hours=str(item.freshness_hours),
        description=truncate(item.description, 80),
        version=str(item.version),
        visible=f"{item.visible}",
        row_count=str(item.row_count),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_digest_views(items: list[DimensionDigest]) -> list[DimensionDigestView]:
    views: list[DimensionDigestView] = []
    for item in items:
        views.append(to_dimension_digest_view(item))
    return views


def sum_dimension_digest_view(view: DimensionDigestView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_version = int(view.version)
    parsed_row_count = int(view.row_count)
    return float(parsed_freshness_hours) + float(parsed_version) + float(parsed_row_count)


@dataclass
class DimensionDigestReport:
    """Totals of dimension digests by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_dimension_digest_report(title: str, items: list[DimensionDigest], clock: Clock) -> DimensionDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return DimensionDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def dimension_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29105.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29105.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dimension_digest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
