"""Lenient deployment cycles: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientDeploymentCycleStatus(StrEnum):
    """Where a lenient deployment cycle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientDeploymentCycle:
    """A lenient deployment cycle. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    limit: int
    channel: str
    category: str
    duration_minutes: int
    version: int
    status: LenientDeploymentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDeploymentCycleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientDeploymentCycleStatus) -> bool:
        match self.status:
            case LenientDeploymentCycleStatus.OPEN:
                match next_:
                    case LenientDeploymentCycleStatus.REOPENED:
                        return True
                return False
            case LenientDeploymentCycleStatus.IN_REVIEW:
                return next_ == LenientDeploymentCycleStatus.REOPENED or next_ == LenientDeploymentCycleStatus.ARCHIVED
            case LenientDeploymentCycleStatus.RESOLVED:
                return next_ == LenientDeploymentCycleStatus.REOPENED or next_ == LenientDeploymentCycleStatus.ARCHIVED
            case LenientDeploymentCycleStatus.REOPENED:
                return next_ == LenientDeploymentCycleStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientDeploymentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient deployment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_volume(self) -> float:
        return round(float(self.version) - float(self.bytes_scanned), 2)

    def copy(self) -> LenientDeploymentCycle:
        return LenientDeploymentCycle(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            channel=self.channel,
            category=self.category,
            duration_minutes=self.duration_minutes,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_deployment_cycle(code: str, title: str) -> LenientDeploymentCycle:
    """Starts a lenient deployment cycle in status open."""
    return LenientDeploymentCycle(
        code=code,
        title=title,
        bytes_scanned=0,
        limit=0,
        channel="",
        category="",
        duration_minutes=0,
        version=0,
        status=LenientDeploymentCycleStatus.OPEN,
    )


class LenientDeploymentCycleRule(Protocol):
    """A rule a lenient deployment cycle must pass. Check returns its problems, or none."""

    def check(self, item: LenientDeploymentCycle) -> list[str]: ...


@dataclass
class LenientDeploymentCycleRequiredChannelRule:
    message: str

    def check(self, item: LenientDeploymentCycle) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentCycleLimitRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentCycle) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class LenientDeploymentCycleRequiredCategoryRule:
    message: str

    def check(self, item: LenientDeploymentCycle) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDeploymentCycleAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: LenientDeploymentCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is missing"]
        return []


@dataclass
class LenientDeploymentCycleDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: LenientDeploymentCycle) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class LenientDeploymentCycleValidator:
    """Runs every rule of a lenient deployment cycle."""

    rules: list[LenientDeploymentCycleRule]

    def validate(self, item: LenientDeploymentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientDeploymentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDeploymentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_deployment_cycle_validator() -> LenientDeploymentCycleValidator:
    return LenientDeploymentCycleValidator(
        rules=[LenientDeploymentCycleRequiredChannelRule(message="lenient deployment cycle needs this field"), LenientDeploymentCycleLimitRangeRule(min=32, max=64), LenientDeploymentCycleRequiredCategoryRule(message="lenient deployment cycle needs an entry"), LenientDeploymentCycleAllowedCategoryRule(allowed=[]), LenientDeploymentCycleDurationMinutesRangeRule(min=32, max=86400)],
    )


class LenientDeploymentCycleStore(Protocol):
    """Keeps lenient deployment cycles by code."""

    def find(self, code: str) -> LenientDeploymentCycle | None: ...

    def save(self, item: LenientDeploymentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDeploymentCycle]: ...


@dataclass
class MemoryLenientDeploymentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDeploymentCycle]
    order: list[str]

    def find(self, code: str) -> LenientDeploymentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDeploymentCycle) -> None:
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

    def list(self) -> list[LenientDeploymentCycle]:
        out: list[LenientDeploymentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_deployment_cycle_store() -> LenientDeploymentCycleStore:
    return MemoryLenientDeploymentCycleStore(items={}, order=[])


@dataclass
class CachedLenientDeploymentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDeploymentCycleStore
    entries: dict[str, LenientDeploymentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDeploymentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDeploymentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDeploymentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDeploymentCycle]:
        return self.inner.list()


def new_cached_lenient_deployment_cycle_store(
    inner: MemoryLenientDeploymentCycleStore,
    ttl: int,
    clock: Clock,
) -> LenientDeploymentCycleStore:
    return CachedLenientDeploymentCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDeploymentCycleQuery:
    """Selects lenient deployment cycles. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDeploymentCycle) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDeploymentCycle]) -> list[LenientDeploymentCycle]:
        matched: list[LenientDeploymentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_deployment_cycles(
    store: LenientDeploymentCycleStore,
    query: LenientDeploymentCycleQuery,
) -> list[LenientDeploymentCycle]:
    return query.apply(store.list())


class LenientDeploymentCycleAdjuster(Protocol):
    """One step of the lenient deployment cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDeploymentCycle, value: float) -> float: ...


@dataclass
class LenientDeploymentCycleDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: LenientDeploymentCycle, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class ChannelLenientDeploymentCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: LenientDeploymentCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLenientDeploymentCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientDeploymentCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientDeploymentCycleEngine:
    """Runs the lenient deployment cycle steps in order and keeps a trace of each."""

    steps: list[LenientDeploymentCycleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientDeploymentCycle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDeploymentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_deployment_cycle_engine() -> LenientDeploymentCycleEngine:
    return LenientDeploymentCycleEngine(
        steps=[LenientDeploymentCycleDurationMinutesOffsetAdjuster(weight=0.7), ChannelLenientDeploymentCycleAdjuster(factors={"north": 1.23, "south": 0.8}), TieredLenientDeploymentCycleAdjuster(bounds=[3323.0, 9058.0], rates=[0.92, 1.19])],
        trace=[],
        floor=4.5,
        ceiling=96714.8,
    )


@dataclass
class LenientDeploymentCycleReport:
    """Totals of lenient deployment cycles by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_lenient_deployment_cycle_report(
    title: str,
    items: list[LenientDeploymentCycle],
    clock: Clock,
) -> LenientDeploymentCycleReport:
    groups: dict[str, list[LenientDeploymentCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientDeploymentCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return LenientDeploymentCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientDeploymentCycleCoordinator:
    """Moves lenient deployment cycles through their life cycle and keeps a journal of what it did."""

    store: LenientDeploymentCycleStore
    validator: LenientDeploymentCycleValidator
    clock: Clock
    journal: list[str]
    engine: LenientDeploymentCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDeploymentCycleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDeploymentCycleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient deployment cycle {code} not found")
        result = self.engine.price(item)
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


def new_lenient_deployment_cycle_coordinator(
    store: LenientDeploymentCycleStore,
    clock: Clock,
) -> LenientDeploymentCycleCoordinator:
    return LenientDeploymentCycleCoordinator(
        store=store,
        validator=default_lenient_deployment_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_deployment_cycle_engine(),
    )


def lenient_deployment_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56063.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_lenient_deployment_cycle(score: float) -> str:
    """Names the band a lenient deployment cycle score falls in."""
    if score < 30.2:
        return "ok"
    if score < 46.9:
        return "critical"
    if score < 80.4:
        return "low"
    return "minimal"


def lenient_deployment_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_deployment_cycle_code(code: str) -> str:
    """Puts a lenient deployment cycle code in its canonical LDC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDC-"):
        return clean
    return f"LDC-{clean.replace(' ', '-')}"
