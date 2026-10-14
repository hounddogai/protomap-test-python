"""Pending consumer lag slots: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingConsumerLagSlotStatus(StrEnum):
    """Where a pending consumer lag slot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingConsumerLagSlot:
    """The record of a pending consumer lag slot and its current status."""

    code: str
    title: str
    freshness_hours: int
    retries: int
    column: str
    pinned: bool
    owner_id: str
    description: str
    status: PendingConsumerLagSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConsumerLagSlotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingConsumerLagSlotStatus) -> bool:
        match self.status:
            case PendingConsumerLagSlotStatus.OPEN:
                match next_:
                    case PendingConsumerLagSlotStatus.IN_REVIEW | PendingConsumerLagSlotStatus.REOPENED:
                        return True
                return False
            case PendingConsumerLagSlotStatus.IN_REVIEW:
                match next_:
                    case PendingConsumerLagSlotStatus.REOPENED | PendingConsumerLagSlotStatus.ARCHIVED:
                        return True
                return False
            case PendingConsumerLagSlotStatus.RESOLVED:
                return next_ == PendingConsumerLagSlotStatus.REOPENED
            case PendingConsumerLagSlotStatus.REOPENED:
                match next_:
                    case PendingConsumerLagSlotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingConsumerLagSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending consumer lag slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_value(self) -> float:
        return round(float(self.freshness_hours) * float(self.retries), 2)

    def copy(self) -> PendingConsumerLagSlot:
        return PendingConsumerLagSlot(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            retries=self.retries,
            column=self.column,
            pinned=self.pinned,
            owner_id=self.owner_id,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_consumer_lag_slot(code: str, title: str) -> PendingConsumerLagSlot:
    """Starts a pending consumer lag slot in status open."""
    return PendingConsumerLagSlot(
        code=code,
        title=title,
        freshness_hours=0,
        retries=0,
        column="",
        pinned=False,
        owner_id="",
        description="",
        status=PendingConsumerLagSlotStatus.OPEN,
    )


class PendingConsumerLagSlotRule(Protocol):
    """A rule a pending consumer lag slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingConsumerLagSlot) -> list[str]: ...


@dataclass
class PendingConsumerLagSlotCodePrefixRule:
    prefix: str

    def check(self, item: PendingConsumerLagSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingConsumerLagSlotRequiredColumnRule:
    message: str

    def check(self, item: PendingConsumerLagSlot) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsumerLagSlotOwnerIdLengthRule:
    max_length: int

    def check(self, item: PendingConsumerLagSlot) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingConsumerLagSlotFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: PendingConsumerLagSlot) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class PendingConsumerLagSlotRequiredOwnerIdRule:
    message: str

    def check(self, item: PendingConsumerLagSlot) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingConsumerLagSlotValidator:
    """Runs every rule of a pending consumer lag slot."""

    rules: list[PendingConsumerLagSlotRule]

    def validate(self, item: PendingConsumerLagSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingConsumerLagSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingConsumerLagSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_consumer_lag_slot_validator() -> PendingConsumerLagSlotValidator:
    return PendingConsumerLagSlotValidator(
        rules=[PendingConsumerLagSlotCodePrefixRule(prefix="Q"), PendingConsumerLagSlotRequiredColumnRule(message="pending consumer lag slot needs this field"), PendingConsumerLagSlotOwnerIdLengthRule(max_length=64), PendingConsumerLagSlotFreshnessHoursRangeRule(min=32, max=120), PendingConsumerLagSlotRequiredOwnerIdRule(message="pending consumer lag slot needs a value")],
    )


class PendingConsumerLagSlotStore(Protocol):
    """Keeps pending consumer lag slots by code."""

    def find(self, code: str) -> PendingConsumerLagSlot | None: ...

    def save(self, item: PendingConsumerLagSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConsumerLagSlot]: ...


@dataclass
class MemoryPendingConsumerLagSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConsumerLagSlot]
    order: list[str]

    def find(self, code: str) -> PendingConsumerLagSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConsumerLagSlot) -> None:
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

    def list(self) -> list[PendingConsumerLagSlot]:
        out: list[PendingConsumerLagSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_consumer_lag_slot_store() -> PendingConsumerLagSlotStore:
    return MemoryPendingConsumerLagSlotStore(items={}, order=[])


@dataclass
class CachedPendingConsumerLagSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConsumerLagSlotStore
    entries: dict[str, PendingConsumerLagSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConsumerLagSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConsumerLagSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConsumerLagSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConsumerLagSlot]:
        return self.inner.list()


def new_cached_pending_consumer_lag_slot_store(
    inner: MemoryPendingConsumerLagSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingConsumerLagSlotStore:
    return CachedPendingConsumerLagSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConsumerLagSlotQuery:
    """Selects pending consumer lag slots. Empty fields match all."""

    title: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConsumerLagSlot) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConsumerLagSlot]) -> list[PendingConsumerLagSlot]:
        matched: list[PendingConsumerLagSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_consumer_lag_slots(
    store: PendingConsumerLagSlotStore,
    query: PendingConsumerLagSlotQuery,
) -> list[PendingConsumerLagSlot]:
    return query.apply(store.list())


@dataclass
class PendingConsumerLagSlotView:
    """How screens and exports show a pending consumer lag slot."""

    code: str
    title: str
    freshness_hours: str
    retries: str
    column: str
    pinned: str
    owner_id_text: str
    description: str
    status_label: str


def to_pending_consumer_lag_slot_view(item: PendingConsumerLagSlot) -> PendingConsumerLagSlotView:
    return PendingConsumerLagSlotView(
        code=item.code,
        title=truncate(item.title, 64),
        freshness_hours=str(item.freshness_hours),
        retries=str(item.retries),
        column=item.column,
        pinned=f"{item.pinned}",
        owner_id_text=item.owner_id,
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_pending_consumer_lag_slot_views(items: list[PendingConsumerLagSlot]) -> list[PendingConsumerLagSlotView]:
    views: list[PendingConsumerLagSlotView] = []
    for item in items:
        views.append(to_pending_consumer_lag_slot_view(item))
    return views


def sum_pending_consumer_lag_slot_view(view: PendingConsumerLagSlotView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_retries = int(view.retries)
    return float(parsed_freshness_hours) + float(parsed_retries)


@dataclass
class PendingConsumerLagSlotReport:
    """Totals of pending consumer lag slots by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_pending_consumer_lag_slot_report(
    title: str,
    items: list[PendingConsumerLagSlot],
    clock: Clock,
) -> PendingConsumerLagSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingConsumerLagSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_consumer_lag_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_consumer_lag_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-consumer-lag-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_consumer_lag_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
