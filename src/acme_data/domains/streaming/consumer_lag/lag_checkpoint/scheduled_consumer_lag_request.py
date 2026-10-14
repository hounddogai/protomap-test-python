"""Scheduled consumer lag requests: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledConsumerLagRequestStatus(StrEnum):
    """Where a scheduled consumer lag request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledConsumerLagRequest:
    """One scheduled consumer lag request, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    null_ratio: float
    summary: str
    window_days: int
    segment: str
    discount: float
    status: ScheduledConsumerLagRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledConsumerLagRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledConsumerLagRequestStatus) -> bool:
        match self.status:
            case ScheduledConsumerLagRequestStatus.OPEN:
                return next_ == ScheduledConsumerLagRequestStatus.RESOLVED or next_ == ScheduledConsumerLagRequestStatus.ARCHIVED
            case ScheduledConsumerLagRequestStatus.IN_REVIEW:
                return next_ == ScheduledConsumerLagRequestStatus.RESOLVED or next_ == ScheduledConsumerLagRequestStatus.ARCHIVED
            case ScheduledConsumerLagRequestStatus.RESOLVED:
                match next_:
                    case ScheduledConsumerLagRequestStatus.REOPENED | ScheduledConsumerLagRequestStatus.ARCHIVED:
                        return True
                return False
            case ScheduledConsumerLagRequestStatus.REOPENED:
                match next_:
                    case ScheduledConsumerLagRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledConsumerLagRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled consumer lag request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(self.discount * float(self.window_days), 2)

    def copy(self) -> ScheduledConsumerLagRequest:
        return ScheduledConsumerLagRequest(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            null_ratio=self.null_ratio,
            summary=self.summary,
            window_days=self.window_days,
            segment=self.segment,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_consumer_lag_request(code: str, label: str) -> ScheduledConsumerLagRequest:
    """Starts a scheduled consumer lag request in status open."""
    return ScheduledConsumerLagRequest(
        code=code,
        label=label,
        external_ref="",
        null_ratio=0.0,
        summary="",
        window_days=0,
        segment="",
        discount=0.0,
        status=ScheduledConsumerLagRequestStatus.OPEN,
    )


class ScheduledConsumerLagRequestRule(Protocol):
    """A rule a scheduled consumer lag request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledConsumerLagRequest) -> list[str]: ...


