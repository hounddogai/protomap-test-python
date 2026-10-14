"""Strict metric ledgers: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.summary.exposure_entry import ExposureEntry, exposure_entry_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StrictMetricLedgerStatus(StrEnum):
    """Where a strict metric ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictMetricLedger:
    """A strict metric ledger as the metric team keeps it."""

    code: str
    title: str
    sequence: int
    margin: float
    pinned: bool
    phone: str
    minimum: float
    unit: str
    feature_name: str
    cost: float
    contact_email: str
    status: StrictMetricLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricLedgerStatus) -> bool:
        match self.status:
            case StrictMetricLedgerStatus.DRAFT:
                match next_:
                    case StrictMetricLedgerStatus.PENDING:
                        return True
                return False
            case StrictMetricLedgerStatus.PENDING:
                match next_:
                    case StrictMetricLedgerStatus.ACTIVE | StrictMetricLedgerStatus.CLOSED:
                        return True
                return False
            case StrictMetricLedgerStatus.ACTIVE:
                return next_ == StrictMetricLedgerStatus.SUSPENDED or next_ == StrictMetricLedgerStatus.CLOSED
            case StrictMetricLedgerStatus.SUSPENDED:
                match next_:
                    case StrictMetricLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMetricLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict metric ledger'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.sequence) - self.cost, 2)

    def copy(self) -> StrictMetricLedger:
        return StrictMetricLedger(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            margin=self.margin,
            pinned=self.pinned,
            phone=self.phone,
            minimum=self.minimum,
            unit=self.unit,
            feature_name=self.feature_name,
            cost=self.cost,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_metric_ledger(code: str, title: str) -> StrictMetricLedger:
    """Starts a strict metric ledger in status draft."""
    return StrictMetricLedger(
        code=code,
        title=title,
        sequence=0,
        margin=0.0,
        pinned=False,
        phone="",
        minimum=0.0,
        unit="",
        feature_name="",
        cost=0.0,
        contact_email="",
        status=StrictMetricLedgerStatus.DRAFT,
    )


class StrictMetricLedgerRule(Protocol):
    """A rule a strict metric ledger must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricLedger) -> list[str]: ...


@dataclass
class StrictMetricLedgerCodeLengthRule:
    max_length: int

    def check(self, item: StrictMetricLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricLedgerRequiredPhoneRule:
    message: str

    def check(self, item: StrictMetricLedger) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMetricLedgerPhoneLengthRule:
    max_length: int

    def check(self, item: StrictMetricLedger) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricLedgerValidator:
    """Runs every rule of a strict metric ledger."""

    rules: list[StrictMetricLedgerRule]

    def validate(self, item: StrictMetricLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMetricLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_ledger_validator() -> StrictMetricLedgerValidator:
    return StrictMetricLedgerValidator(
        rules=[StrictMetricLedgerCodeLengthRule(max_length=16), StrictMetricLedgerRequiredPhoneRule(message="strict metric ledger needs a value"), StrictMetricLedgerPhoneLengthRule(max_length=16)],
    )


class StrictMetricLedgerStore(Protocol):
    """Keeps strict metric ledgers by code."""

    def find(self, code: str) -> StrictMetricLedger | None: ...

    def save(self, item: StrictMetricLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMetricLedger]: ...


@dataclass
class MemoryStrictMetricLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMetricLedger]
    order: list[str]

    def find(self, code: str) -> StrictMetricLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMetricLedger) -> None:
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

    def list(self) -> list[StrictMetricLedger]:
        out: list[StrictMetricLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_metric_ledger_store() -> StrictMetricLedgerStore:
    return MemoryStrictMetricLedgerStore(items={}, order=[])


@dataclass
class CachedStrictMetricLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMetricLedgerStore
    entries: dict[str, StrictMetricLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMetricLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMetricLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMetricLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMetricLedger]:
        return self.inner.list()


def new_cached_strict_metric_ledger_store(
    inner: MemoryStrictMetricLedgerStore,
    ttl: int,
    clock: Clock,
) -> StrictMetricLedgerStore:
    return CachedStrictMetricLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMetricLedgerQuery:
    """Selects strict metric ledgers. Empty fields match all."""

    unit: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMetricLedger) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMetricLedger]) -> list[StrictMetricLedger]:
        matched: list[StrictMetricLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_metric_ledgers(
    store: StrictMetricLedgerStore,
    query: StrictMetricLedgerQuery,
) -> list[StrictMetricLedger]:
    return query.apply(store.list())


@dataclass
class StrictMetricLedgerView:
    """How screens and exports show a strict metric ledger."""

    code: str
    title: str
    sequence: str
    margin_text: str
    pinned_text: str
    phone: str
    minimum: str
    unit_text: str
    feature_name: str
    cost_text: str
    contact_email: str
    status_label: str


def to_strict_metric_ledger_view(item: StrictMetricLedger) -> StrictMetricLedgerView:
    return StrictMetricLedgerView(
        code=item.code,
        title=item.title,
        sequence=str(item.sequence),
        margin_text=format(item.margin, ".2f"),
        pinned_text=f"{item.pinned}",
        phone=item.phone,
        minimum=format(item.minimum, ".2f"),
        unit_text=truncate(item.unit, 120),
        feature_name=truncate(item.feature_name, 64),
        cost_text=format(item.cost, ".2f"),
        contact_email=truncate(item.contact_email, 64),
        status_label=f"{item.status}".upper(),
    )


def to_strict_metric_ledger_views(items: list[StrictMetricLedger]) -> list[StrictMetricLedgerView]:
    views: list[StrictMetricLedgerView] = []
    for item in items:
        views.append(to_strict_metric_ledger_view(item))
    return views


def sum_strict_metric_ledger_view(view: StrictMetricLedgerView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_margin = float(view.margin_text)
    parsed_minimum = float(view.minimum)
    return float(parsed_sequence) + parsed_margin + parsed_minimum


def strict_metric_ledger_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.03
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_metric_ledger_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def strict_metric_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_exposure_entries_for_ledger(items: list[ExposureEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_strict_metric_ledgers_from_entry(items: list[ExposureEntry]) -> list[StrictMetricLedger]:
    out: list[StrictMetricLedger] = []
    for item in items:
        derived = new_strict_metric_ledger(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def assign_strict_metric_ledger(item: StrictMetricLedger) -> float:
    return exposure_entry_weight(9, True)
