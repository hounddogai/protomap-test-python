"""Incident exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class IncidentExceptionStatus(StrEnum):
    """Where a incident exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class IncidentException:
    """A incident exception. Its code is unique within a tenant."""

    code: str
    title: str
    approved: bool
    accuracy: float
    cost: float
    watermark: int
    owner_team: str
    archived: bool
    dataset_id: str
    status: IncidentExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: IncidentExceptionStatus) -> bool:
        match self.status:
            case IncidentExceptionStatus.PROPOSED:
                return next_ == IncidentExceptionStatus.REJECTED
            case IncidentExceptionStatus.APPROVED:
                return next_ == IncidentExceptionStatus.WITHDRAWN
            case IncidentExceptionStatus.REJECTED:
                return next_ == IncidentExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: IncidentExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_volume(self) -> float:
        return round(self.accuracy + float(self.watermark), 2)

    def copy(self) -> IncidentException:
        return IncidentException(
            code=self.code,
            title=self.title,
            approved=self.approved,
            accuracy=self.accuracy,
            cost=self.cost,
            watermark=self.watermark,
            owner_team=self.owner_team,
            archived=self.archived,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_incident_exception(code: str, title: str) -> IncidentException:
    """Starts a incident exception in status proposed."""
    return IncidentException(
        code=code,
        title=title,
        approved=False,
        accuracy=0.0,
        cost=0.0,
        watermark=0,
        owner_team="",
        archived=False,
        dataset_id="",
        status=IncidentExceptionStatus.PROPOSED,
    )


class IncidentExceptionRule(Protocol):
    """A rule a incident exception must pass. Check returns its problems, or none."""

    def check(self, item: IncidentException) -> list[str]: ...


@dataclass
class IncidentExceptionRequiredDatasetIdRule:
    message: str

    def check(self, item: IncidentException) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentExceptionCodePrefixRule:
    prefix: str

    def check(self, item: IncidentException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentExceptionWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: IncidentException) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentExceptionAllowedTitleRule:
    allowed: list[str]

    def check(self, item: IncidentException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is not allowed"]
        return []


@dataclass
class IncidentExceptionValidator:
    """Runs every rule of a incident exception."""

    rules: list[IncidentExceptionRule]

    def validate(self, item: IncidentException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_exception_validator() -> IncidentExceptionValidator:
    return IncidentExceptionValidator(
        rules=[IncidentExceptionRequiredDatasetIdRule(message="incident exception needs this field"), IncidentExceptionCodePrefixRule(prefix="X"), IncidentExceptionWatermarkRangeRule(min=64, max=1000), IncidentExceptionAllowedTitleRule(allowed=["scheduled"])],
    )


class IncidentExceptionStore(Protocol):
    """Keeps incident exceptions by code."""

    def find(self, code: str) -> IncidentException | None: ...

    def save(self, item: IncidentException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentException]: ...


@dataclass
class MemoryIncidentExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentException]
    order: list[str]

    def find(self, code: str) -> IncidentException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentException) -> None:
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

    def list(self) -> list[IncidentException]:
        out: list[IncidentException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_exception_store() -> IncidentExceptionStore:
    return MemoryIncidentExceptionStore(items={}, order=[])


@dataclass
class CachedIncidentExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentExceptionStore
    entries: dict[str, IncidentException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentException]:
        return self.inner.list()


def new_cached_incident_exception_store(
    inner: MemoryIncidentExceptionStore,
    ttl: int,
    clock: Clock,
) -> IncidentExceptionStore:
    return CachedIncidentExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentExceptionQuery:
    """Selects incident exceptions. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentException) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentException]) -> list[IncidentException]:
        matched: list[IncidentException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_exceptions(
    store: IncidentExceptionStore,
    query: IncidentExceptionQuery,
) -> list[IncidentException]:
    return query.apply(store.list())


class IncidentExceptionStep(Protocol):
    """One step of the incident exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentException, value: float) -> float: ...


@dataclass
class OwnerTeamIncidentExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: IncidentException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredIncidentExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingIncidentExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentIncidentExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentExceptionEngine:
    """Runs the incident exception steps in order and keeps a trace of each."""

    steps: list[IncidentExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IncidentException) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_incident_exception_engine() -> IncidentExceptionEngine:
    return IncidentExceptionEngine(
        steps=[OwnerTeamIncidentExceptionAdjuster(factors={"east": 1.11, "west": 1.15, "south": 1.17}), TieredIncidentExceptionAdjuster(bounds=[3063.0, 7962.0], rates=[1.12, 0.92]), RoundingIncidentExceptionAdjuster(step=1.0), PercentIncidentExceptionAdjuster(percent=-2.0)],
        trace=[],
        floor=1.3,
        ceiling=93572.7,
    )


@dataclass
class IncidentExceptionCoordinator:
    """Moves incident exceptions through their life cycle and keeps a journal of what it did."""

    store: IncidentExceptionStore
    validator: IncidentExceptionValidator
    clock: Clock
    journal: list[str]
    engine: IncidentExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident exception {code} not found")
        result = self.engine.compute(item)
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


def new_incident_exception_coordinator(store: IncidentExceptionStore, clock: Clock) -> IncidentExceptionCoordinator:
    return IncidentExceptionCoordinator(
        store=store,
        validator=default_incident_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_exception_engine(),
    )


def incident_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def normalize_incident_exception_code(code: str) -> str:
    """Puts a incident exception code in its canonical IE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IE-"):
        return clean
    return f"IE-{clean.replace(' ', '-')}"


def merge_incident_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def incident_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
