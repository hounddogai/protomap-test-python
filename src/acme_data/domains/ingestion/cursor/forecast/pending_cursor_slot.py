"""Pending cursor slots: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.manifests.backfill_manifest import BackfillManifest
from acme_data.domains.ingestion.backfill.manifests.backfill_template import classify_backfill_template
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingCursorSlotStatus(StrEnum):
    """Where a pending cursor slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingCursorSlot:
    """One pending cursor slot, with what the planners need to act on it."""

    code: str
    name: str
    accuracy: float
    column: str
    budget: float
    status: PendingCursorSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingCursorSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingCursorSlotStatus) -> bool:
        match self.status:
            case PendingCursorSlotStatus.PLANNED:
                return next_ == PendingCursorSlotStatus.CANCELLED
            case PendingCursorSlotStatus.SCHEDULED:
                return next_ == PendingCursorSlotStatus.IN_PROGRESS
            case PendingCursorSlotStatus.IN_PROGRESS:
                match next_:
                    case PendingCursorSlotStatus.COMPLETED:
                        return True
                return False
            case PendingCursorSlotStatus.COMPLETED:
                return next_ == PendingCursorSlotStatus.CANCELLED
        return False

    def move_to(self, next_: PendingCursorSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending cursor slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending cursor slot'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.budget - self.accuracy, 2)

    def copy(self) -> PendingCursorSlot:
        return PendingCursorSlot(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            column=self.column,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_cursor_slot(code: str, name: str) -> PendingCursorSlot:
    """Starts a pending cursor slot in status planned."""
    return PendingCursorSlot(
        code=code,
        name=name,
        accuracy=0.0,
        column="",
        budget=0.0,
        status=PendingCursorSlotStatus.PLANNED,
    )


class PendingCursorSlotRule(Protocol):
    """A rule a pending cursor slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingCursorSlot) -> list[str]: ...


@dataclass
class PendingCursorSlotBudgetRangeRule:
    min: float
    max: float

    def check(self, item: PendingCursorSlot) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class PendingCursorSlotCodeLengthRule:
    max_length: int

    def check(self, item: PendingCursorSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCursorSlotColumnLengthRule:
    max_length: int

    def check(self, item: PendingCursorSlot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingCursorSlotAllowedColumnRule:
    allowed: list[str]

    def check(self, item: PendingCursorSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is above maximum"]
        return []


@dataclass
class PendingCursorSlotAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PendingCursorSlot) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingCursorSlotCodePrefixRule:
    prefix: str

    def check(self, item: PendingCursorSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingCursorSlotValidator:
    """Runs every rule of a pending cursor slot."""

    rules: list[PendingCursorSlotRule]

    def validate(self, item: PendingCursorSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingCursorSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingCursorSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_cursor_slot_validator() -> PendingCursorSlotValidator:
    return PendingCursorSlotValidator(
        rules=[PendingCursorSlotBudgetRangeRule(min=8.4, max=228.1), PendingCursorSlotCodeLengthRule(max_length=255), PendingCursorSlotColumnLengthRule(max_length=1000), PendingCursorSlotAllowedColumnRule(allowed=["regional", "manual", "adaptive"]), PendingCursorSlotAccuracyRangeRule(min=8.3, max=3160.4), PendingCursorSlotCodePrefixRule(prefix="X")],
    )


class PendingCursorSlotStore(Protocol):
    """Keeps pending cursor slots by code."""

    def find(self, code: str) -> PendingCursorSlot | None: ...

    def save(self, item: PendingCursorSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingCursorSlot]: ...


@dataclass
class MemoryPendingCursorSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingCursorSlot]
    order: list[str]

    def find(self, code: str) -> PendingCursorSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingCursorSlot) -> None:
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

    def list(self) -> list[PendingCursorSlot]:
        out: list[PendingCursorSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_cursor_slot_store() -> PendingCursorSlotStore:
    return MemoryPendingCursorSlotStore(items={}, order=[])


@dataclass
class CachedPendingCursorSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingCursorSlotStore
    entries: dict[str, PendingCursorSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingCursorSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingCursorSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingCursorSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingCursorSlot]:
        return self.inner.list()


def new_cached_pending_cursor_slot_store(
    inner: MemoryPendingCursorSlotStore,
    ttl: int,
    clock: Clock,
) -> PendingCursorSlotStore:
    return CachedPendingCursorSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PendingCursorSlotQuery:
    """Selects pending cursor slots. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingCursorSlot) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingCursorSlot]) -> list[PendingCursorSlot]:
        matched: list[PendingCursorSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_cursor_slots(
    store: PendingCursorSlotStore,
    query: PendingCursorSlotQuery,
) -> list[PendingCursorSlot]:
    return query.apply(store.list())


@dataclass
class PendingCursorSlotView:
    """How screens and exports show a pending cursor slot."""

    code: str
    name: str
    accuracy: str
    column: str
    budget_text: str
    status_label: str


def to_pending_cursor_slot_view(item: PendingCursorSlot) -> PendingCursorSlotView:
    return PendingCursorSlotView(
        code=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        column=item.column,
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_cursor_slot_views(items: list[PendingCursorSlot]) -> list[PendingCursorSlotView]:
    views: list[PendingCursorSlotView] = []
    for item in items:
        views.append(to_pending_cursor_slot_view(item))
    return views


def sum_pending_cursor_slot_view(view: PendingCursorSlotView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_budget = float(view.budget_text)
    return parsed_accuracy + parsed_budget


@dataclass
class PendingCursorSlotReport:
    """Totals of pending cursor slots by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_pending_cursor_slot_report(
    title: str,
    items: list[PendingCursorSlot],
    clock: Clock,
) -> PendingCursorSlotReport:
    groups: dict[str, list[PendingCursorSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingCursorSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PendingCursorSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_cursor_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-cursor-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_cursor_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def pending_cursor_slot_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_backfill_manifests_for_slot(items: list[BackfillManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_pending_cursor_slots_from_manifest(items: list[BackfillManifest]) -> list[PendingCursorSlot]:
    out: list[PendingCursorSlot] = []
    for item in items:
        derived = new_pending_cursor_slot(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_pending_cursor_slot(item: PendingCursorSlot) -> str:
    return classify_backfill_template(item.adjusted_load())
