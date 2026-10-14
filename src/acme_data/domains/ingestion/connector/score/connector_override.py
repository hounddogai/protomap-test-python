"""Connector overrides: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ConnectorOverrideStatus(StrEnum):
    """Where a connector override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConnectorOverride:
    """One connector override, with what the planners need to act on it."""

    code: str
    title: str
    description: str
    region: str
    country: str
    duration_minutes: int
    status: ConnectorOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConnectorOverrideStatus) -> bool:
        match self.status:
            case ConnectorOverrideStatus.DRAFT:
                match next_:
                    case ConnectorOverrideStatus.PENDING:
                        return True
                return False
            case ConnectorOverrideStatus.PENDING:
                return next_ == ConnectorOverrideStatus.ACTIVE
            case ConnectorOverrideStatus.ACTIVE:
                match next_:
                    case ConnectorOverrideStatus.SUSPENDED | ConnectorOverrideStatus.CLOSED:
                        return True
                return False
            case ConnectorOverrideStatus.SUSPENDED:
                return next_ == ConnectorOverrideStatus.CLOSED
        return False

    def move_to(self, next_: ConnectorOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> ConnectorOverride:
        return ConnectorOverride(
            code=self.code,
            title=self.title,
            description=self.description,
            region=self.region,
            country=self.country,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_connector_override(code: str, title: str) -> ConnectorOverride:
    """Starts a connector override in status draft."""
    return ConnectorOverride(
        code=code,
        title=title,
        description="",
        region="",
        country="",
        duration_minutes=0,
        status=ConnectorOverrideStatus.DRAFT,
    )


class ConnectorOverrideRule(Protocol):
    """A rule a connector override must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorOverride) -> list[str]: ...


@dataclass
class ConnectorOverrideRequiredCodeRule:
    message: str

    def check(self, item: ConnectorOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorOverrideRequiredDescriptionRule:
    message: str

    def check(self, item: ConnectorOverride) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorOverrideRequiredRegionRule:
    message: str

    def check(self, item: ConnectorOverride) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ConnectorOverrideRegionLengthRule:
    max_length: int

    def check(self, item: ConnectorOverride) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorOverrideTitleLengthRule:
    max_length: int

    def check(self, item: ConnectorOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorOverrideValidator:
    """Runs every rule of a connector override."""

    rules: list[ConnectorOverrideRule]

    def validate(self, item: ConnectorOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_override_validator() -> ConnectorOverrideValidator:
    return ConnectorOverrideValidator(
        rules=[ConnectorOverrideRequiredCodeRule(message="connector override needs an entry"), ConnectorOverrideRequiredDescriptionRule(message="connector override needs a value"), ConnectorOverrideRequiredRegionRule(message="connector override needs a value"), ConnectorOverrideRegionLengthRule(max_length=16), ConnectorOverrideTitleLengthRule(max_length=1000)],
    )


class ConnectorOverrideStore(Protocol):
    """Keeps connector overrides by code."""

    def find(self, code: str) -> ConnectorOverride | None: ...

    def save(self, item: ConnectorOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorOverride]: ...


@dataclass
class MemoryConnectorOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorOverride]
    order: list[str]

    def find(self, code: str) -> ConnectorOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorOverride) -> None:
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

    def list(self) -> list[ConnectorOverride]:
        out: list[ConnectorOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_override_store() -> ConnectorOverrideStore:
    return MemoryConnectorOverrideStore(items={}, order=[])


@dataclass
class CachedConnectorOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorOverrideStore
    entries: dict[str, ConnectorOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorOverride]:
        return self.inner.list()


def new_cached_connector_override_store(
    inner: MemoryConnectorOverrideStore,
    ttl: int,
    clock: Clock,
) -> ConnectorOverrideStore:
    return CachedConnectorOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorOverrideQuery:
    """Selects connector overrides. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorOverride) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorOverride]) -> list[ConnectorOverride]:
        matched: list[ConnectorOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_overrides(
    store: ConnectorOverrideStore,
    query: ConnectorOverrideQuery,
) -> list[ConnectorOverride]:
    return query.apply(store.list())


class ConnectorOverrideStep(Protocol):
    """One step of the connector override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConnectorOverride, value: float) -> float: ...


@dataclass
class RoundingConnectorOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConnectorOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionConnectorOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ConnectorOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentConnectorOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ConnectorOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConnectorOverrideEngine:
    """Runs the connector override steps in order and keeps a trace of each."""

    steps: list[ConnectorOverrideStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ConnectorOverride) -> float:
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

    def evaluate_all(self, items: list[ConnectorOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_connector_override_engine() -> ConnectorOverrideEngine:
    return ConnectorOverrideEngine(
        steps=[RoundingConnectorOverrideAdjuster(step=0.05), RegionConnectorOverrideAdjuster(factors={"south": 1.0, "online": 1.04, "east": 0.8}), PercentConnectorOverrideAdjuster(percent=-15.0)],
        trace=[],
        floor=4.4,
        ceiling=11379.0,
    )


@dataclass
class ConnectorOverrideView:
    """How screens and exports show a connector override."""

    code: str
    title: str
    description: str
    region_text: str
    country_text: str
    duration_minutes: str
    status_label: str


def to_connector_override_view(item: ConnectorOverride) -> ConnectorOverrideView:
    return ConnectorOverrideView(
        code=item.code,
        title=item.title,
        description=truncate(item.description, 40),
        region_text=item.region,
        country_text=item.country,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_connector_override_views(items: list[ConnectorOverride]) -> list[ConnectorOverrideView]:
    views: list[ConnectorOverrideView] = []
    for item in items:
        views.append(to_connector_override_view(item))
    return views


def sum_connector_override_view(view: ConnectorOverrideView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class ConnectorOverrideManager:
    """Moves connector overrides through their life cycle and keeps a journal of what it did."""

    store: ConnectorOverrideStore
    validator: ConnectorOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ConnectorOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector override {code} not found")
        result = self.engine.run(item)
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


def new_connector_override_manager(store: ConnectorOverrideStore, clock: Clock) -> ConnectorOverrideManager:
    return ConnectorOverrideManager(
        store=store,
        validator=default_connector_override_validator(),
        clock=clock,
        journal=[],
        engine=default_connector_override_engine(),
    )


def connector_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_connector_override_code(code: str) -> str:
    """Puts a connector override code in its canonical CO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CO-"):
        return clean
    return f"CO-{clean.replace(' ', '-')}"


def classify_connector_override(score: float) -> str:
    """Names the band a connector override score falls in."""
    if score < 25.1:
        return "critical"
    if score < 86.5:
        return "ok"
    return "low"


def connector_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89406.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89406.0:
            break
        spent += amount
        accepted += 1
    return accepted
