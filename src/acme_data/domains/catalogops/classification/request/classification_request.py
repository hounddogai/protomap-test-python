"""Classification requests: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationRequestStatus(StrEnum):
    """Where a classification request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ClassificationRequest:
    """A classification request as the classification team keeps it."""

    code: str
    name: str
    freshness_hours: int
    attempts: int
    grace_days: int
    status: ClassificationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ClassificationRequestStatus) -> bool:
        match self.status:
            case ClassificationRequestStatus.OPEN:
                return next_ == ClassificationRequestStatus.REOPENED
            case ClassificationRequestStatus.IN_REVIEW:
                return next_ == ClassificationRequestStatus.RESOLVED
            case ClassificationRequestStatus.RESOLVED:
                match next_:
                    case ClassificationRequestStatus.REOPENED:
                        return True
                return False
            case ClassificationRequestStatus.REOPENED:
                return next_ == ClassificationRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: ClassificationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.grace_days) - float(self.attempts), 2)

    def copy(self) -> ClassificationRequest:
        return ClassificationRequest(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_request(code: str, name: str) -> ClassificationRequest:
    """Starts a classification request in status open."""
    return ClassificationRequest(
        code=code,
        name=name,
        freshness_hours=0,
        attempts=0,
        grace_days=0,
        status=ClassificationRequestStatus.OPEN,
    )


class ClassificationRequestRule(Protocol):
    """A rule a classification request must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationRequest) -> list[str]: ...


@dataclass
class ClassificationRequestRequiredCodeRule:
    message: str

    def check(self, item: ClassificationRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationRequestRequiredNameRule:
    message: str

    def check(self, item: ClassificationRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationRequestNameLengthRule:
    max_length: int

    def check(self, item: ClassificationRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationRequestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationRequest) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ClassificationRequestValidator:
    """Runs every rule of a classification request."""

    rules: list[ClassificationRequestRule]

    def validate(self, item: ClassificationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_request_validator() -> ClassificationRequestValidator:
    return ClassificationRequestValidator(
        rules=[ClassificationRequestRequiredCodeRule(message="classification request needs a value"), ClassificationRequestRequiredNameRule(message="classification request needs a value"), ClassificationRequestNameLengthRule(max_length=80), ClassificationRequestAttemptsRangeRule(min=32, max=120)],
    )


class ClassificationRequestStore(Protocol):
    """Keeps classification requests by code."""

    def find(self, code: str) -> ClassificationRequest | None: ...

    def save(self, item: ClassificationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationRequest]: ...


@dataclass
class MemoryClassificationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationRequest]
    order: list[str]

    def find(self, code: str) -> ClassificationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationRequest) -> None:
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

    def list(self) -> list[ClassificationRequest]:
        out: list[ClassificationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_request_store() -> ClassificationRequestStore:
    return MemoryClassificationRequestStore(items={}, order=[])


@dataclass
class CachedClassificationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationRequestStore
    entries: dict[str, ClassificationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationRequest]:
        return self.inner.list()


def new_cached_classification_request_store(
    inner: MemoryClassificationRequestStore,
    ttl: int,
    clock: Clock,
) -> ClassificationRequestStore:
    return CachedClassificationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationRequestQuery:
    """Selects classification requests. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationRequest]) -> list[ClassificationRequest]:
        matched: list[ClassificationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_requests(
    store: ClassificationRequestStore,
    query: ClassificationRequestQuery,
) -> list[ClassificationRequest]:
    return query.apply(store.list())


class ClassificationRequestModifier(Protocol):
    """One step of the classification request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationRequest, value: float) -> float: ...


@dataclass
class PercentClassificationRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedClassificationRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapClassificationRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ClassificationRequestGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ClassificationRequest, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class ClassificationRequestEngine:
    """Runs the classification request steps in order and keeps a trace of each."""

    steps: list[ClassificationRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ClassificationRequest) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[ClassificationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_classification_request_engine(flags: Registry) -> ClassificationRequestEngine:
    return ClassificationRequestEngine(
        steps=[PercentClassificationRequestAdjuster(percent=-20.8), FlaggedClassificationRequestAdjuster(flags=flags, flag="classification-request-manual", percent=-4.3), CapClassificationRequestAdjuster(cap=16729.0), ClassificationRequestGraceDaysOffsetAdjuster(weight=1.44)],
        trace=[],
        floor=5.0,
        ceiling=61168.7,
    )


@dataclass
class ClassificationRequestReport:
    """Totals of classification requests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_classification_request_report(
    title: str,
    items: list[ClassificationRequest],
    clock: Clock,
) -> ClassificationRequestReport:
    groups: dict[str, list[ClassificationRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ClassificationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ClassificationRequestWorkflow:
    """Moves classification requests through their life cycle and keeps a journal of what it did."""

    store: ClassificationRequestStore
    validator: ClassificationRequestValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification request {code} not found")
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


def new_classification_request_workflow(
    store: ClassificationRequestStore,
    clock: Clock,
    flags: Registry,
) -> ClassificationRequestWorkflow:
    return ClassificationRequestWorkflow(
        store=store,
        validator=default_classification_request_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_request_engine(flags),
    )


def probe_classification_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def classification_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_classification_request(score: float) -> str:
    """Names the band a classification request score falls in."""
    if score < 51.0:
        return "elevated"
    if score < 54.1:
        return "watch"
    if score < 93.7:
        return "critical"
    return "medium"


def classification_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3695.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3695.0:
            break
        spent += amount
        accepted += 1
    return accepted
