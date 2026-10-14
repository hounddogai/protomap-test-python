"""Regional parameter overrides: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class RegionalParameterOverrideStatus(StrEnum):
    """Where a regional parameter override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RegionalParameterOverride:
    """A regional parameter override. Its code is unique within a tenant."""

    code: str
    label: str
    revision: int
    weight: float
    maximum: float
    duration_minutes: int
    floor_value: float
    discount: float
    status: RegionalParameterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalParameterOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RegionalParameterOverrideStatus) -> bool:
        match self.status:
            case RegionalParameterOverrideStatus.DRAFT:
                match next_:
                    case RegionalParameterOverrideStatus.ACTIVE | RegionalParameterOverrideStatus.CLOSED:
                        return True
                return False
            case RegionalParameterOverrideStatus.PENDING:
                match next_:
                    case RegionalParameterOverrideStatus.ACTIVE:
                        return True
                return False
            case RegionalParameterOverrideStatus.ACTIVE:
                return next_ == RegionalParameterOverrideStatus.SUSPENDED or next_ == RegionalParameterOverrideStatus.CLOSED
            case RegionalParameterOverrideStatus.SUSPENDED:
                match next_:
                    case RegionalParameterOverrideStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalParameterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional parameter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(self.floor_value - float(self.revision), 2)

    def copy(self) -> RegionalParameterOverride:
        return RegionalParameterOverride(
            code=self.code,
            label=self.label,
            revision=self.revision,
            weight=self.weight,
            maximum=self.maximum,
            duration_minutes=self.duration_minutes,
            floor_value=self.floor_value,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_parameter_override(code: str, label: str) -> RegionalParameterOverride:
    """Starts a regional parameter override in status draft."""
    return RegionalParameterOverride(
        code=code,
        label=label,
        revision=0,
        weight=0.0,
        maximum=0.0,
        duration_minutes=0,
        floor_value=0.0,
        discount=0.0,
        status=RegionalParameterOverrideStatus.DRAFT,
    )


class RegionalParameterOverrideRule(Protocol):
    """A rule a regional parameter override must pass. Check returns its problems, or none."""

    def check(self, item: RegionalParameterOverride) -> list[str]: ...


@dataclass
class RegionalParameterOverrideRequiredLabelRule:
    message: str

    def check(self, item: RegionalParameterOverride) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalParameterOverrideWeightRangeRule:
    min: float
    max: float

    def check(self, item: RegionalParameterOverride) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class RegionalParameterOverrideCodeLengthRule:
    max_length: int

    def check(self, item: RegionalParameterOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalParameterOverrideDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalParameterOverride) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RegionalParameterOverrideValidator:
    """Runs every rule of a regional parameter override."""

    rules: list[RegionalParameterOverrideRule]

    def validate(self, item: RegionalParameterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalParameterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalParameterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_parameter_override_validator() -> RegionalParameterOverrideValidator:
    return RegionalParameterOverrideValidator(
        rules=[RegionalParameterOverrideRequiredLabelRule(message="regional parameter override needs a value"), RegionalParameterOverrideWeightRangeRule(min=0.8, max=2847.3), RegionalParameterOverrideCodeLengthRule(max_length=255), RegionalParameterOverrideDurationMinutesRangeRule(min=32, max=32)],
    )


class RegionalParameterOverrideStore(Protocol):
    """Keeps regional parameter overrides by code."""

    def find(self, code: str) -> RegionalParameterOverride | None: ...

    def save(self, item: RegionalParameterOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalParameterOverride]: ...


@dataclass
class MemoryRegionalParameterOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalParameterOverride]
    order: list[str]

    def find(self, code: str) -> RegionalParameterOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalParameterOverride) -> None:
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

    def list(self) -> list[RegionalParameterOverride]:
        out: list[RegionalParameterOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_parameter_override_store() -> RegionalParameterOverrideStore:
    return MemoryRegionalParameterOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalParameterOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalParameterOverrideStore
    entries: dict[str, RegionalParameterOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalParameterOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalParameterOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalParameterOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalParameterOverride]:
        return self.inner.list()


def new_cached_regional_parameter_override_store(
    inner: MemoryRegionalParameterOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalParameterOverrideStore:
    return CachedRegionalParameterOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalParameterOverrideQuery:
    """Selects regional parameter overrides. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalParameterOverride) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalParameterOverride]) -> list[RegionalParameterOverride]:
        matched: list[RegionalParameterOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_parameter_overrides(
    store: RegionalParameterOverrideStore,
    query: RegionalParameterOverrideQuery,
) -> list[RegionalParameterOverride]:
    return query.apply(store.list())


class RegionalParameterOverrideFactor(Protocol):
    """One step of the regional parameter override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalParameterOverride, value: float) -> float: ...


@dataclass
class CapRegionalParameterOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalParameterOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRegionalParameterOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalParameterOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalParameterOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalParameterOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelRegionalParameterOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: RegionalParameterOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalParameterOverrideEngine:
    """Runs the regional parameter override steps in order and keeps a trace of each."""

    steps: list[RegionalParameterOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalParameterOverride) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RegionalParameterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_parameter_override_engine() -> RegionalParameterOverrideEngine:
    return RegionalParameterOverrideEngine(
        steps=[CapRegionalParameterOverrideAdjuster(cap=40041.0), PercentRegionalParameterOverrideAdjuster(percent=-23.0), RoundingRegionalParameterOverrideAdjuster(step=0.25), LabelRegionalParameterOverrideAdjuster(factors={"central": 0.77})],
        trace=[],
        floor=5.0,
        ceiling=74124.4,
    )


@dataclass
class RegionalParameterOverrideCoordinator:
    """Moves regional parameter overrides through their life cycle and keeps a journal of what it did."""

    store: RegionalParameterOverrideStore
    validator: RegionalParameterOverrideValidator
    clock: Clock
    journal: list[str]
    engine: RegionalParameterOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter override {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalParameterOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalParameterOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional parameter override {code} not found")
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


def new_regional_parameter_override_coordinator(
    store: RegionalParameterOverrideStore,
    clock: Clock,
) -> RegionalParameterOverrideCoordinator:
    return RegionalParameterOverrideCoordinator(
        store=store,
        validator=default_regional_parameter_override_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_parameter_override_engine(),
    )


def regional_parameter_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def regional_parameter_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_parameter_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80564.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80564.0:
            break
        spent += amount
        accepted += 1
    return accepted
