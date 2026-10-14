"""Dead letter overrides: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DeadLetterOverrideStatus(StrEnum):
    """Where a dead letter override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DeadLetterOverride:
    """The record of a dead letter override and its current status."""

    code: str
    name: str
    dataset_id: str
    limit: int
    starts_at: int
    schema_version: int
    status: DeadLetterOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterOverrideStatus) -> bool:
        match self.status:
            case DeadLetterOverrideStatus.IDLE:
                return next_ == DeadLetterOverrideStatus.STOPPED
            case DeadLetterOverrideStatus.WARMING:
                return next_ == DeadLetterOverrideStatus.READY
            case DeadLetterOverrideStatus.READY:
                return next_ == DeadLetterOverrideStatus.STOPPED
            case DeadLetterOverrideStatus.DRAINING:
                return next_ == DeadLetterOverrideStatus.STOPPED
        return False

    def move_to(self, next_: DeadLetterOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'dead letter override'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.limit) - float(self.starts_at), 2)

    def copy(self) -> DeadLetterOverride:
        return DeadLetterOverride(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            limit=self.limit,
            starts_at=self.starts_at,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_dead_letter_override(code: str, name: str) -> DeadLetterOverride:
    """Starts a dead letter override in status idle."""
    return DeadLetterOverride(
        code=code,
        name=name,
        dataset_id="",
        limit=0,
        starts_at=0,
        schema_version=0,
        status=DeadLetterOverrideStatus.IDLE,
    )


class DeadLetterOverrideRule(Protocol):
    """A rule a dead letter override must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterOverride) -> list[str]: ...


@dataclass
class DeadLetterOverrideRequiredNameRule:
    message: str

    def check(self, item: DeadLetterOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterOverrideLimitRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterOverride) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeadLetterOverrideRequiredDatasetIdRule:
    message: str

    def check(self, item: DeadLetterOverride) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeadLetterOverrideNameLengthRule:
    max_length: int

    def check(self, item: DeadLetterOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterOverrideSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DeadLetterOverride) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterOverrideValidator:
    """Runs every rule of a dead letter override."""

    rules: list[DeadLetterOverrideRule]

    def validate(self, item: DeadLetterOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_override_validator() -> DeadLetterOverrideValidator:
    return DeadLetterOverrideValidator(
        rules=[DeadLetterOverrideRequiredNameRule(message="dead letter override needs an entry"), DeadLetterOverrideLimitRangeRule(min=120, max=1000), DeadLetterOverrideRequiredDatasetIdRule(message="dead letter override needs a value"), DeadLetterOverrideNameLengthRule(max_length=86400), DeadLetterOverrideSchemaVersionRangeRule(min=1000, max=3600)],
    )


class DeadLetterOverrideStore(Protocol):
    """Keeps dead letter overrides by code."""

    def find(self, code: str) -> DeadLetterOverride | None: ...

    def save(self, item: DeadLetterOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterOverride]: ...


@dataclass
class MemoryDeadLetterOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterOverride]
    order: list[str]

    def find(self, code: str) -> DeadLetterOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterOverride) -> None:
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

    def list(self) -> list[DeadLetterOverride]:
        out: list[DeadLetterOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_override_store() -> DeadLetterOverrideStore:
    return MemoryDeadLetterOverrideStore(items={}, order=[])


@dataclass
class CachedDeadLetterOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterOverrideStore
    entries: dict[str, DeadLetterOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterOverride]:
        return self.inner.list()


def new_cached_dead_letter_override_store(
    inner: MemoryDeadLetterOverrideStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterOverrideStore:
    return CachedDeadLetterOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeadLetterOverrideQuery:
    """Selects dead letter overrides. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterOverride]) -> list[DeadLetterOverride]:
        matched: list[DeadLetterOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_overrides(
    store: DeadLetterOverrideStore,
    query: DeadLetterOverrideQuery,
) -> list[DeadLetterOverride]:
    return query.apply(store.list())


class DeadLetterOverrideFactor(Protocol):
    """One step of the dead letter override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterOverride, value: float) -> float: ...


@dataclass
class MinimumDeadLetterOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeadLetterOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDeadLetterOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeadLetterOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDeadLetterOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterOverrideEngine:
    """Runs the dead letter override steps in order and keeps a trace of each."""

    steps: list[DeadLetterOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterOverride) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DeadLetterOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_override_engine(flags: Registry) -> DeadLetterOverrideEngine:
    return DeadLetterOverrideEngine(
        steps=[MinimumDeadLetterOverrideAdjuster(minimum=25.6), FlaggedDeadLetterOverrideAdjuster(flags=flags, flag="dead-letter-override-adaptive", percent=-5.8), TieredDeadLetterOverrideAdjuster(bounds=[532.0, 1779.0, 5322.0, 6310.0], rates=[1.14, 1.1, 0.85, 0.98]), RoundingDeadLetterOverrideAdjuster(step=5.0)],
        trace=[],
        floor=4.7,
        ceiling=67513.0,
    )


@dataclass
class DeadLetterOverrideView:
    """How screens and exports show a dead letter override."""

    code: str
    name_text: str
    dataset_id: str
    limit: str
    starts_at: str
    schema_version: str
    status_label: str


def to_dead_letter_override_view(item: DeadLetterOverride) -> DeadLetterOverrideView:
    return DeadLetterOverrideView(
        code=item.code,
        name_text=truncate(item.name, 120),
        dataset_id=item.dataset_id,
        limit=str(item.limit),
        starts_at=str(item.starts_at),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_dead_letter_override_views(items: list[DeadLetterOverride]) -> list[DeadLetterOverrideView]:
    views: list[DeadLetterOverrideView] = []
    for item in items:
        views.append(to_dead_letter_override_view(item))
    return views


def sum_dead_letter_override_view(view: DeadLetterOverrideView) -> float:
    parsed_limit = int(view.limit)
    parsed_starts_at = int(view.starts_at)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_limit) + float(parsed_starts_at) + float(parsed_schema_version)


@dataclass
class DeadLetterOverrideWorkflow:
    """Moves dead letter overrides through their life cycle and keeps a journal of what it did."""

    store: DeadLetterOverrideStore
    validator: DeadLetterOverrideValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter override {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterOverrideStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterOverrideStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_dead_letter_override_workflow(
    store: DeadLetterOverrideStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterOverrideWorkflow:
    return DeadLetterOverrideWorkflow(
        store=store,
        validator=default_dead_letter_override_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_override_engine(flags),
    )


def dead_letter_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6337.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6337.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_dead_letter_override_code(code: str) -> str:
    """Puts a dead letter override code in its canonical DLO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLO-"):
        return clean
    return f"DLO-{clean.replace(' ', '-')}"


def classify_dead_letter_override(score: float) -> str:
    """Names the band a dead letter override score falls in."""
    if score < 71.1:
        return "medium"
    if score < 77.2:
        return "watch"
    if score < 80.2:
        return "low"
    return "high"
