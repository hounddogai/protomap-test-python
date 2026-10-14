"""Schedule requests: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduleRequestStatus(StrEnum):
    """Where a schedule request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduleRequest:
    """A schedule request as the schedule team keeps it."""

    code: str
    title: str
    expires_at: int
    version: int
    window_days: int
    owner_team: str
    region: str
    archived: bool
    status: ScheduleRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduleRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduleRequestStatus) -> bool:
        match self.status:
            case ScheduleRequestStatus.PLANNED:
                match next_:
                    case ScheduleRequestStatus.SCHEDULED:
                        return True
                return False
            case ScheduleRequestStatus.SCHEDULED:
                return next_ == ScheduleRequestStatus.IN_PROGRESS or next_ == ScheduleRequestStatus.COMPLETED
            case ScheduleRequestStatus.IN_PROGRESS:
                match next_:
                    case ScheduleRequestStatus.CANCELLED:
                        return True
                return False
            case ScheduleRequestStatus.COMPLETED:
                return next_ == ScheduleRequestStatus.CANCELLED
        return False

    def move_to(self, next_: ScheduleRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schedule request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'schedule request'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.expires_at) + float(self.window_days), 2)

    def copy(self) -> ScheduleRequest:
        return ScheduleRequest(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            version=self.version,
            window_days=self.window_days,
            owner_team=self.owner_team,
            region=self.region,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_schedule_request(code: str, title: str) -> ScheduleRequest:
    """Starts a schedule request in status planned."""
    return ScheduleRequest(
        code=code,
        title=title,
        expires_at=0,
        version=0,
        window_days=0,
        owner_team="",
        region="",
        archived=False,
        status=ScheduleRequestStatus.PLANNED,
    )


class ScheduleRequestRule(Protocol):
    """A rule a schedule request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduleRequest) -> list[str]: ...


@dataclass
class ScheduleRequestRegionLengthRule:
    max_length: int

    def check(self, item: ScheduleRequest) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleRequestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduleRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduleRequestCodePrefixRule:
    prefix: str

    def check(self, item: ScheduleRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduleRequestValidator:
    """Runs every rule of a schedule request."""

    rules: list[ScheduleRequestRule]

    def validate(self, item: ScheduleRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduleRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduleRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schedule_request_validator() -> ScheduleRequestValidator:
    return ScheduleRequestValidator(
        rules=[ScheduleRequestRegionLengthRule(max_length=255), ScheduleRequestCodeLengthRule(max_length=255), ScheduleRequestCodePrefixRule(prefix="REF")],
    )


class ScheduleRequestStore(Protocol):
    """Keeps schedule requests by code."""

    def find(self, code: str) -> ScheduleRequest | None: ...

    def save(self, item: ScheduleRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduleRequest]: ...


@dataclass
class MemoryScheduleRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduleRequest]
    order: list[str]

    def find(self, code: str) -> ScheduleRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduleRequest) -> None:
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

    def list(self) -> list[ScheduleRequest]:
        out: list[ScheduleRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schedule_request_store() -> ScheduleRequestStore:
    return MemoryScheduleRequestStore(items={}, order=[])


@dataclass
class CachedScheduleRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduleRequestStore
    entries: dict[str, ScheduleRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduleRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduleRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduleRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduleRequest]:
        return self.inner.list()


def new_cached_schedule_request_store(
    inner: MemoryScheduleRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduleRequestStore:
    return CachedScheduleRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ScheduleRequestQuery:
    """Selects schedule requests. Empty fields match all."""

    owner_team: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduleRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduleRequest]) -> list[ScheduleRequest]:
        matched: list[ScheduleRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schedule_requests(store: ScheduleRequestStore, query: ScheduleRequestQuery) -> list[ScheduleRequest]:
    return query.apply(store.list())


class ScheduleRequestModifier(Protocol):
    """One step of the schedule request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduleRequest, value: float) -> float: ...


@dataclass
class ScheduleRequestVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: ScheduleRequest, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumScheduleRequestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduleRequest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredScheduleRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduleRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduleRequestEngine:
    """Runs the schedule request steps in order and keeps a trace of each."""

    steps: list[ScheduleRequestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ScheduleRequest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduleRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_schedule_request_engine() -> ScheduleRequestEngine:
    return ScheduleRequestEngine(
        steps=[ScheduleRequestVersionOffsetAdjuster(weight=1.38), MinimumScheduleRequestAdjuster(minimum=15.5), TieredScheduleRequestAdjuster(bounds=[179.0, 1383.0, 9511.0], rates=[1.03, 1.04, 1.17])],
        trace=[],
        floor=2.0,
        ceiling=3325.4,
    )


@dataclass
class ScheduleRequestView:
    """How screens and exports show a schedule request."""

    code_text: str
    title_text: str
    expires_at: str
    version: str
    window_days: str
    owner_team_text: str
    region: str
    archived: str
    status_label: str


def to_schedule_request_view(item: ScheduleRequest) -> ScheduleRequestView:
    return ScheduleRequestView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        expires_at=str(item.expires_at),
        version=str(item.version),
        window_days=str(item.window_days),
        owner_team_text=truncate(item.owner_team, 40),
        region=item.region,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_schedule_request_views(items: list[ScheduleRequest]) -> list[ScheduleRequestView]:
    views: list[ScheduleRequestView] = []
    for item in items:
        views.append(to_schedule_request_view(item))
    return views


def sum_schedule_request_view(view: ScheduleRequestView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_version = int(view.version)
    parsed_window_days = int(view.window_days)
    return float(parsed_expires_at) + float(parsed_version) + float(parsed_window_days)


def schedule_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 91382.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 91382.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_schedule_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("schedule-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
