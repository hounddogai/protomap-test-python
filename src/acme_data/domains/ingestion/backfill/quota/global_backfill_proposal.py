"""Global backfill proposals: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalBackfillProposalStatus(StrEnum):
    """Where a global backfill proposal is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalBackfillProposal:
    """A global backfill proposal as the backfill team keeps it."""

    code: str
    title: str
    notes: str
    ends_at: int
    description: str
    tags: list[str]
    unit: str
    status: GlobalBackfillProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalBackfillProposalStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalBackfillProposalStatus) -> bool:
        match self.status:
            case GlobalBackfillProposalStatus.DRAFT:
                return next_ == GlobalBackfillProposalStatus.PENDING or next_ == GlobalBackfillProposalStatus.CLOSED
            case GlobalBackfillProposalStatus.PENDING:
                return next_ == GlobalBackfillProposalStatus.SUSPENDED or next_ == GlobalBackfillProposalStatus.CLOSED
            case GlobalBackfillProposalStatus.ACTIVE:
                match next_:
                    case GlobalBackfillProposalStatus.SUSPENDED | GlobalBackfillProposalStatus.CLOSED:
                        return True
                return False
            case GlobalBackfillProposalStatus.SUSPENDED:
                match next_:
                    case GlobalBackfillProposalStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalBackfillProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global backfill proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> GlobalBackfillProposal:
        return GlobalBackfillProposal(
            code=self.code,
            title=self.title,
            notes=self.notes,
            ends_at=self.ends_at,
            description=self.description,
            tags=self.tags,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_backfill_proposal(code: str, title: str) -> GlobalBackfillProposal:
    """Starts a global backfill proposal in status draft."""
    return GlobalBackfillProposal(
        code=code,
        title=title,
        notes="",
        ends_at=0,
        description="",
        tags=[],
        unit="",
        status=GlobalBackfillProposalStatus.DRAFT,
    )


class GlobalBackfillProposalRule(Protocol):
    """A rule a global backfill proposal must pass. Check returns its problems, or none."""

    def check(self, item: GlobalBackfillProposal) -> list[str]: ...


@dataclass
class GlobalBackfillProposalRequiredTitleRule:
    message: str

    def check(self, item: GlobalBackfillProposal) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBackfillProposalCodePrefixRule:
    prefix: str

    def check(self, item: GlobalBackfillProposal) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalBackfillProposalNotesLengthRule:
    max_length: int

    def check(self, item: GlobalBackfillProposal) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalBackfillProposalRequiredDescriptionRule:
    message: str

    def check(self, item: GlobalBackfillProposal) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBackfillProposalAllowedNotesRule:
    allowed: list[str]

    def check(self, item: GlobalBackfillProposal) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is expired"]
        return []


@dataclass
class GlobalBackfillProposalRequiredCodeRule:
    message: str

    def check(self, item: GlobalBackfillProposal) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalBackfillProposalValidator:
    """Runs every rule of a global backfill proposal."""

    rules: list[GlobalBackfillProposalRule]

    def validate(self, item: GlobalBackfillProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalBackfillProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalBackfillProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_backfill_proposal_validator() -> GlobalBackfillProposalValidator:
    return GlobalBackfillProposalValidator(
        rules=[GlobalBackfillProposalRequiredTitleRule(message="global backfill proposal needs an entry"), GlobalBackfillProposalCodePrefixRule(prefix="Q"), GlobalBackfillProposalNotesLengthRule(max_length=16), GlobalBackfillProposalRequiredDescriptionRule(message="global backfill proposal needs a value"), GlobalBackfillProposalAllowedNotesRule(allowed=["rolling", "capped", "strict"]), GlobalBackfillProposalRequiredCodeRule(message="global backfill proposal needs a value")],
    )


class GlobalBackfillProposalStore(Protocol):
    """Keeps global backfill proposals by code."""

    def find(self, code: str) -> GlobalBackfillProposal | None: ...

    def save(self, item: GlobalBackfillProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalBackfillProposal]: ...


@dataclass
class MemoryGlobalBackfillProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalBackfillProposal]
    order: list[str]

    def find(self, code: str) -> GlobalBackfillProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalBackfillProposal) -> None:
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

    def list(self) -> list[GlobalBackfillProposal]:
        out: list[GlobalBackfillProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_backfill_proposal_store() -> GlobalBackfillProposalStore:
    return MemoryGlobalBackfillProposalStore(items={}, order=[])


@dataclass
class CachedGlobalBackfillProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalBackfillProposalStore
    entries: dict[str, GlobalBackfillProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalBackfillProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalBackfillProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalBackfillProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalBackfillProposal]:
        return self.inner.list()


def new_cached_global_backfill_proposal_store(
    inner: MemoryGlobalBackfillProposalStore,
    ttl: int,
    clock: Clock,
) -> GlobalBackfillProposalStore:
    return CachedGlobalBackfillProposalStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalBackfillProposalQuery:
    """Selects global backfill proposals. Empty fields match all."""

    unit: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalBackfillProposal) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalBackfillProposal]) -> list[GlobalBackfillProposal]:
        matched: list[GlobalBackfillProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_backfill_proposals(
    store: GlobalBackfillProposalStore,
    query: GlobalBackfillProposalQuery,
) -> list[GlobalBackfillProposal]:
    return query.apply(store.list())


class GlobalBackfillProposalModifier(Protocol):
    """One step of the global backfill proposal calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalBackfillProposal, value: float) -> float: ...


@dataclass
class PercentGlobalBackfillProposalAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalBackfillProposal, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalBackfillProposalEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: GlobalBackfillProposal, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredGlobalBackfillProposalAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalBackfillProposal, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalBackfillProposalEngine:
    """Runs the global backfill proposal steps in order and keeps a trace of each."""

    steps: list[GlobalBackfillProposalModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalBackfillProposal) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlobalBackfillProposal]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_backfill_proposal_engine() -> GlobalBackfillProposalEngine:
    return GlobalBackfillProposalEngine(
        steps=[PercentGlobalBackfillProposalAdjuster(percent=-17.3), GlobalBackfillProposalEndsAtOffsetAdjuster(weight=0.9), TieredGlobalBackfillProposalAdjuster(bounds=[150.0, 4202.0, 4709.0, 7553.0], rates=[1.05, 0.82, 1.02, 1.05])],
        trace=[],
        floor=4.6,
        ceiling=45330.7,
    )


@dataclass
class GlobalBackfillProposalView:
    """How screens and exports show a global backfill proposal."""

    code: str
    title_text: str
    notes_text: str
    ends_at: str
    description: str
    unit: str
    status_label: str


def to_global_backfill_proposal_view(item: GlobalBackfillProposal) -> GlobalBackfillProposalView:
    return GlobalBackfillProposalView(
        code=item.code,
        title_text=item.title,
        notes_text=item.notes,
        ends_at=str(item.ends_at),
        description=item.description,
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_global_backfill_proposal_views(items: list[GlobalBackfillProposal]) -> list[GlobalBackfillProposalView]:
    views: list[GlobalBackfillProposalView] = []
    for item in items:
        views.append(to_global_backfill_proposal_view(item))
    return views


def sum_global_backfill_proposal_view(view: GlobalBackfillProposalView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class GlobalBackfillProposalReport:
    """Totals of global backfill proposals by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_global_backfill_proposal_report(
    title: str,
    items: list[GlobalBackfillProposal],
    clock: Clock,
) -> GlobalBackfillProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalBackfillProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_backfill_proposal_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_global_backfill_proposal_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def global_backfill_proposal_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32728.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32728.0:
            break
        spent += amount
        accepted += 1
    return accepted
