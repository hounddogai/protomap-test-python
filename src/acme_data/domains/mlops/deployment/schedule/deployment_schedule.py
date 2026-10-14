"""Deployment schedules: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentScheduleStatus(StrEnum):
    """Where a deployment schedule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeploymentSchedule:
    """A deployment schedule. Its code is unique within a tenant."""

    code: str
    name: str
    version: int
    ratio: float
    country: str
    amount: float
    checksum: str
    job_id: str
    description: str
    status: DeploymentScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentScheduleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeploymentScheduleStatus) -> bool:
        match self.status:
            case DeploymentScheduleStatus.OPEN:
                return next_ == DeploymentScheduleStatus.IN_REVIEW
            case DeploymentScheduleStatus.IN_REVIEW:
                match next_:
                    case DeploymentScheduleStatus.REOPENED | DeploymentScheduleStatus.ARCHIVED:
                        return True
                return False
            case DeploymentScheduleStatus.RESOLVED:
                match next_:
                    case DeploymentScheduleStatus.REOPENED | DeploymentScheduleStatus.ARCHIVED:
                        return True
                return False
            case DeploymentScheduleStatus.REOPENED:
                match next_:
                    case DeploymentScheduleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_volume(self) -> float:
        return round(self.ratio * self.amount, 2)

    def copy(self) -> DeploymentSchedule:
        return DeploymentSchedule(
            code=self.code,
            name=self.name,
            version=self.version,
            ratio=self.ratio,
            country=self.country,
            amount=self.amount,
            checksum=self.checksum,
            job_id=self.job_id,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_deployment_schedule(code: str, name: str) -> DeploymentSchedule:
    """Starts a deployment schedule in status open."""
    return DeploymentSchedule(
        code=code,
        name=name,
        version=0,
        ratio=0.0,
        country="",
        amount=0.0,
        checksum="",
        job_id="",
        description="",
        status=DeploymentScheduleStatus.OPEN,
    )


class DeploymentScheduleRule(Protocol):
    """A rule a deployment schedule must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentSchedule) -> list[str]: ...


@dataclass
class DeploymentScheduleRequiredCodeRule:
    message: str

    def check(self, item: DeploymentSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentScheduleRequiredNameRule:
    message: str

    def check(self, item: DeploymentSchedule) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentScheduleAmountRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentSchedule) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentScheduleValidator:
    """Runs every rule of a deployment schedule."""

    rules: list[DeploymentScheduleRule]

    def validate(self, item: DeploymentSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_schedule_validator() -> DeploymentScheduleValidator:
    return DeploymentScheduleValidator(
        rules=[DeploymentScheduleRequiredCodeRule(message="deployment schedule needs an entry"), DeploymentScheduleRequiredNameRule(message="deployment schedule needs a value"), DeploymentScheduleAmountRangeRule(min=3.9, max=2986.6)],
    )


class DeploymentScheduleStore(Protocol):
    """Keeps deployment schedules by code."""

    def find(self, code: str) -> DeploymentSchedule | None: ...

    def save(self, item: DeploymentSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentSchedule]: ...


@dataclass
class MemoryDeploymentScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentSchedule]
    order: list[str]

    def find(self, code: str) -> DeploymentSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentSchedule) -> None:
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

    def list(self) -> list[DeploymentSchedule]:
        out: list[DeploymentSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_schedule_store() -> DeploymentScheduleStore:
    return MemoryDeploymentScheduleStore(items={}, order=[])


@dataclass
class CachedDeploymentScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentScheduleStore
    entries: dict[str, DeploymentSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentSchedule]:
        return self.inner.list()


def new_cached_deployment_schedule_store(
    inner: MemoryDeploymentScheduleStore,
    ttl: int,
    clock: Clock,
) -> DeploymentScheduleStore:
    return CachedDeploymentScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentScheduleQuery:
    """Selects deployment schedules. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentSchedule) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentSchedule]) -> list[DeploymentSchedule]:
        matched: list[DeploymentSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_schedules(
    store: DeploymentScheduleStore,
    query: DeploymentScheduleQuery,
) -> list[DeploymentSchedule]:
    return query.apply(store.list())


class DeploymentScheduleModifier(Protocol):
    """One step of the deployment schedule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentSchedule, value: float) -> float: ...


@dataclass
class TieredDeploymentScheduleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentSchedule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentDeploymentScheduleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentSchedule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentScheduleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentSchedule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentScheduleAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: DeploymentSchedule, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class MinimumDeploymentScheduleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentSchedule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentScheduleEngine:
    """Runs the deployment schedule steps in order and keeps a trace of each."""

    steps: list[DeploymentScheduleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentSchedule) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[DeploymentSchedule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_schedule_engine() -> DeploymentScheduleEngine:
    return DeploymentScheduleEngine(
        steps=[TieredDeploymentScheduleAdjuster(bounds=[6208.0, 7184.0], rates=[1.05, 1.04]), PercentDeploymentScheduleAdjuster(percent=10.8), RoundingDeploymentScheduleAdjuster(step=5.0), DeploymentScheduleAmountOffsetAdjuster(weight=0.62), MinimumDeploymentScheduleAdjuster(minimum=0.5)],
        trace=[],
        floor=3.4,
        ceiling=44424.0,
    )


@dataclass
class DeploymentScheduleCoordinator:
    """Moves deployment schedules through their life cycle and keeps a journal of what it did."""

    store: DeploymentScheduleStore
    validator: DeploymentScheduleValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentScheduleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentScheduleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentScheduleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment schedule {code} not found")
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


def new_deployment_schedule_coordinator(
    store: DeploymentScheduleStore,
    clock: Clock,
) -> DeploymentScheduleCoordinator:
    return DeploymentScheduleCoordinator(
        store=store,
        validator=default_deployment_schedule_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_schedule_engine(),
    )


def merge_deployment_schedule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_deployment_schedule(score: float) -> str:
    """Names the band a deployment schedule score falls in."""
    if score < 1.7:
        return "ok"
    if score < 27.9:
        return "medium"
    if score < 62.1:
        return "high"
    return "watch"


def deployment_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.86
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
