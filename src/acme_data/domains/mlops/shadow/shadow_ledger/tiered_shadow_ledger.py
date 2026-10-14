"""Tiered shadow ledgers: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.deployment_target.deployment_exception import DeploymentException
from acme_data.domains.mlops.deployment.deployment_target.primary_deployment_target import (
    normalize_primary_deployment_target_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class TieredShadowLedgerStatus(StrEnum):
    """Where a tiered shadow ledger is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredShadowLedger:
    """One tiered shadow ledger, with what the planners need to act on it."""

    code: str
    title: str
    segment: str
    ends_at: int
    column: str
    status: TieredShadowLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredShadowLedgerStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredShadowLedgerStatus) -> bool:
        match self.status:
            case TieredShadowLedgerStatus.IDLE:
                return next_ == TieredShadowLedgerStatus.READY or next_ == TieredShadowLedgerStatus.DRAINING
            case TieredShadowLedgerStatus.WARMING:
                match next_:
                    case TieredShadowLedgerStatus.READY | TieredShadowLedgerStatus.STOPPED:
                        return True
                return False
            case TieredShadowLedgerStatus.READY:
                return next_ == TieredShadowLedgerStatus.STOPPED
            case TieredShadowLedgerStatus.DRAINING:
                match next_:
                    case TieredShadowLedgerStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredShadowLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered shadow ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> TieredShadowLedger:
        return TieredShadowLedger(
            code=self.code,
            title=self.title,
            segment=self.segment,
            ends_at=self.ends_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_shadow_ledger(code: str, title: str) -> TieredShadowLedger:
    """Starts a tiered shadow ledger in status idle."""
    return TieredShadowLedger(
        code=code,
        title=title,
        segment="",
        ends_at=0,
        column="",
        status=TieredShadowLedgerStatus.IDLE,
    )


class TieredShadowLedgerRule(Protocol):
    """A rule a tiered shadow ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredShadowLedger) -> list[str]: ...


@dataclass
class TieredShadowLedgerRequiredCodeRule:
    message: str

    def check(self, item: TieredShadowLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowLedgerEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredShadowLedger) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredShadowLedgerRequiredColumnRule:
    message: str

    def check(self, item: TieredShadowLedger) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredShadowLedgerCodePrefixRule:
    prefix: str

    def check(self, item: TieredShadowLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredShadowLedgerCodeLengthRule:
    max_length: int

    def check(self, item: TieredShadowLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredShadowLedgerValidator:
    """Runs every rule of a tiered shadow ledger."""

    rules: list[TieredShadowLedgerRule]

    def validate(self, item: TieredShadowLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredShadowLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredShadowLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_shadow_ledger_validator() -> TieredShadowLedgerValidator:
    return TieredShadowLedgerValidator(
        rules=[TieredShadowLedgerRequiredCodeRule(message="tiered shadow ledger needs a value"), TieredShadowLedgerEndsAtRangeRule(min=3600, max=86400), TieredShadowLedgerRequiredColumnRule(message="tiered shadow ledger needs a value"), TieredShadowLedgerCodePrefixRule(prefix="X"), TieredShadowLedgerCodeLengthRule(max_length=120)],
    )


class TieredShadowLedgerStore(Protocol):
    """Keeps tiered shadow ledgers by code."""

    def find(self, code: str) -> TieredShadowLedger | None: ...

    def save(self, item: TieredShadowLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredShadowLedger]: ...


@dataclass
class MemoryTieredShadowLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredShadowLedger]
    order: list[str]

    def find(self, code: str) -> TieredShadowLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredShadowLedger) -> None:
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

    def list(self) -> list[TieredShadowLedger]:
        out: list[TieredShadowLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_shadow_ledger_store() -> TieredShadowLedgerStore:
    return MemoryTieredShadowLedgerStore(items={}, order=[])


@dataclass
class CachedTieredShadowLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredShadowLedgerStore
    entries: dict[str, TieredShadowLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredShadowLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredShadowLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredShadowLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredShadowLedger]:
        return self.inner.list()


def new_cached_tiered_shadow_ledger_store(
    inner: MemoryTieredShadowLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredShadowLedgerStore:
    return CachedTieredShadowLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredShadowLedgerQuery:
    """Selects tiered shadow ledgers. Empty fields match all."""

    segment: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredShadowLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredShadowLedger]) -> list[TieredShadowLedger]:
        matched: list[TieredShadowLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_shadow_ledgers(
    store: TieredShadowLedgerStore,
    query: TieredShadowLedgerQuery,
) -> list[TieredShadowLedger]:
    return query.apply(store.list())


class TieredShadowLedgerFactor(Protocol):
    """One step of the tiered shadow ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredShadowLedger, value: float) -> float: ...


@dataclass
class MinimumTieredShadowLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredShadowLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTieredShadowLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredShadowLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowLedgerEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: TieredShadowLedger, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredTieredShadowLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredShadowLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredShadowLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredShadowLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentTieredShadowLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredShadowLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowLedgerEngine:
    """Runs the tiered shadow ledger steps in order and keeps a trace of each."""

    steps: list[TieredShadowLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredShadowLedger) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredShadowLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_shadow_ledger_engine(flags: Registry) -> TieredShadowLedgerEngine:
    return TieredShadowLedgerEngine(
        steps=[MinimumTieredShadowLedgerAdjuster(minimum=6.1), FlaggedTieredShadowLedgerAdjuster(flags=flags, flag="tiered-shadow-ledger-legacy", percent=-2.4), TieredShadowLedgerEndsAtOffsetAdjuster(weight=0.44), TieredTieredShadowLedgerAdjuster(bounds=[2955.0, 5668.0, 6893.0], rates=[0.8, 0.96, 0.92]), CapTieredShadowLedgerAdjuster(cap=49710.0), PercentTieredShadowLedgerAdjuster(percent=-3.4)],
        trace=[],
        floor=4.5,
        ceiling=75250.0,
    )


@dataclass
class TieredShadowLedgerManager:
    """Moves tiered shadow ledgers through their life cycle and keeps a journal of what it did."""

    store: TieredShadowLedgerStore
    validator: TieredShadowLedgerValidator
    clock: Clock
    journal: list[str]
    engine: TieredShadowLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered shadow ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredShadowLedgerStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered shadow ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredShadowLedgerStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered shadow ledger {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_shadow_ledger_manager(
    store: TieredShadowLedgerStore,
    clock: Clock,
    flags: Registry,
) -> TieredShadowLedgerManager:
    return TieredShadowLedgerManager(
        store=store,
        validator=default_tiered_shadow_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_shadow_ledger_engine(flags),
    )


def merge_tiered_shadow_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_shadow_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def tiered_shadow_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_deployment_exceptions_for_ledger(items: list[DeploymentException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_shadow_ledgers_from_exception(items: list[DeploymentException]) -> list[TieredShadowLedger]:
    out: list[TieredShadowLedger] = []
    for item in items:
        derived = new_tiered_shadow_ledger(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_tiered_shadow_ledger(item: TieredShadowLedger) -> str:
    return normalize_primary_deployment_target_code(item.code)
