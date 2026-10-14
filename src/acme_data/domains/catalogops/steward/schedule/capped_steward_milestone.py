"""Capped steward milestones: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class CappedStewardMilestoneStatus(StrEnum):
    """Where a capped steward milestone is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedStewardMilestone:
    """A capped steward milestone as the steward team keeps it."""

    code: str
    name: str
    timezone: str
    locale: str
    tags: list[str]
    pinned: bool
    amount: float
    status: CappedStewardMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedStewardMilestoneStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedStewardMilestoneStatus) -> bool:
        match self.status:
            case CappedStewardMilestoneStatus.IDLE:
                return next_ == CappedStewardMilestoneStatus.WARMING or next_ == CappedStewardMilestoneStatus.DRAINING
            case CappedStewardMilestoneStatus.WARMING:
                match next_:
                    case CappedStewardMilestoneStatus.STOPPED:
                        return True
                return False
            case CappedStewardMilestoneStatus.READY:
                return next_ == CappedStewardMilestoneStatus.DRAINING
            case CappedStewardMilestoneStatus.DRAINING:
                match next_:
                    case CappedStewardMilestoneStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedStewardMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped steward milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'capped steward milestone'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> CappedStewardMilestone:
        return CappedStewardMilestone(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            locale=self.locale,
            tags=self.tags,
            pinned=self.pinned,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_steward_milestone(code: str, name: str) -> CappedStewardMilestone:
    """Starts a capped steward milestone in status idle."""
    return CappedStewardMilestone(
        code=code,
        name=name,
        timezone="",
        locale="",
        tags=[],
        pinned=False,
        amount=0.0,
        status=CappedStewardMilestoneStatus.IDLE,
    )


class CappedStewardMilestoneRule(Protocol):
    """A rule a capped steward milestone must pass. Check returns its problems, or none."""

    def check(self, item: CappedStewardMilestone) -> list[str]: ...


@dataclass
class CappedStewardMilestoneRequiredTimezoneRule:
    message: str

    def check(self, item: CappedStewardMilestone) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedStewardMilestoneNameLengthRule:
    max_length: int

    def check(self, item: CappedStewardMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStewardMilestoneAmountRangeRule:
    min: float
    max: float

    def check(self, item: CappedStewardMilestone) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class CappedStewardMilestoneLocaleLengthRule:
    max_length: int

    def check(self, item: CappedStewardMilestone) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedStewardMilestoneValidator:
    """Runs every rule of a capped steward milestone."""

    rules: list[CappedStewardMilestoneRule]

    def validate(self, item: CappedStewardMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedStewardMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedStewardMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_steward_milestone_validator() -> CappedStewardMilestoneValidator:
    return CappedStewardMilestoneValidator(
        rules=[CappedStewardMilestoneRequiredTimezoneRule(message="capped steward milestone needs a value"), CappedStewardMilestoneNameLengthRule(max_length=1000), CappedStewardMilestoneAmountRangeRule(min=6.4, max=2488.3), CappedStewardMilestoneLocaleLengthRule(max_length=255)],
    )


class CappedStewardMilestoneStore(Protocol):
    """Keeps capped steward milestones by code."""

    def find(self, code: str) -> CappedStewardMilestone | None: ...

    def save(self, item: CappedStewardMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedStewardMilestone]: ...


@dataclass
class MemoryCappedStewardMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedStewardMilestone]
    order: list[str]

    def find(self, code: str) -> CappedStewardMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedStewardMilestone) -> None:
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

    def list(self) -> list[CappedStewardMilestone]:
        out: list[CappedStewardMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_steward_milestone_store() -> CappedStewardMilestoneStore:
    return MemoryCappedStewardMilestoneStore(items={}, order=[])


@dataclass
class CachedCappedStewardMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedStewardMilestoneStore
    entries: dict[str, CappedStewardMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedStewardMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedStewardMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedStewardMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedStewardMilestone]:
        return self.inner.list()


def new_cached_capped_steward_milestone_store(
    inner: MemoryCappedStewardMilestoneStore,
    ttl: int,
    clock: Clock,
) -> CappedStewardMilestoneStore:
    return CachedCappedStewardMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedStewardMilestoneQuery:
    """Selects capped steward milestones. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedStewardMilestone) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedStewardMilestone]) -> list[CappedStewardMilestone]:
        matched: list[CappedStewardMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_steward_milestones(
    store: CappedStewardMilestoneStore,
    query: CappedStewardMilestoneQuery,
) -> list[CappedStewardMilestone]:
    return query.apply(store.list())


class CappedStewardMilestoneFactor(Protocol):
    """One step of the capped steward milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedStewardMilestone, value: float) -> float: ...


@dataclass
class LocaleCappedStewardMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedStewardMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedStewardMilestoneAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedStewardMilestone, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedStewardMilestoneAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedStewardMilestone, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedStewardMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedStewardMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedStewardMilestoneAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: CappedStewardMilestone, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class CappedStewardMilestoneEngine:
    """Runs the capped steward milestone steps in order and keeps a trace of each."""

    steps: list[CappedStewardMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedStewardMilestone) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedStewardMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_steward_milestone_engine() -> CappedStewardMilestoneEngine:
    return CappedStewardMilestoneEngine(
        steps=[LocaleCappedStewardMilestoneAdjuster(factors={"east": 1.03, "north": 1.04, "west": 1.22}), PercentCappedStewardMilestoneAdjuster(percent=-6.7), CapCappedStewardMilestoneAdjuster(cap=17526.0), TieredCappedStewardMilestoneAdjuster(bounds=[1098.0, 3237.0, 5003.0], rates=[1.14, 1.18, 1.15]), CappedStewardMilestoneAmountOffsetAdjuster(weight=0.2)],
        trace=[],
        floor=0.1,
        ceiling=19114.4,
    )


@dataclass
class CappedStewardMilestoneCoordinator:
    """Moves capped steward milestones through their life cycle and keeps a journal of what it did."""

    store: CappedStewardMilestoneStore
    validator: CappedStewardMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: CappedStewardMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedStewardMilestoneStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedStewardMilestoneStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped steward milestone {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_capped_steward_milestone_coordinator(
    store: CappedStewardMilestoneStore,
    clock: Clock,
) -> CappedStewardMilestoneCoordinator:
    return CappedStewardMilestoneCoordinator(
        store=store,
        validator=default_capped_steward_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_steward_milestone_engine(),
    )


def classify_capped_steward_milestone(score: float) -> str:
    """Names the band a capped steward milestone score falls in."""
    if score < 79.6:
        return "minimal"
    if score < 87.1:
        return "medium"
    if score < 88.8:
        return "low"
    return "critical"


def normalize_capped_steward_milestone_code(code: str) -> str:
    """Puts a capped steward milestone code in its canonical CSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CSM-"):
        return clean
    return f"CSM-{clean.replace(' ', '-')}"


def capped_steward_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 25563.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 25563.0:
            break
        spent += amount
        accepted += 1
    return accepted
