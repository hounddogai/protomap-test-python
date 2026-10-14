"""Fallback chargeback ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class FallbackChargebackLedgerStatus(StrEnum):
    """Where a fallback chargeback ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackChargebackLedger:
    """A fallback chargeback ledger as the chargeback team keeps it."""

    code: str
    title: str
    schema_version: int
    window_days: int
    revision: int
    discount: float
    segment: str
    watermark: int
    active: bool
    row_count: int
    duration_minutes: int
    status: FallbackChargebackLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackChargebackLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackChargebackLedgerStatus) -> bool:
        match self.status:
            case FallbackChargebackLedgerStatus.REQUESTED:
                return next_ == FallbackChargebackLedgerStatus.REVOKED
            case FallbackChargebackLedgerStatus.GRANTED:
                match next_:
                    case FallbackChargebackLedgerStatus.REVOKED | FallbackChargebackLedgerStatus.EXPIRED:
                        return True
                return False
            case FallbackChargebackLedgerStatus.REVOKED:
                match next_:
                    case FallbackChargebackLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackChargebackLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback chargeback ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(float(self.window_days) * float(self.watermark), 2)

    def copy(self) -> FallbackChargebackLedger:
        return FallbackChargebackLedger(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            window_days=self.window_days,
            revision=self.revision,
            discount=self.discount,
            segment=self.segment,
            watermark=self.watermark,
            active=self.active,
            row_count=self.row_count,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_chargeback_ledger(code: str, title: str) -> FallbackChargebackLedger:
    """Starts a fallback chargeback ledger in status requested."""
    return FallbackChargebackLedger(
        code=code,
        title=title,
        schema_version=0,
        window_days=0,
        revision=0,
        discount=0.0,
        segment="",
        watermark=0,
        active=False,
        row_count=0,
        duration_minutes=0,
        status=FallbackChargebackLedgerStatus.REQUESTED,
    )


class FallbackChargebackLedgerRule(Protocol):
    """A rule a fallback chargeback ledger must pass. Check returns its problems, or none."""

    def check(self, item: FallbackChargebackLedger) -> list[str]: ...


@dataclass
class FallbackChargebackLedgerWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackChargebackLedger) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class FallbackChargebackLedgerRequiredTitleRule:
    message: str

    def check(self, item: FallbackChargebackLedger) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackLedgerRequiredSegmentRule:
    message: str

    def check(self, item: FallbackChargebackLedger) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackChargebackLedgerSegmentLengthRule:
    max_length: int

    def check(self, item: FallbackChargebackLedger) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackChargebackLedgerDiscountRangeRule:
    min: float
    max: float

    def check(self, item: FallbackChargebackLedger) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackChargebackLedgerValidator:
    """Runs every rule of a fallback chargeback ledger."""

    rules: list[FallbackChargebackLedgerRule]

    def validate(self, item: FallbackChargebackLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackChargebackLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackChargebackLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_chargeback_ledger_validator() -> FallbackChargebackLedgerValidator:
    return FallbackChargebackLedgerValidator(
        rules=[FallbackChargebackLedgerWindowDaysRangeRule(min=1000, max=1000), FallbackChargebackLedgerRequiredTitleRule(message="fallback chargeback ledger needs a value"), FallbackChargebackLedgerRequiredSegmentRule(message="fallback chargeback ledger needs an entry"), FallbackChargebackLedgerSegmentLengthRule(max_length=16), FallbackChargebackLedgerDiscountRangeRule(min=3.3, max=1933.4)],
    )


class FallbackChargebackLedgerStore(Protocol):
    """Keeps fallback chargeback ledgers by code."""

    def find(self, code: str) -> FallbackChargebackLedger | None: ...

    def save(self, item: FallbackChargebackLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackChargebackLedger]: ...


@dataclass
class MemoryFallbackChargebackLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackChargebackLedger]
    order: list[str]

    def find(self, code: str) -> FallbackChargebackLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackChargebackLedger) -> None:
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

    def list(self) -> list[FallbackChargebackLedger]:
        out: list[FallbackChargebackLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_chargeback_ledger_store() -> FallbackChargebackLedgerStore:
    return MemoryFallbackChargebackLedgerStore(items={}, order=[])


@dataclass
class CachedFallbackChargebackLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackChargebackLedgerStore
    entries: dict[str, FallbackChargebackLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackChargebackLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackChargebackLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackChargebackLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackChargebackLedger]:
        return self.inner.list()


def new_cached_fallback_chargeback_ledger_store(
    inner: MemoryFallbackChargebackLedgerStore,
    ttl: int,
    clock: Clock,
) -> FallbackChargebackLedgerStore:
    return CachedFallbackChargebackLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackChargebackLedgerQuery:
    """Selects fallback chargeback ledgers. Empty fields match all."""

    segment: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackChargebackLedger) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackChargebackLedger]) -> list[FallbackChargebackLedger]:
        matched: list[FallbackChargebackLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_chargeback_ledgers(
    store: FallbackChargebackLedgerStore,
    query: FallbackChargebackLedgerQuery,
) -> list[FallbackChargebackLedger]:
    return query.apply(store.list())


@dataclass
class FallbackChargebackLedgerView:
    """How screens and exports show a fallback chargeback ledger."""

    code: str
    title_text: str
    schema_version: str
    window_days: str
    revision: str
    discount_text: str
    segment: str
    watermark_text: str
    active: str
    row_count_text: str
    duration_minutes: str
    status_label: str


def to_fallback_chargeback_ledger_view(item: FallbackChargebackLedger) -> FallbackChargebackLedgerView:
    return FallbackChargebackLedgerView(
        code=item.code,
        title_text=item.title,
        schema_version=str(item.schema_version),
        window_days=str(item.window_days),
        revision=str(item.revision),
        discount_text=format(item.discount, ".2f"),
        segment=item.segment,
        watermark_text=str(item.watermark),
        active=f"{item.active}",
        row_count_text=str(item.row_count),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_chargeback_ledger_views(
    items: list[FallbackChargebackLedger],
) -> list[FallbackChargebackLedgerView]:
    views: list[FallbackChargebackLedgerView] = []
    for item in items:
        views.append(to_fallback_chargeback_ledger_view(item))
    return views


def sum_fallback_chargeback_ledger_view(view: FallbackChargebackLedgerView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days)
    parsed_revision = int(view.revision)
    return float(parsed_schema_version) + float(parsed_window_days) + float(parsed_revision)


@dataclass
class FallbackChargebackLedgerManager:
    """Moves fallback chargeback ledgers through their life cycle and keeps a journal of what it did."""

    store: FallbackChargebackLedgerStore
    validator: FallbackChargebackLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback chargeback ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackChargebackLedgerStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback chargeback ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackChargebackLedgerStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_fallback_chargeback_ledger_manager(
    store: FallbackChargebackLedgerStore,
    clock: Clock,
) -> FallbackChargebackLedgerManager:
    return FallbackChargebackLedgerManager(
        store=store,
        validator=default_fallback_chargeback_ledger_validator(),
        clock=clock,
        journal=[],
    )


def fallback_chargeback_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def fallback_chargeback_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.21
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
