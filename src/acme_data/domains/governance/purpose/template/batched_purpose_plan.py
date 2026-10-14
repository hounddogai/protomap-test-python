"""Batched purpose plans: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class BatchedPurposePlanStatus(StrEnum):
    """Where a batched purpose plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedPurposePlan:
    """The record of a batched purpose plan and its current status."""

    code: str
    title: str
    duration_minutes: int
    rate: float
    locale: str
    active: bool
    approved: bool
    margin: float
    attempts: int
    pinned: bool
    status: BatchedPurposePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedPurposePlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedPurposePlanStatus) -> bool:
        match self.status:
            case BatchedPurposePlanStatus.REQUESTED:
                match next_:
                    case BatchedPurposePlanStatus.GRANTED:
                        return True
                return False
            case BatchedPurposePlanStatus.GRANTED:
                match next_:
                    case BatchedPurposePlanStatus.REVOKED | BatchedPurposePlanStatus.EXPIRED:
                        return True
                return False
            case BatchedPurposePlanStatus.REVOKED:
                match next_:
                    case BatchedPurposePlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedPurposePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched purpose plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(self.margin * float(self.attempts), 2)

    def copy(self) -> BatchedPurposePlan:
        return BatchedPurposePlan(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            rate=self.rate,
            locale=self.locale,
            active=self.active,
            approved=self.approved,
            margin=self.margin,
            attempts=self.attempts,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_purpose_plan(code: str, title: str) -> BatchedPurposePlan:
    """Starts a batched purpose plan in status requested."""
    return BatchedPurposePlan(
        code=code,
        title=title,
        duration_minutes=0,
        rate=0.0,
        locale="",
        active=False,
        approved=False,
        margin=0.0,
        attempts=0,
        pinned=False,
        status=BatchedPurposePlanStatus.REQUESTED,
    )


class BatchedPurposePlanRule(Protocol):
    """A rule a batched purpose plan must pass. Check returns its problems, or none."""

    def check(self, item: BatchedPurposePlan) -> list[str]: ...


@dataclass
class BatchedPurposePlanCodePrefixRule:
    prefix: str

    def check(self, item: BatchedPurposePlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedPurposePlanRateRangeRule:
    min: float
    max: float

    def check(self, item: BatchedPurposePlan) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class BatchedPurposePlanRequiredLocaleRule:
    message: str

    def check(self, item: BatchedPurposePlan) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedPurposePlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: BatchedPurposePlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class BatchedPurposePlanCodeLengthRule:
    max_length: int

    def check(self, item: BatchedPurposePlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedPurposePlanDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedPurposePlan) -> list[str]:
        value = item.duration_minutes
        if value < self.min or value > self.max:
            return [f"duration minutes {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedPurposePlanValidator:
    """Runs every rule of a batched purpose plan."""

    rules: list[BatchedPurposePlanRule]

    def validate(self, item: BatchedPurposePlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedPurposePlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedPurposePlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_purpose_plan_validator() -> BatchedPurposePlanValidator:
    return BatchedPurposePlanValidator(
        rules=[BatchedPurposePlanCodePrefixRule(prefix="OPS"), BatchedPurposePlanRateRangeRule(min=6.7, max=283.6), BatchedPurposePlanRequiredLocaleRule(message="batched purpose plan needs a value"), BatchedPurposePlanMarginRangeRule(min=4.9, max=4897.2), BatchedPurposePlanCodeLengthRule(max_length=1000), BatchedPurposePlanDurationMinutesRangeRule(min=32, max=255)],
    )


class BatchedPurposePlanStore(Protocol):
    """Keeps batched purpose plans by code."""

    def find(self, code: str) -> BatchedPurposePlan | None: ...

    def save(self, item: BatchedPurposePlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedPurposePlan]: ...


@dataclass
class MemoryBatchedPurposePlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedPurposePlan]
    order: list[str]

    def find(self, code: str) -> BatchedPurposePlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedPurposePlan) -> None:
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

    def list(self) -> list[BatchedPurposePlan]:
        out: list[BatchedPurposePlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_purpose_plan_store() -> BatchedPurposePlanStore:
    return MemoryBatchedPurposePlanStore(items={}, order=[])


@dataclass
class CachedBatchedPurposePlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedPurposePlanStore
    entries: dict[str, BatchedPurposePlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedPurposePlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedPurposePlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedPurposePlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedPurposePlan]:
        return self.inner.list()


def new_cached_batched_purpose_plan_store(
    inner: MemoryBatchedPurposePlanStore,
    ttl: int,
    clock: Clock,
) -> BatchedPurposePlanStore:
    return CachedBatchedPurposePlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedPurposePlanQuery:
    """Selects batched purpose plans. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedPurposePlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedPurposePlan]) -> list[BatchedPurposePlan]:
        matched: list[BatchedPurposePlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_purpose_plans(
    store: BatchedPurposePlanStore,
    query: BatchedPurposePlanQuery,
) -> list[BatchedPurposePlan]:
    return query.apply(store.list())


@dataclass
class BatchedPurposePlanView:
    """How screens and exports show a batched purpose plan."""

    code_text: str
    title: str
    duration_minutes: str
    rate: str
    locale: str
    active: str
    approved_text: str
    margin: str
    attempts_text: str
    pinned_text: str
    status_label: str


def to_batched_purpose_plan_view(item: BatchedPurposePlan) -> BatchedPurposePlanView:
    return BatchedPurposePlanView(
        code_text=truncate(item.code, 64),
        title=item.title,
        duration_minutes=str(item.duration_minutes),
        rate=format(item.rate, ".2f"),
        locale=item.locale,
        active=f"{item.active}",
        approved_text=f"{item.approved}",
        margin=format(item.margin, ".2f"),
        attempts_text=str(item.attempts),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_batched_purpose_plan_views(items: list[BatchedPurposePlan]) -> list[BatchedPurposePlanView]:
    views: list[BatchedPurposePlanView] = []
    for item in items:
        views.append(to_batched_purpose_plan_view(item))
    return views


def sum_batched_purpose_plan_view(view: BatchedPurposePlanView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_rate = float(view.rate)
    parsed_margin = float(view.margin)
    return float(parsed_duration_minutes) + parsed_rate + parsed_margin


@dataclass
class BatchedPurposePlanCoordinator:
    """Moves batched purpose plans through their life cycle and keeps a journal of what it did."""

    store: BatchedPurposePlanStore
    validator: BatchedPurposePlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedPurposePlanStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched purpose plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedPurposePlanStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_batched_purpose_plan_coordinator(
    store: BatchedPurposePlanStore,
    clock: Clock,
) -> BatchedPurposePlanCoordinator:
    return BatchedPurposePlanCoordinator(
        store=store,
        validator=default_batched_purpose_plan_validator(),
        clock=clock,
        journal=[],
    )


def batched_purpose_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def batched_purpose_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def batched_purpose_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600
