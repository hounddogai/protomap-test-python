"""Dead letter requests: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.digest.replay_bundle import ReplayBundle
from acme_data.domains.streaming.replay.digest.replay_preference import replay_preference_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class DeadLetterRequestStatus(StrEnum):
    """Where a dead letter request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeadLetterRequest:
    """A dead letter request. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    floor_value: float
    reviewer: str
    minimum: float
    budget: float
    unit: str
    freshness_hours: int
    revision: int
    status: DeadLetterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeadLetterRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeadLetterRequestStatus) -> bool:
        match self.status:
            case DeadLetterRequestStatus.PLANNED:
                return next_ == DeadLetterRequestStatus.SCHEDULED or next_ == DeadLetterRequestStatus.IN_PROGRESS
            case DeadLetterRequestStatus.SCHEDULED:
                return next_ == DeadLetterRequestStatus.CANCELLED
            case DeadLetterRequestStatus.IN_PROGRESS:
                return next_ == DeadLetterRequestStatus.COMPLETED or next_ == DeadLetterRequestStatus.CANCELLED
            case DeadLetterRequestStatus.COMPLETED:
                return next_ == DeadLetterRequestStatus.CANCELLED
        return False

    def move_to(self, next_: DeadLetterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dead letter request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(float(self.revision) + self.minimum, 2)

    def copy(self) -> DeadLetterRequest:
        return DeadLetterRequest(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            floor_value=self.floor_value,
            reviewer=self.reviewer,
            minimum=self.minimum,
            budget=self.budget,
            unit=self.unit,
            freshness_hours=self.freshness_hours,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_dead_letter_request(code: str, title: str) -> DeadLetterRequest:
    """Starts a dead letter request in status planned."""
    return DeadLetterRequest(
        code=code,
        title=title,
        attempts=0,
        floor_value=0.0,
        reviewer="",
        minimum=0.0,
        budget=0.0,
        unit="",
        freshness_hours=0,
        revision=0,
        status=DeadLetterRequestStatus.PLANNED,
    )


class DeadLetterRequestRule(Protocol):
    """A rule a dead letter request must pass. Check returns its problems, or none."""

    def check(self, item: DeadLetterRequest) -> list[str]: ...


@dataclass
class DeadLetterRequestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeadLetterRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DeadLetterRequestMinimumRangeRule:
    min: float
    max: float

    def check(self, item: DeadLetterRequest) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class DeadLetterRequestCodeLengthRule:
    max_length: int

    def check(self, item: DeadLetterRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeadLetterRequestValidator:
    """Runs every rule of a dead letter request."""

    rules: list[DeadLetterRequestRule]

    def validate(self, item: DeadLetterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeadLetterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeadLetterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dead_letter_request_validator() -> DeadLetterRequestValidator:
    return DeadLetterRequestValidator(
        rules=[DeadLetterRequestAllowedCodeRule(allowed=[]), DeadLetterRequestMinimumRangeRule(min=3.1, max=4454.6), DeadLetterRequestCodeLengthRule(max_length=64)],
    )


class DeadLetterRequestStore(Protocol):
    """Keeps dead letter requests by code."""

    def find(self, code: str) -> DeadLetterRequest | None: ...

    def save(self, item: DeadLetterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeadLetterRequest]: ...


@dataclass
class MemoryDeadLetterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeadLetterRequest]
    order: list[str]

    def find(self, code: str) -> DeadLetterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeadLetterRequest) -> None:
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

    def list(self) -> list[DeadLetterRequest]:
        out: list[DeadLetterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dead_letter_request_store() -> DeadLetterRequestStore:
    return MemoryDeadLetterRequestStore(items={}, order=[])


@dataclass
class CachedDeadLetterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeadLetterRequestStore
    entries: dict[str, DeadLetterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeadLetterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeadLetterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeadLetterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeadLetterRequest]:
        return self.inner.list()


def new_cached_dead_letter_request_store(
    inner: MemoryDeadLetterRequestStore,
    ttl: int,
    clock: Clock,
) -> DeadLetterRequestStore:
    return CachedDeadLetterRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeadLetterRequestQuery:
    """Selects dead letter requests. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeadLetterRequest) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeadLetterRequest]) -> list[DeadLetterRequest]:
        matched: list[DeadLetterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dead_letter_requests(
    store: DeadLetterRequestStore,
    query: DeadLetterRequestQuery,
) -> list[DeadLetterRequest]:
    return query.apply(store.list())


class DeadLetterRequestAdjuster(Protocol):
    """One step of the dead letter request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeadLetterRequest, value: float) -> float: ...


@dataclass
class TieredDeadLetterRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeadLetterRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDeadLetterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeadLetterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedDeadLetterRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeadLetterRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeadLetterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeadLetterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeadLetterRequestRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: DeadLetterRequest, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class DeadLetterRequestEngine:
    """Runs the dead letter request steps in order and keeps a trace of each."""

    steps: list[DeadLetterRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeadLetterRequest) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[DeadLetterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_dead_letter_request_engine(flags: Registry) -> DeadLetterRequestEngine:
    return DeadLetterRequestEngine(
        steps=[TieredDeadLetterRequestAdjuster(bounds=[1122.0, 2658.0, 7063.0], rates=[0.86, 1.09, 1.12]), CapDeadLetterRequestAdjuster(cap=14175.0), FlaggedDeadLetterRequestAdjuster(flags=flags, flag="dead-letter-request-adaptive", percent=4.3), RoundingDeadLetterRequestAdjuster(step=0.05), DeadLetterRequestRevisionOffsetAdjuster(weight=0.26)],
        trace=[],
        floor=2.0,
        ceiling=87849.2,
    )


@dataclass
class DeadLetterRequestCoordinator:
    """Moves dead letter requests through their life cycle and keeps a journal of what it did."""

    store: DeadLetterRequestStore
    validator: DeadLetterRequestValidator
    clock: Clock
    journal: list[str]
    engine: DeadLetterRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter request {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeadLetterRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeadLetterRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dead letter request {code} not found")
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


def new_dead_letter_request_coordinator(
    store: DeadLetterRequestStore,
    clock: Clock,
    flags: Registry,
) -> DeadLetterRequestCoordinator:
    return DeadLetterRequestCoordinator(
        store=store,
        validator=default_dead_letter_request_validator(),
        clock=clock,
        journal=[],
        engine=default_dead_letter_request_engine(flags),
    )


def normalize_dead_letter_request_code(code: str) -> str:
    """Puts a dead letter request code in its canonical DLR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DLR-"):
        return clean
    return f"DLR-{clean.replace(' ', '-')}"


def dead_letter_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87853.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87853.0:
            break
        spent += amount
        accepted += 1
    return accepted


def dead_letter_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def dead_letter_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_replay_bundles_for_request(items: list[ReplayBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_dead_letter_requests_from_bundle(items: list[ReplayBundle]) -> list[DeadLetterRequest]:
    out: list[DeadLetterRequest] = []
    for item in items:
        derived = new_dead_letter_request(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_dead_letter_request(item: DeadLetterRequest) -> float:
    return replay_preference_weight(6, True)
