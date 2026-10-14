"""Tiered rollback ledgers: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.allocation.adaptive_deployment_milestone import AdaptiveDeploymentMilestone
from acme_data.domains.mlops.deployment.allocation.seasonal_deployment_reservation import (
    seasonal_deployment_reservation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TieredRollbackLedgerStatus(StrEnum):
    """Where a tiered rollback ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredRollbackLedger:
    """A tiered rollback ledger. Its code is unique within a tenant."""

    code: str
    name: str
    expires_at: int
    watermark: int
    summary: str
    window_days: int
    bytes_scanned: int
    ends_at: int
    discount: float
    status: TieredRollbackLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRollbackLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredRollbackLedgerStatus) -> bool:
        match self.status:
            case TieredRollbackLedgerStatus.CREATED:
                return next_ == TieredRollbackLedgerStatus.VALIDATED or next_ == TieredRollbackLedgerStatus.PUBLISHED
            case TieredRollbackLedgerStatus.VALIDATED:
                match next_:
                    case TieredRollbackLedgerStatus.PUBLISHED:
                        return True
                return False
            case TieredRollbackLedgerStatus.PUBLISHED:
                match next_:
                    case TieredRollbackLedgerStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredRollbackLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rollback ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_load(self) -> float:
        return round(float(self.window_days) * float(self.watermark), 2)

    def copy(self) -> TieredRollbackLedger:
        return TieredRollbackLedger(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            watermark=self.watermark,
            summary=self.summary,
            window_days=self.window_days,
            bytes_scanned=self.bytes_scanned,
            ends_at=self.ends_at,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_rollback_ledger(code: str, name: str) -> TieredRollbackLedger:
    """Starts a tiered rollback ledger in status created."""
    return TieredRollbackLedger(
        code=code,
        name=name,
        expires_at=0,
        watermark=0,
        summary="",
        window_days=0,
        bytes_scanned=0,
        ends_at=0,
        discount=0.0,
        status=TieredRollbackLedgerStatus.CREATED,
    )


class TieredRollbackLedgerRule(Protocol):
    """A rule a tiered rollback ledger must pass. Check returns its problems, or none."""

    def check(self, item: TieredRollbackLedger) -> list[str]: ...


@dataclass
class TieredRollbackLedgerWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: TieredRollbackLedger) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredRollbackLedgerBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: TieredRollbackLedger) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class TieredRollbackLedgerWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: TieredRollbackLedger) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredRollbackLedgerRequiredSummaryRule:
    message: str

    def check(self, item: TieredRollbackLedger) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackLedgerRequiredCodeRule:
    message: str

    def check(self, item: TieredRollbackLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRollbackLedgerValidator:
    """Runs every rule of a tiered rollback ledger."""

    rules: list[TieredRollbackLedgerRule]

    def validate(self, item: TieredRollbackLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredRollbackLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRollbackLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rollback_ledger_validator() -> TieredRollbackLedgerValidator:
    return TieredRollbackLedgerValidator(
        rules=[TieredRollbackLedgerWatermarkRangeRule(min=16, max=16), TieredRollbackLedgerBytesScannedRangeRule(min=64, max=120), TieredRollbackLedgerWindowDaysRangeRule(min=3600, max=3600), TieredRollbackLedgerRequiredSummaryRule(message="tiered rollback ledger needs an entry"), TieredRollbackLedgerRequiredCodeRule(message="tiered rollback ledger needs a value")],
    )


class TieredRollbackLedgerStore(Protocol):
    """Keeps tiered rollback ledgers by code."""

    def find(self, code: str) -> TieredRollbackLedger | None: ...

    def save(self, item: TieredRollbackLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRollbackLedger]: ...


@dataclass
class MemoryTieredRollbackLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRollbackLedger]
    order: list[str]

    def find(self, code: str) -> TieredRollbackLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRollbackLedger) -> None:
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

    def list(self) -> list[TieredRollbackLedger]:
        out: list[TieredRollbackLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rollback_ledger_store() -> TieredRollbackLedgerStore:
    return MemoryTieredRollbackLedgerStore(items={}, order=[])


@dataclass
class CachedTieredRollbackLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRollbackLedgerStore
    entries: dict[str, TieredRollbackLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRollbackLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRollbackLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRollbackLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRollbackLedger]:
        return self.inner.list()


def new_cached_tiered_rollback_ledger_store(
    inner: MemoryTieredRollbackLedgerStore,
    ttl: int,
    clock: Clock,
) -> TieredRollbackLedgerStore:
    return CachedTieredRollbackLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRollbackLedgerQuery:
    """Selects tiered rollback ledgers. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRollbackLedger) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRollbackLedger]) -> list[TieredRollbackLedger]:
        matched: list[TieredRollbackLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rollback_ledgers(
    store: TieredRollbackLedgerStore,
    query: TieredRollbackLedgerQuery,
) -> list[TieredRollbackLedger]:
    return query.apply(store.list())


class TieredRollbackLedgerAdjuster(Protocol):
    """One step of the tiered rollback ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRollbackLedger, value: float) -> float: ...


