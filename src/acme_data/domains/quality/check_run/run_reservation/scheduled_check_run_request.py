"""Scheduled check run requests: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ScheduledCheckRunRequestStatus(StrEnum):
    """Where a scheduled check run request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledCheckRunRequest:
    """A scheduled check run request. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    ceiling: float
    weight: float
    column: str
    version: int
    status: ScheduledCheckRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCheckRunRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCheckRunRequestStatus) -> bool:
        match self.status:
            case ScheduledCheckRunRequestStatus.OPEN:
                match next_:
                    case ScheduledCheckRunRequestStatus.IN_REVIEW:
                        return True
                return False
            case ScheduledCheckRunRequestStatus.IN_REVIEW:
                return next_ == ScheduledCheckRunRequestStatus.RESOLVED or next_ == ScheduledCheckRunRequestStatus.REOPENED
            case ScheduledCheckRunRequestStatus.RESOLVED:
                match next_:
                    case ScheduledCheckRunRequestStatus.REOPENED:
                        return True
                return False
            case ScheduledCheckRunRequestStatus.REOPENED:
                match next_:
                    case ScheduledCheckRunRequestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledCheckRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled check run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.version) * self.ceiling, 2)

    def copy(self) -> ScheduledCheckRunRequest:
        return ScheduledCheckRunRequest(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            ceiling=self.ceiling,
            weight=self.weight,
            column=self.column,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_scheduled_check_run_request(code: str, name: str) -> ScheduledCheckRunRequest:
    """Starts a scheduled check run request in status open."""
    return ScheduledCheckRunRequest(
        code=code,
        name=name,
        null_ratio=0.0,
        ceiling=0.0,
        weight=0.0,
        column="",
        version=0,
        status=ScheduledCheckRunRequestStatus.OPEN,
    )


class ScheduledCheckRunRequestRule(Protocol):
    """A rule a scheduled check run request must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCheckRunRequest) -> list[str]: ...


@dataclass
class ScheduledCheckRunRequestNameLengthRule:
    max_length: int

    def check(self, item: ScheduledCheckRunRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCheckRunRequestWeightRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCheckRunRequest) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledCheckRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCheckRunRequestValidator:
    """Runs every rule of a scheduled check run request."""

    rules: list[ScheduledCheckRunRequestRule]

    def validate(self, item: ScheduledCheckRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledCheckRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCheckRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_check_run_request_validator() -> ScheduledCheckRunRequestValidator:
    return ScheduledCheckRunRequestValidator(
        rules=[ScheduledCheckRunRequestNameLengthRule(max_length=120), ScheduledCheckRunRequestWeightRangeRule(min=6.5, max=3496.2), ScheduledCheckRunRequestCodeLengthRule(max_length=1000)],
    )


class ScheduledCheckRunRequestStore(Protocol):
    """Keeps scheduled check run requests by code."""

    def find(self, code: str) -> ScheduledCheckRunRequest | None: ...

    def save(self, item: ScheduledCheckRunRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCheckRunRequest]: ...


@dataclass
class MemoryScheduledCheckRunRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCheckRunRequest]
    order: list[str]

    def find(self, code: str) -> ScheduledCheckRunRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCheckRunRequest) -> None:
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

    def list(self) -> list[ScheduledCheckRunRequest]:
        out: list[ScheduledCheckRunRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_check_run_request_store() -> ScheduledCheckRunRequestStore:
    return MemoryScheduledCheckRunRequestStore(items={}, order=[])


@dataclass
class CachedScheduledCheckRunRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCheckRunRequestStore
    entries: dict[str, ScheduledCheckRunRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCheckRunRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCheckRunRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCheckRunRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCheckRunRequest]:
        return self.inner.list()


def new_cached_scheduled_check_run_request_store(
    inner: MemoryScheduledCheckRunRequestStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCheckRunRequestStore:
    return CachedScheduledCheckRunRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCheckRunRequestQuery:
    """Selects scheduled check run requests. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCheckRunRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCheckRunRequest]) -> list[ScheduledCheckRunRequest]:
        matched: list[ScheduledCheckRunRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_check_run_requests(
    store: ScheduledCheckRunRequestStore,
    query: ScheduledCheckRunRequestQuery,
) -> list[ScheduledCheckRunRequest]:
    return query.apply(store.list())


def normalize_scheduled_check_run_request_code(code: str) -> str:
    """Puts a scheduled check run request code in its canonical SCRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCRR-"):
        return clean
    return f"SCRR-{clean.replace(' ', '-')}"


def scheduled_check_run_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def probe_scheduled_check_run_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-check-run-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