@dataclass
class ScheduledConsumerLagRequestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledConsumerLagRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledConsumerLagRequestRequiredSummaryRule:
    message: str

    def check(self, item: ScheduledConsumerLagRequest) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledConsumerLagRequestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledConsumerLagRequest) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledConsumerLagRequestValidator:
    """Runs every rule of a scheduled consumer lag request."""

    rules: list[ScheduledConsumerLagRequestRule]

    def validate(self, item: ScheduledConsumerLagRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledConsumerLagRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledConsumerLagRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_consumer_lag_request_validator() -> ScheduledConsumerLagRequestValidator:
    return ScheduledConsumerLagRequestValidator(
        rules=[ScheduledConsumerLagRequestCodeLengthRule(max_length=3600), ScheduledConsumerLagRequestRequiredSummaryRule(message="scheduled consumer lag request needs an entry"), ScheduledConsumerLagRequestDiscountRangeRule(min=8.3, max=4470.6)],
    )


class ScheduledConsumerLagRequestStore(Protocol):
    """Keeps scheduled consumer lag requests by code."""

    def find(self, code: str) -> ScheduledConsumerLagRequest | None: ...

    def save(self, item: ScheduledConsumerLagRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledConsumerLagRequest]: ...


@dataclass
class MemoryScheduledConsumerLagRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledConsumerLagRequest]
    order: list[str]

    def find(self, code: str) -> ScheduledConsumerLagRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledConsumerLagRequest) -> None:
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

    def list(self) -> list[ScheduledConsumerLagRequest]:
        out: list[ScheduledConsumerLagRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_consumer_lag_request_store() -> ScheduledConsumerLagRequestStore:
    return MemoryScheduledConsumerLagRequestStore(items={}, order=[])


@dataclass
class CachedScheduledConsumerLagRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledConsumerLagRequestStore
    entries: dict[str, ScheduledConsumerLagRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledConsumerLagRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledConsumerLagRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledConsumerLagRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledConsumerLagRequest]:
        return self.inner.list()


def new_cached_scheduled_consumer_lag_request_store(
    inner: MemoryScheduledConsumerLagRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledConsumerLagRequestStore:
    return CachedScheduledConsumerLagRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledConsumerLagRequestQuery:
    """Selects scheduled consumer lag requests. Empty fields match all."""

    segment: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledConsumerLagRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledConsumerLagRequest]) -> list[ScheduledConsumerLagRequest]:
        matched: list[ScheduledConsumerLagRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_consumer_lag_requests(
    store: ScheduledConsumerLagRequestStore,
    query: ScheduledConsumerLagRequestQuery,
) -> list[ScheduledConsumerLagRequest]:
    return query.apply(store.list())


class ScheduledConsumerLagRequestAdjuster(Protocol):
    """One step of the scheduled consumer lag request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledConsumerLagRequest, value: float) -> float: ...


@dataclass
class SegmentScheduledConsumerLagRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ScheduledConsumerLagRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledConsumerLagRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledConsumerLagRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumScheduledConsumerLagRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledConsumerLagRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ScheduledConsumerLagRequestEngine:
    """Runs the scheduled consumer lag request steps in order and keeps a trace of each."""

    steps: list[ScheduledConsumerLagRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledConsumerLagRequest) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledConsumerLagRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_consumer_lag_request_engine() -> ScheduledConsumerLagRequestEngine:
    return ScheduledConsumerLagRequestEngine(
        steps=[SegmentScheduledConsumerLagRequestAdjuster(factors={"retail": 1.0, "east": 1.35, "south": 1.04}), RoundingScheduledConsumerLagRequestAdjuster(step=0.25), MinimumScheduledConsumerLagRequestAdjuster(minimum=10.7)],
        trace=[],
        floor=4.0,
        ceiling=57363.4,
    )


@dataclass
class ScheduledConsumerLagRequestView:
    """How screens and exports show a scheduled consumer lag request."""

    code: str
    label_text: str
    external_ref_text: str
    null_ratio: str
    summary: str
    window_days: str
    segment_text: str
    discount: str
    status_label: str


def to_scheduled_consumer_lag_request_view(item: ScheduledConsumerLagRequest) -> ScheduledConsumerLagRequestView:
    return ScheduledConsumerLagRequestView(
        code=item.code,
        label_text=item.label,
        external_ref_text=truncate(item.external_ref, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        summary=truncate(item.summary, 80),
        window_days=str(item.window_days),
        segment_text=truncate(item.segment, 80),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_consumer_lag_request_views(
    items: list[ScheduledConsumerLagRequest],
) -> list[ScheduledConsumerLagRequestView]:
    views: list[ScheduledConsumerLagRequestView] = []
    for item in items:
        views.append(to_scheduled_consumer_lag_request_view(item))
    return views


def sum_scheduled_consumer_lag_request_view(view: ScheduledConsumerLagRequestView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_window_days = int(view.window_days)
    parsed_discount = float(view.discount)
    return parsed_null_ratio + float(parsed_window_days) + parsed_discount


@dataclass
class ScheduledConsumerLagRequestCoordinator:
    """Moves scheduled consumer lag requests through their life cycle and keeps a journal of what it did."""

    store: ScheduledConsumerLagRequestStore
    validator: ScheduledConsumerLagRequestValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledConsumerLagRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consumer lag request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledConsumerLagRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consumer lag request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledConsumerLagRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled consumer lag request {code} not found")
        result = self.engine.evaluate(item)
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


def new_scheduled_consumer_lag_request_coordinator(
    store: ScheduledConsumerLagRequestStore,
    clock: Clock,
) -> ScheduledConsumerLagRequestCoordinator:
    return ScheduledConsumerLagRequestCoordinator(
        store=store,
        validator=default_scheduled_consumer_lag_request_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_consumer_lag_request_engine(),
    )


def classify_scheduled_consumer_lag_request(score: float) -> str:
    """Names the band a scheduled consumer lag request score falls in."""
    if score < 45.5:
        return "ok"
    if score < 90.3:
        return "critical"
    return "minimal"


def scheduled_consumer_lag_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32710.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32710.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_consumer_lag_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-consumer-lag-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_consumer_lag_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
