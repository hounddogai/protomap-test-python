"""Strict shadow ledgers: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class StrictShadowLedgerStatus(StrEnum):
    """Where a strict shadow ledger is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictShadowLedger:
    """The record of a strict shadow ledger and its current status."""

    code: str
    label: str
    limit: int
    discount: float
    drift: float
    expires_at: int
    sample_rate: float
    status: StrictShadowLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictShadowLedgerStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictShadowLedgerStatus) -> bool:
        match self.status:
            case StrictShadowLedgerStatus.OPEN:
                return next_ == StrictShadowLedgerStatus.REOPENED
            case StrictShadowLedgerStatus.IN_REVIEW:
                return next_ == StrictShadowLedgerStatus.REOPENED
            case StrictShadowLedgerStatus.RESOLVED:
                match next_:
                    case StrictShadowLedgerStatus.REOPENED:
                        return True
                return False
            case StrictShadowLedgerStatus.REOPENED:
                return next_ == StrictShadowLedgerStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictShadowLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict shadow ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.discount + self.drift, 2)

    def copy(self) -> StrictShadowLedger:
        return StrictShadowLedger(
            code=self.code,
            label=self.label,
            limit=self.limit,
            discount=self.discount,
            drift=self.drift,
            expires_at=self.expires_at,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_shadow_ledger(code: str, label: str) -> StrictShadowLedger:
    """Starts a strict shadow ledger in status open."""
    return StrictShadowLedger(
        code=code,
        label=label,
        limit=0,
        discount=0.0,
        drift=0.0,
        expires_at=0,
        sample_rate=0.0,
        status=StrictShadowLedgerStatus.OPEN,
    )


class StrictShadowLedgerRule(Protocol):
    """A rule a strict shadow ledger must pass. Check returns its problems, or none."""

    def check(self, item: StrictShadowLedger) -> list[str]: ...


@dataclass
class StrictShadowLedgerDiscountRangeRule:
    min: float
    max: float

    def check(self, item: StrictShadowLedger) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictShadowLedgerDriftRangeRule:
    min: float
    max: float

    def check(self, item: StrictShadowLedger) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictShadowLedgerLimitRangeRule:
    min: int
    max: int

    def check(self, item: StrictShadowLedger) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class StrictShadowLedgerCodeLengthRule:
    max_length: int

    def check(self, item: StrictShadowLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictShadowLedgerValidator:
    """Runs every rule of a strict shadow ledger."""

    rules: list[StrictShadowLedgerRule]

    def validate(self, item: StrictShadowLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictShadowLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictShadowLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_shadow_ledger_validator() -> StrictShadowLedgerValidator:
    return StrictShadowLedgerValidator(
        rules=[StrictShadowLedgerDiscountRangeRule(min=4.0, max=1383.7), StrictShadowLedgerDriftRangeRule(min=7.3, max=3564.9), StrictShadowLedgerLimitRangeRule(min=1000, max=3600), StrictShadowLedgerCodeLengthRule(max_length=255)],
    )


class StrictShadowLedgerStore(Protocol):
    """Keeps strict shadow ledgers by code."""

    def find(self, code: str) -> StrictShadowLedger | None: ...

    def save(self, item: StrictShadowLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictShadowLedger]: ...


@dataclass
class MemoryStrictShadowLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictShadowLedger]
    order: list[str]

    def find(self, code: str) -> StrictShadowLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictShadowLedger) -> None:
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

    def list(self) -> list[StrictShadowLedger]:
        out: list[StrictShadowLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_shadow_ledger_store() -> StrictShadowLedgerStore:
    return MemoryStrictShadowLedgerStore(items={}, order=[])


@dataclass
class CachedStrictShadowLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictShadowLedgerStore
    entries: dict[str, StrictShadowLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictShadowLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictShadowLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictShadowLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictShadowLedger]:
        return self.inner.list()


def new_cached_strict_shadow_ledger_store(
    inner: MemoryStrictShadowLedgerStore,
    ttl: int,
    clock: Clock,
) -> StrictShadowLedgerStore:
    return CachedStrictShadowLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictShadowLedgerQuery:
    """Selects strict shadow ledgers. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictShadowLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictShadowLedger]) -> list[StrictShadowLedger]:
        matched: list[StrictShadowLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_shadow_ledgers(
    store: StrictShadowLedgerStore,
    query: StrictShadowLedgerQuery,
) -> list[StrictShadowLedger]:
    return query.apply(store.list())


@dataclass
class StrictShadowLedgerView:
    """How screens and exports show a strict shadow ledger."""

    code: str
    label: str
    limit_text: str
    discount_text: str
    drift_text: str
    expires_at: str
    sample_rate: str
    status_label: str


def to_strict_shadow_ledger_view(item: StrictShadowLedger) -> StrictShadowLedgerView:
    return StrictShadowLedgerView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 40),
        limit_text=str(item.limit),
        discount_text=format(item.discount, ".2f"),
        drift_text=format(item.drift, ".2f"),
        expires_at=str(item.expires_at),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_shadow_ledger_views(items: list[StrictShadowLedger]) -> list[StrictShadowLedgerView]:
    views: list[StrictShadowLedgerView] = []
    for item in items:
        views.append(to_strict_shadow_ledger_view(item))
    return views


def sum_strict_shadow_ledger_view(view: StrictShadowLedgerView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_discount = float(view.discount_text)
    parsed_drift = float(view.drift_text)
    return float(parsed_limit) + parsed_discount + parsed_drift


@dataclass
class StrictShadowLedgerCoordinator:
    """Moves strict shadow ledgers through their life cycle and keeps a journal of what it did."""

    store: StrictShadowLedgerStore
    validator: StrictShadowLedgerValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict shadow ledger {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictShadowLedgerStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict shadow ledger {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictShadowLedgerStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_shadow_ledger_coordinator(
    store: StrictShadowLedgerStore,
    clock: Clock,
) -> StrictShadowLedgerCoordinator:
    return StrictShadowLedgerCoordinator(
        store=store,
        validator=default_strict_shadow_ledger_validator(),
        clock=clock,
        journal=[],
    )


def strict_shadow_ledger_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_strict_shadow_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
