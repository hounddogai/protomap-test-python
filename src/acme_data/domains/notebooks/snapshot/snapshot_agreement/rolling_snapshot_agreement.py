"""Rolling snapshot agreements: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingSnapshotAgreementStatus(StrEnum):
    """Where a rolling snapshot agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingSnapshotAgreement:
    """One rolling snapshot agreement, with what the planners need to act on it."""

    code: str
    title: str
    quantity: int
    notes: str
    bytes_scanned: int
    weight: float
    created_at: int
    minimum: float
    schema_version: int
    status: RollingSnapshotAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingSnapshotAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingSnapshotAgreementStatus) -> bool:
        match self.status:
            case RollingSnapshotAgreementStatus.DRAFT:
                return next_ == RollingSnapshotAgreementStatus.CLOSED
            case RollingSnapshotAgreementStatus.PENDING:
                return next_ == RollingSnapshotAgreementStatus.SUSPENDED
            case RollingSnapshotAgreementStatus.ACTIVE:
                return next_ == RollingSnapshotAgreementStatus.CLOSED
            case RollingSnapshotAgreementStatus.SUSPENDED:
                return next_ == RollingSnapshotAgreementStatus.CLOSED
        return False

    def move_to(self, next_: RollingSnapshotAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling snapshot agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.quantity) + float(self.bytes_scanned), 2)

    def copy(self) -> RollingSnapshotAgreement:
        return RollingSnapshotAgreement(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            weight=self.weight,
            created_at=self.created_at,
            minimum=self.minimum,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_snapshot_agreement(code: str, title: str) -> RollingSnapshotAgreement:
    """Starts a rolling snapshot agreement in status draft."""
    return RollingSnapshotAgreement(
        code=code,
        title=title,
        quantity=0,
        notes="",
        bytes_scanned=0,
        weight=0.0,
        created_at=0,
        minimum=0.0,
        schema_version=0,
        status=RollingSnapshotAgreementStatus.DRAFT,
    )


class RollingSnapshotAgreementRule(Protocol):
    """A rule a rolling snapshot agreement must pass. Check returns its problems, or none."""

    def check(self, item: RollingSnapshotAgreement) -> list[str]: ...


@dataclass
class RollingSnapshotAgreementRequiredCodeRule:
    message: str

    def check(self, item: RollingSnapshotAgreement) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSnapshotAgreementCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingSnapshotAgreement) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingSnapshotAgreementRequiredNotesRule:
    message: str

    def check(self, item: RollingSnapshotAgreement) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingSnapshotAgreementValidator:
    """Runs every rule of a rolling snapshot agreement."""

    rules: list[RollingSnapshotAgreementRule]

    def validate(self, item: RollingSnapshotAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingSnapshotAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingSnapshotAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_snapshot_agreement_validator() -> RollingSnapshotAgreementValidator:
    return RollingSnapshotAgreementValidator(
        rules=[RollingSnapshotAgreementRequiredCodeRule(message="rolling snapshot agreement needs this field"), RollingSnapshotAgreementCreatedAtRangeRule(min=64, max=120), RollingSnapshotAgreementRequiredNotesRule(message="rolling snapshot agreement needs a value")],
    )


class RollingSnapshotAgreementStore(Protocol):
    """Keeps rolling snapshot agreements by code."""

    def find(self, code: str) -> RollingSnapshotAgreement | None: ...

    def save(self, item: RollingSnapshotAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingSnapshotAgreement]: ...


@dataclass
class MemoryRollingSnapshotAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingSnapshotAgreement]
    order: list[str]

    def find(self, code: str) -> RollingSnapshotAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingSnapshotAgreement) -> None:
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

    def list(self) -> list[RollingSnapshotAgreement]:
        out: list[RollingSnapshotAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_snapshot_agreement_store() -> RollingSnapshotAgreementStore:
    return MemoryRollingSnapshotAgreementStore(items={}, order=[])


@dataclass
class CachedRollingSnapshotAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingSnapshotAgreementStore
    entries: dict[str, RollingSnapshotAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingSnapshotAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingSnapshotAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingSnapshotAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingSnapshotAgreement]:
        return self.inner.list()


def new_cached_rolling_snapshot_agreement_store(
    inner: MemoryRollingSnapshotAgreementStore,
    ttl: int,
    clock: Clock,
) -> RollingSnapshotAgreementStore:
    return CachedRollingSnapshotAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingSnapshotAgreementQuery:
    """Selects rolling snapshot agreements. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingSnapshotAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingSnapshotAgreement]) -> list[RollingSnapshotAgreement]:
        matched: list[RollingSnapshotAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_snapshot_agreements(
    store: RollingSnapshotAgreementStore,
    query: RollingSnapshotAgreementQuery,
) -> list[RollingSnapshotAgreement]:
    return query.apply(store.list())


class RollingSnapshotAgreementAdjuster(Protocol):
    """One step of the rolling snapshot agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingSnapshotAgreement, value: float) -> float: ...


