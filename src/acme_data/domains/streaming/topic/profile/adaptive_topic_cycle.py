"""Adaptive topic cycles: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveTopicCycleStatus(StrEnum):
    """Where a adaptive topic cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AdaptiveTopicCycle:
    """A adaptive topic cycle. Its code is unique within a tenant."""

    code: str
    label: str
    margin: float
    category: str
    row_count: int
    discount: float
    ceiling: float
    floor_value: float
    name: str
    status: AdaptiveTopicCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveTopicCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AdaptiveTopicCycleStatus) -> bool:
        match self.status:
            case AdaptiveTopicCycleStatus.PROPOSED:
                match next_:
                    case AdaptiveTopicCycleStatus.REJECTED | AdaptiveTopicCycleStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveTopicCycleStatus.APPROVED:
                match next_:
                    case AdaptiveTopicCycleStatus.REJECTED | AdaptiveTopicCycleStatus.WITHDRAWN:
                        return True
                return False
            case AdaptiveTopicCycleStatus.REJECTED:
                match next_:
                    case AdaptiveTopicCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveTopicCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive topic cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive topic cycle'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.row_count) * self.ceiling, 2)

    def copy(self) -> AdaptiveTopicCycle:
        return AdaptiveTopicCycle(
            code=self.code,
            label=self.label,
            margin=self.margin,
            category=self.category,
            row_count=self.row_count,
            discount=self.discount,
            ceiling=self.ceiling,
            floor_value=self.floor_value,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_adaptive_topic_cycle(code: str, label: str) -> AdaptiveTopicCycle:
    """Starts a adaptive topic cycle in status proposed."""
    return AdaptiveTopicCycle(
        code=code,
        label=label,
        margin=0.0,
        category="",
        row_count=0,
        discount=0.0,
        ceiling=0.0,
        floor_value=0.0,
        name="",
        status=AdaptiveTopicCycleStatus.PROPOSED,
    )


class AdaptiveTopicCycleRule(Protocol):
    """A rule a adaptive topic cycle must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveTopicCycle) -> list[str]: ...


@dataclass
class AdaptiveTopicCycleDiscountRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveTopicCycle) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveTopicCycleCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveTopicCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveTopicCycleMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveTopicCycle) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveTopicCycleRequiredCategoryRule:
    message: str

    def check(self, item: AdaptiveTopicCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTopicCycleRequiredNameRule:
    message: str

    def check(self, item: AdaptiveTopicCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveTopicCycleValidator:
    """Runs every rule of a adaptive topic cycle."""

    rules: list[AdaptiveTopicCycleRule]

    def validate(self, item: AdaptiveTopicCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveTopicCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveTopicCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_topic_cycle_validator() -> AdaptiveTopicCycleValidator:
    return AdaptiveTopicCycleValidator(
        rules=[AdaptiveTopicCycleDiscountRangeRule(min=3.1, max=2594.3), AdaptiveTopicCycleCodeLengthRule(max_length=80), AdaptiveTopicCycleMarginRangeRule(min=3.6, max=106.4), AdaptiveTopicCycleRequiredCategoryRule(message="adaptive topic cycle needs a value"), AdaptiveTopicCycleRequiredNameRule(message="adaptive topic cycle needs a value")],
    )


class AdaptiveTopicCycleStore(Protocol):
    """Keeps adaptive topic cycles by code."""

    def find(self, code: str) -> AdaptiveTopicCycle | None: ...

    def save(self, item: AdaptiveTopicCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveTopicCycle]: ...


@dataclass
class MemoryAdaptiveTopicCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveTopicCycle]
    order: list[str]

    def find(self, code: str) -> AdaptiveTopicCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveTopicCycle) -> None:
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

    def list(self) -> list[AdaptiveTopicCycle]:
        out: list[AdaptiveTopicCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_topic_cycle_store() -> AdaptiveTopicCycleStore:
    return MemoryAdaptiveTopicCycleStore(items={}, order=[])


@dataclass
class CachedAdaptiveTopicCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveTopicCycleStore
    entries: dict[str, AdaptiveTopicCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveTopicCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveTopicCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveTopicCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveTopicCycle]:
        return self.inner.list()


def new_cached_adaptive_topic_cycle_store(
    inner: MemoryAdaptiveTopicCycleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveTopicCycleStore:
    return CachedAdaptiveTopicCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveTopicCycleQuery:
    """Selects adaptive topic cycles. Empty fields match all."""

    category: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveTopicCycle) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveTopicCycle]) -> list[AdaptiveTopicCycle]:
        matched: list[AdaptiveTopicCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_topic_cycles(
    store: AdaptiveTopicCycleStore,
    query: AdaptiveTopicCycleQuery,
) -> list[AdaptiveTopicCycle]:
    return query.apply(store.list())


class AdaptiveTopicCycleAdjuster(Protocol):
    """One step of the adaptive topic cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveTopicCycle, value: float) -> float: ...


@dataclass
class PercentAdaptiveTopicCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveTopicCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptiveTopicCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveTopicCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveTopicCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveTopicCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveTopicCycleEngine:
    """Runs the adaptive topic cycle steps in order and keeps a trace of each."""

    steps: list[AdaptiveTopicCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveTopicCycle) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveTopicCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_topic_cycle_engine() -> AdaptiveTopicCycleEngine:
    return AdaptiveTopicCycleEngine(
        steps=[PercentAdaptiveTopicCycleAdjuster(percent=0.7), TieredAdaptiveTopicCycleAdjuster(bounds=[1099.0, 3289.0, 7966.0], rates=[1.14, 1.13, 0.89]), CapAdaptiveTopicCycleAdjuster(cap=40013.0)],
        trace=[],
        floor=4.0,
        ceiling=31476.3,
    )


@dataclass
class AdaptiveTopicCycleReport:
    """Totals of adaptive topic cycles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_adaptive_topic_cycle_report(
    title: str,
    items: list[AdaptiveTopicCycle],
    clock: Clock,
) -> AdaptiveTopicCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveTopicCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveTopicCycleDesk:
    """Moves adaptive topic cycles through their life cycle and keeps a journal of what it did."""

    store: AdaptiveTopicCycleStore
    validator: AdaptiveTopicCycleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveTopicCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive topic cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveTopicCycleStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive topic cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveTopicCycleStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive topic cycle {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_topic_cycle_desk(store: AdaptiveTopicCycleStore, clock: Clock) -> AdaptiveTopicCycleDesk:
    return AdaptiveTopicCycleDesk(
        store=store,
        validator=default_adaptive_topic_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_topic_cycle_engine(),
    )


def adaptive_topic_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_topic_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_topic_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def adaptive_topic_cycle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
