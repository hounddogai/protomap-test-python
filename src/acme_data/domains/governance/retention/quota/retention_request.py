"""Retention requests: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.adjustment.purpose_profile import purpose_profile_bucket
from acme_data.domains.governance.purpose.adjustment.purpose_tier import PurposeTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionRequestStatus(StrEnum):
    """Where a retention request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RetentionRequest:
    """The record of a retention request and its current status."""

    code: str
    title: str
    quantity: int
    maximum: float
    checksum: str
    status: RetentionRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RetentionRequestStatus) -> bool:
        match self.status:
            case RetentionRequestStatus.PLANNED:
                match next_:
                    case RetentionRequestStatus.SCHEDULED:
                        return True
                return False
            case RetentionRequestStatus.SCHEDULED:
                return next_ == RetentionRequestStatus.COMPLETED or next_ == RetentionRequestStatus.CANCELLED
            case RetentionRequestStatus.IN_PROGRESS:
                return next_ == RetentionRequestStatus.COMPLETED
            case RetentionRequestStatus.COMPLETED:
                match next_:
                    case RetentionRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_load(self) -> float:
        return round(self.maximum - float(self.quantity), 2)

    def copy(self) -> RetentionRequest:
        return RetentionRequest(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            maximum=self.maximum,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_retention_request(code: str, title: str) -> RetentionRequest:
    """Starts a retention request in status planned."""
    return RetentionRequest(
        code=code,
        title=title,
        quantity=0,
        maximum=0.0,
        checksum="",
        status=RetentionRequestStatus.PLANNED,
    )


class RetentionRequestRule(Protocol):
    """A rule a retention request must pass. Check returns its problems, or none."""

    def check(self, item: RetentionRequest) -> list[str]: ...


@dataclass
class RetentionRequestChecksumLengthRule:
    max_length: int

    def check(self, item: RetentionRequest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionRequestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: RetentionRequest) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionRequestMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RetentionRequest) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class RetentionRequestValidator:
    """Runs every rule of a retention request."""

    rules: list[RetentionRequestRule]

    def validate(self, item: RetentionRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_request_validator() -> RetentionRequestValidator:
    return RetentionRequestValidator(
        rules=[RetentionRequestChecksumLengthRule(max_length=3600), RetentionRequestQuantityRangeRule(min=80, max=3600), RetentionRequestMaximumRangeRule(min=0.4, max=1711.2)],
    )


class RetentionRequestStore(Protocol):
    """Keeps retention requests by code."""

    def find(self, code: str) -> RetentionRequest | None: ...

    def save(self, item: RetentionRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionRequest]: ...


@dataclass
class MemoryRetentionRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionRequest]
    order: list[str]

    def find(self, code: str) -> RetentionRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionRequest) -> None:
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

    def list(self) -> list[RetentionRequest]:
        out: list[RetentionRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_request_store() -> RetentionRequestStore:
    return MemoryRetentionRequestStore(items={}, order=[])


@dataclass
class CachedRetentionRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionRequestStore
    entries: dict[str, RetentionRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionRequest]:
        return self.inner.list()


def new_cached_retention_request_store(
    inner: MemoryRetentionRequestStore,
    ttl: int,
    clock: Clock,
) -> RetentionRequestStore:
    return CachedRetentionRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionRequestQuery:
    """Selects retention requests. Empty fields match all."""

    title: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionRequest]) -> list[RetentionRequest]:
        matched: list[RetentionRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_requests(store: RetentionRequestStore, query: RetentionRequestQuery) -> list[RetentionRequest]:
    return query.apply(store.list())


class RetentionRequestStep(Protocol):
    """One step of the retention request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionRequest, value: float) -> float: ...


@dataclass
class PercentRetentionRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRetentionRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRetentionRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RetentionRequestEngine:
    """Runs the retention request steps in order and keeps a trace of each."""

    steps: list[RetentionRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RetentionRequest) -> float:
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

    def evaluate_all(self, items: list[RetentionRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_retention_request_engine() -> RetentionRequestEngine:
    return RetentionRequestEngine(
        steps=[PercentRetentionRequestAdjuster(percent=-18.3), MinimumRetentionRequestAdjuster(minimum=25.1), CapRetentionRequestAdjuster(cap=18373.0)],
        trace=[],
        floor=0.0,
        ceiling=23727.4,
    )


@dataclass
class RetentionRequestView:
    """How screens and exports show a retention request."""

    code: str
    title: str
    quantity: str
    maximum: str
    checksum: str
    status_label: str


def to_retention_request_view(item: RetentionRequest) -> RetentionRequestView:
    return RetentionRequestView(
        code=item.code,
        title=item.title,
        quantity=str(item.quantity),
        maximum=format(item.maximum, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_retention_request_views(items: list[RetentionRequest]) -> list[RetentionRequestView]:
    views: list[RetentionRequestView] = []
    for item in items:
        views.append(to_retention_request_view(item))
    return views


def sum_retention_request_view(view: RetentionRequestView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_maximum = float(view.maximum)
    return float(parsed_quantity) + parsed_maximum


@dataclass
class RetentionRequestReport:
    """Totals of retention requests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_retention_request_report(
    title: str,
    items: list[RetentionRequest],
    clock: Clock,
) -> RetentionRequestReport:
    groups: dict[str, list[RetentionRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return RetentionRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionRequestManager:
    """Moves retention requests through their life cycle and keeps a journal of what it did."""

    store: RetentionRequestStore
    validator: RetentionRequestValidator
    clock: Clock
    journal: list[str]
    engine: RetentionRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention request {code} not found")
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


def new_retention_request_manager(store: RetentionRequestStore, clock: Clock) -> RetentionRequestManager:
    return RetentionRequestManager(
        store=store,
        validator=default_retention_request_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_request_engine(),
    )


def retention_request_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_retention_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_retention_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_purpose_tiers_for_request(items: list[PurposeTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_retention_requests_from_tier(items: list[PurposeTier]) -> list[RetentionRequest]:
    out: list[RetentionRequest] = []
    for item in items:
        derived = new_retention_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_retention_request(item: RetentionRequest) -> str:
    return purpose_profile_bucket(item.weighted_load())
