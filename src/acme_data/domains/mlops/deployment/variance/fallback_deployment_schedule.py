"""Fallback deployment schedules: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_adjustment import (
    normalize_legacy_rollback_adjustment_code,
)
from acme_data.domains.mlops.rollback.rollback_adjustment.legacy_rollback_manifest import LegacyRollbackManifest
from acme_data.domains.mlops.training_run.digest.capped_training_run_agreement import CappedTrainingRunAgreement
from acme_data.domains.mlops.training_run.digest.fallback_training_run_schedule import (
    classify_fallback_training_run_schedule,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class FallbackDeploymentScheduleStatus(StrEnum):
    """Where a fallback deployment schedule is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FallbackDeploymentSchedule:
    """A fallback deployment schedule as the deployment team keeps it."""

    code: str
    name: str
    grace_days: int
    sample_rate: float
    floor_value: float
    attributes: dict[str, str]
    margin: float
    row_count: int
    status: FallbackDeploymentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackDeploymentScheduleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FallbackDeploymentScheduleStatus) -> bool:
        match self.status:
            case FallbackDeploymentScheduleStatus.IDLE:
                return next_ == FallbackDeploymentScheduleStatus.READY
            case FallbackDeploymentScheduleStatus.WARMING:
                match next_:
                    case FallbackDeploymentScheduleStatus.READY | FallbackDeploymentScheduleStatus.STOPPED:
                        return True
                return False
            case FallbackDeploymentScheduleStatus.READY:
                return next_ == FallbackDeploymentScheduleStatus.DRAINING
            case FallbackDeploymentScheduleStatus.DRAINING:
                match next_:
                    case FallbackDeploymentScheduleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackDeploymentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback deployment schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'fallback deployment schedule'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.grace_days) * float(self.row_count), 2)

    def copy(self) -> FallbackDeploymentSchedule:
        return FallbackDeploymentSchedule(
            code=self.code,
            name=self.name,
            grace_days=self.grace_days,
            sample_rate=self.sample_rate,
            floor_value=self.floor_value,
            attributes=self.attributes,
            margin=self.margin,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_fallback_deployment_schedule(code: str, name: str) -> FallbackDeploymentSchedule:
    """Starts a fallback deployment schedule in status idle."""
    return FallbackDeploymentSchedule(
        code=code,
        name=name,
        grace_days=0,
        sample_rate=0.0,
        floor_value=0.0,
        attributes={},
        margin=0.0,
        row_count=0,
        status=FallbackDeploymentScheduleStatus.IDLE,
    )


class FallbackDeploymentScheduleRule(Protocol):
    """A rule a fallback deployment schedule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackDeploymentSchedule) -> list[str]: ...


@dataclass
class FallbackDeploymentScheduleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackDeploymentSchedule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeploymentScheduleRequiredNameRule:
    message: str

    def check(self, item: FallbackDeploymentSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackDeploymentScheduleFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: FallbackDeploymentSchedule) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class FallbackDeploymentScheduleNameLengthRule:
    max_length: int

    def check(self, item: FallbackDeploymentSchedule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackDeploymentScheduleGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackDeploymentSchedule) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackDeploymentScheduleValidator:
    """Runs every rule of a fallback deployment schedule."""

    rules: list[FallbackDeploymentScheduleRule]

    def validate(self, item: FallbackDeploymentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackDeploymentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackDeploymentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_deployment_schedule_validator() -> FallbackDeploymentScheduleValidator:
    return FallbackDeploymentScheduleValidator(
        rules=[FallbackDeploymentScheduleCodeLengthRule(max_length=64), FallbackDeploymentScheduleRequiredNameRule(message="fallback deployment schedule needs this field"), FallbackDeploymentScheduleFloorValueRangeRule(min=4.4, max=2291.7), FallbackDeploymentScheduleNameLengthRule(max_length=32), FallbackDeploymentScheduleGraceDaysRangeRule(min=255, max=1000)],
    )


class FallbackDeploymentScheduleStore(Protocol):
    """Keeps fallback deployment schedules by code."""

    def find(self, code: str) -> FallbackDeploymentSchedule | None: ...

    def save(self, item: FallbackDeploymentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackDeploymentSchedule]: ...


@dataclass
class MemoryFallbackDeploymentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackDeploymentSchedule]
    order: list[str]

    def find(self, code: str) -> FallbackDeploymentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackDeploymentSchedule) -> None:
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

    def list(self) -> list[FallbackDeploymentSchedule]:
        out: list[FallbackDeploymentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_deployment_schedule_store() -> FallbackDeploymentScheduleStore:
    return MemoryFallbackDeploymentScheduleStore(items={}, order=[])


@dataclass
class CachedFallbackDeploymentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackDeploymentScheduleStore
    entries: dict[str, FallbackDeploymentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackDeploymentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackDeploymentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackDeploymentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackDeploymentSchedule]:
        return self.inner.list()


def new_cached_fallback_deployment_schedule_store(
    inner: MemoryFallbackDeploymentScheduleStore,
    ttl: int,
    clock: Clock,
) -> FallbackDeploymentScheduleStore:
    return CachedFallbackDeploymentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackDeploymentScheduleQuery:
    """Selects fallback deployment schedules. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackDeploymentSchedule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackDeploymentSchedule]) -> list[FallbackDeploymentSchedule]:
        matched: list[FallbackDeploymentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_deployment_schedules(
    store: FallbackDeploymentScheduleStore,
    query: FallbackDeploymentScheduleQuery,
) -> list[FallbackDeploymentSchedule]:
    return query.apply(store.list())


class FallbackDeploymentScheduleAdjuster(Protocol):
    """One step of the fallback deployment schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackDeploymentSchedule, value: float) -> float: ...


@dataclass
class FallbackDeploymentScheduleSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: FallbackDeploymentSchedule, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class TieredFallbackDeploymentScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackDeploymentSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapFallbackDeploymentScheduleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackDeploymentSchedule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingFallbackDeploymentScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackDeploymentSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFallbackDeploymentScheduleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackDeploymentSchedule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackDeploymentScheduleEngine:
    """Runs the fallback deployment schedule steps in order and keeps a trace of each."""

    steps: list[FallbackDeploymentScheduleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackDeploymentSchedule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackDeploymentSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_deployment_schedule_engine(flags: Registry) -> FallbackDeploymentScheduleEngine:
    return FallbackDeploymentScheduleEngine(
        steps=[FallbackDeploymentScheduleSampleRateOffsetAdjuster(weight=1.22), TieredFallbackDeploymentScheduleAdjuster(bounds=[2240.0, 4374.0, 6831.0, 7861.0], rates=[0.95, 0.95, 1.06, 0.9]), CapFallbackDeploymentScheduleAdjuster(cap=20069.0), RoundingFallbackDeploymentScheduleAdjuster(step=0.5), FlaggedFallbackDeploymentScheduleAdjuster(flags=flags, flag="fallback-deployment-schedule-scheduled", percent=-2.6)],
        trace=[],
        floor=0.4,
        ceiling=18342.9,
    )


@dataclass
class FallbackDeploymentScheduleManager:
    """Moves fallback deployment schedules through their life cycle and keeps a journal of what it did."""

    store: FallbackDeploymentScheduleStore
    validator: FallbackDeploymentScheduleValidator
    clock: Clock
    journal: list[str]
    engine: FallbackDeploymentScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback deployment schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackDeploymentScheduleStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback deployment schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackDeploymentScheduleStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback deployment schedule {code} not found")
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


def new_fallback_deployment_schedule_manager(
    store: FallbackDeploymentScheduleStore,
    clock: Clock,
    flags: Registry,
) -> FallbackDeploymentScheduleManager:
    return FallbackDeploymentScheduleManager(
        store=store,
        validator=default_fallback_deployment_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_deployment_schedule_engine(flags),
    )


def fallback_deployment_schedule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5262.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5262.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_fallback_deployment_schedule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-deployment-schedule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def fallback_deployment_schedule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_fallback_deployment_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_rollback_manifests_for_schedule(items: list[LegacyRollbackManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_fallback_deployment_schedules_from_manifest(
    items: list[LegacyRollbackManifest],
) -> list[FallbackDeploymentSchedule]:
    out: list[FallbackDeploymentSchedule] = []
    for item in items:
        derived = new_fallback_deployment_schedule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_fallback_deployment_schedule(item: FallbackDeploymentSchedule) -> str:
    return normalize_legacy_rollback_adjustment_code(item.code)


def summarize_capped_training_run_agreements_for_schedule(
    items: list[CappedTrainingRunAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_fallback_deployment_schedules_from_agreement(
    items: list[CappedTrainingRunAgreement],
) -> list[FallbackDeploymentSchedule]:
    out: list[FallbackDeploymentSchedule] = []
    for item in items:
        derived = new_fallback_deployment_schedule(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def derive_fallback_deployment_schedule(item: FallbackDeploymentSchedule) -> str:
    return classify_fallback_training_run_schedule(item.effective_total())
