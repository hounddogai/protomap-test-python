"""Rolling rollback requests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingRollbackRequestStatus(StrEnum):
    """Where a rolling rollback request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingRollbackRequest:
    """A rolling rollback request as the rollback team keeps it."""

    code: str
    name: str
    version: int
    attempts: int
    drift: float
    summary: str
    channel: str
    reviewer: str
    status: RollingRollbackRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRollbackRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingRollbackRequestStatus) -> bool:
        match self.status:
            case RollingRollbackRequestStatus.DRAFT:
                return next_ == RollingRollbackRequestStatus.SUSPENDED or next_ == RollingRollbackRequestStatus.CLOSED
            case RollingRollbackRequestStatus.PENDING:
                match next_:
                    case RollingRollbackRequestStatus.SUSPENDED:
                        return True
                return False
            case RollingRollbackRequestStatus.ACTIVE:
                return next_ == RollingRollbackRequestStatus.CLOSED
            case RollingRollbackRequestStatus.SUSPENDED:
                return next_ == RollingRollbackRequestStatus.CLOSED
        return False

    def move_to(self, next_: RollingRollbackRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling rollback request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_load(self) -> float:
        return round(float(self.version) * float(self.attempts), 2)

    def copy(self) -> RollingRollbackRequest:
        return RollingRollbackRequest(
            code=self.code,
            name=self.name,
            version=self.version,
            attempts=self.attempts,
            drift=self.drift,
            summary=self.summary,
            channel=self.channel,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_rollback_request(code: str, name: str) -> RollingRollbackRequest:
    """Starts a rolling rollback request in status draft."""
    return RollingRollbackRequest(
        code=code,
        name=name,
        version=0,
        attempts=0,
        drift=0.0,
        summary="",
        channel="",
        reviewer="",
        status=RollingRollbackRequestStatus.DRAFT,
    )


class RollingRollbackRequestRule(Protocol):
    """A rule a rolling rollback request must pass. Check returns its problems, or none."""

    def check(self, item: RollingRollbackRequest) -> list[str]: ...


@dataclass
class RollingRollbackRequestDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingRollbackRequest) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RollingRollbackRequestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RollingRollbackRequest) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RollingRollbackRequestRequiredChannelRule:
    message: str

    def check(self, item: RollingRollbackRequest) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRollbackRequestChannelLengthRule:
    max_length: int

    def check(self, item: RollingRollbackRequest) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingRollbackRequestValidator:
    """Runs every rule of a rolling rollback request."""

    rules: list[RollingRollbackRequestRule]

    def validate(self, item: RollingRollbackRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingRollbackRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRollbackRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_rollback_request_validator() -> RollingRollbackRequestValidator:
    return RollingRollbackRequestValidator(
        rules=[RollingRollbackRequestDriftRangeRule(min=2.2, max=3344.8), RollingRollbackRequestAttemptsRangeRule(min=80, max=3600), RollingRollbackRequestRequiredChannelRule(message="rolling rollback request needs a value"), RollingRollbackRequestChannelLengthRule(max_length=86400)],
    )


class RollingRollbackRequestStore(Protocol):
    """Keeps rolling rollback requests by code."""

    def find(self, code: str) -> RollingRollbackRequest | None: ...

    def save(self, item: RollingRollbackRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRollbackRequest]: ...


@dataclass
class MemoryRollingRollbackRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRollbackRequest]
    order: list[str]

    def find(self, code: str) -> RollingRollbackRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRollbackRequest) -> None:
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

    def list(self) -> list[RollingRollbackRequest]:
        out: list[RollingRollbackRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_rollback_request_store() -> RollingRollbackRequestStore:
    return MemoryRollingRollbackRequestStore(items={}, order=[])


@dataclass
class CachedRollingRollbackRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRollbackRequestStore
    entries: dict[str, RollingRollbackRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRollbackRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRollbackRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRollbackRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRollbackRequest]:
        return self.inner.list()


def new_cached_rolling_rollback_request_store(
    inner: MemoryRollingRollbackRequestStore,
    ttl: int,
    clock: Clock,
) -> RollingRollbackRequestStore:
    return CachedRollingRollbackRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRollbackRequestQuery:
    """Selects rolling rollback requests. Empty fields match all."""

    channel: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRollbackRequest) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRollbackRequest]) -> list[RollingRollbackRequest]:
        matched: list[RollingRollbackRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_rollback_requests(
    store: RollingRollbackRequestStore,
    query: RollingRollbackRequestQuery,
) -> list[RollingRollbackRequest]:
    return query.apply(store.list())


@dataclass
class RollingRollbackRequestView:
    """How screens and exports show a rolling rollback request."""

    code: str
    name: str
    version: str
    attempts: str
    drift_text: str
    summary: str
    channel: str
    reviewer: str
    status_label: str


def to_rolling_rollback_request_view(item: RollingRollbackRequest) -> RollingRollbackRequestView:
    return RollingRollbackRequestView(
        code=truncate(item.code, 80),
        name=item.name,
        version=str(item.version),
        attempts=str(item.attempts),
        drift_text=format(item.drift, ".2f"),
        summary=item.summary,
        channel=item.channel,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_rollback_request_views(items: list[RollingRollbackRequest]) -> list[RollingRollbackRequestView]:
    views: list[RollingRollbackRequestView] = []
    for item in items:
        views.append(to_rolling_rollback_request_view(item))
    return views


def sum_rolling_rollback_request_view(view: RollingRollbackRequestView) -> float:
    parsed_version = int(view.version)
    parsed_attempts = int(view.attempts)
    parsed_drift = float(view.drift_text)
    return float(parsed_version) + float(parsed_attempts) + parsed_drift


@dataclass
class RollingRollbackRequestService:
    """Moves rolling rollback requests through their life cycle and keeps a journal of what it did."""

    store: RollingRollbackRequestStore
    validator: RollingRollbackRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling rollback request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingRollbackRequestStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling rollback request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingRollbackRequestStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_rolling_rollback_request_service(
    store: RollingRollbackRequestStore,
    clock: Clock,
) -> RollingRollbackRequestService:
    return RollingRollbackRequestService(
        store=store,
        validator=default_rolling_rollback_request_validator(),
        clock=clock,
        journal=[],
    )


def rolling_rollback_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_rolling_rollback_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-rollback-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
