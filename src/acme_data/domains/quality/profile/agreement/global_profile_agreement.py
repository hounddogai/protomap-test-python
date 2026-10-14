"""Global profile agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class GlobalProfileAgreementStatus(StrEnum):
    """Where a global profile agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class GlobalProfileAgreement:
    """The record of a global profile agreement and its current status."""

    code: str
    name: str
    pinned: bool
    sample_rate: float
    bytes_scanned: int
    maximum: float
    priority: int
    rate: float
    drift: float
    starts_at: int
    owner_team: str
    status: GlobalProfileAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalProfileAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: GlobalProfileAgreementStatus) -> bool:
        match self.status:
            case GlobalProfileAgreementStatus.IDLE:
                return next_ == GlobalProfileAgreementStatus.DRAINING
            case GlobalProfileAgreementStatus.WARMING:
                match next_:
                    case GlobalProfileAgreementStatus.READY | GlobalProfileAgreementStatus.STOPPED:
                        return True
                return False
            case GlobalProfileAgreementStatus.READY:
                match next_:
                    case GlobalProfileAgreementStatus.STOPPED:
                        return True
                return False
            case GlobalProfileAgreementStatus.DRAINING:
                return next_ == GlobalProfileAgreementStatus.STOPPED
        return False

    def move_to(self, next_: GlobalProfileAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global profile agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.priority), 2)

    def copy(self) -> GlobalProfileAgreement:
        return GlobalProfileAgreement(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            sample_rate=self.sample_rate,
            bytes_scanned=self.bytes_scanned,
            maximum=self.maximum,
            priority=self.priority,
            rate=self.rate,
            drift=self.drift,
            starts_at=self.starts_at,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_profile_agreement(code: str, name: str) -> GlobalProfileAgreement:
    """Starts a global profile agreement in status idle."""
    return GlobalProfileAgreement(
        code=code,
        name=name,
        pinned=False,
        sample_rate=0.0,
        bytes_scanned=0,
        maximum=0.0,
        priority=0,
        rate=0.0,
        drift=0.0,
        starts_at=0,
        owner_team="",
        status=GlobalProfileAgreementStatus.IDLE,
    )


class GlobalProfileAgreementRule(Protocol):
    """A rule a global profile agreement must pass. Check returns its problems, or none."""

    def check(self, item: GlobalProfileAgreement) -> list[str]: ...


@dataclass
class GlobalProfileAgreementMaximumRangeRule:
    min: float
    max: float

    def check(self, item: GlobalProfileAgreement) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalProfileAgreementPriorityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalProfileAgreement) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class GlobalProfileAgreementNameLengthRule:
    max_length: int

    def check(self, item: GlobalProfileAgreement) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalProfileAgreementValidator:
    """Runs every rule of a global profile agreement."""

    rules: list[GlobalProfileAgreementRule]

    def validate(self, item: GlobalProfileAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalProfileAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalProfileAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_profile_agreement_validator() -> GlobalProfileAgreementValidator:
    return GlobalProfileAgreementValidator(
        rules=[GlobalProfileAgreementMaximumRangeRule(min=1.5, max=2652.3), GlobalProfileAgreementPriorityRangeRule(min=16, max=1000), GlobalProfileAgreementNameLengthRule(max_length=80)],
    )


class GlobalProfileAgreementStore(Protocol):
    """Keeps global profile agreements by code."""

    def find(self, code: str) -> GlobalProfileAgreement | None: ...

    def save(self, item: GlobalProfileAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalProfileAgreement]: ...


@dataclass
class MemoryGlobalProfileAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalProfileAgreement]
    order: list[str]

    def find(self, code: str) -> GlobalProfileAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalProfileAgreement) -> None:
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

    def list(self) -> list[GlobalProfileAgreement]:
        out: list[GlobalProfileAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_profile_agreement_store() -> GlobalProfileAgreementStore:
    return MemoryGlobalProfileAgreementStore(items={}, order=[])


@dataclass
class CachedGlobalProfileAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalProfileAgreementStore
    entries: dict[str, GlobalProfileAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalProfileAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalProfileAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalProfileAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalProfileAgreement]:
        return self.inner.list()


def new_cached_global_profile_agreement_store(
    inner: MemoryGlobalProfileAgreementStore,
    ttl: int,
    clock: Clock,
) -> GlobalProfileAgreementStore:
    return CachedGlobalProfileAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalProfileAgreementQuery:
    """Selects global profile agreements. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalProfileAgreement) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalProfileAgreement]) -> list[GlobalProfileAgreement]:
        matched: list[GlobalProfileAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_profile_agreements(
    store: GlobalProfileAgreementStore,
    query: GlobalProfileAgreementQuery,
) -> list[GlobalProfileAgreement]:
    return query.apply(store.list())


class GlobalProfileAgreementFactor(Protocol):
    """One step of the global profile agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalProfileAgreement, value: float) -> float: ...


@dataclass
class MinimumGlobalProfileAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalProfileAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredGlobalProfileAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalProfileAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalProfileAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalProfileAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalProfileAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalProfileAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamGlobalProfileAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: GlobalProfileAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalProfileAgreementEngine:
    """Runs the global profile agreement steps in order and keeps a trace of each."""

    steps: list[GlobalProfileAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalProfileAgreement) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalProfileAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_profile_agreement_engine(flags: Registry) -> GlobalProfileAgreementEngine:
    return GlobalProfileAgreementEngine(
        steps=[MinimumGlobalProfileAgreementAdjuster(minimum=1.5), TieredGlobalProfileAgreementAdjuster(bounds=[2502.0, 5373.0, 5697.0, 8053.0], rates=[1.16, 0.93, 1.16, 0.8]), FlaggedGlobalProfileAgreementAdjuster(flags=flags, flag="global-profile-agreement-regional", percent=0.7), CapGlobalProfileAgreementAdjuster(cap=35468.0), OwnerTeamGlobalProfileAgreementAdjuster(factors={"online": 0.87, "north": 0.71, "central": 0.78})],
        trace=[],
        floor=1.7,
        ceiling=10414.5,
    )


@dataclass
class GlobalProfileAgreementService:
    """Moves global profile agreements through their life cycle and keeps a journal of what it did."""

    store: GlobalProfileAgreementStore
    validator: GlobalProfileAgreementValidator
    clock: Clock
    journal: list[str]
    engine: GlobalProfileAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global profile agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalProfileAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global profile agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalProfileAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global profile agreement {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_profile_agreement_service(
    store: GlobalProfileAgreementStore,
    clock: Clock,
    flags: Registry,
) -> GlobalProfileAgreementService:
    return GlobalProfileAgreementService(
        store=store,
        validator=default_global_profile_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_global_profile_agreement_engine(flags),
    )


def global_profile_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_global_profile_agreement(score: float) -> str:
    """Names the band a global profile agreement score falls in."""
    if score < 45.7:
        return "watch"
    if score < 54.8:
        return "critical"
    if score < 66.8:
        return "ok"
    return "medium"


def global_profile_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42377.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42377.0:
            break
        spent += amount
        accepted += 1
    return accepted
