"""Throttle slots: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleSlotStatus(StrEnum):
    """Where a throttle slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ThrottleSlot:
    """A throttle slot. Its code is unique within a tenant."""

    code: str
    title: str
    currency: str
    freshness_hours: int
    attributes: dict[str, str]
    label: str
    archived: bool
    watermark: int
    cost: float
    budget: float
    status: ThrottleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ThrottleSlotStatus) -> bool:
        match self.status:
            case ThrottleSlotStatus.OPEN:
                return next_ == ThrottleSlotStatus.IN_REVIEW or next_ == ThrottleSlotStatus.RESOLVED
            case ThrottleSlotStatus.IN_REVIEW:
                match next_:
                    case ThrottleSlotStatus.ARCHIVED:
                        return True
                return False
            case ThrottleSlotStatus.RESOLVED:
                match next_:
                    case ThrottleSlotStatus.REOPENED:
                        return True
                return False
            case ThrottleSlotStatus.REOPENED:
                match next_:
                    case ThrottleSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'throttle slot'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_value(self) -> float:
        return round(float(self.watermark) - self.cost, 2)

    def copy(self) -> ThrottleSlot:
        return ThrottleSlot(
            code=self.code,
            title=self.title,
            currency=self.currency,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            label=self.label,
            archived=self.archived,
            watermark=self.watermark,
            cost=self.cost,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_throttle_slot(code: str, title: str) -> ThrottleSlot:
    """Starts a throttle slot in status open."""
    return ThrottleSlot(
        code=code,
        title=title,
        currency="",
        freshness_hours=0,
        attributes={},
        label="",
        archived=False,
        watermark=0,
        cost=0.0,
        budget=0.0,
        status=ThrottleSlotStatus.OPEN,
    )


class ThrottleSlotRule(Protocol):
    """A rule a throttle slot must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleSlot) -> list[str]: ...


@dataclass
class ThrottleSlotCodeLengthRule:
    max_length: int

    def check(self, item: ThrottleSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleSlotCodePrefixRule:
    prefix: str

    def check(self, item: ThrottleSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottleSlotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ThrottleSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class ThrottleSlotRequiredTitleRule:
    message: str

    def check(self, item: ThrottleSlot) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleSlotValidator:
    """Runs every rule of a throttle slot."""

    rules: list[ThrottleSlotRule]

    def validate(self, item: ThrottleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_slot_validator() -> ThrottleSlotValidator:
    return ThrottleSlotValidator(
        rules=[ThrottleSlotCodeLengthRule(max_length=80), ThrottleSlotCodePrefixRule(prefix="REF"), ThrottleSlotAllowedCodeRule(allowed=[]), ThrottleSlotRequiredTitleRule(message="throttle slot needs this field")],
    )


class ThrottleSlotStore(Protocol):
    """Keeps throttle slots by code."""

    def find(self, code: str) -> ThrottleSlot | None: ...

    def save(self, item: ThrottleSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleSlot]: ...


@dataclass
class MemoryThrottleSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleSlot]
    order: list[str]

    def find(self, code: str) -> ThrottleSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleSlot) -> None:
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

    def list(self) -> list[ThrottleSlot]:
        out: list[ThrottleSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_slot_store() -> ThrottleSlotStore:
    return MemoryThrottleSlotStore(items={}, order=[])


@dataclass
class CachedThrottleSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleSlotStore
    entries: dict[str, ThrottleSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleSlot]:
        return self.inner.list()


def new_cached_throttle_slot_store(inner: MemoryThrottleSlotStore, ttl: int, clock: Clock) -> ThrottleSlotStore:
    return CachedThrottleSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleSlotQuery:
    """Selects throttle slots. Empty fields match all."""

    title: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleSlot]) -> list[ThrottleSlot]:
        matched: list[ThrottleSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_slots(store: ThrottleSlotStore, query: ThrottleSlotQuery) -> list[ThrottleSlot]:
    return query.apply(store.list())


class ThrottleSlotStep(Protocol):
    """One step of the throttle slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleSlot, value: float) -> float: ...


@dataclass
class ThrottleSlotFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: ThrottleSlot, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RoundingThrottleSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ThrottleSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredThrottleSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ThrottleSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ThrottleSlotEngine:
    """Runs the throttle slot steps in order and keeps a trace of each."""

    steps: list[ThrottleSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottleSlot) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_slot_engine() -> ThrottleSlotEngine:
    return ThrottleSlotEngine(
        steps=[ThrottleSlotFreshnessHoursOffsetAdjuster(weight=0.68), RoundingThrottleSlotAdjuster(step=0.1), TieredThrottleSlotAdjuster(bounds=[2787.0, 8651.0, 9145.0, 9569.0], rates=[0.88, 0.89, 0.91, 1.04])],
        trace=[],
        floor=2.9,
        ceiling=44774.6,
    )


@dataclass
class ThrottleSlotReport:
    """Totals of throttle slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_throttle_slot_report(title: str, items: list[ThrottleSlot], clock: Clock) -> ThrottleSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ThrottleSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_throttle_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_throttle_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("throttle-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_throttle_slot_code(code: str) -> str:
    """Puts a throttle slot code in its canonical TS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TS-"):
        return clean
    return f"TS-{clean.replace(' ', '-')}"


def throttle_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89646.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89646.0:
            break
        spent += amount
        accepted += 1
    return accepted
