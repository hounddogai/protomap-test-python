"""Connector targets: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.backfill_score.backfill_adjustment import BackfillAdjustment
from acme_data.domains.ingestion.backfill.backfill_score.fallback_backfill_request import (
    fallback_backfill_request_bucket,
)
from acme_data.domains.ingestion.sync_run.run_request.tiered_sync_run_request import (
    TieredSyncRunRequest,
    classify_tiered_sync_run_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ConnectorTargetStatus(StrEnum):
    """Where a connector target is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConnectorTarget:
    """One connector target, with what the planners need to act on it."""

    code: str
    title: str
    currency: str
    budget: float
    bytes_scanned: int
    ceiling: float
    quantity: int
    column: str
    reviewer: str
    approved: bool
    status: ConnectorTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorTargetStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConnectorTargetStatus) -> bool:
        match self.status:
            case ConnectorTargetStatus.OPEN:
                match next_:
                    case ConnectorTargetStatus.IN_REVIEW | ConnectorTargetStatus.RESOLVED:
                        return True
                return False
            case ConnectorTargetStatus.IN_REVIEW:
                match next_:
                    case ConnectorTargetStatus.REOPENED:
                        return True
                return False
            case ConnectorTargetStatus.RESOLVED:
                match next_:
                    case ConnectorTargetStatus.REOPENED | ConnectorTargetStatus.ARCHIVED:
                        return True
                return False
            case ConnectorTargetStatus.REOPENED:
                match next_:
                    case ConnectorTargetStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(float(self.bytes_scanned) + float(self.quantity), 2)

    def copy(self) -> ConnectorTarget:
        return ConnectorTarget(
            code=self.code,
            title=self.title,
            currency=self.currency,
            budget=self.budget,
            bytes_scanned=self.bytes_scanned,
            ceiling=self.ceiling,
            quantity=self.quantity,
            column=self.column,
            reviewer=self.reviewer,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_connector_target(code: str, title: str) -> ConnectorTarget:
    """Starts a connector target in status open."""
    return ConnectorTarget(
        code=code,
        title=title,
        currency="",
        budget=0.0,
        bytes_scanned=0,
        ceiling=0.0,
        quantity=0,
        column="",
        reviewer="",
        approved=False,
        status=ConnectorTargetStatus.OPEN,
    )


class ConnectorTargetRule(Protocol):
    """A rule a connector target must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorTarget) -> list[str]: ...


@dataclass
class ConnectorTargetQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorTarget) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ConnectorTargetCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ConnectorTarget) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorTargetCodeLengthRule:
    max_length: int

    def check(self, item: ConnectorTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorTargetBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorTarget) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorTargetRequiredCurrencyRule:
    message: str

    def check(self, item: ConnectorTarget) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorTargetValidator:
    """Runs every rule of a connector target."""

    rules: list[ConnectorTargetRule]

    def validate(self, item: ConnectorTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConnectorTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_target_validator() -> ConnectorTargetValidator:
    return ConnectorTargetValidator(
        rules=[ConnectorTargetQuantityRangeRule(min=64, max=86400), ConnectorTargetCeilingRangeRule(min=5.6, max=2261.9), ConnectorTargetCodeLengthRule(max_length=1000), ConnectorTargetBytesScannedRangeRule(min=255, max=86400), ConnectorTargetRequiredCurrencyRule(message="connector target needs this field")],
    )


class ConnectorTargetStore(Protocol):
    """Keeps connector targets by code."""

    def find(self, code: str) -> ConnectorTarget | None: ...

    def save(self, item: ConnectorTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorTarget]: ...


@dataclass
class MemoryConnectorTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorTarget]
    order: list[str]

    def find(self, code: str) -> ConnectorTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorTarget) -> None:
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

    def list(self) -> list[ConnectorTarget]:
        out: list[ConnectorTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_target_store() -> ConnectorTargetStore:
    return MemoryConnectorTargetStore(items={}, order=[])


@dataclass
class CachedConnectorTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorTargetStore
    entries: dict[str, ConnectorTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorTarget]:
        return self.inner.list()


def new_cached_connector_target_store(
    inner: MemoryConnectorTargetStore,
    ttl: int,
    clock: Clock,
) -> ConnectorTargetStore:
    return CachedConnectorTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorTargetQuery:
    """Selects connector targets. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorTarget]) -> list[ConnectorTarget]:
        matched: list[ConnectorTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_targets(store: ConnectorTargetStore, query: ConnectorTargetQuery) -> list[ConnectorTarget]:
    return query.apply(store.list())


class ConnectorTargetFactor(Protocol):
    """One step of the connector target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorTarget, value: float) -> float: ...


@dataclass
class RoundingConnectorTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleConnectorTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ConnectorTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConnectorTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConnectorTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConnectorTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConnectorTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConnectorTargetEngine:
    """Runs the connector target steps in order and keeps a trace of each."""

    steps: list[ConnectorTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConnectorTarget) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[ConnectorTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_connector_target_engine() -> ConnectorTargetEngine:
    return ConnectorTargetEngine(
        steps=[RoundingConnectorTargetAdjuster(step=5.0), TitleConnectorTargetAdjuster(factors={"retail": 0.75, "north": 1.07}), CapConnectorTargetAdjuster(cap=1361.0), MinimumConnectorTargetAdjuster(minimum=23.9)],
        trace=[],
        floor=3.1,
        ceiling=96891.3,
    )


@dataclass
class ConnectorTargetManager:
    """Moves connector targets through their life cycle and keeps a journal of what it did."""

    store: ConnectorTargetStore
    validator: ConnectorTargetValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector target {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorTargetStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorTargetStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector target {code} not found")
        result = self.engine.price(item)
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


def new_connector_target_manager(store: ConnectorTargetStore, clock: Clock) -> ConnectorTargetManager:
    return ConnectorTargetManager(
        store=store,
        validator=default_connector_target_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_target_engine(),
    )


def connector_target_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_connector_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_connector_target(score: float) -> str:
    """Names the band a connector target score falls in."""
    if score < 8.2:
        return "medium"
    if score < 10.4:
        return "low"
    if score < 97.4:
        return "critical"
    return "minimal"


def summarize_tiered_sync_run_requests_for_target(items: list[TieredSyncRunRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_connector_targets_from_request(items: list[TieredSyncRunRequest]) -> list[ConnectorTarget]:
    out: list[ConnectorTarget] = []
    for item in items:
        derived = new_connector_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_connector_target(item: ConnectorTarget) -> str:
    return classify_tiered_sync_run_request(item.effective_total())


def summarize_backfill_adjustments_for_target(items: list[BackfillAdjustment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_connector_targets_from_adjustment(items: list[BackfillAdjustment]) -> list[ConnectorTarget]:
    out: list[ConnectorTarget] = []
    for item in items:
        derived = new_connector_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def score_connector_target(item: ConnectorTarget) -> str:
    return fallback_backfill_request_bucket(item.effective_total())
