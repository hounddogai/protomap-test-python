"""Fallback access request ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class FallbackAccessRequestLedgerStatus(StrEnum):
    """Where a fallback access request ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class FallbackAccessRequestLedger:
    """A fallback access request ledger. Its code is unique within a tenant."""

    code: str
    label: str
    accuracy: float
    freshness_hours: int
    amount: float
    locale: str
    owner_id: str
    channel: str
    visible: bool
    segment: str
    status: FallbackAccessRequestLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestLedgerStatus) -> bool:
        match self.status:
            case FallbackAccessRequestLedgerStatus.OPEN:
                match next_:
                    case FallbackAccessRequestLedgerStatus.IN_REVIEW:
                        return True
                return False
            case FallbackAccessRequestLedgerStatus.IN_REVIEW:
                return next_ == FallbackAccessRequestLedgerStatus.REOPENED
            case FallbackAccessRequestLedgerStatus.RESOLVED:
                match next_:
                    case FallbackAccessRequestLedgerStatus.REOPENED | FallbackAccessRequestLedgerStatus.ARCHIVED:
                        return True
                return False
            case FallbackAccessRequestLedgerStatus.REOPENED:
                match next_:
                    case FallbackAccessRequestLedgerStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackAccessRequestLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_volume(self) -> float:
        return round(self.amount * float(self.freshness_hours), 2)

    def copy(self) -> FallbackAccessRequestLedger:
        return FallbackAccessRequestLedger(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            freshness_hours=self.freshness_hours,
            amount=self.amount,
            locale=self.locale,
            owner_id=self.owner_id,
            channel=self.channel,
            visible=self.visible,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_fallback_access_request_ledger(code: str, label: str) -> FallbackAccessRequestLedger:
    """Starts a fallback access request ledger in status open."""
    return FallbackAccessRequestLedger(
        code=code,
        label=label,
        accuracy=0.0,
        freshness_hours=0,
        amount=0.0,
        locale="",
        owner_id="",
        channel="",
        visible=False,
        segment="",
        status=FallbackAccessRequestLedgerStatus.OPEN,
    )


class FallbackAccessRequestLedgerRule(Protocol):
    """A rule a fallback access request ledger must pass. Check returns its problems, or none."""

    def check(self, item: FallbackAccessRequestLedger) -> list[str]: ...


@dataclass
class FallbackAccessRequestLedgerAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: FallbackAccessRequestLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is blocked"]
        return []


@dataclass
class FallbackAccessRequestLedgerAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: FallbackAccessRequestLedger) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackAccessRequestLedgerVisibleGuardRule:
    limit: float

    def check(self, item: FallbackAccessRequestLedger) -> list[str]:
        if item.visible and item.accuracy > self.limit:
            return [f"accuracy {item.accuracy} exceeds {self.limit} while visible"]
        return []


