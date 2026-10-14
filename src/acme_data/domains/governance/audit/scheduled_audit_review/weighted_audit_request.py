"""Weighted audit requests: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedAuditRequestStatus(StrEnum):
    """Where a weighted audit request is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedAuditRequest:
    """The record of a weighted audit request and its current status."""

    code: str
    name: str
    owner_id: str
    threshold: float
    margin: float
    status: WeightedAuditRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAuditRequestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedAuditRequestStatus) -> bool:
        match self.status:
            case WeightedAuditRequestStatus.NEW:
                return next_ == WeightedAuditRequestStatus.FAILED
            case WeightedAuditRequestStatus.QUEUED:
                return next_ == WeightedAuditRequestStatus.DONE
            case WeightedAuditRequestStatus.RUNNING:
                match next_:
                    case WeightedAuditRequestStatus.DONE | WeightedAuditRequestStatus.FAILED:
                        return True
                return False
            case WeightedAuditRequestStatus.DONE:
                match next_:
                    case WeightedAuditRequestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAuditRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted audit request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_load(self) -> float:
        return round(self.margin - self.threshold, 2)

    def copy(self) -> WeightedAuditRequest:
        return WeightedAuditRequest(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            threshold=self.threshold,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_audit_request(code: str, name: str) -> WeightedAuditRequest:
    """Starts a weighted audit request in status new."""
    return WeightedAuditRequest(
        code=code,
        name=name,
        owner_id="",
        threshold=0.0,
        margin=0.0,
        status=WeightedAuditRequestStatus.NEW,
    )


class WeightedAuditRequestRule(Protocol):
    """A rule a weighted audit request must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAuditRequest) -> list[str]: ...


@dataclass
class WeightedAuditRequestThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WeightedAuditRequest) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAuditRequestRequiredCodeRule:
    message: str

    def check(self, item: WeightedAuditRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAuditRequestNameLengthRule:
    max_length: int

    def check(self, item: WeightedAuditRequest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAuditRequestValidator:
    """Runs every rule of a weighted audit request."""

    rules: list[WeightedAuditRequestRule]

    def validate(self, item: WeightedAuditRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAuditRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAuditRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_audit_request_validator() -> WeightedAuditRequestValidator:
    return WeightedAuditRequestValidator(
        rules=[WeightedAuditRequestThresholdRangeRule(min=9.8, max=4526.7), WeightedAuditRequestRequiredCodeRule(message="weighted audit request needs an entry"), WeightedAuditRequestNameLengthRule(max_length=86400)],
    )


class WeightedAuditRequestStore(Protocol):
    """Keeps weighted audit requests by code."""

    def find(self, code: str) -> WeightedAuditRequest | None: ...

    def save(self, item: WeightedAuditRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAuditRequest]: ...


@dataclass
class MemoryWeightedAuditRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAuditRequest]
    order: list[str]

    def find(self, code: str) -> WeightedAuditRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAuditRequest) -> None:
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

    def list(self) -> list[WeightedAuditRequest]:
        out: list[WeightedAuditRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_audit_request_store() -> WeightedAuditRequestStore:
    return MemoryWeightedAuditRequestStore(items={}, order=[])


@dataclass
class CachedWeightedAuditRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAuditRequestStore
    entries: dict[str, WeightedAuditRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAuditRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAuditRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAuditRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAuditRequest]:
        return self.inner.list()


def new_cached_weighted_audit_request_store(
    inner: MemoryWeightedAuditRequestStore,
    ttl: int,
    clock: Clock,
) -> WeightedAuditRequestStore:
    return CachedWeightedAuditRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAuditRequestQuery:
    """Selects weighted audit requests. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAuditRequest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAuditRequest]) -> list[WeightedAuditRequest]:
        matched: list[WeightedAuditRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_audit_requests(
    store: WeightedAuditRequestStore,
    query: WeightedAuditRequestQuery,
) -> list[WeightedAuditRequest]:
    return query.apply(store.list())


@dataclass
class WeightedAuditRequestManager:
    """Moves weighted audit requests through their life cycle and keeps a journal of what it did."""

    store: WeightedAuditRequestStore
    validator: WeightedAuditRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit request {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedAuditRequestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted audit request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedAuditRequestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_weighted_audit_request_manager(
    store: WeightedAuditRequestStore,
    clock: Clock,
) -> WeightedAuditRequestManager:
    return WeightedAuditRequestManager(
        store=store,
        validator=default_weighted_audit_request_validator(),
        clock=clock,
        journal=[],
    )


def weighted_audit_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62030.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62030.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_audit_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-audit-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_audit_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_weighted_audit_request_code(code: str) -> str:
    """Puts a weighted audit request code in its canonical WAR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WAR-"):
        return clean
    return f"WAR-{clean.replace(' ', '-')}"
