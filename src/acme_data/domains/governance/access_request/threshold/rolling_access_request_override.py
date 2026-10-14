"""Rolling access request overrides: the record, its validation rules, stores, calculation, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RollingAccessRequestOverrideStatus(StrEnum):
    """Where a rolling access request override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingAccessRequestOverride:
    """A rolling access request override as the access request team keeps it."""

    code: str
    name: str
    partition: str
    timezone: str
    window_days: int
    amount: float
    title: str
    status: RollingAccessRequestOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAccessRequestOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingAccessRequestOverrideStatus) -> bool:
        match self.status:
            case RollingAccessRequestOverrideStatus.DRAFT:
                return next_ == RollingAccessRequestOverrideStatus.PENDING or next_ == RollingAccessRequestOverrideStatus.SUSPENDED
            case RollingAccessRequestOverrideStatus.PENDING:
                return next_ == RollingAccessRequestOverrideStatus.ACTIVE
            case RollingAccessRequestOverrideStatus.ACTIVE:
                return next_ == RollingAccessRequestOverrideStatus.SUSPENDED or next_ == RollingAccessRequestOverrideStatus.CLOSED
            case RollingAccessRequestOverrideStatus.SUSPENDED:
                return next_ == RollingAccessRequestOverrideStatus.CLOSED
        return False

    def move_to(self, next_: RollingAccessRequestOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling access request override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(self.amount - float(self.window_days), 2)

    def copy(self) -> RollingAccessRequestOverride:
        return RollingAccessRequestOverride(
            code=self.code,
            name=self.name,
            partition=self.partition,
            timezone=self.timezone,
            window_days=self.window_days,
            amount=self.amount,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_access_request_override(code: str, name: str) -> RollingAccessRequestOverride:
    """Starts a rolling access request override in status draft."""
    return RollingAccessRequestOverride(
        code=code,
        name=name,
        partition="",
        timezone="",
        window_days=0,
        amount=0.0,
        title="",
        status=RollingAccessRequestOverrideStatus.DRAFT,
    )


class RollingAccessRequestOverrideRule(Protocol):
    """A rule a rolling access request override must pass. Check returns its problems, or none."""

    def check(self, item: RollingAccessRequestOverride) -> list[str]: ...


@dataclass
class RollingAccessRequestOverridePartitionLengthRule:
    max_length: int

    def check(self, item: RollingAccessRequestOverride) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAccessRequestOverrideCodePrefixRule:
    prefix: str

    def check(self, item: RollingAccessRequestOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingAccessRequestOverrideRequiredPartitionRule:
    message: str

    def check(self, item: RollingAccessRequestOverride) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAccessRequestOverrideAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingAccessRequestOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class RollingAccessRequestOverrideValidator:
    """Runs every rule of a rolling access request override."""

    rules: list[RollingAccessRequestOverrideRule]

    def validate(self, item: RollingAccessRequestOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAccessRequestOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAccessRequestOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_access_request_override_validator() -> RollingAccessRequestOverrideValidator:
    return RollingAccessRequestOverrideValidator(
        rules=[RollingAccessRequestOverridePartitionLengthRule(max_length=64), RollingAccessRequestOverrideCodePrefixRule(prefix="Q"), RollingAccessRequestOverrideRequiredPartitionRule(message="rolling access request override needs a value"), RollingAccessRequestOverrideAllowedNameRule(allowed=["lenient", "legacy", "adaptive"])],
    )


class RollingAccessRequestOverrideStore(Protocol):
    """Keeps rolling access request overrides by code."""

    def find(self, code: str) -> RollingAccessRequestOverride | None: ...

    def save(self, item: RollingAccessRequestOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAccessRequestOverride]: ...


@dataclass
class MemoryRollingAccessRequestOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAccessRequestOverride]
    order: list[str]

    def find(self, code: str) -> RollingAccessRequestOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAccessRequestOverride) -> None:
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

    def list(self) -> list[RollingAccessRequestOverride]:
        out: list[RollingAccessRequestOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_access_request_override_store() -> RollingAccessRequestOverrideStore:
    return MemoryRollingAccessRequestOverrideStore(items={}, order=[])


@dataclass
class CachedRollingAccessRequestOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAccessRequestOverrideStore
    entries: dict[str, RollingAccessRequestOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAccessRequestOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAccessRequestOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAccessRequestOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAccessRequestOverride]:
        return self.inner.list()


def new_cached_rolling_access_request_override_store(
    inner: MemoryRollingAccessRequestOverrideStore,
    ttl: int,
    clock: Clock,
) -> RollingAccessRequestOverrideStore:
    return CachedRollingAccessRequestOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAccessRequestOverrideQuery:
    """Selects rolling access request overrides. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAccessRequestOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAccessRequestOverride]) -> list[RollingAccessRequestOverride]:
        matched: list[RollingAccessRequestOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_access_request_overrides(
    store: RollingAccessRequestOverrideStore,
    query: RollingAccessRequestOverrideQuery,
) -> list[RollingAccessRequestOverride]:
    return query.apply(store.list())


class RollingAccessRequestOverrideStep(Protocol):
    """One step of the rolling access request override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingAccessRequestOverride, value: float) -> float: ...


@dataclass
class NameRollingAccessRequestOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingAccessRequestOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRollingAccessRequestOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingAccessRequestOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRollingAccessRequestOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingAccessRequestOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRollingAccessRequestOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingAccessRequestOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRollingAccessRequestOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingAccessRequestOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingAccessRequestOverrideEngine:
    """Runs the rolling access request override steps in order and keeps a trace of each."""

    steps: list[RollingAccessRequestOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingAccessRequestOverride) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[RollingAccessRequestOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_access_request_override_engine() -> RollingAccessRequestOverrideEngine:
    return RollingAccessRequestOverrideEngine(
        steps=[NameRollingAccessRequestOverrideAdjuster(factors={"south": 1.1, "west": 0.98}), CapRollingAccessRequestOverrideAdjuster(cap=38535.0), MinimumRollingAccessRequestOverrideAdjuster(minimum=24.3), PercentRollingAccessRequestOverrideAdjuster(percent=15.6), RoundingRollingAccessRequestOverrideAdjuster(step=5.0)],
        trace=[],
        floor=0.1,
        ceiling=72068.6,
    )


@dataclass
class RollingAccessRequestOverrideManager:
    """Moves rolling access request overrides through their life cycle and keeps a journal of what it did."""

    store: RollingAccessRequestOverrideStore
    validator: RollingAccessRequestOverrideValidator
    clock: Clock
    journal: list[str]
    engine: RollingAccessRequestOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling access request override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingAccessRequestOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling access request override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingAccessRequestOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling access request override {code} not found")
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


def new_rolling_access_request_override_manager(
    store: RollingAccessRequestOverrideStore,
    clock: Clock,
) -> RollingAccessRequestOverrideManager:
    return RollingAccessRequestOverrideManager(
        store=store,
        validator=default_rolling_access_request_override_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_access_request_override_engine(),
    )


def rolling_access_request_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32875.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32875.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_access_request_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_rolling_access_request_override_code(code: str) -> str:
    """Puts a rolling access request override code in its canonical RARO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RARO-"):
        return clean
    return f"RARO-{clean.replace(' ', '-')}"


def merge_rolling_access_request_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
