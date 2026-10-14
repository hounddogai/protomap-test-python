"""Access request policies: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AccessRequestPolicyStatus(StrEnum):
    """Where a access request policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AccessRequestPolicy:
    """A access request policy as the access request team keeps it."""

    code: str
    name: str
    threshold: float
    floor_value: float
    visible: bool
    drift: float
    ends_at: int
    active: bool
    sample_rate: float
    source: str
    status: AccessRequestPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestPolicyStatus) -> bool:
        match self.status:
            case AccessRequestPolicyStatus.DRAFT:
                return next_ == AccessRequestPolicyStatus.PENDING or next_ == AccessRequestPolicyStatus.ACTIVE
            case AccessRequestPolicyStatus.PENDING:
                return next_ == AccessRequestPolicyStatus.ACTIVE
            case AccessRequestPolicyStatus.ACTIVE:
                match next_:
                    case AccessRequestPolicyStatus.CLOSED:
                        return True
                return False
            case AccessRequestPolicyStatus.SUSPENDED:
                match next_:
                    case AccessRequestPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_value(self) -> float:
        return round(self.sample_rate * self.threshold, 2)

    def copy(self) -> AccessRequestPolicy:
        return AccessRequestPolicy(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            floor_value=self.floor_value,
            visible=self.visible,
            drift=self.drift,
            ends_at=self.ends_at,
            active=self.active,
            sample_rate=self.sample_rate,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_access_request_policy(code: str, name: str) -> AccessRequestPolicy:
    """Starts a access request policy in status draft."""
    return AccessRequestPolicy(
        code=code,
        name=name,
        threshold=0.0,
        floor_value=0.0,
        visible=False,
        drift=0.0,
        ends_at=0,
        active=False,
        sample_rate=0.0,
        source="",
        status=AccessRequestPolicyStatus.DRAFT,
    )


class AccessRequestPolicyRule(Protocol):
    """A rule a access request policy must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestPolicy) -> list[str]: ...


@dataclass
class AccessRequestPolicyThresholdRangeRule:
    min: float
    max: float

    def check(self, item: AccessRequestPolicy) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class AccessRequestPolicySourceLengthRule:
    max_length: int

    def check(self, item: AccessRequestPolicy) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestPolicyRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestPolicyRequiredNameRule:
    message: str

    def check(self, item: AccessRequestPolicy) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestPolicyValidator:
    """Runs every rule of a access request policy."""

    rules: list[AccessRequestPolicyRule]

    def validate(self, item: AccessRequestPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AccessRequestPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_policy_validator() -> AccessRequestPolicyValidator:
    return AccessRequestPolicyValidator(
        rules=[AccessRequestPolicyThresholdRangeRule(min=6.6, max=2946.2), AccessRequestPolicySourceLengthRule(max_length=86400), AccessRequestPolicyRequiredCodeRule(message="access request policy needs this field"), AccessRequestPolicyRequiredNameRule(message="access request policy needs a value")],
    )


class AccessRequestPolicyStore(Protocol):
    """Keeps access request policies by code."""

    def find(self, code: str) -> AccessRequestPolicy | None: ...

    def save(self, item: AccessRequestPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestPolicy]: ...


@dataclass
class MemoryAccessRequestPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestPolicy]
    order: list[str]

    def find(self, code: str) -> AccessRequestPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestPolicy) -> None:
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

    def list(self) -> list[AccessRequestPolicy]:
        out: list[AccessRequestPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_policy_store() -> AccessRequestPolicyStore:
    return MemoryAccessRequestPolicyStore(items={}, order=[])


@dataclass
class CachedAccessRequestPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestPolicyStore
    entries: dict[str, AccessRequestPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestPolicy]:
        return self.inner.list()


def new_cached_access_request_policy_store(
    inner: MemoryAccessRequestPolicyStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestPolicyStore:
    return CachedAccessRequestPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestPolicyQuery:
    """Selects access request policies. Empty fields match all."""

    source: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestPolicy) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestPolicy]) -> list[AccessRequestPolicy]:
        matched: list[AccessRequestPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_policies(
    store: AccessRequestPolicyStore,
    query: AccessRequestPolicyQuery,
) -> list[AccessRequestPolicy]:
    return query.apply(store.list())


@dataclass
class AccessRequestPolicyView:
    """How screens and exports show a access request policy."""

    code: str
    name_text: str
    threshold: str
    floor_value: str
    visible: str
    drift_text: str
    ends_at_text: str
    active: str
    sample_rate_text: str
    source: str
    status_label: str


def to_access_request_policy_view(item: AccessRequestPolicy) -> AccessRequestPolicyView:
    return AccessRequestPolicyView(
        code=item.code,
        name_text=item.name,
        threshold=format(item.threshold, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        visible=f"{item.visible}",
        drift_text=format(item.drift, ".2f"),
        ends_at_text=str(item.ends_at),
        active=f"{item.active}",
        sample_rate_text=format(item.sample_rate, ".2f"),
        source=truncate(item.source, 120),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_policy_views(items: list[AccessRequestPolicy]) -> list[AccessRequestPolicyView]:
    views: list[AccessRequestPolicyView] = []
    for item in items:
        views.append(to_access_request_policy_view(item))
    return views


def sum_access_request_policy_view(view: AccessRequestPolicyView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_floor_value = float(view.floor_value)
    parsed_drift = float(view.drift_text)
    return parsed_threshold + parsed_floor_value + parsed_drift


@dataclass
class AccessRequestPolicyService:
    """Moves access request policies through their life cycle and keeps a journal of what it did."""

    store: AccessRequestPolicyStore
    validator: AccessRequestPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_access_request_policy_service(store: AccessRequestPolicyStore, clock: Clock) -> AccessRequestPolicyService:
    return AccessRequestPolicyService(
        store=store,
        validator=default_access_request_policy_validator(),
        clock=clock,
        journal=[],
    )


def merge_access_request_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_access_request_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
