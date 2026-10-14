"""Training run requests: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TrainingRunRequestStatus(StrEnum):
    """Where a training run request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TrainingRunRequest:
    """A training run request as the training run team keeps it."""

    code: str
    title: str
    reviewer: str
    category: str
    row_count: int
    approved: bool
    status: TrainingRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunRequestStatus) -> bool:
        match self.status:
            case TrainingRunRequestStatus.OPEN:
                match next_:
                    case TrainingRunRequestStatus.REOPENED:
                        return True
                return False
            case TrainingRunRequestStatus.IN_REVIEW:
                match next_:
                    case TrainingRunRequestStatus.RESOLVED:
                        return True
                return False
            case TrainingRunRequestStatus.RESOLVED:
                return next_ == TrainingRunRequestStatus.REOPENED
            case TrainingRunRequestStatus.REOPENED:
                return next_ == TrainingRunRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: TrainingRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'training run request'} {self.code}"

    def measured_value(self) -> float:
        return float(self.row_count)

    def copy(self) -> TrainingRunRequest:
        return TrainingRunRequest(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            category=self.category,
            row_count=self.row_count,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_training_run_request(code: str, title: str) -> TrainingRunRequest:
    """Starts a training run request in status open."""
    return TrainingRunRequest(
        code=code,
        title=title,
        reviewer="",
        category="",
        row_count=0,
        approved=False,
        status=TrainingRunRequestStatus.OPEN,
    )


class TrainingRunRequestRule(Protocol):
    """A rule a training run request must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunRequest) -> list[str]: ...


@dataclass
class TrainingRunRequestCategoryLengthRule:
    max_length: int

    def check(self, item: TrainingRunRequest) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunRequestApprovedGuardRule:
    limit: int

    def check(self, item: TrainingRunRequest) -> list[str]:
        if item.approved and item.row_count > self.limit:
            return [f"row count {item.row_count} exceeds {self.limit} while approved"]
        return []


@dataclass
class TrainingRunRequestRequiredTitleRule:
    message: str

    def check(self, item: TrainingRunRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunRequestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunRequest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TrainingRunRequestTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunRequestValidator:
    """Runs every rule of a training run request."""

    rules: list[TrainingRunRequestRule]

    def validate(self, item: TrainingRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_request_validator() -> TrainingRunRequestValidator:
    return TrainingRunRequestValidator(
        rules=[TrainingRunRequestCategoryLengthRule(max_length=1000), TrainingRunRequestApprovedGuardRule(limit=3600), TrainingRunRequestRequiredTitleRule(message="training run request needs this field"), TrainingRunRequestRowCountRangeRule(min=80, max=255), TrainingRunRequestTitleLengthRule(max_length=255)],
    )


class TrainingRunRequestStore(Protocol):
    """Keeps training run requests by code."""

    def find(self, code: str) -> TrainingRunRequest | None: ...

    def save(self, item: TrainingRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunRequest]: ...


@dataclass
class MemoryTrainingRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunRequest]
    order: list[str]

    def find(self, code: str) -> TrainingRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunRequest) -> None:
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

    def list(self) -> list[TrainingRunRequest]:
        out: list[TrainingRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_request_store() -> TrainingRunRequestStore:
    return MemoryTrainingRunRequestStore(items={}, order=[])


@dataclass
class CachedTrainingRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunRequestStore
    entries: dict[str, TrainingRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunRequest]:
        return self.inner.list()


def new_cached_training_run_request_store(
    inner: MemoryTrainingRunRequestStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunRequestStore:
    return CachedTrainingRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunRequestQuery:
    """Selects training run requests. Empty fields match all."""

    category: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunRequest) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunRequest]) -> list[TrainingRunRequest]:
        matched: list[TrainingRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_requests(
    store: TrainingRunRequestStore,
    query: TrainingRunRequestQuery,
) -> list[TrainingRunRequest]:
    return query.apply(store.list())


class TrainingRunRequestModifier(Protocol):
    """One step of the training run request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunRequest, value: float) -> float: ...


@dataclass
class TrainingRunRequestRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: TrainingRunRequest, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class MinimumTrainingRunRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTrainingRunRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTrainingRunRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TrainingRunRequestEngine:
    """Runs the training run request steps in order and keeps a trace of each."""

    steps: list[TrainingRunRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TrainingRunRequest) -> float:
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

    def evaluate_all(self, items: list[TrainingRunRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_training_run_request_engine() -> TrainingRunRequestEngine:
    return TrainingRunRequestEngine(
        steps=[TrainingRunRequestRowCountOffsetAdjuster(weight=0.25), MinimumTrainingRunRequestAdjuster(minimum=21.0), CapTrainingRunRequestAdjuster(cap=18967.0), RoundingTrainingRunRequestAdjuster(step=0.1)],
        trace=[],
        floor=2.0,
        ceiling=35230.4,
    )


@dataclass
class TrainingRunRequestView:
    """How screens and exports show a training run request."""

    code_text: str
    title: str
    reviewer_text: str
    category: str
    row_count_text: str
    approved: str
    status_label: str


def to_training_run_request_view(item: TrainingRunRequest) -> TrainingRunRequestView:
    return TrainingRunRequestView(
        code_text=item.code,
        title=item.title,
        reviewer_text=truncate(item.reviewer, 80),
        category=truncate(item.category, 80),
        row_count_text=str(item.row_count),
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_training_run_request_views(items: list[TrainingRunRequest]) -> list[TrainingRunRequestView]:
    views: list[TrainingRunRequestView] = []
    for item in items:
        views.append(to_training_run_request_view(item))
    return views


def sum_training_run_request_view(view: TrainingRunRequestView) -> float:
    parsed_row_count = int(view.row_count_text)
    return float(parsed_row_count)


@dataclass
class TrainingRunRequestManager:
    """Moves training run requests through their life cycle and keeps a journal of what it did."""

    store: TrainingRunRequestStore
    validator: TrainingRunRequestValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run request {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run request {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_training_run_request_manager(store: TrainingRunRequestStore, clock: Clock) -> TrainingRunRequestManager:
    return TrainingRunRequestManager(
        store=store,
        validator=default_training_run_request_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_request_engine(),
    )


def training_run_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def probe_training_run_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
