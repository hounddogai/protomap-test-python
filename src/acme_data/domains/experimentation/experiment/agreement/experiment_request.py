"""Experiment requests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ExperimentRequestStatus(StrEnum):
    """Where a experiment request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExperimentRequest:
    """A experiment request as the experiment team keeps it."""

    code: str
    name: str
    amount: float
    priority: int
    phone: str
    column: str
    owner_id: str
    minimum: float
    segment: str
    floor_value: float
    expires_at: int
    status: ExperimentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExperimentRequestStatus) -> bool:
        match self.status:
            case ExperimentRequestStatus.NEW:
                return next_ == ExperimentRequestStatus.QUEUED or next_ == ExperimentRequestStatus.FAILED
            case ExperimentRequestStatus.QUEUED:
                match next_:
                    case ExperimentRequestStatus.RUNNING | ExperimentRequestStatus.DONE:
                        return True
                return False
            case ExperimentRequestStatus.RUNNING:
                match next_:
                    case ExperimentRequestStatus.FAILED:
                        return True
                return False
            case ExperimentRequestStatus.DONE:
                match next_:
                    case ExperimentRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'experiment request'} {self.code}"

    def net_volume(self) -> float:
        return round(self.amount + float(self.expires_at), 2)

    def copy(self) -> ExperimentRequest:
        return ExperimentRequest(
            code=self.code,
            name=self.name,
            amount=self.amount,
            priority=self.priority,
            phone=self.phone,
            column=self.column,
            owner_id=self.owner_id,
            minimum=self.minimum,
            segment=self.segment,
            floor_value=self.floor_value,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_experiment_request(code: str, name: str) -> ExperimentRequest:
    """Starts a experiment request in status new."""
    return ExperimentRequest(
        code=code,
        name=name,
        amount=0.0,
        priority=0,
        phone="",
        column="",
        owner_id="",
        minimum=0.0,
        segment="",
        floor_value=0.0,
        expires_at=0,
        status=ExperimentRequestStatus.NEW,
    )


class ExperimentRequestRule(Protocol):
    """A rule a experiment request must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentRequest) -> list[str]: ...


@dataclass
class ExperimentRequestCodeLengthRule:
    max_length: int

    def check(self, item: ExperimentRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRequestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentRequest) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentRequestPhoneLengthRule:
    max_length: int

    def check(self, item: ExperimentRequest) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExperimentRequestRequiredColumnRule:
    message: str

    def check(self, item: ExperimentRequest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentRequestValidator:
    """Runs every rule of a experiment request."""

    rules: list[ExperimentRequestRule]

    def validate(self, item: ExperimentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExperimentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_request_validator() -> ExperimentRequestValidator:
    return ExperimentRequestValidator(
        rules=[ExperimentRequestCodeLengthRule(max_length=255), ExperimentRequestMinimumRangeRule(min=3.5, max=2885.9), ExperimentRequestPhoneLengthRule(max_length=120), ExperimentRequestRequiredColumnRule(message="experiment request needs an entry")],
    )


class ExperimentRequestStore(Protocol):
    """Keeps experiment requests by code."""

    def find(self, code: str) -> ExperimentRequest | None: ...

    def save(self, item: ExperimentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentRequest]: ...


@dataclass
class MemoryExperimentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentRequest]
    order: list[str]

    def find(self, code: str) -> ExperimentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentRequest) -> None:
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

    def list(self) -> list[ExperimentRequest]:
        out: list[ExperimentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_request_store() -> ExperimentRequestStore:
    return MemoryExperimentRequestStore(items={}, order=[])


@dataclass
class CachedExperimentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentRequestStore
    entries: dict[str, ExperimentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentRequest]:
        return self.inner.list()


def new_cached_experiment_request_store(
    inner: MemoryExperimentRequestStore,
    ttl: int,
    clock: Clock,
) -> ExperimentRequestStore:
    return CachedExperimentRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentRequestQuery:
    """Selects experiment requests. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentRequest]) -> list[ExperimentRequest]:
        matched: list[ExperimentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_requests(
    store: ExperimentRequestStore,
    query: ExperimentRequestQuery,
) -> list[ExperimentRequest]:
    return query.apply(store.list())


class ExperimentRequestModifier(Protocol):
    """One step of the experiment request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExperimentRequest, value: float) -> float: ...


@dataclass
class TieredExperimentRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExperimentRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExperimentRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExperimentRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExperimentRequestAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ExperimentRequest, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class PercentExperimentRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExperimentRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExperimentRequestEngine:
    """Runs the experiment request steps in order and keeps a trace of each."""

    steps: list[ExperimentRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExperimentRequest) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[ExperimentRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_experiment_request_engine() -> ExperimentRequestEngine:
    return ExperimentRequestEngine(
        steps=[TieredExperimentRequestAdjuster(bounds=[2152.0, 3873.0, 9433.0], rates=[1.07, 1.12, 1.05]), CapExperimentRequestAdjuster(cap=3477.0), ExperimentRequestAmountOffsetAdjuster(weight=1.12), PercentExperimentRequestAdjuster(percent=24.6)],
        trace=[],
        floor=2.7,
        ceiling=15515.5,
    )


@dataclass
class ExperimentRequestView:
    """How screens and exports show a experiment request."""

    code: str
    name: str
    amount: str
    priority: str
    phone: str
    column: str
    owner_id: str
    minimum: str
    segment: str
    floor_value: str
    expires_at: str
    status_label: str


def to_experiment_request_view(item: ExperimentRequest) -> ExperimentRequestView:
    return ExperimentRequestView(
        code=item.code,
        name=item.name,
        amount=format(item.amount, ".2f"),
        priority=str(item.priority),
        phone=truncate(item.phone, 40),
        column=truncate(item.column, 64),
        owner_id=truncate(item.owner_id, 64),
        minimum=format(item.minimum, ".2f"),
        segment=truncate(item.segment, 40),
        floor_value=format(item.floor_value, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_experiment_request_views(items: list[ExperimentRequest]) -> list[ExperimentRequestView]:
    views: list[ExperimentRequestView] = []
    for item in items:
        views.append(to_experiment_request_view(item))
    return views


def sum_experiment_request_view(view: ExperimentRequestView) -> float:
    parsed_amount = float(view.amount)
    parsed_priority = int(view.priority)
    parsed_minimum = float(view.minimum)
    return parsed_amount + float(parsed_priority) + parsed_minimum


@dataclass
class ExperimentRequestWorkflow:
    """Moves experiment requests through their life cycle and keeps a journal of what it did."""

    store: ExperimentRequestStore
    validator: ExperimentRequestValidator
    clock: Clock
    journal: list[str]
    engine: ExperimentRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_experiment_request_workflow(store: ExperimentRequestStore, clock: Clock) -> ExperimentRequestWorkflow:
    return ExperimentRequestWorkflow(
        store=store,
        validator=default_experiment_request_validator(),
        clock=clock,
        journal=[],
        engine=default_experiment_request_engine(),
    )


def experiment_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def experiment_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def experiment_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
