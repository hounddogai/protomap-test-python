"""Measure requests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.ledger.dimension_assignment import (
    DimensionAssignment,
    classify_dimension_assignment,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MeasureRequestStatus(StrEnum):
    """Where a measure request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class MeasureRequest:
    """A measure request as the measure team keeps it."""

    code: str
    name: str
    threshold: float
    phone: str
    version: int
    priority: int
    approved: bool
    attributes: dict[str, str]
    batch_size: int
    window_days: int
    status: MeasureRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MeasureRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: MeasureRequestStatus) -> bool:
        match self.status:
            case MeasureRequestStatus.PLANNED:
                return next_ == MeasureRequestStatus.COMPLETED
            case MeasureRequestStatus.SCHEDULED:
                match next_:
                    case MeasureRequestStatus.COMPLETED | MeasureRequestStatus.CANCELLED:
                        return True
                return False
            case MeasureRequestStatus.IN_PROGRESS:
                return next_ == MeasureRequestStatus.CANCELLED
            case MeasureRequestStatus.COMPLETED:
                match next_:
                    case MeasureRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: MeasureRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"measure request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_total(self) -> float:
        return round(float(self.priority) * float(self.window_days), 2)

    def copy(self) -> MeasureRequest:
        return MeasureRequest(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            phone=self.phone,
            version=self.version,
            priority=self.priority,
            approved=self.approved,
            attributes=self.attributes,
            batch_size=self.batch_size,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_measure_request(code: str, name: str) -> MeasureRequest:
    """Starts a measure request in status planned."""
    return MeasureRequest(
        code=code,
        name=name,
        threshold=0.0,
        phone="",
        version=0,
        priority=0,
        approved=False,
        attributes={},
        batch_size=0,
        window_days=0,
        status=MeasureRequestStatus.PLANNED,
    )


class MeasureRequestRule(Protocol):
    """A rule a measure request must pass. Check returns its problems, or none."""

    def check(self, item: MeasureRequest) -> list[str]: ...


@dataclass
class MeasureRequestApprovedGuardRule:
    limit: float

    def check(self, item: MeasureRequest) -> list[str]:
        if item.approved and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while approved"]
        return []


@dataclass
class MeasureRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: MeasureRequest) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class MeasureRequestBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: MeasureRequest) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MeasureRequestCodeLengthRule:
    max_length: int

    def check(self, item: MeasureRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MeasureRequestCodePrefixRule:
    prefix: str

    def check(self, item: MeasureRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MeasureRequestValidator:
    """Runs every rule of a measure request."""

    rules: list[MeasureRequestRule]

    def validate(self, item: MeasureRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MeasureRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MeasureRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_measure_request_validator() -> MeasureRequestValidator:
    return MeasureRequestValidator(
        rules=[MeasureRequestApprovedGuardRule(limit=4.2), MeasureRequestThresholdRangeRule(min=7.9, max=1684.8), MeasureRequestBatchSizeRangeRule(min=16, max=80), MeasureRequestCodeLengthRule(max_length=64), MeasureRequestCodePrefixRule(prefix="X")],
    )


class MeasureRequestStore(Protocol):
    """Keeps measure requests by code."""

    def find(self, code: str) -> MeasureRequest | None: ...

    def save(self, item: MeasureRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MeasureRequest]: ...


@dataclass
class MemoryMeasureRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MeasureRequest]
    order: list[str]

    def find(self, code: str) -> MeasureRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MeasureRequest) -> None:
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

    def list(self) -> list[MeasureRequest]:
        out: list[MeasureRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_measure_request_store() -> MeasureRequestStore:
    return MemoryMeasureRequestStore(items={}, order=[])


@dataclass
class CachedMeasureRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMeasureRequestStore
    entries: dict[str, MeasureRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MeasureRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MeasureRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MeasureRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MeasureRequest]:
        return self.inner.list()


def new_cached_measure_request_store(
    inner: MemoryMeasureRequestStore,
    ttl: int,
    clock: Clock,
) -> MeasureRequestStore:
    return CachedMeasureRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MeasureRequestQuery:
    """Selects measure requests. Empty fields match all."""

    name: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: MeasureRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MeasureRequest]) -> list[MeasureRequest]:
        matched: list[MeasureRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_measure_requests(store: MeasureRequestStore, query: MeasureRequestQuery) -> list[MeasureRequest]:
    return query.apply(store.list())


class MeasureRequestModifier(Protocol):
    """One step of the measure request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MeasureRequest, value: float) -> float: ...


@dataclass
class RoundingMeasureRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MeasureRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedMeasureRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MeasureRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumMeasureRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MeasureRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentMeasureRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MeasureRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMeasureRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MeasureRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MeasureRequestEngine:
    """Runs the measure request steps in order and keeps a trace of each."""

    steps: list[MeasureRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MeasureRequest) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[MeasureRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_measure_request_engine(flags: Registry) -> MeasureRequestEngine:
    return MeasureRequestEngine(
        steps=[RoundingMeasureRequestAdjuster(step=0.05), FlaggedMeasureRequestAdjuster(flags=flags, flag="measure-request-seasonal", percent=3.8), MinimumMeasureRequestAdjuster(minimum=39.7), PercentMeasureRequestAdjuster(percent=13.2), TieredMeasureRequestAdjuster(bounds=[207.0, 1796.0], rates=[1.07, 0.97])],
        trace=[],
        floor=0.1,
        ceiling=88801.5,
    )


@dataclass
class MeasureRequestView:
    """How screens and exports show a measure request."""

    code: str
    name: str
    threshold: str
    phone: str
    version: str
    priority: str
    approved: str
    batch_size: str
    window_days: str
    status_label: str


def to_measure_request_view(item: MeasureRequest) -> MeasureRequestView:
    return MeasureRequestView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        phone=item.phone,
        version=str(item.version),
        priority=str(item.priority),
        approved=f"{item.approved}",
        batch_size=str(item.batch_size),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_measure_request_views(items: list[MeasureRequest]) -> list[MeasureRequestView]:
    views: list[MeasureRequestView] = []
    for item in items:
        views.append(to_measure_request_view(item))
    return views


def sum_measure_request_view(view: MeasureRequestView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_version = int(view.version)
    parsed_priority = int(view.priority)
    return parsed_threshold + float(parsed_version) + float(parsed_priority)


@dataclass
class MeasureRequestWorkflow:
    """Moves measure requests through their life cycle and keeps a journal of what it did."""

    store: MeasureRequestStore
    validator: MeasureRequestValidator
    clock: Clock
    journal: list[str]
    engine: MeasureRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure request {code} not found")
        self.validator.require_valid(item)
        item.move_to(MeasureRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MeasureRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"measure request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_measure_request_workflow(
    store: MeasureRequestStore,
    clock: Clock,
    flags: Registry,
) -> MeasureRequestWorkflow:
    return MeasureRequestWorkflow(
        store=store,
        validator=default_measure_request_validator(),
        clock=clock,
        journal=[],
        engine=default_measure_request_engine(flags),
    )


def measure_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def measure_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_measure_request_code(code: str) -> str:
    """Puts a measure request code in its canonical MR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MR-"):
        return clean
    return f"MR-{clean.replace(' ', '-')}"


def summarize_dimension_assignments_for_request(items: list[DimensionAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_measure_requests_from_assignment(items: list[DimensionAssignment]) -> list[MeasureRequest]:
    out: list[MeasureRequest] = []
    for item in items:
        derived = new_measure_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def settle_measure_request(item: MeasureRequest) -> str:
    return classify_dimension_assignment(item.projected_total())
