"""Manual warehouse credit schedules: the record, its validation rules, stores, calculation, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.group.chargeback_group import chargeback_group_weight
from acme_data.domains.costops.chargeback.group.manual_chargeback_tier import ManualChargebackTier
from acme_data.domains.costops.storage_tier.tier_rollup.global_storage_tier_rollup import GlobalStorageTierRollup
from acme_data.domains.costops.storage_tier.tier_rollup.strict_storage_tier_summary import (
    strict_storage_tier_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualWarehouseCreditScheduleStatus(StrEnum):
    """Where a manual warehouse credit schedule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualWarehouseCreditSchedule:
    """The record of a manual warehouse credit schedule and its current status."""

    code: str
    title: str
    minimum: float
    label: str
    maximum: float
    grace_days: int
    dataset_id: str
    status: ManualWarehouseCreditScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualWarehouseCreditScheduleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualWarehouseCreditScheduleStatus) -> bool:
        match self.status:
            case ManualWarehouseCreditScheduleStatus.REQUESTED:
                return next_ == ManualWarehouseCreditScheduleStatus.GRANTED
            case ManualWarehouseCreditScheduleStatus.GRANTED:
                match next_:
                    case ManualWarehouseCreditScheduleStatus.EXPIRED:
                        return True
                return False
            case ManualWarehouseCreditScheduleStatus.REVOKED:
                return next_ == ManualWarehouseCreditScheduleStatus.EXPIRED
        return False

    def move_to(self, next_: ManualWarehouseCreditScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual warehouse credit schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual warehouse credit schedule'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.grace_days) * self.maximum, 2)

    def copy(self) -> ManualWarehouseCreditSchedule:
        return ManualWarehouseCreditSchedule(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            label=self.label,
            maximum=self.maximum,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_warehouse_credit_schedule(code: str, title: str) -> ManualWarehouseCreditSchedule:
    """Starts a manual warehouse credit schedule in status requested."""
    return ManualWarehouseCreditSchedule(
        code=code,
        title=title,
        minimum=0.0,
        label="",
        maximum=0.0,
        grace_days=0,
        dataset_id="",
        status=ManualWarehouseCreditScheduleStatus.REQUESTED,
    )


class ManualWarehouseCreditScheduleRule(Protocol):
    """A rule a manual warehouse credit schedule must pass. Check returns its problems, or none."""

    def check(self, item: ManualWarehouseCreditSchedule) -> list[str]: ...


@dataclass
class ManualWarehouseCreditScheduleRequiredDatasetIdRule:
    message: str

    def check(self, item: ManualWarehouseCreditSchedule) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditScheduleMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ManualWarehouseCreditSchedule) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualWarehouseCreditScheduleRequiredTitleRule:
    message: str

    def check(self, item: ManualWarehouseCreditSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditScheduleValidator:
    """Runs every rule of a manual warehouse credit schedule."""

    rules: list[ManualWarehouseCreditScheduleRule]

    def validate(self, item: ManualWarehouseCreditSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualWarehouseCreditSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualWarehouseCreditSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_warehouse_credit_schedule_validator() -> ManualWarehouseCreditScheduleValidator:
    return ManualWarehouseCreditScheduleValidator(
        rules=[ManualWarehouseCreditScheduleRequiredDatasetIdRule(message="manual warehouse credit schedule needs an entry"), ManualWarehouseCreditScheduleMinimumRangeRule(min=9.1, max=1000.6), ManualWarehouseCreditScheduleRequiredTitleRule(message="manual warehouse credit schedule needs a value")],
    )


class ManualWarehouseCreditScheduleStore(Protocol):
    """Keeps manual warehouse credit schedules by code."""

    def find(self, code: str) -> ManualWarehouseCreditSchedule | None: ...

    def save(self, item: ManualWarehouseCreditSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualWarehouseCreditSchedule]: ...


@dataclass
class MemoryManualWarehouseCreditScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualWarehouseCreditSchedule]
    order: list[str]

    def find(self, code: str) -> ManualWarehouseCreditSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualWarehouseCreditSchedule) -> None:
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

    def list(self) -> list[ManualWarehouseCreditSchedule]:
        out: list[ManualWarehouseCreditSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_warehouse_credit_schedule_store() -> ManualWarehouseCreditScheduleStore:
    return MemoryManualWarehouseCreditScheduleStore(items={}, order=[])


@dataclass
class CachedManualWarehouseCreditScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualWarehouseCreditScheduleStore
    entries: dict[str, ManualWarehouseCreditSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualWarehouseCreditSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualWarehouseCreditSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualWarehouseCreditSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualWarehouseCreditSchedule]:
        return self.inner.list()


def new_cached_manual_warehouse_credit_schedule_store(
    inner: MemoryManualWarehouseCreditScheduleStore,
    ttl: int,
    clock: Clock,
) -> ManualWarehouseCreditScheduleStore:
    return CachedManualWarehouseCreditScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualWarehouseCreditScheduleQuery:
    """Selects manual warehouse credit schedules. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualWarehouseCreditSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualWarehouseCreditSchedule]) -> list[ManualWarehouseCreditSchedule]:
        matched: list[ManualWarehouseCreditSchedule] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_warehouse_credit_schedules(
    store: ManualWarehouseCreditScheduleStore,
    query: ManualWarehouseCreditScheduleQuery,
) -> list[ManualWarehouseCreditSchedule]:
    return query.apply(store.list())


class ManualWarehouseCreditScheduleAdjuster(Protocol):
    """One step of the manual warehouse credit schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualWarehouseCreditSchedule, value: float) -> float: ...


@dataclass
class TieredManualWarehouseCreditScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualWarehouseCreditSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingManualWarehouseCreditScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualWarehouseCreditSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentManualWarehouseCreditScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualWarehouseCreditSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualWarehouseCreditScheduleEngine:
    """Runs the manual warehouse credit schedule steps in order and keeps a trace of each."""

    steps: list[ManualWarehouseCreditScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualWarehouseCreditSchedule) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ManualWarehouseCreditSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_warehouse_credit_schedule_engine() -> ManualWarehouseCreditScheduleEngine:
    return ManualWarehouseCreditScheduleEngine(
        steps=[TieredManualWarehouseCreditScheduleAdjuster(bounds=[1723.0, 9824.0], rates=[1.01, 0.85]), RoundingManualWarehouseCreditScheduleAdjuster(step=0.25), PercentManualWarehouseCreditScheduleAdjuster(percent=6.6)],
        trace=[],
        floor=1.1,
        ceiling=42995.6,
    )


@dataclass
class ManualWarehouseCreditScheduleWorkflow:
    """Moves manual warehouse credit schedules through their life cycle and keeps a journal of what it did."""

    store: ManualWarehouseCreditScheduleStore
    validator: ManualWarehouseCreditScheduleValidator
    clock: Clock
    journal: list[str]
    engine: ManualWarehouseCreditScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualWarehouseCreditScheduleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualWarehouseCreditScheduleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit schedule {code} not found")
        result = self.engine.compute(item)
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


def new_manual_warehouse_credit_schedule_workflow(
    store: ManualWarehouseCreditScheduleStore,
    clock: Clock,
) -> ManualWarehouseCreditScheduleWorkflow:
    return ManualWarehouseCreditScheduleWorkflow(
        store=store,
        validator=default_manual_warehouse_credit_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_warehouse_credit_schedule_engine(),
    )


def manual_warehouse_credit_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_manual_warehouse_credit_schedule(score: float) -> str:
    """Names the band a manual warehouse credit schedule score falls in."""
    if score < 9.3:
        return "critical"
    if score < 53.5:
        return "watch"
    return "medium"


def merge_manual_warehouse_credit_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_warehouse_credit_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def summarize_manual_chargeback_tiers_for_schedule(items: list[ManualChargebackTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_manual_warehouse_credit_schedules_from_tier(
    items: list[ManualChargebackTier],
) -> list[ManualWarehouseCreditSchedule]:
    out: list[ManualWarehouseCreditSchedule] = []
    for item in items:
        derived = new_manual_warehouse_credit_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_manual_warehouse_credit_schedule(item: ManualWarehouseCreditSchedule) -> float:
    return chargeback_group_weight(8, True)


def summarize_global_storage_tier_rollups_for_schedule(items: list[GlobalStorageTierRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_warehouse_credit_schedules_from_rollup(
    items: list[GlobalStorageTierRollup],
) -> list[ManualWarehouseCreditSchedule]:
    out: list[ManualWarehouseCreditSchedule] = []
    for item in items:
        derived = new_manual_warehouse_credit_schedule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_manual_warehouse_credit_schedule(item: ManualWarehouseCreditSchedule) -> str:
    return strict_storage_tier_summary_bucket(item.effective_load())
