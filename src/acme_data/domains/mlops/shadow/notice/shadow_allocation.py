"""Shadow allocations: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ShadowAllocationStatus(StrEnum):
    """Where a shadow allocation is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ShadowAllocation:
    """A shadow allocation. Its code is unique within a tenant."""

    code: str
    title: str
    name: str
    score: float
    tags: list[str]
    pinned: bool
    country: str
    approved: bool
    status: ShadowAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowAllocationStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ShadowAllocationStatus) -> bool:
        match self.status:
            case ShadowAllocationStatus.CREATED:
                match next_:
                    case ShadowAllocationStatus.VALIDATED | ShadowAllocationStatus.RETIRED:
                        return True
                return False
            case ShadowAllocationStatus.VALIDATED:
                return next_ == ShadowAllocationStatus.PUBLISHED
            case ShadowAllocationStatus.PUBLISHED:
                match next_:
                    case ShadowAllocationStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ShadowAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> ShadowAllocation:
        return ShadowAllocation(
            code=self.code,
            title=self.title,
            name=self.name,
            score=self.score,
            tags=self.tags,
            pinned=self.pinned,
            country=self.country,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_shadow_allocation(code: str, title: str) -> ShadowAllocation:
    """Starts a shadow allocation in status created."""
    return ShadowAllocation(
        code=code,
        title=title,
        name="",
        score=0.0,
        tags=[],
        pinned=False,
        country="",
        approved=False,
        status=ShadowAllocationStatus.CREATED,
    )


class ShadowAllocationRule(Protocol):
    """A rule a shadow allocation must pass. Check returns its problems, or none."""

    def check(self, item: ShadowAllocation) -> list[str]: ...


@dataclass
class ShadowAllocationAllowedCountryRule:
    allowed: list[str]

    def check(self, item: ShadowAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is too long"]
        return []


@dataclass
class ShadowAllocationCountryLengthRule:
    max_length: int

    def check(self, item: ShadowAllocation) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAllocationTitleLengthRule:
    max_length: int

    def check(self, item: ShadowAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowAllocationCodePrefixRule:
    prefix: str

    def check(self, item: ShadowAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowAllocationRequiredCodeRule:
    message: str

    def check(self, item: ShadowAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowAllocationValidator:
    """Runs every rule of a shadow allocation."""

    rules: list[ShadowAllocationRule]

    def validate(self, item: ShadowAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ShadowAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_allocation_validator() -> ShadowAllocationValidator:
    return ShadowAllocationValidator(
        rules=[ShadowAllocationAllowedCountryRule(allowed=["regional"]), ShadowAllocationCountryLengthRule(max_length=1000), ShadowAllocationTitleLengthRule(max_length=16), ShadowAllocationCodePrefixRule(prefix="OPS"), ShadowAllocationRequiredCodeRule(message="shadow allocation needs an entry")],
    )


class ShadowAllocationStore(Protocol):
    """Keeps shadow allocations by code."""

    def find(self, code: str) -> ShadowAllocation | None: ...

    def save(self, item: ShadowAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ShadowAllocation]: ...


@dataclass
class MemoryShadowAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ShadowAllocation]
    order: list[str]

    def find(self, code: str) -> ShadowAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ShadowAllocation) -> None:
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

    def list(self) -> list[ShadowAllocation]:
        out: list[ShadowAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_shadow_allocation_store() -> ShadowAllocationStore:
    return MemoryShadowAllocationStore(items={}, order=[])


@dataclass
class CachedShadowAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryShadowAllocationStore
    entries: dict[str, ShadowAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ShadowAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ShadowAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ShadowAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ShadowAllocation]:
        return self.inner.list()


def new_cached_shadow_allocation_store(
    inner: MemoryShadowAllocationStore,
    ttl: int,
    clock: Clock,
) -> ShadowAllocationStore:
    return CachedShadowAllocationStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ShadowAllocationQuery:
    """Selects shadow allocations. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ShadowAllocation) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ShadowAllocation]) -> list[ShadowAllocation]:
        matched: list[ShadowAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_shadow_allocations(store: ShadowAllocationStore, query: ShadowAllocationQuery) -> list[ShadowAllocation]:
    return query.apply(store.list())


class ShadowAllocationModifier(Protocol):
    """One step of the shadow allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowAllocation, value: float) -> float: ...


@dataclass
class ShadowAllocationScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ShadowAllocation, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PercentShadowAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingShadowAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryShadowAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ShadowAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredShadowAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapShadowAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ShadowAllocationEngine:
    """Runs the shadow allocation steps in order and keeps a trace of each."""

    steps: list[ShadowAllocationModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ShadowAllocation) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_shadow_allocation_engine() -> ShadowAllocationEngine:
    return ShadowAllocationEngine(
        steps=[ShadowAllocationScoreOffsetAdjuster(weight=0.79), PercentShadowAllocationAdjuster(percent=-7.2), RoundingShadowAllocationAdjuster(step=5.0), CountryShadowAllocationAdjuster(factors={"south": 1.03, "north": 1.21, "west": 0.74}), TieredShadowAllocationAdjuster(bounds=[2928.0, 2998.0, 9226.0, 9250.0], rates=[0.99, 1.15, 0.88, 1.18]), CapShadowAllocationAdjuster(cap=9498.0)],
        trace=[],
        floor=0.7,
        ceiling=3114.8,
    )


@dataclass
class ShadowAllocationReport:
    """Totals of shadow allocations by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_shadow_allocation_report(
    title: str,
    items: list[ShadowAllocation],
    clock: Clock,
) -> ShadowAllocationReport:
    groups: dict[str, list[ShadowAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ShadowAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ShadowAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ShadowAllocationManager:
    """Moves shadow allocations through their life cycle and keeps a journal of what it did."""

    store: ShadowAllocationStore
    validator: ShadowAllocationValidator
    clock: Clock
    journal: list[str]
    engine: ShadowAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ShadowAllocationStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ShadowAllocationStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"shadow allocation {code} not found")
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


def new_shadow_allocation_manager(store: ShadowAllocationStore, clock: Clock) -> ShadowAllocationManager:
    return ShadowAllocationManager(
        store=store,
        validator=default_shadow_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_shadow_allocation_engine(),
    )


def shadow_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def shadow_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66039.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66039.0:
            break
        spent += amount
        accepted += 1
    return accepted
