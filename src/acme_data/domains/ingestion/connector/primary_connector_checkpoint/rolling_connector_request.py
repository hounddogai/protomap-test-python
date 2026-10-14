"""Rolling connector requests: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.sync_run.regional_run_rollup.primary_sync_run_rule import PrimarySyncRunRule
from acme_data.domains.ingestion.sync_run.regional_run_rollup.scheduled_sync_run_rollup import (
    normalize_scheduled_sync_run_rollup_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingConnectorRequestStatus(StrEnum):
    """Where a rolling connector request is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingConnectorRequest:
    """One rolling connector request, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    limit: int
    updated_at: int
    status: RollingConnectorRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingConnectorRequestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingConnectorRequestStatus) -> bool:
        match self.status:
            case RollingConnectorRequestStatus.PLANNED:
                match next_:
                    case RollingConnectorRequestStatus.IN_PROGRESS:
                        return True
                return False
            case RollingConnectorRequestStatus.SCHEDULED:
                return next_ == RollingConnectorRequestStatus.IN_PROGRESS or next_ == RollingConnectorRequestStatus.COMPLETED
            case RollingConnectorRequestStatus.IN_PROGRESS:
                match next_:
                    case RollingConnectorRequestStatus.COMPLETED:
                        return True
                return False
            case RollingConnectorRequestStatus.COMPLETED:
                match next_:
                    case RollingConnectorRequestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingConnectorRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling connector request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.updated_at) + float(self.limit), 2)

    def copy(self) -> RollingConnectorRequest:
        return RollingConnectorRequest(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            limit=self.limit,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_connector_request(code: str, label: str) -> RollingConnectorRequest:
    """Starts a rolling connector request in status planned."""
    return RollingConnectorRequest(
        code=code,
        label=label,
        attempts=0,
        limit=0,
        updated_at=0,
        status=RollingConnectorRequestStatus.PLANNED,
    )


class RollingConnectorRequestRule(Protocol):
    """A rule a rolling connector request must pass. Check returns its problems, or none."""

    def check(self, item: RollingConnectorRequest) -> list[str]: ...


@dataclass
class RollingConnectorRequestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingConnectorRequest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConnectorRequestRequiredLabelRule:
    message: str

    def check(self, item: RollingConnectorRequest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConnectorRequestRequiredCodeRule:
    message: str

    def check(self, item: RollingConnectorRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingConnectorRequestLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingConnectorRequest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingConnectorRequestValidator:
    """Runs every rule of a rolling connector request."""

    rules: list[RollingConnectorRequestRule]

    def validate(self, item: RollingConnectorRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingConnectorRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingConnectorRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_connector_request_validator() -> RollingConnectorRequestValidator:
    return RollingConnectorRequestValidator(
        rules=[RollingConnectorRequestUpdatedAtRangeRule(min=16, max=64), RollingConnectorRequestRequiredLabelRule(message="rolling connector request needs this field"), RollingConnectorRequestRequiredCodeRule(message="rolling connector request needs a value"), RollingConnectorRequestLimitRangeRule(min=64, max=80)],
    )


class RollingConnectorRequestStore(Protocol):
    """Keeps rolling connector requests by code."""

    def find(self, code: str) -> RollingConnectorRequest | None: ...

    def save(self, item: RollingConnectorRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingConnectorRequest]: ...


@dataclass
class MemoryRollingConnectorRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingConnectorRequest]
    order: list[str]

    def find(self, code: str) -> RollingConnectorRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingConnectorRequest) -> None:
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

    def list(self) -> list[RollingConnectorRequest]:
        out: list[RollingConnectorRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_connector_request_store() -> RollingConnectorRequestStore:
    return MemoryRollingConnectorRequestStore(items={}, order=[])


@dataclass
class CachedRollingConnectorRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingConnectorRequestStore
    entries: dict[str, RollingConnectorRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingConnectorRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingConnectorRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingConnectorRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingConnectorRequest]:
        return self.inner.list()


def new_cached_rolling_connector_request_store(
    inner: MemoryRollingConnectorRequestStore,
    ttl: int,
    clock: Clock,
) -> RollingConnectorRequestStore:
    return CachedRollingConnectorRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingConnectorRequestQuery:
    """Selects rolling connector requests. Empty fields match all."""

    label: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingConnectorRequest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingConnectorRequest]) -> list[RollingConnectorRequest]:
        matched: list[RollingConnectorRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_connector_requests(
    store: RollingConnectorRequestStore,
    query: RollingConnectorRequestQuery,
) -> list[RollingConnectorRequest]:
    return query.apply(store.list())


@dataclass
class RollingConnectorRequestView:
    """How screens and exports show a rolling connector request."""

    code: str
    label: str
    attempts_text: str
    limit_text: str
    updated_at: str
    status_label: str


def to_rolling_connector_request_view(item: RollingConnectorRequest) -> RollingConnectorRequestView:
    return RollingConnectorRequestView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        attempts_text=str(item.attempts),
        limit_text=str(item.limit),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_connector_request_views(items: list[RollingConnectorRequest]) -> list[RollingConnectorRequestView]:
    views: list[RollingConnectorRequestView] = []
    for item in items:
        views.append(to_rolling_connector_request_view(item))
    return views


def sum_rolling_connector_request_view(view: RollingConnectorRequestView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_limit = int(view.limit_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_attempts) + float(parsed_limit) + float(parsed_updated_at)


@dataclass
class RollingConnectorRequestDesk:
    """Moves rolling connector requests through their life cycle and keeps a journal of what it did."""

    store: RollingConnectorRequestStore
    validator: RollingConnectorRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling connector request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingConnectorRequestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling connector request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingConnectorRequestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_connector_request_desk(
    store: RollingConnectorRequestStore,
    clock: Clock,
) -> RollingConnectorRequestDesk:
    return RollingConnectorRequestDesk(
        store=store,
        validator=default_rolling_connector_request_validator(),
        clock=clock,
        journal=[],
    )


def probe_rolling_connector_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-connector-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_rolling_connector_request_code(code: str) -> str:
    """Puts a rolling connector request code in its canonical RCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCR-"):
        return clean
    return f"RCR-{clean.replace(' ', '-')}"


def summarize_primary_sync_run_rules_for_request(items: list[PrimarySyncRunRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_rolling_connector_requests_from_rule(items: list[PrimarySyncRunRule]) -> list[RollingConnectorRequest]:
    out: list[RollingConnectorRequest] = []
    for item in items:
        derived = new_rolling_connector_request(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_rolling_connector_request(item: RollingConnectorRequest) -> str:
    return normalize_scheduled_sync_run_rollup_code(item.code)
