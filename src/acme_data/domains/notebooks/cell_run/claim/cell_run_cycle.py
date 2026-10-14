"""Cell run cycles: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CellRunCycleStatus(StrEnum):
    """Where a cell run cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CellRunCycle:
    """The record of a cell run cycle and its current status."""

    code: str
    label: str
    threshold: float
    score: float
    amount: float
    timezone: str
    ends_at: int
    created_at: int
    discount: float
    column: str
    status: CellRunCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CellRunCycleStatus) -> bool:
        match self.status:
            case CellRunCycleStatus.CREATED:
                match next_:
                    case CellRunCycleStatus.VALIDATED | CellRunCycleStatus.RETIRED:
                        return True
                return False
            case CellRunCycleStatus.VALIDATED:
                match next_:
                    case CellRunCycleStatus.PUBLISHED | CellRunCycleStatus.RETIRED:
                        return True
                return False
            case CellRunCycleStatus.PUBLISHED:
                match next_:
                    case CellRunCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) - float(self.created_at), 2)

    def copy(self) -> CellRunCycle:
        return CellRunCycle(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            score=self.score,
            amount=self.amount,
            timezone=self.timezone,
            ends_at=self.ends_at,
            created_at=self.created_at,
            discount=self.discount,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cell_run_cycle(code: str, label: str) -> CellRunCycle:
    """Starts a cell run cycle in status created."""
    return CellRunCycle(
        code=code,
        label=label,
        threshold=0.0,
        score=0.0,
        amount=0.0,
        timezone="",
        ends_at=0,
        created_at=0,
        discount=0.0,
        column="",
        status=CellRunCycleStatus.CREATED,
    )


class CellRunCycleRule(Protocol):
    """A rule a cell run cycle must pass. Check returns its problems, or none."""

    def check(self, item: CellRunCycle) -> list[str]: ...


@dataclass
class CellRunCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: CellRunCycle) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class CellRunCycleAmountRangeRule:
    min: float
    max: float

    def check(self, item: CellRunCycle) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CellRunCycleCodePrefixRule:
    prefix: str

    def check(self, item: CellRunCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CellRunCycleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: CellRunCycle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunCycleValidator:
    """Runs every rule of a cell run cycle."""

    rules: list[CellRunCycleRule]

    def validate(self, item: CellRunCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_cycle_validator() -> CellRunCycleValidator:
    return CellRunCycleValidator(
        rules=[CellRunCycleScoreRangeRule(min=1.6, max=1928.4), CellRunCycleAmountRangeRule(min=5.2, max=1265.5), CellRunCycleCodePrefixRule(prefix="ACM"), CellRunCycleThresholdRangeRule(min=5.6, max=545.8)],
    )


class CellRunCycleStore(Protocol):
    """Keeps cell run cycles by code."""

    def find(self, code: str) -> CellRunCycle | None: ...

    def save(self, item: CellRunCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunCycle]: ...


@dataclass
class MemoryCellRunCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunCycle]
    order: list[str]

    def find(self, code: str) -> CellRunCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunCycle) -> None:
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

    def list(self) -> list[CellRunCycle]:
        out: list[CellRunCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_cycle_store() -> CellRunCycleStore:
    return MemoryCellRunCycleStore(items={}, order=[])


@dataclass
class CachedCellRunCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunCycleStore
    entries: dict[str, CellRunCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunCycle]:
        return self.inner.list()


def new_cached_cell_run_cycle_store(inner: MemoryCellRunCycleStore, ttl: int, clock: Clock) -> CellRunCycleStore:
    return CachedCellRunCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunCycleQuery:
    """Selects cell run cycles. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunCycle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunCycle]) -> list[CellRunCycle]:
        matched: list[CellRunCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_cycles(store: CellRunCycleStore, query: CellRunCycleQuery) -> list[CellRunCycle]:
    return query.apply(store.list())


class CellRunCycleAdjuster(Protocol):
    """One step of the cell run cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunCycle, value: float) -> float: ...


@dataclass
class FlaggedCellRunCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelCellRunCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CellRunCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCellRunCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingCellRunCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunCycleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: CellRunCycle, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CellRunCycleEngine:
    """Runs the cell run cycle steps in order and keeps a trace of each."""

    steps: list[CellRunCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CellRunCycle) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CellRunCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cell_run_cycle_engine(flags: Registry) -> CellRunCycleEngine:
    return CellRunCycleEngine(
        steps=[FlaggedCellRunCycleAdjuster(flags=flags, flag="cell-run-cycle-default", percent=5.1), LabelCellRunCycleAdjuster(factors={"west": 0.81, "south": 0.82}), TieredCellRunCycleAdjuster(bounds=[4625.0, 7075.0], rates=[0.9, 1.17]), RoundingCellRunCycleAdjuster(step=0.25), CellRunCycleScoreOffsetAdjuster(weight=1.87)],
        trace=[],
        floor=2.9,
        ceiling=77656.3,
    )


@dataclass
class CellRunCycleView:
    """How screens and exports show a cell run cycle."""

    code: str
    label: str
    threshold: str
    score: str
    amount: str
    timezone: str
    ends_at: str
    created_at: str
    discount: str
    column_text: str
    status_label: str


def to_cell_run_cycle_view(item: CellRunCycle) -> CellRunCycleView:
    return CellRunCycleView(
        code=item.code,
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        score=format(item.score, ".2f"),
        amount=format(item.amount, ".2f"),
        timezone=truncate(item.timezone, 120),
        ends_at=str(item.ends_at),
        created_at=str(item.created_at),
        discount=format(item.discount, ".2f"),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_cycle_views(items: list[CellRunCycle]) -> list[CellRunCycleView]:
    views: list[CellRunCycleView] = []
    for item in items:
        views.append(to_cell_run_cycle_view(item))
    return views


def sum_cell_run_cycle_view(view: CellRunCycleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_score = float(view.score)
    parsed_amount = float(view.amount)
    return parsed_threshold + parsed_score + parsed_amount


def normalize_cell_run_cycle_code(code: str) -> str:
    """Puts a cell run cycle code in its canonical CRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRC-"):
        return clean
    return f"CRC-{clean.replace(' ', '-')}"


def cell_run_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