@dataclass
class PercentRollingSnapshotAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingSnapshotAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRollingSnapshotAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingSnapshotAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingSnapshotAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingSnapshotAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingSnapshotAgreementEngine:
    """Runs the rolling snapshot agreement steps in order and keeps a trace of each."""

    steps: list[RollingSnapshotAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingSnapshotAgreement) -> float:
        current = item.net_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingSnapshotAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_snapshot_agreement_engine() -> RollingSnapshotAgreementEngine:
    return RollingSnapshotAgreementEngine(
        steps=[PercentRollingSnapshotAgreementAdjuster(percent=24.8), TieredRollingSnapshotAgreementAdjuster(bounds=[5435.0, 6256.0, 7200.0], rates=[0.86, 0.99, 0.91]), CapRollingSnapshotAgreementAdjuster(cap=44985.0)],
        trace=[],
        floor=0.2,
        ceiling=56823.9,
    )


@dataclass
class RollingSnapshotAgreementView:
    """How screens and exports show a rolling snapshot agreement."""

    code_text: str
    title: str
    quantity: str
    notes: str
    bytes_scanned_text: str
    weight: str
    created_at: str
    minimum: str
    schema_version: str
    status_label: str


def to_rolling_snapshot_agreement_view(item: RollingSnapshotAgreement) -> RollingSnapshotAgreementView:
    return RollingSnapshotAgreementView(
        code_text=item.code,
        title=item.title,
        quantity=str(item.quantity),
        notes=item.notes,
        bytes_scanned_text=str(item.bytes_scanned),
        weight=format(item.weight, ".2f"),
        created_at=str(item.created_at),
        minimum=format(item.minimum, ".2f"),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_snapshot_agreement_views(
    items: list[RollingSnapshotAgreement],
) -> list[RollingSnapshotAgreementView]:
    views: list[RollingSnapshotAgreementView] = []
    for item in items:
        views.append(to_rolling_snapshot_agreement_view(item))
    return views


def sum_rolling_snapshot_agreement_view(view: RollingSnapshotAgreementView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_weight = float(view.weight)
    return float(parsed_quantity) + float(parsed_bytes_scanned) + parsed_weight


@dataclass
class RollingSnapshotAgreementReport:
    """Totals of rolling snapshot agreements by title."""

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


def build_rolling_snapshot_agreement_report(
    title: str,
    items: list[RollingSnapshotAgreement],
    clock: Clock,
) -> RollingSnapshotAgreementReport:
    groups: dict[str, list[RollingSnapshotAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingSnapshotAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return RollingSnapshotAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_snapshot_agreement_code(code: str) -> str:
    """Puts a rolling snapshot agreement code in its canonical RSA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSA-"):
        return clean
    return f"RSA-{clean.replace(' ', '-')}"


def merge_rolling_snapshot_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_snapshot_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def rolling_snapshot_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 13973.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 13973.0:
            break
        spent += amount
        accepted += 1
    return accepted
