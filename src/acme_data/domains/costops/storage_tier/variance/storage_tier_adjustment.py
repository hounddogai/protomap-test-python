"""Storage tier adjustments: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StorageTierAdjustmentStatus(StrEnum):
    """Where a storage tier adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StorageTierAdjustment:
    """The record of a storage tier adjustment and its current status."""

    code: str
    title: str
    threshold: float
    cost: float
    visible: bool
    summary: str
    sequence: int
    locale: str
    status: StorageTierAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StorageTierAdjustmentStatus) -> bool:
        match self.status:
            case StorageTierAdjustmentStatus.IDLE:
                match next_:
                    case StorageTierAdjustmentStatus.WARMING:
                        return True
                return False
            case StorageTierAdjustmentStatus.WARMING:
                match next_:
                    case StorageTierAdjustmentStatus.READY:
                        return True
                return False
            case StorageTierAdjustmentStatus.READY:
                return next_ == StorageTierAdjustmentStatus.DRAINING or next_ == StorageTierAdjustmentStatus.STOPPED
            case StorageTierAdjustmentStatus.DRAINING:
                match next_:
                    case StorageTierAdjustmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StorageTierAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'storage tier adjustment'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(float(self.sequence) + self.threshold, 2)

    def copy(self) -> StorageTierAdjustment:
        return StorageTierAdjustment(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            cost=self.cost,
            visible=self.visible,
            summary=self.summary,
            sequence=self.sequence,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_storage_tier_adjustment(code: str, title: str) -> StorageTierAdjustment:
    """Starts a storage tier adjustment in status idle."""
    return StorageTierAdjustment(
        code=code,
        title=title,
        threshold=0.0,
        cost=0.0,
        visible=False,
        summary="",
        sequence=0,
        locale="",
        status=StorageTierAdjustmentStatus.IDLE,
    )


class StorageTierAdjustmentRule(Protocol):
    """A rule a storage tier adjustment must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierAdjustment) -> list[str]: ...


@dataclass
class StorageTierAdjustmentLocaleLengthRule:
    max_length: int

    def check(self, item: StorageTierAdjustment) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: StorageTierAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAdjustmentCostRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierAdjustment) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class StorageTierAdjustmentSequenceRangeRule:
    min: int
    max: int

    def check(self, item: StorageTierAdjustment) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StorageTierAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: StorageTierAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAdjustmentValidator:
    """Runs every rule of a storage tier adjustment."""

    rules: list[StorageTierAdjustmentRule]

    def validate(self, item: StorageTierAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_adjustment_validator() -> StorageTierAdjustmentValidator:
    return StorageTierAdjustmentValidator(
        rules=[StorageTierAdjustmentLocaleLengthRule(max_length=32), StorageTierAdjustmentCodeLengthRule(max_length=80), StorageTierAdjustmentCostRangeRule(min=0.4, max=2979.7), StorageTierAdjustmentSequenceRangeRule(min=16, max=64), StorageTierAdjustmentTitleLengthRule(max_length=120)],
    )


class StorageTierAdjustmentStore(Protocol):
    """Keeps storage tier adjustments by code."""

    def find(self, code: str) -> StorageTierAdjustment | None: ...

    def save(self, item: StorageTierAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StorageTierAdjustment]: ...


@dataclass
class MemoryStorageTierAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StorageTierAdjustment]
    order: list[str]

    def find(self, code: str) -> StorageTierAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StorageTierAdjustment) -> None:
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

    def list(self) -> list[StorageTierAdjustment]:
        out: list[StorageTierAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_storage_tier_adjustment_store() -> StorageTierAdjustmentStore:
    return MemoryStorageTierAdjustmentStore(items={}, order=[])


@dataclass
class CachedStorageTierAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStorageTierAdjustmentStore
    entries: dict[str, StorageTierAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StorageTierAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StorageTierAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StorageTierAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StorageTierAdjustment]:
        return self.inner.list()


def new_cached_storage_tier_adjustment_store(
    inner: MemoryStorageTierAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> StorageTierAdjustmentStore:
    return CachedStorageTierAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StorageTierAdjustmentQuery:
    """Selects storage tier adjustments. Empty fields match all."""

    locale: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: StorageTierAdjustment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StorageTierAdjustment]) -> list[StorageTierAdjustment]:
        matched: list[StorageTierAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_storage_tier_adjustments(
    store: StorageTierAdjustmentStore,
    query: StorageTierAdjustmentQuery,
) -> list[StorageTierAdjustment]:
    return query.apply(store.list())


class StorageTierAdjustmentModifier(Protocol):
    """One step of the storage tier adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StorageTierAdjustment, value: float) -> float: ...


@dataclass
class LocaleStorageTierAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StorageTierAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStorageTierAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StorageTierAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStorageTierAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StorageTierAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentStorageTierAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StorageTierAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStorageTierAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StorageTierAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StorageTierAdjustmentEngine:
    """Runs the storage tier adjustment steps in order and keeps a trace of each."""

    steps: list[StorageTierAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StorageTierAdjustment) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[StorageTierAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_storage_tier_adjustment_engine() -> StorageTierAdjustmentEngine:
    return StorageTierAdjustmentEngine(
        steps=[LocaleStorageTierAdjustmentAdjuster(factors={"central": 0.73}), TieredStorageTierAdjustmentAdjuster(bounds=[4021.0, 7764.0], rates=[0.96, 0.8]), RoundingStorageTierAdjustmentAdjuster(step=0.05), PercentStorageTierAdjustmentAdjuster(percent=17.9), MinimumStorageTierAdjustmentAdjuster(minimum=33.9)],
        trace=[],
        floor=2.2,
        ceiling=31185.7,
    )


@dataclass
class StorageTierAdjustmentView:
    """How screens and exports show a storage tier adjustment."""

    code_text: str
    title: str
    threshold: str
    cost_text: str
    visible: str
    summary: str
    sequence_text: str
    locale: str
    status_label: str


def to_storage_tier_adjustment_view(item: StorageTierAdjustment) -> StorageTierAdjustmentView:
    return StorageTierAdjustmentView(
        code_text=truncate(item.code, 80),
        title=item.title,
        threshold=format(item.threshold, ".2f"),
        cost_text=format(item.cost, ".2f"),
        visible=f"{item.visible}",
        summary=item.summary,
        sequence_text=str(item.sequence),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_storage_tier_adjustment_views(items: list[StorageTierAdjustment]) -> list[StorageTierAdjustmentView]:
    views: list[StorageTierAdjustmentView] = []
    for item in items:
        views.append(to_storage_tier_adjustment_view(item))
    return views


def sum_storage_tier_adjustment_view(view: StorageTierAdjustmentView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_cost = float(view.cost_text)
    parsed_sequence = int(view.sequence_text)
    return parsed_threshold + parsed_cost + float(parsed_sequence)


@dataclass
class StorageTierAdjustmentReport:
    """Totals of storage tier adjustments by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_storage_tier_adjustment_report(
    title: str,
    items: list[StorageTierAdjustment],
    clock: Clock,
) -> StorageTierAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return StorageTierAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_storage_tier_adjustment_code(code: str) -> str:
    """Puts a storage tier adjustment code in its canonical STA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STA-"):
        return clean
    return f"STA-{clean.replace(' ', '-')}"


def storage_tier_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93342.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93342.0:
            break
        spent += amount
        accepted += 1
    return accepted


def storage_tier_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
