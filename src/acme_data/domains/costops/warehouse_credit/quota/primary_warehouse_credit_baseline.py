"""Primary warehouse credit baselines: the record, its validation rules, stores, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryWarehouseCreditBaselineStatus(StrEnum):
    """Where a primary warehouse credit baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryWarehouseCreditBaseline:
    """A primary warehouse credit baseline. Its code is unique within a tenant."""

    code: str
    label: str
    source: str
    pinned: bool
    title: str
    amount: float
    status: PrimaryWarehouseCreditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryWarehouseCreditBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryWarehouseCreditBaselineStatus) -> bool:
        match self.status:
            case PrimaryWarehouseCreditBaselineStatus.OPEN:
                return next_ == PrimaryWarehouseCreditBaselineStatus.ARCHIVED
            case PrimaryWarehouseCreditBaselineStatus.IN_REVIEW:
                match next_:
                    case PrimaryWarehouseCreditBaselineStatus.REOPENED | PrimaryWarehouseCreditBaselineStatus.ARCHIVED:
                        return True
                return False
            case PrimaryWarehouseCreditBaselineStatus.RESOLVED:
                match next_:
                    case PrimaryWarehouseCreditBaselineStatus.REOPENED:
                        return True
                return False
            case PrimaryWarehouseCreditBaselineStatus.REOPENED:
                match next_:
                    case PrimaryWarehouseCreditBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryWarehouseCreditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary warehouse credit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PrimaryWarehouseCreditBaseline:
        return PrimaryWarehouseCreditBaseline(
            code=self.code,
            label=self.label,
            source=self.source,
            pinned=self.pinned,
            title=self.title,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_warehouse_credit_baseline(code: str, label: str) -> PrimaryWarehouseCreditBaseline:
    """Starts a primary warehouse credit baseline in status open."""
    return PrimaryWarehouseCreditBaseline(
        code=code,
        label=label,
        source="",
        pinned=False,
        title="",
        amount=0.0,
        status=PrimaryWarehouseCreditBaselineStatus.OPEN,
    )


class PrimaryWarehouseCreditBaselineRule(Protocol):
    """A rule a primary warehouse credit baseline must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]: ...


@dataclass
class PrimaryWarehouseCreditBaselineCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditBaselineRequiredCodeRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditBaselinePinnedGuardRule:
    limit: float

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        if item.pinned and item.amount > self.limit:
            return [f"amount {item.amount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PrimaryWarehouseCreditBaselineSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditBaselineRequiredTitleRule:
    message: str

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryWarehouseCreditBaselineTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryWarehouseCreditBaselineValidator:
    """Runs every rule of a primary warehouse credit baseline."""

    rules: list[PrimaryWarehouseCreditBaselineRule]

    def validate(self, item: PrimaryWarehouseCreditBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryWarehouseCreditBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryWarehouseCreditBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_warehouse_credit_baseline_validator() -> PrimaryWarehouseCreditBaselineValidator:
    return PrimaryWarehouseCreditBaselineValidator(
        rules=[PrimaryWarehouseCreditBaselineCodeLengthRule(max_length=120), PrimaryWarehouseCreditBaselineRequiredCodeRule(message="primary warehouse credit baseline needs an entry"), PrimaryWarehouseCreditBaselinePinnedGuardRule(limit=4.9), PrimaryWarehouseCreditBaselineSourceLengthRule(max_length=64), PrimaryWarehouseCreditBaselineRequiredTitleRule(message="primary warehouse credit baseline needs an entry"), PrimaryWarehouseCreditBaselineTitleLengthRule(max_length=3600)],
    )


class PrimaryWarehouseCreditBaselineStore(Protocol):
    """Keeps primary warehouse credit baselines by code."""

    def find(self, code: str) -> PrimaryWarehouseCreditBaseline | None: ...

    def save(self, item: PrimaryWarehouseCreditBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryWarehouseCreditBaseline]: ...


@dataclass
class MemoryPrimaryWarehouseCreditBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryWarehouseCreditBaseline]
    order: list[str]

    def find(self, code: str) -> PrimaryWarehouseCreditBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryWarehouseCreditBaseline) -> None:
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

    def list(self) -> list[PrimaryWarehouseCreditBaseline]:
        out: list[PrimaryWarehouseCreditBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_warehouse_credit_baseline_store() -> PrimaryWarehouseCreditBaselineStore:
    return MemoryPrimaryWarehouseCreditBaselineStore(items={}, order=[])


@dataclass
class CachedPrimaryWarehouseCreditBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryWarehouseCreditBaselineStore
    entries: dict[str, PrimaryWarehouseCreditBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryWarehouseCreditBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryWarehouseCreditBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryWarehouseCreditBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryWarehouseCreditBaseline]:
        return self.inner.list()


def new_cached_primary_warehouse_credit_baseline_store(
    inner: MemoryPrimaryWarehouseCreditBaselineStore,
    ttl: int,
    clock: Clock,
) -> PrimaryWarehouseCreditBaselineStore:
    return CachedPrimaryWarehouseCreditBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryWarehouseCreditBaselineQuery:
    """Selects primary warehouse credit baselines. Empty fields match all."""

    source: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryWarehouseCreditBaseline) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryWarehouseCreditBaseline]) -> list[PrimaryWarehouseCreditBaseline]:
        matched: list[PrimaryWarehouseCreditBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_warehouse_credit_baselines(
    store: PrimaryWarehouseCreditBaselineStore,
    query: PrimaryWarehouseCreditBaselineQuery,
) -> list[PrimaryWarehouseCreditBaseline]:
    return query.apply(store.list())


@dataclass
class PrimaryWarehouseCreditBaselineView:
    """How screens and exports show a primary warehouse credit baseline."""

    code_text: str
    label: str
    source: str
    pinned: str
    title: str
    amount_text: str
    status_label: str


def to_primary_warehouse_credit_baseline_view(
    item: PrimaryWarehouseCreditBaseline,
) -> PrimaryWarehouseCreditBaselineView:
    return PrimaryWarehouseCreditBaselineView(
        code_text=item.code,
        label=truncate(item.label, 120),
        source=item.source,
        pinned=f"{item.pinned}",
        title=item.title,
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_warehouse_credit_baseline_views(
    items: list[PrimaryWarehouseCreditBaseline],
) -> list[PrimaryWarehouseCreditBaselineView]:
    views: list[PrimaryWarehouseCreditBaselineView] = []
    for item in items:
        views.append(to_primary_warehouse_credit_baseline_view(item))
    return views


def sum_primary_warehouse_credit_baseline_view(view: PrimaryWarehouseCreditBaselineView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class PrimaryWarehouseCreditBaselineReport:
    """Totals of primary warehouse credit baselines by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_warehouse_credit_baseline_report(
    title: str,
    items: list[PrimaryWarehouseCreditBaseline],
    clock: Clock,
) -> PrimaryWarehouseCreditBaselineReport:
    groups: dict[str, list[PrimaryWarehouseCreditBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryWarehouseCreditBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryWarehouseCreditBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryWarehouseCreditBaselineDesk:
    """Moves primary warehouse credit baselines through their life cycle and keeps a journal of what it did."""

    store: PrimaryWarehouseCreditBaselineStore
    validator: PrimaryWarehouseCreditBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryWarehouseCreditBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary warehouse credit baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryWarehouseCreditBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_primary_warehouse_credit_baseline_desk(
    store: PrimaryWarehouseCreditBaselineStore,
    clock: Clock,
) -> PrimaryWarehouseCreditBaselineDesk:
    return PrimaryWarehouseCreditBaselineDesk(
        store=store,
        validator=default_primary_warehouse_credit_baseline_validator(),
        clock=clock,
        journal=[],
    )


def primary_warehouse_credit_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30605.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30605.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_warehouse_credit_baseline_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def primary_warehouse_credit_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