@dataclass
class FallbackAccessRequestLedgerCodePrefixRule:
    prefix: str

    def check(self, item: FallbackAccessRequestLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackAccessRequestLedgerValidator:
    """Runs every rule of a fallback access request ledger."""

    rules: list[FallbackAccessRequestLedgerRule]

    def validate(self, item: FallbackAccessRequestLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackAccessRequestLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackAccessRequestLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_access_request_ledger_validator() -> FallbackAccessRequestLedgerValidator:
    return FallbackAccessRequestLedgerValidator(
        rules=[FallbackAccessRequestLedgerAllowedSegmentRule(allowed=["pending"]), FallbackAccessRequestLedgerAccuracyRangeRule(min=2.1, max=2865.1), FallbackAccessRequestLedgerVisibleGuardRule(limit=3.8), FallbackAccessRequestLedgerCodePrefixRule(prefix="OPS")],
    )


class FallbackAccessRequestLedgerStore(Protocol):
    """Keeps fallback access request ledgers by code."""

    def find(self, code: str) -> FallbackAccessRequestLedger | None: ...

    def save(self, item: FallbackAccessRequestLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackAccessRequestLedger]: ...


@dataclass
class MemoryFallbackAccessRequestLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackAccessRequestLedger]
    order: list[str]

    def find(self, code: str) -> FallbackAccessRequestLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackAccessRequestLedger) -> None:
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

    def list(self) -> list[FallbackAccessRequestLedger]:
        out: list[FallbackAccessRequestLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_access_request_ledger_store() -> FallbackAccessRequestLedgerStore:
    return MemoryFallbackAccessRequestLedgerStore(items={}, order=[])


@dataclass
class CachedFallbackAccessRequestLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackAccessRequestLedgerStore
    entries: dict[str, FallbackAccessRequestLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackAccessRequestLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackAccessRequestLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackAccessRequestLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackAccessRequestLedger]:
        return self.inner.list()


def new_cached_fallback_access_request_ledger_store(
    inner: MemoryFallbackAccessRequestLedgerStore,
    ttl: int,
    clock: Clock,
) -> FallbackAccessRequestLedgerStore:
    return CachedFallbackAccessRequestLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackAccessRequestLedgerQuery:
    """Selects fallback access request ledgers. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackAccessRequestLedger) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackAccessRequestLedger]) -> list[FallbackAccessRequestLedger]:
        matched: list[FallbackAccessRequestLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_access_request_ledgers(
    store: FallbackAccessRequestLedgerStore,
    query: FallbackAccessRequestLedgerQuery,
) -> list[FallbackAccessRequestLedger]:
    return query.apply(store.list())


@dataclass
class FallbackAccessRequestLedgerView:
    """How screens and exports show a fallback access request ledger."""

    code: str
    label_text: str
    accuracy: str
    freshness_hours_text: str
    amount: str
    locale: str
    owner_id: str
    channel: str
    visible_text: str
    segment: str
    status_label: str


def to_fallback_access_request_ledger_view(item: FallbackAccessRequestLedger) -> FallbackAccessRequestLedgerView:
    return FallbackAccessRequestLedgerView(
        code=item.code,
        label_text=truncate(item.label, 64),
        accuracy=format(item.accuracy, ".2f"),
        freshness_hours_text=str(item.freshness_hours),
        amount=format(item.amount, ".2f"),
        locale=truncate(item.locale, 64),
        owner_id=item.owner_id,
        channel=item.channel,
        visible_text=f"{item.visible}",
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_access_request_ledger_views(
    items: list[FallbackAccessRequestLedger],
) -> list[FallbackAccessRequestLedgerView]:
    views: list[FallbackAccessRequestLedgerView] = []
    for item in items:
        views.append(to_fallback_access_request_ledger_view(item))
    return views


def sum_fallback_access_request_ledger_view(view: FallbackAccessRequestLedgerView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_amount = float(view.amount)
    return parsed_accuracy + float(parsed_freshness_hours) + parsed_amount


@dataclass
class FallbackAccessRequestLedgerCoordinator:
    """Moves fallback access request ledgers through their life cycle and keeps a journal of what it did."""

    store: FallbackAccessRequestLedgerStore
    validator: FallbackAccessRequestLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackAccessRequestLedgerStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback access request ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackAccessRequestLedgerStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_fallback_access_request_ledger_coordinator(
    store: FallbackAccessRequestLedgerStore,
    clock: Clock,
) -> FallbackAccessRequestLedgerCoordinator:
    return FallbackAccessRequestLedgerCoordinator(
        store=store,
        validator=default_fallback_access_request_ledger_validator(),
        clock=clock,
        journal=[],
    )


def classify_fallback_access_request_ledger(score: float) -> str:
    """Names the band a fallback access request ledger score falls in."""
    if score < 29.4:
        return "high"
    if score < 36.6:
        return "medium"
    if score < 50.6:
        return "ok"
    return "watch"


def fallback_access_request_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49130.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49130.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_access_request_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.28
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
