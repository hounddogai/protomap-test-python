"""Manual tag policy requests: the record, its validation rules, stores, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.window.regional_glossary_term_cycle import (
    RegionalGlossaryTermCycle,
    regional_glossary_term_cycle_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualTagPolicyRequestStatus(StrEnum):
    """Where a manual tag policy request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualTagPolicyRequest:
    """A manual tag policy request. Its code is unique within a tenant."""

    code: str
    title: str
    batch_size: int
    column: str
    owner_id: str
    accuracy: float
    active: bool
    status: ManualTagPolicyRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTagPolicyRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualTagPolicyRequestStatus) -> bool:
        match self.status:
            case ManualTagPolicyRequestStatus.IDLE:
                match next_:
                    case ManualTagPolicyRequestStatus.WARMING | ManualTagPolicyRequestStatus.DRAINING:
                        return True
                return False
            case ManualTagPolicyRequestStatus.WARMING:
                match next_:
                    case ManualTagPolicyRequestStatus.READY | ManualTagPolicyRequestStatus.STOPPED:
                        return True
                return False
            case ManualTagPolicyRequestStatus.READY:
                return next_ == ManualTagPolicyRequestStatus.DRAINING or next_ == ManualTagPolicyRequestStatus.STOPPED
            case ManualTagPolicyRequestStatus.DRAINING:
                return next_ == ManualTagPolicyRequestStatus.STOPPED
        return False

    def move_to(self, next_: ManualTagPolicyRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual tag policy request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'manual tag policy request'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.accuracy * float(self.batch_size), 2)

    def copy(self) -> ManualTagPolicyRequest:
        return ManualTagPolicyRequest(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            column=self.column,
            owner_id=self.owner_id,
            accuracy=self.accuracy,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_tag_policy_request(code: str, title: str) -> ManualTagPolicyRequest:
    """Starts a manual tag policy request in status idle."""
    return ManualTagPolicyRequest(
        code=code,
        title=title,
        batch_size=0,
        column="",
        owner_id="",
        accuracy=0.0,
        active=False,
        status=ManualTagPolicyRequestStatus.IDLE,
    )


class ManualTagPolicyRequestRule(Protocol):
    """A rule a manual tag policy request must pass. Check returns its problems, or none."""

    def check(self, item: ManualTagPolicyRequest) -> list[str]: ...


@dataclass
class ManualTagPolicyRequestRequiredColumnRule:
    message: str

    def check(self, item: ManualTagPolicyRequest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyRequestActiveGuardRule:
    limit: int

    def check(self, item: ManualTagPolicyRequest) -> list[str]:
        if item.active and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while active"]
        return []


@dataclass
class ManualTagPolicyRequestRequiredOwnerIdRule:
    message: str

    def check(self, item: ManualTagPolicyRequest) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyRequestOwnerIdLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyRequest) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyRequestColumnLengthRule:
    max_length: int

    def check(self, item: ManualTagPolicyRequest) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualTagPolicyRequestRequiredCodeRule:
    message: str

    def check(self, item: ManualTagPolicyRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyRequestValidator:
    """Runs every rule of a manual tag policy request."""

    rules: list[ManualTagPolicyRequestRule]

    def validate(self, item: ManualTagPolicyRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualTagPolicyRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTagPolicyRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_tag_policy_request_validator() -> ManualTagPolicyRequestValidator:
    return ManualTagPolicyRequestValidator(
        rules=[ManualTagPolicyRequestRequiredColumnRule(message="manual tag policy request needs a value"), ManualTagPolicyRequestActiveGuardRule(limit=32), ManualTagPolicyRequestRequiredOwnerIdRule(message="manual tag policy request needs an entry"), ManualTagPolicyRequestOwnerIdLengthRule(max_length=86400), ManualTagPolicyRequestColumnLengthRule(max_length=16), ManualTagPolicyRequestRequiredCodeRule(message="manual tag policy request needs this field")],
    )


class ManualTagPolicyRequestStore(Protocol):
    """Keeps manual tag policy requests by code."""

    def find(self, code: str) -> ManualTagPolicyRequest | None: ...

    def save(self, item: ManualTagPolicyRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTagPolicyRequest]: ...


@dataclass
class MemoryManualTagPolicyRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTagPolicyRequest]
    order: list[str]

    def find(self, code: str) -> ManualTagPolicyRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTagPolicyRequest) -> None:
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

    def list(self) -> list[ManualTagPolicyRequest]:
        out: list[ManualTagPolicyRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_tag_policy_request_store() -> ManualTagPolicyRequestStore:
    return MemoryManualTagPolicyRequestStore(items={}, order=[])


@dataclass
class CachedManualTagPolicyRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTagPolicyRequestStore
    entries: dict[str, ManualTagPolicyRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTagPolicyRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTagPolicyRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTagPolicyRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTagPolicyRequest]:
        return self.inner.list()


def new_cached_manual_tag_policy_request_store(
    inner: MemoryManualTagPolicyRequestStore,
    ttl: int,
    clock: Clock,
) -> ManualTagPolicyRequestStore:
    return CachedManualTagPolicyRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTagPolicyRequestQuery:
    """Selects manual tag policy requests. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTagPolicyRequest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTagPolicyRequest]) -> list[ManualTagPolicyRequest]:
        matched: list[ManualTagPolicyRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_tag_policy_requests(
    store: ManualTagPolicyRequestStore,
    query: ManualTagPolicyRequestQuery,
) -> list[ManualTagPolicyRequest]:
    return query.apply(store.list())


@dataclass
class ManualTagPolicyRequestManager:
    """Moves manual tag policy requests through their life cycle and keeps a journal of what it did."""

    store: ManualTagPolicyRequestStore
    validator: ManualTagPolicyRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTagPolicyRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTagPolicyRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_manual_tag_policy_request_manager(
    store: ManualTagPolicyRequestStore,
    clock: Clock,
) -> ManualTagPolicyRequestManager:
    return ManualTagPolicyRequestManager(
        store=store,
        validator=default_manual_tag_policy_request_validator(),
        clock=clock,
        journal=[],
    )


def probe_manual_tag_policy_request() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-tag-policy-request")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_tag_policy_request_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def manual_tag_policy_request_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_regional_glossary_term_cycles_for_request(items: list[RegionalGlossaryTermCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_manual_tag_policy_requests_from_cycle(
    items: list[RegionalGlossaryTermCycle],
) -> list[ManualTagPolicyRequest]:
    out: list[ManualTagPolicyRequest] = []
    for item in items:
        derived = new_manual_tag_policy_request(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_manual_tag_policy_request(item: ManualTagPolicyRequest) -> float:
    return regional_glossary_term_cycle_weight(2, True)
