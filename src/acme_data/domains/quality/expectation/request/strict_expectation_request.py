"""Strict expectation requests: the record, its validation rules, stores, calculation, reports, and policies."""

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


class StrictExpectationRequestStatus(StrEnum):
    """Where a strict expectation request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StrictExpectationRequest:
    """The record of a strict expectation request and its current status."""

    code: str
    label: str
    timezone: str
    external_ref: str
    capacity: int
    archived: bool
    sample_rate: float
    locale: str
    schema_version: int
    status: StrictExpectationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExpectationRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StrictExpectationRequestStatus) -> bool:
        match self.status:
            case StrictExpectationRequestStatus.PLANNED:
                match next_:
                    case StrictExpectationRequestStatus.SCHEDULED:
                        return True
                return False
            case StrictExpectationRequestStatus.SCHEDULED:
                match next_:
                    case StrictExpectationRequestStatus.IN_PROGRESS | StrictExpectationRequestStatus.COMPLETED:
                        return True
                return False
            case StrictExpectationRequestStatus.IN_PROGRESS:
                match next_:
                    case StrictExpectationRequestStatus.CANCELLED:
                        return True
                return False
            case StrictExpectationRequestStatus.COMPLETED:
                match next_:
                    case StrictExpectationRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictExpectationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict expectation request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'strict expectation request'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.capacity) - self.sample_rate, 2)

    def copy(self) -> StrictExpectationRequest:
        return StrictExpectationRequest(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            external_ref=self.external_ref,
            capacity=self.capacity,
            archived=self.archived,
            sample_rate=self.sample_rate,
            locale=self.locale,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_expectation_request(code: str, label: str) -> StrictExpectationRequest:
    """Starts a strict expectation request in status planned."""
    return StrictExpectationRequest(
        code=code,
        label=label,
        timezone="",
        external_ref="",
        capacity=0,
        archived=False,
        sample_rate=0.0,
        locale="",
        schema_version=0,
        status=StrictExpectationRequestStatus.PLANNED,
    )


class StrictExpectationRequestRule(Protocol):
    """A rule a strict expectation request must pass. Check returns its problems, or none."""

    def check(self, item: StrictExpectationRequest) -> list[str]: ...


@dataclass
class StrictExpectationRequestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: StrictExpectationRequest) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExpectationRequestLabelLengthRule:
    max_length: int

    def check(self, item: StrictExpectationRequest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExpectationRequestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictExpectationRequest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class StrictExpectationRequestRequiredExternalRefRule:
    message: str

    def check(self, item: StrictExpectationRequest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExpectationRequestValidator:
    """Runs every rule of a strict expectation request."""

    rules: list[StrictExpectationRequestRule]

    def validate(self, item: StrictExpectationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictExpectationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExpectationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_expectation_request_validator() -> StrictExpectationRequestValidator:
    return StrictExpectationRequestValidator(
        rules=[StrictExpectationRequestCapacityRangeRule(min=16, max=255), StrictExpectationRequestLabelLengthRule(max_length=255), StrictExpectationRequestSchemaVersionRangeRule(min=80, max=1000), StrictExpectationRequestRequiredExternalRefRule(message="strict expectation request needs an entry")],
    )


class StrictExpectationRequestStore(Protocol):
    """Keeps strict expectation requests by code."""

    def find(self, code: str) -> StrictExpectationRequest | None: ...

    def save(self, item: StrictExpectationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExpectationRequest]: ...


@dataclass
class MemoryStrictExpectationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExpectationRequest]
    order: list[str]

    def find(self, code: str) -> StrictExpectationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExpectationRequest) -> None:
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

    def list(self) -> list[StrictExpectationRequest]:
        out: list[StrictExpectationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_expectation_request_store() -> StrictExpectationRequestStore:
    return MemoryStrictExpectationRequestStore(items={}, order=[])


@dataclass
class CachedStrictExpectationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExpectationRequestStore
    entries: dict[str, StrictExpectationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExpectationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExpectationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExpectationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExpectationRequest]:
        return self.inner.list()


def new_cached_strict_expectation_request_store(
    inner: MemoryStrictExpectationRequestStore,
    ttl: int,
    clock: Clock,
) -> StrictExpectationRequestStore:
    return CachedStrictExpectationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExpectationRequestQuery:
    """Selects strict expectation requests. Empty fields match all."""

    locale: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExpectationRequest) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExpectationRequest]) -> list[StrictExpectationRequest]:
        matched: list[StrictExpectationRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_expectation_requests(
    store: StrictExpectationRequestStore,
    query: StrictExpectationRequestQuery,
) -> list[StrictExpectationRequest]:
    return query.apply(store.list())


class StrictExpectationRequestFactor(Protocol):
    """One step of the strict expectation request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExpectationRequest, value: float) -> float: ...


@dataclass
class LocaleStrictExpectationRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: StrictExpectationRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictExpectationRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExpectationRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictExpectationRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictExpectationRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictExpectationRequestEngine:
    """Runs the strict expectation request steps in order and keeps a trace of each."""

    steps: list[StrictExpectationRequestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictExpectationRequest) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[StrictExpectationRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_expectation_request_engine(flags: Registry) -> StrictExpectationRequestEngine:
    return StrictExpectationRequestEngine(
        steps=[LocaleStrictExpectationRequestAdjuster(factors={"west": 0.87}), PercentStrictExpectationRequestAdjuster(percent=22.6), FlaggedStrictExpectationRequestAdjuster(flags=flags, flag="strict-expectation-request-adaptive", percent=5.4)],
        trace=[],
        floor=4.1,
        ceiling=59348.8,
    )


@dataclass
class StrictExpectationRequestReport:
    """Totals of strict expectation requests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_strict_expectation_request_report(
    title: str,
    items: list[StrictExpectationRequest],
    clock: Clock,
) -> StrictExpectationRequestReport:
    groups: dict[str, list[StrictExpectationRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictExpectationRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return StrictExpectationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_expectation_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-expectation-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_expectation_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_strict_expectation_request(score: float) -> str:
    """Names the band a strict expectation request score falls in."""
    if score < 15.6:
        return "low"
    if score < 75.0:
        return "minimal"
    if score < 83.3:
        return "medium"
    return "high"
