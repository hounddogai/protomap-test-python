"""Weighted partition plan notices: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.regional_schema_agreement.default_schema_bundle import DefaultSchemaBundle
from acme_data.domains.streaming.schema.regional_schema_agreement.global_schema_baseline import (
    global_schema_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class WeightedPartitionPlanNoticeStatus(StrEnum):
    """Where a weighted partition plan notice is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedPartitionPlanNotice:
    """One weighted partition plan notice, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    phone: str
    active: bool
    status: WeightedPartitionPlanNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedPartitionPlanNoticeStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedPartitionPlanNoticeStatus) -> bool:
        match self.status:
            case WeightedPartitionPlanNoticeStatus.DRAFT:
                match next_:
                    case WeightedPartitionPlanNoticeStatus.ACTIVE:
                        return True
                return False
            case WeightedPartitionPlanNoticeStatus.PENDING:
                match next_:
                    case WeightedPartitionPlanNoticeStatus.SUSPENDED:
                        return True
                return False
            case WeightedPartitionPlanNoticeStatus.ACTIVE:
                return next_ == WeightedPartitionPlanNoticeStatus.SUSPENDED or next_ == WeightedPartitionPlanNoticeStatus.CLOSED
            case WeightedPartitionPlanNoticeStatus.SUSPENDED:
                return next_ == WeightedPartitionPlanNoticeStatus.CLOSED
        return False

    def move_to(self, next_: WeightedPartitionPlanNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted partition plan notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> WeightedPartitionPlanNotice:
        return WeightedPartitionPlanNotice(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            phone=self.phone,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_partition_plan_notice(code: str, label: str) -> WeightedPartitionPlanNotice:
    """Starts a weighted partition plan notice in status draft."""
    return WeightedPartitionPlanNotice(
        code=code,
        label=label,
        updated_at=0,
        phone="",
        active=False,
        status=WeightedPartitionPlanNoticeStatus.DRAFT,
    )


class WeightedPartitionPlanNoticeRule(Protocol):
    """A rule a weighted partition plan notice must pass. Check returns its problems, or none."""

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]: ...


@dataclass
class WeightedPartitionPlanNoticeRequiredPhoneRule:
    message: str

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanNoticeActiveGuardRule:
    limit: int

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]:
        if item.active and item.updated_at > self.limit:
            return [f"updated at {item.updated_at} exceeds {self.limit} while active"]
        return []


@dataclass
class WeightedPartitionPlanNoticeRequiredCodeRule:
    message: str

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanNoticeRequiredLabelRule:
    message: str

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedPartitionPlanNoticeCodePrefixRule:
    prefix: str

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedPartitionPlanNoticePhoneLengthRule:
    max_length: int

    def check(self, item: WeightedPartitionPlanNotice) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedPartitionPlanNoticeValidator:
    """Runs every rule of a weighted partition plan notice."""

    rules: list[WeightedPartitionPlanNoticeRule]

    def validate(self, item: WeightedPartitionPlanNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedPartitionPlanNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedPartitionPlanNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_partition_plan_notice_validator() -> WeightedPartitionPlanNoticeValidator:
    return WeightedPartitionPlanNoticeValidator(
        rules=[WeightedPartitionPlanNoticeRequiredPhoneRule(message="weighted partition plan notice needs a value"), WeightedPartitionPlanNoticeActiveGuardRule(limit=80), WeightedPartitionPlanNoticeRequiredCodeRule(message="weighted partition plan notice needs an entry"), WeightedPartitionPlanNoticeRequiredLabelRule(message="weighted partition plan notice needs a value"), WeightedPartitionPlanNoticeCodePrefixRule(prefix="OPS"), WeightedPartitionPlanNoticePhoneLengthRule(max_length=16)],
    )


class WeightedPartitionPlanNoticeStore(Protocol):
    """Keeps weighted partition plan notices by code."""

    def find(self, code: str) -> WeightedPartitionPlanNotice | None: ...

    def save(self, item: WeightedPartitionPlanNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedPartitionPlanNotice]: ...


@dataclass
class MemoryWeightedPartitionPlanNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedPartitionPlanNotice]
    order: list[str]

    def find(self, code: str) -> WeightedPartitionPlanNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedPartitionPlanNotice) -> None:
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

    def list(self) -> list[WeightedPartitionPlanNotice]:
        out: list[WeightedPartitionPlanNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_partition_plan_notice_store() -> WeightedPartitionPlanNoticeStore:
    return MemoryWeightedPartitionPlanNoticeStore(items={}, order=[])


@dataclass
class CachedWeightedPartitionPlanNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedPartitionPlanNoticeStore
    entries: dict[str, WeightedPartitionPlanNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedPartitionPlanNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedPartitionPlanNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedPartitionPlanNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedPartitionPlanNotice]:
        return self.inner.list()


def new_cached_weighted_partition_plan_notice_store(
    inner: MemoryWeightedPartitionPlanNoticeStore,
    ttl: int,
    clock: Clock,
) -> WeightedPartitionPlanNoticeStore:
    return CachedWeightedPartitionPlanNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedPartitionPlanNoticeQuery:
    """Selects weighted partition plan notices. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedPartitionPlanNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedPartitionPlanNotice]) -> list[WeightedPartitionPlanNotice]:
        matched: list[WeightedPartitionPlanNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_partition_plan_notices(
    store: WeightedPartitionPlanNoticeStore,
    query: WeightedPartitionPlanNoticeQuery,
) -> list[WeightedPartitionPlanNotice]:
    return query.apply(store.list())


class WeightedPartitionPlanNoticeFactor(Protocol):
    """One step of the weighted partition plan notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedPartitionPlanNotice, value: float) -> float: ...


@dataclass
class PercentWeightedPartitionPlanNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedPartitionPlanNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedPartitionPlanNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedPartitionPlanNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedPartitionPlanNoticeUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: WeightedPartitionPlanNotice, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class TieredWeightedPartitionPlanNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedPartitionPlanNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedPartitionPlanNoticeEngine:
    """Runs the weighted partition plan notice steps in order and keeps a trace of each."""

    steps: list[WeightedPartitionPlanNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedPartitionPlanNotice) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WeightedPartitionPlanNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_partition_plan_notice_engine(flags: Registry) -> WeightedPartitionPlanNoticeEngine:
    return WeightedPartitionPlanNoticeEngine(
        steps=[PercentWeightedPartitionPlanNoticeAdjuster(percent=-18.6), FlaggedWeightedPartitionPlanNoticeAdjuster(flags=flags, flag="weighted-partition-plan-notice-default", percent=-7.9), WeightedPartitionPlanNoticeUpdatedAtOffsetAdjuster(weight=0.78), TieredWeightedPartitionPlanNoticeAdjuster(bounds=[3660.0, 4114.0, 5002.0, 9795.0], rates=[1.11, 0.92, 0.98, 0.84])],
        trace=[],
        floor=0.2,
        ceiling=84018.2,
    )


@dataclass
class WeightedPartitionPlanNoticeCoordinator:
    """Moves weighted partition plan notices through their life cycle and keeps a journal of what it did."""

    store: WeightedPartitionPlanNoticeStore
    validator: WeightedPartitionPlanNoticeValidator
    clock: Clock
    journal: list[str]
    engine: WeightedPartitionPlanNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedPartitionPlanNoticeStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedPartitionPlanNoticeStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted partition plan notice {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_partition_plan_notice_coordinator(
    store: WeightedPartitionPlanNoticeStore,
    clock: Clock,
    flags: Registry,
) -> WeightedPartitionPlanNoticeCoordinator:
    return WeightedPartitionPlanNoticeCoordinator(
        store=store,
        validator=default_weighted_partition_plan_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_partition_plan_notice_engine(flags),
    )


def weighted_partition_plan_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_weighted_partition_plan_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_partition_plan_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_partition_plan_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 11886.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 11886.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_schema_bundles_for_notice(items: list[DefaultSchemaBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_weighted_partition_plan_notices_from_bundle(
    items: list[DefaultSchemaBundle],
) -> list[WeightedPartitionPlanNotice]:
    out: list[WeightedPartitionPlanNotice] = []
    for item in items:
        derived = new_weighted_partition_plan_notice(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_weighted_partition_plan_notice(item: WeightedPartitionPlanNotice) -> str:
    return global_schema_baseline_bucket(item.measured_value())
