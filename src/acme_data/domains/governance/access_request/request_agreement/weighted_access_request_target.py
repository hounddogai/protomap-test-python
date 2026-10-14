"""Weighted access request targets: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedAccessRequestTargetStatus(StrEnum):
    """Where a weighted access request target is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class WeightedAccessRequestTarget:
    """A weighted access request target as the access request team keeps it."""

    code: str
    name: str
    priority: int
    dataset_id: str
    owner_id: str
    archived: bool
    watermark: int
    version: int
    grace_days: int
    starts_at: int
    status: WeightedAccessRequestTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedAccessRequestTargetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: WeightedAccessRequestTargetStatus) -> bool:
        match self.status:
            case WeightedAccessRequestTargetStatus.DRAFT:
                match next_:
                    case WeightedAccessRequestTargetStatus.ACTIVE | WeightedAccessRequestTargetStatus.CLOSED:
                        return True
                return False
            case WeightedAccessRequestTargetStatus.PENDING:
                return next_ == WeightedAccessRequestTargetStatus.ACTIVE or next_ == WeightedAccessRequestTargetStatus.SUSPENDED
            case WeightedAccessRequestTargetStatus.ACTIVE:
                match next_:
                    case WeightedAccessRequestTargetStatus.SUSPENDED:
                        return True
                return False
            case WeightedAccessRequestTargetStatus.SUSPENDED:
                match next_:
                    case WeightedAccessRequestTargetStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedAccessRequestTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted access request target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.grace_days) * float(self.starts_at), 2)

    def copy(self) -> WeightedAccessRequestTarget:
        return WeightedAccessRequestTarget(
            code=self.code,
            name=self.name,
            priority=self.priority,
            dataset_id=self.dataset_id,
            owner_id=self.owner_id,
            archived=self.archived,
            watermark=self.watermark,
            version=self.version,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_access_request_target(code: str, name: str) -> WeightedAccessRequestTarget:
    """Starts a weighted access request target in status draft."""
    return WeightedAccessRequestTarget(
        code=code,
        name=name,
        priority=0,
        dataset_id="",
        owner_id="",
        archived=False,
        watermark=0,
        version=0,
        grace_days=0,
        starts_at=0,
        status=WeightedAccessRequestTargetStatus.DRAFT,
    )


class WeightedAccessRequestTargetRule(Protocol):
    """A rule a weighted access request target must pass. Check returns its problems, or none."""

    def check(self, item: WeightedAccessRequestTarget) -> list[str]: ...


@dataclass
class WeightedAccessRequestTargetPriorityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedAccessRequestTarget) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedAccessRequestTargetOwnerIdLengthRule:
    max_length: int

    def check(self, item: WeightedAccessRequestTarget) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedAccessRequestTargetRequiredOwnerIdRule:
    message: str

    def check(self, item: WeightedAccessRequestTarget) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedAccessRequestTargetAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: WeightedAccessRequestTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is blocked"]
        return []


@dataclass
class WeightedAccessRequestTargetCodePrefixRule:
    prefix: str

    def check(self, item: WeightedAccessRequestTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedAccessRequestTargetValidator:
    """Runs every rule of a weighted access request target."""

    rules: list[WeightedAccessRequestTargetRule]

    def validate(self, item: WeightedAccessRequestTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedAccessRequestTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedAccessRequestTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_access_request_target_validator() -> WeightedAccessRequestTargetValidator:
    return WeightedAccessRequestTargetValidator(
        rules=[WeightedAccessRequestTargetPriorityRangeRule(min=120, max=120), WeightedAccessRequestTargetOwnerIdLengthRule(max_length=80), WeightedAccessRequestTargetRequiredOwnerIdRule(message="weighted access request target needs an entry"), WeightedAccessRequestTargetAllowedDatasetIdRule(allowed=["pending"]), WeightedAccessRequestTargetCodePrefixRule(prefix="Q")],
    )


class WeightedAccessRequestTargetStore(Protocol):
    """Keeps weighted access request targets by code."""

    def find(self, code: str) -> WeightedAccessRequestTarget | None: ...

    def save(self, item: WeightedAccessRequestTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedAccessRequestTarget]: ...


@dataclass
class MemoryWeightedAccessRequestTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedAccessRequestTarget]
    order: list[str]

    def find(self, code: str) -> WeightedAccessRequestTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedAccessRequestTarget) -> None:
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

    def list(self) -> list[WeightedAccessRequestTarget]:
        out: list[WeightedAccessRequestTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_access_request_target_store() -> WeightedAccessRequestTargetStore:
    return MemoryWeightedAccessRequestTargetStore(items={}, order=[])


@dataclass
class CachedWeightedAccessRequestTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedAccessRequestTargetStore
    entries: dict[str, WeightedAccessRequestTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedAccessRequestTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedAccessRequestTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedAccessRequestTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedAccessRequestTarget]:
        return self.inner.list()


def new_cached_weighted_access_request_target_store(
    inner: MemoryWeightedAccessRequestTargetStore,
    ttl: int,
    clock: Clock,
) -> WeightedAccessRequestTargetStore:
    return CachedWeightedAccessRequestTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedAccessRequestTargetQuery:
    """Selects weighted access request targets. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedAccessRequestTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedAccessRequestTarget]) -> list[WeightedAccessRequestTarget]:
        matched: list[WeightedAccessRequestTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_access_request_targets(
    store: WeightedAccessRequestTargetStore,
    query: WeightedAccessRequestTargetQuery,
) -> list[WeightedAccessRequestTarget]:
    return query.apply(store.list())


@dataclass
class WeightedAccessRequestTargetView:
    """How screens and exports show a weighted access request target."""

    code: str
    name: str
    priority: str
    dataset_id: str
    owner_id_text: str
    archived: str
    watermark: str
    version: str
    grace_days: str
    starts_at: str
    status_label: str


def to_weighted_access_request_target_view(item: WeightedAccessRequestTarget) -> WeightedAccessRequestTargetView:
    return WeightedAccessRequestTargetView(
        code=item.code,
        name=truncate(item.name, 40),
        priority=str(item.priority),
        dataset_id=truncate(item.dataset_id, 64),
        owner_id_text=item.owner_id,
        archived=f"{item.archived}",
        watermark=str(item.watermark),
        version=str(item.version),
        grace_days=str(item.grace_days),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_access_request_target_views(
    items: list[WeightedAccessRequestTarget],
) -> list[WeightedAccessRequestTargetView]:
    views: list[WeightedAccessRequestTargetView] = []
    for item in items:
        views.append(to_weighted_access_request_target_view(item))
    return views


def sum_weighted_access_request_target_view(view: WeightedAccessRequestTargetView) -> float:
    parsed_priority = int(view.priority)
    parsed_watermark = int(view.watermark)
    parsed_version = int(view.version)
    return float(parsed_priority) + float(parsed_watermark) + float(parsed_version)


@dataclass
class WeightedAccessRequestTargetWorkflow:
    """Moves weighted access request targets through their life cycle and keeps a journal of what it did."""

    store: WeightedAccessRequestTargetStore
    validator: WeightedAccessRequestTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted access request target {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedAccessRequestTargetStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted access request target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedAccessRequestTargetStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_access_request_target_workflow(
    store: WeightedAccessRequestTargetStore,
    clock: Clock,
) -> WeightedAccessRequestTargetWorkflow:
    return WeightedAccessRequestTargetWorkflow(
        store=store,
        validator=default_weighted_access_request_target_validator(),
        clock=clock,
        journal=[],
    )


def weighted_access_request_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def weighted_access_request_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_weighted_access_request_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-access-request-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
