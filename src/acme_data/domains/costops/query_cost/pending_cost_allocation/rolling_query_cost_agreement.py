"""Rolling query cost agreements: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class RollingQueryCostAgreementStatus(StrEnum):
    """Where a rolling query cost agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingQueryCostAgreement:
    """The record of a rolling query cost agreement and its current status."""

    code: str
    name: str
    approved: bool
    minimum: float
    version: int
    status: RollingQueryCostAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingQueryCostAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingQueryCostAgreementStatus) -> bool:
        match self.status:
            case RollingQueryCostAgreementStatus.IDLE:
                return next_ == RollingQueryCostAgreementStatus.READY
            case RollingQueryCostAgreementStatus.WARMING:
                return next_ == RollingQueryCostAgreementStatus.STOPPED
            case RollingQueryCostAgreementStatus.READY:
                match next_:
                    case RollingQueryCostAgreementStatus.DRAINING | RollingQueryCostAgreementStatus.STOPPED:
                        return True
                return False
            case RollingQueryCostAgreementStatus.DRAINING:
                return next_ == RollingQueryCostAgreementStatus.STOPPED
        return False

    def move_to(self, next_: RollingQueryCostAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling query cost agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.version) * self.minimum, 2)

    def copy(self) -> RollingQueryCostAgreement:
        return RollingQueryCostAgreement(
            code=self.code,
            name=self.name,
            approved=self.approved,
            minimum=self.minimum,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_query_cost_agreement(code: str, name: str) -> RollingQueryCostAgreement:
    """Starts a rolling query cost agreement in status idle."""
    return RollingQueryCostAgreement(
        code=code,
        name=name,
        approved=False,
        minimum=0.0,
        version=0,
        status=RollingQueryCostAgreementStatus.IDLE,
    )


class RollingQueryCostAgreementRule(Protocol):
    """A rule a rolling query cost agreement must pass. Check returns its problems, or none."""

    def check(self, item: RollingQueryCostAgreement) -> list[str]: ...


@dataclass
class RollingQueryCostAgreementCodePrefixRule:
    prefix: str

    def check(self, item: RollingQueryCostAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingQueryCostAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: RollingQueryCostAgreement) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingQueryCostAgreementAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingQueryCostAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class RollingQueryCostAgreementValidator:
    """Runs every rule of a rolling query cost agreement."""

    rules: list[RollingQueryCostAgreementRule]

    def validate(self, item: RollingQueryCostAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingQueryCostAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingQueryCostAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_query_cost_agreement_validator() -> RollingQueryCostAgreementValidator:
    return RollingQueryCostAgreementValidator(
        rules=[RollingQueryCostAgreementCodePrefixRule(prefix="Q"), RollingQueryCostAgreementMinimumRangeRule(min=6.8, max=1568.4), RollingQueryCostAgreementAllowedNameRule(allowed=["default", "scheduled"])],
    )


class RollingQueryCostAgreementStore(Protocol):
    """Keeps rolling query cost agreements by code."""

    def find(self, code: str) -> RollingQueryCostAgreement | None: ...

    def save(self, item: RollingQueryCostAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingQueryCostAgreement]: ...


@dataclass
class MemoryRollingQueryCostAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingQueryCostAgreement]
    order: list[str]

    def find(self, code: str) -> RollingQueryCostAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingQueryCostAgreement) -> None:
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

    def list(self) -> list[RollingQueryCostAgreement]:
        out: list[RollingQueryCostAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_query_cost_agreement_store() -> RollingQueryCostAgreementStore:
    return MemoryRollingQueryCostAgreementStore(items={}, order=[])


@dataclass
class CachedRollingQueryCostAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingQueryCostAgreementStore
    entries: dict[str, RollingQueryCostAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingQueryCostAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingQueryCostAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingQueryCostAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingQueryCostAgreement]:
        return self.inner.list()


def new_cached_rolling_query_cost_agreement_store(
    inner: MemoryRollingQueryCostAgreementStore,
    ttl: int,
    clock: Clock,
) -> RollingQueryCostAgreementStore:
    return CachedRollingQueryCostAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingQueryCostAgreementQuery:
    """Selects rolling query cost agreements. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingQueryCostAgreement) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingQueryCostAgreement]) -> list[RollingQueryCostAgreement]:
        matched: list[RollingQueryCostAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_query_cost_agreements(
    store: RollingQueryCostAgreementStore,
    query: RollingQueryCostAgreementQuery,
) -> list[RollingQueryCostAgreement]:
    return query.apply(store.list())


class RollingQueryCostAgreementStep(Protocol):
    """One step of the rolling query cost agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingQueryCostAgreement, value: float) -> float: ...


@dataclass
class TieredRollingQueryCostAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingQueryCostAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingQueryCostAgreementVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: RollingQueryCostAgreement, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapRollingQueryCostAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingQueryCostAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRollingQueryCostAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingQueryCostAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingQueryCostAgreementEngine:
    """Runs the rolling query cost agreement steps in order and keeps a trace of each."""

    steps: list[RollingQueryCostAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RollingQueryCostAgreement) -> float:
        current = item.adjusted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingQueryCostAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_rolling_query_cost_agreement_engine() -> RollingQueryCostAgreementEngine:
    return RollingQueryCostAgreementEngine(
        steps=[TieredRollingQueryCostAgreementAdjuster(bounds=[2446.0, 3521.0, 8061.0, 9739.0], rates=[1.08, 1.06, 0.93, 0.88]), RollingQueryCostAgreementVersionOffsetAdjuster(weight=1.82), CapRollingQueryCostAgreementAdjuster(cap=47475.0), NameRollingQueryCostAgreementAdjuster(factors={"east": 0.76, "south": 1.12, "north": 0.8})],
        trace=[],
        floor=1.3,
        ceiling=87500.7,
    )


@dataclass
class RollingQueryCostAgreementCoordinator:
    """Moves rolling query cost agreements through their life cycle and keeps a journal of what it did."""

    store: RollingQueryCostAgreementStore
    validator: RollingQueryCostAgreementValidator
    clock: Clock
    journal: list[str]
    engine: RollingQueryCostAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingQueryCostAgreementStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingQueryCostAgreementStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling query cost agreement {code} not found")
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


def new_rolling_query_cost_agreement_coordinator(
    store: RollingQueryCostAgreementStore,
    clock: Clock,
) -> RollingQueryCostAgreementCoordinator:
    return RollingQueryCostAgreementCoordinator(
        store=store,
        validator=default_rolling_query_cost_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_query_cost_agreement_engine(),
    )


def rolling_query_cost_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def rolling_query_cost_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_rolling_query_cost_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