@dataclass
class TieredRollbackLedgerExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: TieredRollbackLedger, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumTieredRollbackLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredRollbackLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredRollbackLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredRollbackLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredTieredRollbackLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredRollbackLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredRollbackLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredRollbackLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredRollbackLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredRollbackLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredRollbackLedgerEngine:
    """Runs the tiered rollback ledger steps in order and keeps a trace of each."""

    steps: list[TieredRollbackLedgerAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredRollbackLedger) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredRollbackLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_rollback_ledger_engine() -> TieredRollbackLedgerEngine:
    return TieredRollbackLedgerEngine(
        steps=[TieredRollbackLedgerExpiresAtOffsetAdjuster(weight=0.82), MinimumTieredRollbackLedgerAdjuster(minimum=33.4), CapTieredRollbackLedgerAdjuster(cap=1579.0), TieredTieredRollbackLedgerAdjuster(bounds=[3977.0, 6613.0, 7329.0, 9597.0], rates=[1.04, 1.08, 1.11, 1.16]), PercentTieredRollbackLedgerAdjuster(percent=8.8), RoundingTieredRollbackLedgerAdjuster(step=0.05)],
        trace=[],
        floor=3.9,
        ceiling=13787.7,
    )


@dataclass
class TieredRollbackLedgerView:
    """How screens and exports show a tiered rollback ledger."""

    code_text: str
    name: str
    expires_at: str
    watermark: str
    summary: str
    window_days_text: str
    bytes_scanned: str
    ends_at: str
    discount_text: str
    status_label: str


def to_tiered_rollback_ledger_view(item: TieredRollbackLedger) -> TieredRollbackLedgerView:
    return TieredRollbackLedgerView(
        code_text=truncate(item.code, 80),
        name=item.name,
        expires_at=str(item.expires_at),
        watermark=str(item.watermark),
        summary=item.summary,
        window_days_text=str(item.window_days),
        bytes_scanned=str(item.bytes_scanned),
        ends_at=str(item.ends_at),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_rollback_ledger_views(items: list[TieredRollbackLedger]) -> list[TieredRollbackLedgerView]:
    views: list[TieredRollbackLedgerView] = []
    for item in items:
        views.append(to_tiered_rollback_ledger_view(item))
    return views


def sum_tiered_rollback_ledger_view(view: TieredRollbackLedgerView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_watermark = int(view.watermark)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_expires_at) + float(parsed_watermark) + float(parsed_window_days)


@dataclass
class TieredRollbackLedgerService:
    """Moves tiered rollback ledgers through their life cycle and keeps a journal of what it did."""

    store: TieredRollbackLedgerStore
    validator: TieredRollbackLedgerValidator
    clock: Clock
    journal: list[str]
    engine: TieredRollbackLedgerEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRollbackLedgerStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRollbackLedgerStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rollback ledger {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_rollback_ledger_service(
    store: TieredRollbackLedgerStore,
    clock: Clock,
) -> TieredRollbackLedgerService:
    return TieredRollbackLedgerService(
        store=store,
        validator=default_tiered_rollback_ledger_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_rollback_ledger_engine(),
    )


def classify_tiered_rollback_ledger(score: float) -> str:
    """Names the band a tiered rollback ledger score falls in."""
    if score < 6.8:
        return "critical"
    if score < 49.5:
        return "watch"
    if score < 50.3:
        return "high"
    if score < 74.2:
        return "low"
    return "ok"


def tiered_rollback_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_rollback_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_adaptive_deployment_milestones_for_ledger(
    items: list[AdaptiveDeploymentMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_rollback_ledgers_from_milestone(
    items: list[AdaptiveDeploymentMilestone],
) -> list[TieredRollbackLedger]:
    out: list[TieredRollbackLedger] = []
    for item in items:
        derived = new_tiered_rollback_ledger(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_tiered_rollback_ledger_extra(item: TieredRollbackLedger) -> str:
    return seasonal_deployment_reservation_bucket(item.adjusted_load())
