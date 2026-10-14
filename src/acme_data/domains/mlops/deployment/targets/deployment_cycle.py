"""Deployment cycles: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeploymentCycleStatus(StrEnum):
    """Where a deployment cycle is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DeploymentCycle:
    """A deployment cycle as the deployment team keeps it."""

    code: str
    name: str
    limit: int
    source: str
    owner_team: str
    retries: int
    category: str
    capacity: int
    margin: float
    region: str
    window_days: int
    status: DeploymentCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentCycleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentCycleStatus) -> bool:
        match self.status:
            case DeploymentCycleStatus.CREATED:
                return next_ == DeploymentCycleStatus.VALIDATED
            case DeploymentCycleStatus.VALIDATED:
                match next_:
                    case DeploymentCycleStatus.RETIRED:
                        return True
                return False
            case DeploymentCycleStatus.PUBLISHED:
                match next_:
                    case DeploymentCycleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'deployment cycle'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.window_days) - self.margin, 2)

    def copy(self) -> DeploymentCycle:
        return DeploymentCycle(
            code=self.code,
            name=self.name,
            limit=self.limit,
            source=self.source,
            owner_team=self.owner_team,
            retries=self.retries,
            category=self.category,
            capacity=self.capacity,
            margin=self.margin,
            region=self.region,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_deployment_cycle(code: str, name: str) -> DeploymentCycle:
    """Starts a deployment cycle in status created."""
    return DeploymentCycle(
        code=code,
        name=name,
        limit=0,
        source="",
        owner_team="",
        retries=0,
        category="",
        capacity=0,
        margin=0.0,
        region="",
        window_days=0,
        status=DeploymentCycleStatus.CREATED,
    )


class DeploymentCycleRule(Protocol):
    """A rule a deployment cycle must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentCycle) -> list[str]: ...


@dataclass
class DeploymentCycleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentCycle) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class DeploymentCycleRequiredNameRule:
    message: str

    def check(self, item: DeploymentCycle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentCycleSourceLengthRule:
    max_length: int

    def check(self, item: DeploymentCycle) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentCycleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DeploymentCycle) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentCycleValidator:
    """Runs every rule of a deployment cycle."""

    rules: list[DeploymentCycleRule]

    def validate(self, item: DeploymentCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_cycle_validator() -> DeploymentCycleValidator:
    return DeploymentCycleValidator(
        rules=[DeploymentCycleRetriesRangeRule(min=32, max=80), DeploymentCycleRequiredNameRule(message="deployment cycle needs this field"), DeploymentCycleSourceLengthRule(max_length=255), DeploymentCycleOwnerTeamLengthRule(max_length=80)],
    )


class DeploymentCycleStore(Protocol):
    """Keeps deployment cycles by code."""

    def find(self, code: str) -> DeploymentCycle | None: ...

    def save(self, item: DeploymentCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentCycle]: ...


@dataclass
class MemoryDeploymentCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentCycle]
    order: list[str]

    def find(self, code: str) -> DeploymentCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentCycle) -> None:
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

    def list(self) -> list[DeploymentCycle]:
        out: list[DeploymentCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_cycle_store() -> DeploymentCycleStore:
    return MemoryDeploymentCycleStore(items={}, order=[])


@dataclass
class CachedDeploymentCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentCycleStore
    entries: dict[str, DeploymentCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentCycle]:
        return self.inner.list()


def new_cached_deployment_cycle_store(
    inner: MemoryDeploymentCycleStore,
    ttl: int,
    clock: Clock,
) -> DeploymentCycleStore:
    return CachedDeploymentCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentCycleQuery:
    """Selects deployment cycles. Empty fields match all."""

    source: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentCycle) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentCycle]) -> list[DeploymentCycle]:
        matched: list[DeploymentCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_cycles(store: DeploymentCycleStore, query: DeploymentCycleQuery) -> list[DeploymentCycle]:
    return query.apply(store.list())


class DeploymentCycleStep(Protocol):
    """One step of the deployment cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentCycle, value: float) -> float: ...


@dataclass
class CapDeploymentCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeploymentCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentCycleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: DeploymentCycle, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class PercentDeploymentCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentCycleEngine:
    """Runs the deployment cycle steps in order and keeps a trace of each."""

    steps: list[DeploymentCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentCycle) -> float:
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

    def evaluate_all(self, items: list[DeploymentCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_cycle_engine() -> DeploymentCycleEngine:
    return DeploymentCycleEngine(
        steps=[CapDeploymentCycleAdjuster(cap=39738.0), RoundingDeploymentCycleAdjuster(step=0.25), DeploymentCycleRetriesOffsetAdjuster(weight=0.79), PercentDeploymentCycleAdjuster(percent=16.2)],
        trace=[],
        floor=0.4,
        ceiling=60735.2,
    )


@dataclass
class DeploymentCycleService:
    """Moves deployment cycles through their life cycle and keeps a journal of what it did."""

    store: DeploymentCycleStore
    validator: DeploymentCycleValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentCycleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentCycleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment cycle {code} not found")
        result = self.engine.evaluate(item)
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


def new_deployment_cycle_service(store: DeploymentCycleStore, clock: Clock) -> DeploymentCycleService:
    return DeploymentCycleService(
        store=store,
        validator=default_deployment_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_cycle_engine(),
    )


def deployment_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_cycle_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def deployment_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33847.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33847.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
