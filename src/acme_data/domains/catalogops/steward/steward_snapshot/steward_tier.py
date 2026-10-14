"""Steward tiers: the record, its validation rules, stores, calculation, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StewardTierStatus(StrEnum):
    """Where a steward tier is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardTier:
    """A steward tier. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    budget: float
    priority: int
    ceiling: float
    status: StewardTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardTierStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardTierStatus) -> bool:
        match self.status:
            case StewardTierStatus.REQUESTED:
                match next_:
                    case StewardTierStatus.GRANTED | StewardTierStatus.EXPIRED:
                        return True
                return False
            case StewardTierStatus.GRANTED:
                return next_ == StewardTierStatus.REVOKED or next_ == StewardTierStatus.EXPIRED
            case StewardTierStatus.REVOKED:
                return next_ == StewardTierStatus.EXPIRED
        return False

    def move_to(self, next_: StewardTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'steward tier'} {self.code}"

    def projected_value(self) -> float:
        return round(self.budget - float(self.batch_size), 2)

    def copy(self) -> StewardTier:
        return StewardTier(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            budget=self.budget,
            priority=self.priority,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_steward_tier(code: str, name: str) -> StewardTier:
    """Starts a steward tier in status requested."""
    return StewardTier(
        code=code,
        name=name,
        batch_size=0,
        budget=0.0,
        priority=0,
        ceiling=0.0,
        status=StewardTierStatus.REQUESTED,
    )


class StewardTierRule(Protocol):
    """A rule a steward tier must pass. Check returns its problems, or none."""

    def check(self, item: StewardTier) -> list[str]: ...


@dataclass
class StewardTierAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StewardTier) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class StewardTierPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StewardTier) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class StewardTierBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StewardTier) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class StewardTierValidator:
    """Runs every rule of a steward tier."""

    rules: list[StewardTierRule]

    def validate(self, item: StewardTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_tier_validator() -> StewardTierValidator:
    return StewardTierValidator(
        rules=[StewardTierAllowedCodeRule(allowed=["strict", "fallback"]), StewardTierPriorityRangeRule(min=80, max=1000), StewardTierBudgetRangeRule(min=8.7, max=2587.8)],
    )


class StewardTierStore(Protocol):
    """Keeps steward tiers by code."""

    def find(self, code: str) -> StewardTier | None: ...

    def save(self, item: StewardTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardTier]: ...


@dataclass
class MemoryStewardTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardTier]
    order: list[str]

    def find(self, code: str) -> StewardTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardTier) -> None:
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

    def list(self) -> list[StewardTier]:
        out: list[StewardTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_tier_store() -> StewardTierStore:
    return MemoryStewardTierStore(items={}, order=[])


@dataclass
class CachedStewardTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardTierStore
    entries: dict[str, StewardTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardTier]:
        return self.inner.list()


def new_cached_steward_tier_store(inner: MemoryStewardTierStore, ttl: int, clock: Clock) -> StewardTierStore:
    return CachedStewardTierStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardTierQuery:
    """Selects steward tiers. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardTier]) -> list[StewardTier]:
        matched: list[StewardTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_tiers(store: StewardTierStore, query: StewardTierQuery) -> list[StewardTier]:
    return query.apply(store.list())


class StewardTierModifier(Protocol):
    """One step of the steward tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardTier, value: float) -> float: ...


@dataclass
class TieredStewardTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStewardTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumStewardTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NameStewardTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: StewardTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardTierEngine:
    """Runs the steward tier steps in order and keeps a trace of each."""

    steps: list[StewardTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardTier) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[StewardTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_tier_engine() -> StewardTierEngine:
    return StewardTierEngine(
        steps=[TieredStewardTierAdjuster(bounds=[2879.0, 7713.0], rates=[0.9, 1.09]), CapStewardTierAdjuster(cap=11668.0), MinimumStewardTierAdjuster(minimum=37.7), NameStewardTierAdjuster(factors={"retail": 1.19})],
        trace=[],
        floor=3.3,
        ceiling=7003.3,
    )


@dataclass
class StewardTierView:
    """How screens and exports show a steward tier."""

    code_text: str
    name: str
    batch_size: str
    budget_text: str
    priority_text: str
    ceiling: str
    status_label: str


def to_steward_tier_view(item: StewardTier) -> StewardTierView:
    return StewardTierView(
        code_text=item.code,
        name=truncate(item.name, 80),
        batch_size=str(item.batch_size),
        budget_text=format(item.budget, ".2f"),
        priority_text=str(item.priority),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_steward_tier_views(items: list[StewardTier]) -> list[StewardTierView]:
    views: list[StewardTierView] = []
    for item in items:
        views.append(to_steward_tier_view(item))
    return views


def sum_steward_tier_view(view: StewardTierView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_budget = float(view.budget_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_batch_size) + parsed_budget + float(parsed_priority)


@dataclass
class StewardTierReport:
    """Totals of steward tiers by name."""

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


def build_steward_tier_report(title: str, items: list[StewardTier], clock: Clock) -> StewardTierReport:
    groups: dict[str, list[StewardTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return StewardTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StewardTierDesk:
    """Moves steward tiers through their life cycle and keeps a journal of what it did."""

    store: StewardTierStore
    validator: StewardTierValidator
    clock: Clock
    journal: list[str]
    engine: StewardTierEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward tier {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardTierStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward tier {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardTierStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward tier {code} not found")
        result = self.engine.run(item)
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


def new_steward_tier_desk(store: StewardTierStore, clock: Clock) -> StewardTierDesk:
    return StewardTierDesk(
        store=store,
        validator=default_steward_tier_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_tier_engine(),
    )


def steward_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 64201.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 64201.0:
            break
        spent += amount
        accepted += 1
    return accepted


def steward_tier_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def steward_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
