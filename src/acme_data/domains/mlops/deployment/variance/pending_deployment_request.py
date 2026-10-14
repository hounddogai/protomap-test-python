"""Pending deployment requests: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class PendingDeploymentRequestStatus(StrEnum):
    """Where a pending deployment request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingDeploymentRequest:
    """A pending deployment request as the deployment team keeps it."""

    code: str
    name: str
    retries: int
    drift: float
    description: str
    limit: int
    attempts: int
    amount: float
    updated_at: int
    ceiling: float
    status: PendingDeploymentRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeploymentRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingDeploymentRequestStatus) -> bool:
        match self.status:
            case PendingDeploymentRequestStatus.NEW:
                match next_:
                    case PendingDeploymentRequestStatus.RUNNING:
                        return True
                return False
            case PendingDeploymentRequestStatus.QUEUED:
                match next_:
                    case PendingDeploymentRequestStatus.FAILED:
                        return True
                return False
            case PendingDeploymentRequestStatus.RUNNING:
                return next_ == PendingDeploymentRequestStatus.DONE or next_ == PendingDeploymentRequestStatus.FAILED
            case PendingDeploymentRequestStatus.DONE:
                return next_ == PendingDeploymentRequestStatus.FAILED
        return False

    def move_to(self, next_: PendingDeploymentRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending deployment request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def adjusted_load(self) -> float:
        return round(self.drift + self.amount, 2)

    def copy(self) -> PendingDeploymentRequest:
        return PendingDeploymentRequest(
            code=self.code,
            name=self.name,
            retries=self.retries,
            drift=self.drift,
            description=self.description,
            limit=self.limit,
            attempts=self.attempts,
            amount=self.amount,
            updated_at=self.updated_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_deployment_request(code: str, name: str) -> PendingDeploymentRequest:
    """Starts a pending deployment request in status new."""
    return PendingDeploymentRequest(
        code=code,
        name=name,
        retries=0,
        drift=0.0,
        description="",
        limit=0,
        attempts=0,
        amount=0.0,
        updated_at=0,
        ceiling=0.0,
        status=PendingDeploymentRequestStatus.NEW,
    )


class PendingDeploymentRequestRule(Protocol):
    """A rule a pending deployment request must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeploymentRequest) -> list[str]: ...


@dataclass
class PendingDeploymentRequestRequiredCodeRule:
    message: str

    def check(self, item: PendingDeploymentRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentRequestAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingDeploymentRequest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class PendingDeploymentRequestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: PendingDeploymentRequest) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class PendingDeploymentRequestDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingDeploymentRequest) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PendingDeploymentRequestRequiredNameRule:
    message: str

    def check(self, item: PendingDeploymentRequest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentRequestValidator:
    """Runs every rule of a pending deployment request."""

    rules: list[PendingDeploymentRequestRule]

    def validate(self, item: PendingDeploymentRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingDeploymentRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeploymentRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_deployment_request_validator() -> PendingDeploymentRequestValidator:
    return PendingDeploymentRequestValidator(
        rules=[PendingDeploymentRequestRequiredCodeRule(message="pending deployment request needs this field"), PendingDeploymentRequestAllowedNameRule(allowed=["manual", "adaptive"]), PendingDeploymentRequestAttemptsRangeRule(min=120, max=255), PendingDeploymentRequestDriftRangeRule(min=9.7, max=4673.8), PendingDeploymentRequestRequiredNameRule(message="pending deployment request needs an entry")],
    )


class PendingDeploymentRequestStore(Protocol):
    """Keeps pending deployment requests by code."""

    def find(self, code: str) -> PendingDeploymentRequest | None: ...

    def save(self, item: PendingDeploymentRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeploymentRequest]: ...


@dataclass
class MemoryPendingDeploymentRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeploymentRequest]
    order: list[str]

    def find(self, code: str) -> PendingDeploymentRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeploymentRequest) -> None:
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

    def list(self) -> list[PendingDeploymentRequest]:
        out: list[PendingDeploymentRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_deployment_request_store() -> PendingDeploymentRequestStore:
    return MemoryPendingDeploymentRequestStore(items={}, order=[])


@dataclass
class CachedPendingDeploymentRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeploymentRequestStore
    entries: dict[str, PendingDeploymentRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeploymentRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeploymentRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeploymentRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeploymentRequest]:
        return self.inner.list()


def new_cached_pending_deployment_request_store(
    inner: MemoryPendingDeploymentRequestStore,
    ttl: int,
    clock: Clock,
) -> PendingDeploymentRequestStore:
    return CachedPendingDeploymentRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeploymentRequestQuery:
    """Selects pending deployment requests. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeploymentRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeploymentRequest]) -> list[PendingDeploymentRequest]:
        matched: list[PendingDeploymentRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_deployment_requests(
    store: PendingDeploymentRequestStore,
    query: PendingDeploymentRequestQuery,
) -> list[PendingDeploymentRequest]:
    return query.apply(store.list())


@dataclass
class PendingDeploymentRequestView:
    """How screens and exports show a pending deployment request."""

    code: str
    name: str
    retries: str
    drift: str
    description: str
    limit: str
    attempts_text: str
    amount_text: str
    updated_at_text: str
    ceiling: str
    status_label: str


def to_pending_deployment_request_view(item: PendingDeploymentRequest) -> PendingDeploymentRequestView:
    return PendingDeploymentRequestView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 80),
        retries=str(item.retries),
        drift=format(item.drift, ".2f"),
        description=item.description,
        limit=str(item.limit),
        attempts_text=str(item.attempts),
        amount_text=format(item.amount, ".2f"),
        updated_at_text=str(item.updated_at),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_deployment_request_views(
    items: list[PendingDeploymentRequest],
) -> list[PendingDeploymentRequestView]:
    views: list[PendingDeploymentRequestView] = []
    for item in items:
        views.append(to_pending_deployment_request_view(item))
    return views


def sum_pending_deployment_request_view(view: PendingDeploymentRequestView) -> float:
    parsed_retries = int(view.retries)
    parsed_drift = float(view.drift)
    parsed_limit = int(view.limit)
    return float(parsed_retries) + parsed_drift + float(parsed_limit)


def pending_deployment_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_pending_deployment_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_deployment_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
