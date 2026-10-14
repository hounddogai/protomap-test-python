"""Analysis tiers: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisTierStatus(StrEnum):
    """Where a analysis tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AnalysisTier:
    """The record of a analysis tier and its current status."""

    code: str
    name: str
    title: str
    region: str
    owner_id: str
    minimum: float
    partition: str
    window_days: int
    duration_minutes: int
    capacity: int
    locale: str
    status: AnalysisTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AnalysisTierStatus) -> bool:
        match self.status:
            case AnalysisTierStatus.NEW:
                return next_ == AnalysisTierStatus.DONE
            case AnalysisTierStatus.QUEUED:
                match next_:
                    case AnalysisTierStatus.RUNNING:
                        return True
                return False
            case AnalysisTierStatus.RUNNING:
                return next_ == AnalysisTierStatus.DONE
            case AnalysisTierStatus.DONE:
                match next_:
                    case AnalysisTierStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(float(self.window_days) - float(self.duration_minutes), 2)

    def copy(self) -> AnalysisTier:
        return AnalysisTier(
            code=self.code,
            name=self.name,
            title=self.title,
            region=self.region,
            owner_id=self.owner_id,
            minimum=self.minimum,
            partition=self.partition,
            window_days=self.window_days,
            duration_minutes=self.duration_minutes,
            capacity=self.capacity,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_analysis_tier(code: str, name: str) -> AnalysisTier:
    """Starts a analysis tier in status new."""
    return AnalysisTier(
        code=code,
        name=name,
        title="",
        region="",
        owner_id="",
        minimum=0.0,
        partition="",
        window_days=0,
        duration_minutes=0,
        capacity=0,
        locale="",
        status=AnalysisTierStatus.NEW,
    )


class AnalysisTierRule(Protocol):
    """A rule a analysis tier must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisTier) -> list[str]: ...


@dataclass
class AnalysisTierRegionLengthRule:
    max_length: int

    def check(self, item: AnalysisTier) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisTierRequiredCodeRule:
    message: str

    def check(self, item: AnalysisTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisTierMinimumRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisTier) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class AnalysisTierValidator:
    """Runs every rule of a analysis tier."""

    rules: list[AnalysisTierRule]

    def validate(self, item: AnalysisTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_tier_validator() -> AnalysisTierValidator:
    return AnalysisTierValidator(
        rules=[AnalysisTierRegionLengthRule(max_length=32), AnalysisTierRequiredCodeRule(message="analysis tier needs an entry"), AnalysisTierMinimumRangeRule(min=7.5, max=1070.9)],
    )


class AnalysisTierStore(Protocol):
    """Keeps analysis tiers by code."""

    def find(self, code: str) -> AnalysisTier | None: ...

    def save(self, item: AnalysisTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisTier]: ...


@dataclass
class MemoryAnalysisTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisTier]
    order: list[str]

    def find(self, code: str) -> AnalysisTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisTier) -> None:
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

    def list(self) -> list[AnalysisTier]:
        out: list[AnalysisTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_tier_store() -> AnalysisTierStore:
    return MemoryAnalysisTierStore(items={}, order=[])


@dataclass
class CachedAnalysisTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisTierStore
    entries: dict[str, AnalysisTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisTier]:
        return self.inner.list()


def new_cached_analysis_tier_store(inner: MemoryAnalysisTierStore, ttl: int, clock: Clock) -> AnalysisTierStore:
    return CachedAnalysisTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisTierQuery:
    """Selects analysis tiers. Empty fields match all."""

    region: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisTier) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisTier]) -> list[AnalysisTier]:
        matched: list[AnalysisTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_tiers(store: AnalysisTierStore, query: AnalysisTierQuery) -> list[AnalysisTier]:
    return query.apply(store.list())


class AnalysisTierStep(Protocol):
    """One step of the analysis tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisTier, value: float) -> float: ...


@dataclass
class PercentAnalysisTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAnalysisTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionAnalysisTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: AnalysisTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AnalysisTierEngine:
    """Runs the analysis tier steps in order and keeps a trace of each."""

    steps: list[AnalysisTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisTier) -> float:
        current = item.net_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AnalysisTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_tier_engine() -> AnalysisTierEngine:
    return AnalysisTierEngine(
        steps=[PercentAnalysisTierAdjuster(percent=-21.0), MinimumAnalysisTierAdjuster(minimum=8.3), RoundingAnalysisTierAdjuster(step=0.5), RegionAnalysisTierAdjuster(factors={"west": 1.22})],
        trace=[],
        floor=2.8,
        ceiling=52668.2,
    )


@dataclass
class AnalysisTierReport:
    """Totals of analysis tiers by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_analysis_tier_report(title: str, items: list[AnalysisTier], clock: Clock) -> AnalysisTierReport:
    groups: dict[str, list[AnalysisTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AnalysisTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return AnalysisTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisTierDesk:
    """Moves analysis tiers through their life cycle and keeps a journal of what it did."""

    store: AnalysisTierStore
    validator: AnalysisTierValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisTierStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisTierStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis tier {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_analysis_tier_desk(store: AnalysisTierStore, clock: Clock) -> AnalysisTierDesk:
    return AnalysisTierDesk(
        store=store,
        validator=default_analysis_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_tier_engine(),
    )


def analysis_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def analysis_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2830.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2830.0:
            break
        spent += amount
        accepted += 1
    return accepted
