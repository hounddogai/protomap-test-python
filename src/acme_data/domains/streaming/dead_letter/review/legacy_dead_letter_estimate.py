"""Legacy dead letter estimates: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyDeadLetterEstimateStatus(StrEnum):
    """Where a legacy dead letter estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyDeadLetterEstimate:
    """The record of a legacy dead letter estimate and its current status."""

    code: str
    name: str
    expires_at: int
    priority: int
    retries: int
    currency: str
    timezone: str
    approved: bool
    duration_minutes: int
    reviewer: str
    external_ref: str
    status: LegacyDeadLetterEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeadLetterEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeadLetterEstimateStatus) -> bool:
        match self.status:
            case LegacyDeadLetterEstimateStatus.REQUESTED:
                match next_:
                    case LegacyDeadLetterEstimateStatus.GRANTED | LegacyDeadLetterEstimateStatus.REVOKED:
                        return True
                return False
            case LegacyDeadLetterEstimateStatus.GRANTED:
                match next_:
                    case LegacyDeadLetterEstimateStatus.REVOKED | LegacyDeadLetterEstimateStatus.EXPIRED:
                        return True
                return False
            case LegacyDeadLetterEstimateStatus.REVOKED:
                match next_:
                    case LegacyDeadLetterEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyDeadLetterEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dead letter estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_total(self) -> float:
        return round(float(self.duration_minutes) * float(self.expires_at), 2)

    def copy(self) -> LegacyDeadLetterEstimate:
        return LegacyDeadLetterEstimate(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            priority=self.priority,
            retries=self.retries,
            currency=self.currency,
            timezone=self.timezone,
            approved=self.approved,
            duration_minutes=self.duration_minutes,
            reviewer=self.reviewer,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_dead_letter_estimate(code: str, name: str) -> LegacyDeadLetterEstimate:
    """Starts a legacy dead letter estimate in status requested."""
    return LegacyDeadLetterEstimate(
        code=code,
        name=name,
        expires_at=0,
        priority=0,
        retries=0,
        currency="",
        timezone="",
        approved=False,
        duration_minutes=0,
        reviewer="",
        external_ref="",
        status=LegacyDeadLetterEstimateStatus.REQUESTED,
    )


class LegacyDeadLetterEstimateRule(Protocol):
    """A rule a legacy dead letter estimate must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeadLetterEstimate) -> list[str]: ...


@dataclass
class LegacyDeadLetterEstimateCodePrefixRule:
    prefix: str

    def check(self, item: LegacyDeadLetterEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyDeadLetterEstimateApprovedGuardRule:
    limit: int

    def check(self, item: LegacyDeadLetterEstimate) -> list[str]:
        if item.approved and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class LegacyDeadLetterEstimateRequiredNameRule:
    message: str

    def check(self, item: LegacyDeadLetterEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDeadLetterEstimateValidator:
    """Runs every rule of a legacy dead letter estimate."""

    rules: list[LegacyDeadLetterEstimateRule]

    def validate(self, item: LegacyDeadLetterEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeadLetterEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeadLetterEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dead_letter_estimate_validator() -> LegacyDeadLetterEstimateValidator:
    return LegacyDeadLetterEstimateValidator(
        rules=[LegacyDeadLetterEstimateCodePrefixRule(prefix="Q"), LegacyDeadLetterEstimateApprovedGuardRule(limit=32), LegacyDeadLetterEstimateRequiredNameRule(message="legacy dead letter estimate needs this field")],
    )


class LegacyDeadLetterEstimateStore(Protocol):
    """Keeps legacy dead letter estimates by code."""

    def find(self, code: str) -> LegacyDeadLetterEstimate | None: ...

    def save(self, item: LegacyDeadLetterEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeadLetterEstimate]: ...


@dataclass
class MemoryLegacyDeadLetterEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeadLetterEstimate]
    order: list[str]

    def find(self, code: str) -> LegacyDeadLetterEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeadLetterEstimate) -> None:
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

    def list(self) -> list[LegacyDeadLetterEstimate]:
        out: list[LegacyDeadLetterEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dead_letter_estimate_store() -> LegacyDeadLetterEstimateStore:
    return MemoryLegacyDeadLetterEstimateStore(items={}, order=[])


@dataclass
class CachedLegacyDeadLetterEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeadLetterEstimateStore
    entries: dict[str, LegacyDeadLetterEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeadLetterEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeadLetterEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeadLetterEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeadLetterEstimate]:
        return self.inner.list()


def new_cached_legacy_dead_letter_estimate_store(
    inner: MemoryLegacyDeadLetterEstimateStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeadLetterEstimateStore:
    return CachedLegacyDeadLetterEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeadLetterEstimateQuery:
    """Selects legacy dead letter estimates. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeadLetterEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeadLetterEstimate]) -> list[LegacyDeadLetterEstimate]:
        matched: list[LegacyDeadLetterEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dead_letter_estimates(
    store: LegacyDeadLetterEstimateStore,
    query: LegacyDeadLetterEstimateQuery,
) -> list[LegacyDeadLetterEstimate]:
    return query.apply(store.list())


class LegacyDeadLetterEstimateAdjuster(Protocol):
    """One step of the legacy dead letter estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDeadLetterEstimate, value: float) -> float: ...


@dataclass
class NameLegacyDeadLetterEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyDeadLetterEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyDeadLetterEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDeadLetterEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyDeadLetterEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyDeadLetterEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyDeadLetterEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDeadLetterEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyDeadLetterEstimateEngine:
    """Runs the legacy dead letter estimate steps in order and keeps a trace of each."""

    steps: list[LegacyDeadLetterEstimateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyDeadLetterEstimate) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[LegacyDeadLetterEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_dead_letter_estimate_engine() -> LegacyDeadLetterEstimateEngine:
    return LegacyDeadLetterEstimateEngine(
        steps=[NameLegacyDeadLetterEstimateAdjuster(factors={"north": 0.8}), MinimumLegacyDeadLetterEstimateAdjuster(minimum=33.8), PercentLegacyDeadLetterEstimateAdjuster(percent=3.9), TieredLegacyDeadLetterEstimateAdjuster(bounds=[2244.0, 7530.0, 7537.0, 9549.0], rates=[0.98, 0.97, 1.17, 1.03])],
        trace=[],
        floor=1.4,
        ceiling=14030.0,
    )


@dataclass
class LegacyDeadLetterEstimateReport:
    """Totals of legacy dead letter estimates by name."""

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


def build_legacy_dead_letter_estimate_report(
    title: str,
    items: list[LegacyDeadLetterEstimate],
    clock: Clock,
) -> LegacyDeadLetterEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyDeadLetterEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyDeadLetterEstimateCoordinator:
    """Moves legacy dead letter estimates through their life cycle and keeps a journal of what it did."""

    store: LegacyDeadLetterEstimateStore
    validator: LegacyDeadLetterEstimateValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDeadLetterEstimateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDeadLetterEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDeadLetterEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter estimate {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_legacy_dead_letter_estimate_coordinator(
    store: LegacyDeadLetterEstimateStore,
    clock: Clock,
) -> LegacyDeadLetterEstimateCoordinator:
    return LegacyDeadLetterEstimateCoordinator(
        store=store,
        validator=default_legacy_dead_letter_estimate_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dead_letter_estimate_engine(),
    )


def legacy_dead_letter_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.76
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_dead_letter_estimate(score: float) -> str:
    """Names the band a legacy dead letter estimate score falls in."""
    if score < 63.1:
        return "minimal"
    if score < 81.9:
        return "low"
    if score < 93.7:
        return "ok"
    return "high"


def legacy_dead_letter_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62900.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62900.0:
            break
        spent += amount
        accepted += 1
    return accepted
