"""Join path requests: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.policy.cache_entry_policy import CacheEntryPolicy
from acme_data.domains.semantic.cache_entry.policy.pending_cache_entry_rollup import (
    normalize_pending_cache_entry_rollup_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class JoinPathRequestStatus(StrEnum):
    """Where a join path request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class JoinPathRequest:
    """A join path request. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    priority: int
    sequence: int
    pinned: bool
    active: bool
    status: JoinPathRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: JoinPathRequestStatus) -> bool:
        match self.status:
            case JoinPathRequestStatus.PLANNED:
                return next_ == JoinPathRequestStatus.IN_PROGRESS
            case JoinPathRequestStatus.SCHEDULED:
                return next_ == JoinPathRequestStatus.COMPLETED
            case JoinPathRequestStatus.IN_PROGRESS:
                return next_ == JoinPathRequestStatus.COMPLETED or next_ == JoinPathRequestStatus.CANCELLED
            case JoinPathRequestStatus.COMPLETED:
                match next_:
                    case JoinPathRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.priority) - float(self.sequence), 2)

    def copy(self) -> JoinPathRequest:
        return JoinPathRequest(
            code=self.code,
            title=self.title,
            archived=self.archived,
            priority=self.priority,
            sequence=self.sequence,
            pinned=self.pinned,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_join_path_request(code: str, title: str) -> JoinPathRequest:
    """Starts a join path request in status planned."""
    return JoinPathRequest(
        code=code,
        title=title,
        archived=False,
        priority=0,
        sequence=0,
        pinned=False,
        active=False,
        status=JoinPathRequestStatus.PLANNED,
    )


class JoinPathRequestRule(Protocol):
    """A rule a join path request must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathRequest) -> list[str]: ...


@dataclass
class JoinPathRequestRequiredTitleRule:
    message: str

    def check(self, item: JoinPathRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathRequestAllowedTitleRule:
    allowed: list[str]

    def check(self, item: JoinPathRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class JoinPathRequestCodeLengthRule:
    max_length: int

    def check(self, item: JoinPathRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathRequestPriorityRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathRequest) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class JoinPathRequestValidator:
    """Runs every rule of a join path request."""

    rules: list[JoinPathRequestRule]

    def validate(self, item: JoinPathRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_request_validator() -> JoinPathRequestValidator:
    return JoinPathRequestValidator(
        rules=[JoinPathRequestRequiredTitleRule(message="join path request needs a value"), JoinPathRequestAllowedTitleRule(allowed=["scheduled"]), JoinPathRequestCodeLengthRule(max_length=32), JoinPathRequestPriorityRangeRule(min=80, max=120)],
    )


class JoinPathRequestStore(Protocol):
    """Keeps join path requests by code."""

    def find(self, code: str) -> JoinPathRequest | None: ...

    def save(self, item: JoinPathRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathRequest]: ...


@dataclass
class MemoryJoinPathRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathRequest]
    order: list[str]

    def find(self, code: str) -> JoinPathRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathRequest) -> None:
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

    def list(self) -> list[JoinPathRequest]:
        out: list[JoinPathRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_request_store() -> JoinPathRequestStore:
    return MemoryJoinPathRequestStore(items={}, order=[])


@dataclass
class CachedJoinPathRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathRequestStore
    entries: dict[str, JoinPathRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathRequest]:
        return self.inner.list()


def new_cached_join_path_request_store(
    inner: MemoryJoinPathRequestStore,
    ttl: int,
    clock: Clock,
) -> JoinPathRequestStore:
    return CachedJoinPathRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathRequestQuery:
    """Selects join path requests. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathRequest]) -> list[JoinPathRequest]:
        matched: list[JoinPathRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_requests(store: JoinPathRequestStore, query: JoinPathRequestQuery) -> list[JoinPathRequest]:
    return query.apply(store.list())


class JoinPathRequestStep(Protocol):
    """One step of the join path request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathRequest, value: float) -> float: ...


@dataclass
class TitleJoinPathRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: JoinPathRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumJoinPathRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingJoinPathRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class JoinPathRequestEngine:
    """Runs the join path request steps in order and keeps a trace of each."""

    steps: list[JoinPathRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathRequest) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_request_engine() -> JoinPathRequestEngine:
    return JoinPathRequestEngine(
        steps=[TitleJoinPathRequestAdjuster(factors={"north": 1.11, "retail": 1.13, "south": 0.76}), MinimumJoinPathRequestAdjuster(minimum=9.5), RoundingJoinPathRequestAdjuster(step=0.25)],
        trace=[],
        floor=1.7,
        ceiling=26751.5,
    )


@dataclass
class JoinPathRequestView:
    """How screens and exports show a join path request."""

    code_text: str
    title: str
    archived: str
    priority: str
    sequence: str
    pinned: str
    active: str
    status_label: str


def to_join_path_request_view(item: JoinPathRequest) -> JoinPathRequestView:
    return JoinPathRequestView(
        code_text=item.code,
        title=item.title,
        archived=f"{item.archived}",
        priority=str(item.priority),
        sequence=str(item.sequence),
        pinned=f"{item.pinned}",
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_join_path_request_views(items: list[JoinPathRequest]) -> list[JoinPathRequestView]:
    views: list[JoinPathRequestView] = []
    for item in items:
        views.append(to_join_path_request_view(item))
    return views


def sum_join_path_request_view(view: JoinPathRequestView) -> float:
    parsed_priority = int(view.priority)
    parsed_sequence = int(view.sequence)
    return float(parsed_priority) + float(parsed_sequence)


@dataclass
class JoinPathRequestService:
    """Moves join path requests through their life cycle and keeps a journal of what it did."""

    store: JoinPathRequestStore
    validator: JoinPathRequestValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path request {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path request {code} not found")
        result = self.engine.price(item)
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


def new_join_path_request_service(store: JoinPathRequestStore, clock: Clock) -> JoinPathRequestService:
    return JoinPathRequestService(
        store=store,
        validator=default_join_path_request_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_request_engine(),
    )


def join_path_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_join_path_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_cache_entry_policies_for_request(items: list[CacheEntryPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_join_path_requests_from_policy(items: list[CacheEntryPolicy]) -> list[JoinPathRequest]:
    out: list[JoinPathRequest] = []
    for item in items:
        derived = new_join_path_request(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_join_path_request(item: JoinPathRequest) -> str:
    return normalize_pending_cache_entry_rollup_code(item.code)
