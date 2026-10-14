"""Schema thresholds: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class SchemaThresholdStatus(StrEnum):
    """Where a schema threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SchemaThreshold:
    """The record of a schema threshold and its current status."""

    code: str
    name: str
    sample_rate: float
    pinned: bool
    summary: str
    ends_at: int
    channel: str
    batch_size: int
    ceiling: float
    status: SchemaThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SchemaThresholdStatus) -> bool:
        match self.status:
            case SchemaThresholdStatus.DRAFT:
                match next_:
                    case SchemaThresholdStatus.ACTIVE:
                        return True
                return False
            case SchemaThresholdStatus.PENDING:
                return next_ == SchemaThresholdStatus.ACTIVE or next_ == SchemaThresholdStatus.CLOSED
            case SchemaThresholdStatus.ACTIVE:
                return next_ == SchemaThresholdStatus.SUSPENDED
            case SchemaThresholdStatus.SUSPENDED:
                return next_ == SchemaThresholdStatus.CLOSED
        return False

    def move_to(self, next_: SchemaThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'schema threshold'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.batch_size) - float(self.ends_at), 2)

    def copy(self) -> SchemaThreshold:
        return SchemaThreshold(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            pinned=self.pinned,
            summary=self.summary,
            ends_at=self.ends_at,
            channel=self.channel,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_schema_threshold(code: str, name: str) -> SchemaThreshold:
    """Starts a schema threshold in status draft."""
    return SchemaThreshold(
        code=code,
        name=name,
        sample_rate=0.0,
        pinned=False,
        summary="",
        ends_at=0,
        channel="",
        batch_size=0,
        ceiling=0.0,
        status=SchemaThresholdStatus.DRAFT,
    )


class SchemaThresholdRule(Protocol):
    """A rule a schema threshold must pass. Check returns its problems, or none."""

    def check(self, item: SchemaThreshold) -> list[str]: ...


@dataclass
class SchemaThresholdAllowedChannelRule:
    allowed: list[str]

    def check(self, item: SchemaThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is out of range"]
        return []


@dataclass
class SchemaThresholdRequiredSummaryRule:
    message: str

    def check(self, item: SchemaThreshold) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaThresholdCeilingRangeRule:
    min: float
    max: float

    def check(self, item: SchemaThreshold) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class SchemaThresholdCodeLengthRule:
    max_length: int

    def check(self, item: SchemaThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaThresholdRequiredNameRule:
    message: str

    def check(self, item: SchemaThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaThresholdNameLengthRule:
    max_length: int

    def check(self, item: SchemaThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaThresholdValidator:
    """Runs every rule of a schema threshold."""

    rules: list[SchemaThresholdRule]

    def validate(self, item: SchemaThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_threshold_validator() -> SchemaThresholdValidator:
    return SchemaThresholdValidator(
        rules=[SchemaThresholdAllowedChannelRule(allowed=[]), SchemaThresholdRequiredSummaryRule(message="schema threshold needs an entry"), SchemaThresholdCeilingRangeRule(min=0.5, max=1173.3), SchemaThresholdCodeLengthRule(max_length=80), SchemaThresholdRequiredNameRule(message="schema threshold needs a value"), SchemaThresholdNameLengthRule(max_length=3600)],
    )


class SchemaThresholdStore(Protocol):
    """Keeps schema thresholds by code."""

    def find(self, code: str) -> SchemaThreshold | None: ...

    def save(self, item: SchemaThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaThreshold]: ...


@dataclass
class MemorySchemaThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaThreshold]
    order: list[str]

    def find(self, code: str) -> SchemaThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaThreshold) -> None:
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

    def list(self) -> list[SchemaThreshold]:
        out: list[SchemaThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_threshold_store() -> SchemaThresholdStore:
    return MemorySchemaThresholdStore(items={}, order=[])


@dataclass
class CachedSchemaThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaThresholdStore
    entries: dict[str, SchemaThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaThreshold]:
        return self.inner.list()


def new_cached_schema_threshold_store(
    inner: MemorySchemaThresholdStore,
    ttl: int,
    clock: Clock,
) -> SchemaThresholdStore:
    return CachedSchemaThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaThresholdQuery:
    """Selects schema thresholds. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaThreshold) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaThreshold]) -> list[SchemaThreshold]:
        matched: list[SchemaThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_thresholds(store: SchemaThresholdStore, query: SchemaThresholdQuery) -> list[SchemaThreshold]:
    return query.apply(store.list())


class SchemaThresholdAdjuster(Protocol):
    """One step of the schema threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SchemaThreshold, value: float) -> float: ...


@dataclass
class SchemaThresholdEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: SchemaThreshold, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedSchemaThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SchemaThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSchemaThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SchemaThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredSchemaThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SchemaThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SchemaThresholdEngine:
    """Runs the schema threshold steps in order and keeps a trace of each."""

    steps: list[SchemaThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SchemaThreshold) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SchemaThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_schema_threshold_engine(flags: Registry) -> SchemaThresholdEngine:
    return SchemaThresholdEngine(
        steps=[SchemaThresholdEndsAtOffsetAdjuster(weight=0.45), FlaggedSchemaThresholdAdjuster(flags=flags, flag="schema-threshold-rolling", percent=-9.6), MinimumSchemaThresholdAdjuster(minimum=49.1), TieredSchemaThresholdAdjuster(bounds=[5318.0, 7787.0], rates=[1.11, 1.05])],
        trace=[],
        floor=0.1,
        ceiling=64877.4,
    )


@dataclass
class SchemaThresholdView:
    """How screens and exports show a schema threshold."""

    code_text: str
    name_text: str
    sample_rate: str
    pinned_text: str
    summary_text: str
    ends_at: str
    channel: str
    batch_size: str
    ceiling_text: str
    status_label: str


def to_schema_threshold_view(item: SchemaThreshold) -> SchemaThresholdView:
    return SchemaThresholdView(
        code_text=item.code,
        name_text=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        pinned_text=f"{item.pinned}",
        summary_text=item.summary,
        ends_at=str(item.ends_at),
        channel=item.channel,
        batch_size=str(item.batch_size),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_schema_threshold_views(items: list[SchemaThreshold]) -> list[SchemaThresholdView]:
    views: list[SchemaThresholdView] = []
    for item in items:
        views.append(to_schema_threshold_view(item))
    return views


def sum_schema_threshold_view(view: SchemaThresholdView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_ends_at = int(view.ends_at)
    parsed_batch_size = int(view.batch_size)
    return parsed_sample_rate + float(parsed_ends_at) + float(parsed_batch_size)


@dataclass
class SchemaThresholdService:
    """Moves schema thresholds through their life cycle and keeps a journal of what it did."""

    store: SchemaThresholdStore
    validator: SchemaThresholdValidator
    clock: Clock
    journal: list[str]
    engine: SchemaThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema threshold {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_schema_threshold_service(
    store: SchemaThresholdStore,
    clock: Clock,
    flags: Registry,
) -> SchemaThresholdService:
    return SchemaThresholdService(
        store=store,
        validator=default_schema_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_schema_threshold_engine(flags),
    )


def normalize_schema_threshold_code(code: str) -> str:
    """Puts a schema threshold code in its canonical ST- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ST-"):
        return clean
    return f"ST-{clean.replace(' ', '-')}"


def schema_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84388.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84388.0:
            break
        spent += amount
        accepted += 1
    return accepted
