"""Warehouse credit thresholds: the record, its validation rules, stores, calculation, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.assignment.chargeback_estimate import classify_chargeback_estimate
from acme_data.domains.costops.chargeback.assignment.regional_chargeback_exception import (
    RegionalChargebackException,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WarehouseCreditThresholdStatus(StrEnum):
    """Where a warehouse credit threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WarehouseCreditThreshold:
    """A warehouse credit threshold. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    visible: bool
    batch_size: int
    sequence: int
    window_days: int
    status: WarehouseCreditThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditThresholdStatus) -> bool:
        match self.status:
            case WarehouseCreditThresholdStatus.PROPOSED:
                match next_:
                    case WarehouseCreditThresholdStatus.APPROVED | WarehouseCreditThresholdStatus.WITHDRAWN:
                        return True
                return False
            case WarehouseCreditThresholdStatus.APPROVED:
                match next_:
                    case WarehouseCreditThresholdStatus.REJECTED:
                        return True
                return False
            case WarehouseCreditThresholdStatus.REJECTED:
                return next_ == WarehouseCreditThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: WarehouseCreditThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(float(self.sequence) + float(self.batch_size), 2)

    def copy(self) -> WarehouseCreditThreshold:
        return WarehouseCreditThreshold(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            visible=self.visible,
            batch_size=self.batch_size,
            sequence=self.sequence,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_threshold(code: str, label: str) -> WarehouseCreditThreshold:
    """Starts a warehouse credit threshold in status proposed."""
    return WarehouseCreditThreshold(
        code=code,
        label=label,
        job_id="",
        visible=False,
        batch_size=0,
        sequence=0,
        window_days=0,
        status=WarehouseCreditThresholdStatus.PROPOSED,
    )


class WarehouseCreditThresholdRule(Protocol):
    """A rule a warehouse credit threshold must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditThreshold) -> list[str]: ...


@dataclass
class WarehouseCreditThresholdVisibleGuardRule:
    limit: int

    def check(self, item: WarehouseCreditThreshold) -> list[str]:
        if item.visible and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while visible"]
        return []


@dataclass
class WarehouseCreditThresholdLabelLengthRule:
    max_length: int

    def check(self, item: WarehouseCreditThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WarehouseCreditThresholdRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditThresholdBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditThreshold) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: WarehouseCreditThreshold) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class WarehouseCreditThresholdValidator:
    """Runs every rule of a warehouse credit threshold."""

    rules: list[WarehouseCreditThresholdRule]

    def validate(self, item: WarehouseCreditThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WarehouseCreditThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_threshold_validator() -> WarehouseCreditThresholdValidator:
    return WarehouseCreditThresholdValidator(
        rules=[WarehouseCreditThresholdVisibleGuardRule(limit=255), WarehouseCreditThresholdLabelLengthRule(max_length=32), WarehouseCreditThresholdRequiredCodeRule(message="warehouse credit threshold needs this field"), WarehouseCreditThresholdBatchSizeRangeRule(min=32, max=1000), WarehouseCreditThresholdWindowDaysRangeRule(min=64, max=80)],
    )


class WarehouseCreditThresholdStore(Protocol):
    """Keeps warehouse credit thresholds by code."""

    def find(self, code: str) -> WarehouseCreditThreshold | None: ...

    def save(self, item: WarehouseCreditThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WarehouseCreditThreshold]: ...


@dataclass
class MemoryWarehouseCreditThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WarehouseCreditThreshold]
    order: list[str]

    def find(self, code: str) -> WarehouseCreditThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WarehouseCreditThreshold) -> None:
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

    def list(self) -> list[WarehouseCreditThreshold]:
        out: list[WarehouseCreditThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_warehouse_credit_threshold_store() -> WarehouseCreditThresholdStore:
    return MemoryWarehouseCreditThresholdStore(items={}, order=[])


@dataclass
class CachedWarehouseCreditThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWarehouseCreditThresholdStore
    entries: dict[str, WarehouseCreditThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WarehouseCreditThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WarehouseCreditThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WarehouseCreditThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WarehouseCreditThreshold]:
        return self.inner.list()


def new_cached_warehouse_credit_threshold_store(
    inner: MemoryWarehouseCreditThresholdStore,
    ttl: int,
    clock: Clock,
) -> WarehouseCreditThresholdStore:
    return CachedWarehouseCreditThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WarehouseCreditThresholdQuery:
    """Selects warehouse credit thresholds. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: WarehouseCreditThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WarehouseCreditThreshold]) -> list[WarehouseCreditThreshold]:
        matched: list[WarehouseCreditThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_warehouse_credit_thresholds(
    store: WarehouseCreditThresholdStore,
    query: WarehouseCreditThresholdQuery,
) -> list[WarehouseCreditThreshold]:
    return query.apply(store.list())


class WarehouseCreditThresholdModifier(Protocol):
    """One step of the warehouse credit threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float: ...


@dataclass
class LabelWarehouseCreditThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingWarehouseCreditThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWarehouseCreditThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditThresholdBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumWarehouseCreditThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentWarehouseCreditThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WarehouseCreditThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WarehouseCreditThresholdEngine:
    """Runs the warehouse credit threshold steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditThreshold) -> float:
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

    def evaluate_all(self, items: list[WarehouseCreditThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_threshold_engine(flags: Registry) -> WarehouseCreditThresholdEngine:
    return WarehouseCreditThresholdEngine(
        steps=[LabelWarehouseCreditThresholdAdjuster(factors={"central": 1.04}), RoundingWarehouseCreditThresholdAdjuster(step=0.5), FlaggedWarehouseCreditThresholdAdjuster(flags=flags, flag="warehouse-credit-threshold-regional", percent=8.2), WarehouseCreditThresholdBatchSizeOffsetAdjuster(weight=1.96), MinimumWarehouseCreditThresholdAdjuster(minimum=45.5), PercentWarehouseCreditThresholdAdjuster(percent=-4.0)],
        trace=[],
        floor=1.8,
        ceiling=95553.2,
    )


@dataclass
class WarehouseCreditThresholdService:
    """Moves warehouse credit thresholds through their life cycle and keeps a journal of what it did."""

    store: WarehouseCreditThresholdStore
    validator: WarehouseCreditThresholdValidator
    clock: Clock
    journal: list[str]
    engine: WarehouseCreditThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(WarehouseCreditThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WarehouseCreditThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"warehouse credit threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_warehouse_credit_threshold_service(
    store: WarehouseCreditThresholdStore,
    clock: Clock,
    flags: Registry,
) -> WarehouseCreditThresholdService:
    return WarehouseCreditThresholdService(
        store=store,
        validator=default_warehouse_credit_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_warehouse_credit_threshold_engine(flags),
    )


def warehouse_credit_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_warehouse_credit_threshold(score: float) -> str:
    """Names the band a warehouse credit threshold score falls in."""
    if score < 10.8:
        return "medium"
    if score < 33.6:
        return "low"
    if score < 93.6:
        return "critical"
    return "elevated"


def summarize_regional_chargeback_exceptions_for_threshold(
    items: list[RegionalChargebackException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_warehouse_credit_thresholds_from_exception(
    items: list[RegionalChargebackException],
) -> list[WarehouseCreditThreshold]:
    out: list[WarehouseCreditThreshold] = []
    for item in items:
        derived = new_warehouse_credit_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_warehouse_credit_threshold(item: WarehouseCreditThreshold) -> str:
    return classify_chargeback_estimate(item.adjusted_total())
