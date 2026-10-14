"""Scheduled sync run rollups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledSyncRunRollupStatus(StrEnum):
    """Where a scheduled sync run rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledSyncRunRollup:
    """A scheduled sync run rollup as the sync run team keeps it."""

    code: str
    name: str
    threshold: float
    unit: str
    model_id: str
    approved: bool
    status: ScheduledSyncRunRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSyncRunRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSyncRunRollupStatus) -> bool:
        match self.status:
            case ScheduledSyncRunRollupStatus.DRAFT:
                return next_ == ScheduledSyncRunRollupStatus.SUSPENDED
            case ScheduledSyncRunRollupStatus.PENDING:
                match next_:
                    case ScheduledSyncRunRollupStatus.SUSPENDED | ScheduledSyncRunRollupStatus.CLOSED:
                        return True
                return False
            case ScheduledSyncRunRollupStatus.ACTIVE:
                match next_:
                    case ScheduledSyncRunRollupStatus.SUSPENDED:
                        return True
                return False
            case ScheduledSyncRunRollupStatus.SUSPENDED:
                return next_ == ScheduledSyncRunRollupStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledSyncRunRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled sync run rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'scheduled sync run rollup'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> ScheduledSyncRunRollup:
        return ScheduledSyncRunRollup(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            unit=self.unit,
            model_id=self.model_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_scheduled_sync_run_rollup(code: str, name: str) -> ScheduledSyncRunRollup:
    """Starts a scheduled sync run rollup in status draft."""
    return ScheduledSyncRunRollup(
        code=code,
        name=name,
        threshold=0.0,
        unit="",
        model_id="",
        approved=False,
        status=ScheduledSyncRunRollupStatus.DRAFT,
    )


class ScheduledSyncRunRollupRule(Protocol):
    """A rule a scheduled sync run rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSyncRunRollup) -> list[str]: ...


@dataclass
class ScheduledSyncRunRollupCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledSyncRunRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledSyncRunRollupRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledSyncRunRollup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunRollupThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledSyncRunRollup) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSyncRunRollupRequiredUnitRule:
    message: str

    def check(self, item: ScheduledSyncRunRollup) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSyncRunRollupValidator:
    """Runs every rule of a scheduled sync run rollup."""

    rules: list[ScheduledSyncRunRollupRule]

    def validate(self, item: ScheduledSyncRunRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSyncRunRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSyncRunRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_sync_run_rollup_validator() -> ScheduledSyncRunRollupValidator:
    return ScheduledSyncRunRollupValidator(
        rules=[ScheduledSyncRunRollupCodePrefixRule(prefix="OPS"), ScheduledSyncRunRollupRequiredModelIdRule(message="scheduled sync run rollup needs an entry"), ScheduledSyncRunRollupThresholdRangeRule(min=6.6, max=2587.4), ScheduledSyncRunRollupRequiredUnitRule(message="scheduled sync run rollup needs a value")],
    )


class ScheduledSyncRunRollupStore(Protocol):
    """Keeps scheduled sync run rollups by code."""

    def find(self, code: str) -> ScheduledSyncRunRollup | None: ...

    def save(self, item: ScheduledSyncRunRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSyncRunRollup]: ...


@dataclass
class MemoryScheduledSyncRunRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSyncRunRollup]
    order: list[str]

    def find(self, code: str) -> ScheduledSyncRunRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSyncRunRollup) -> None:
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

    def list(self) -> list[ScheduledSyncRunRollup]:
        out: list[ScheduledSyncRunRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_sync_run_rollup_store() -> ScheduledSyncRunRollupStore:
    return MemoryScheduledSyncRunRollupStore(items={}, order=[])


@dataclass
class CachedScheduledSyncRunRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSyncRunRollupStore
    entries: dict[str, ScheduledSyncRunRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSyncRunRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSyncRunRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSyncRunRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSyncRunRollup]:
        return self.inner.list()


def new_cached_scheduled_sync_run_rollup_store(
    inner: MemoryScheduledSyncRunRollupStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSyncRunRollupStore:
    return CachedScheduledSyncRunRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSyncRunRollupQuery:
    """Selects scheduled sync run rollups. Empty fields match all."""

    unit: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSyncRunRollup) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSyncRunRollup]) -> list[ScheduledSyncRunRollup]:
        matched: list[ScheduledSyncRunRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_sync_run_rollups(
    store: ScheduledSyncRunRollupStore,
    query: ScheduledSyncRunRollupQuery,
) -> list[ScheduledSyncRunRollup]:
    return query.apply(store.list())


@dataclass
class ScheduledSyncRunRollupView:
    """How screens and exports show a scheduled sync run rollup."""

    code: str
    name: str
    threshold: str
    unit: str
    model_id: str
    approved: str
    status_label: str


def to_scheduled_sync_run_rollup_view(item: ScheduledSyncRunRollup) -> ScheduledSyncRunRollupView:
    return ScheduledSyncRunRollupView(
        code=item.code,
        name=item.name,
        threshold=format(item.threshold, ".2f"),
        unit=item.unit,
        model_id=item.model_id,
        approved=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_sync_run_rollup_views(items: list[ScheduledSyncRunRollup]) -> list[ScheduledSyncRunRollupView]:
    views: list[ScheduledSyncRunRollupView] = []
    for item in items:
        views.append(to_scheduled_sync_run_rollup_view(item))
    return views


def sum_scheduled_sync_run_rollup_view(view: ScheduledSyncRunRollupView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class ScheduledSyncRunRollupReport:
    """Totals of scheduled sync run rollups by unit."""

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


def build_scheduled_sync_run_rollup_report(
    title: str,
    items: list[ScheduledSyncRunRollup],
    clock: Clock,
) -> ScheduledSyncRunRollupReport:
    groups: dict[str, list[ScheduledSyncRunRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledSyncRunRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledSyncRunRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledSyncRunRollupCoordinator:
    """Moves scheduled sync run rollups through their life cycle and keeps a journal of what it did."""

    store: ScheduledSyncRunRollupStore
    validator: ScheduledSyncRunRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSyncRunRollupStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled sync run rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSyncRunRollupStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_scheduled_sync_run_rollup_coordinator(
    store: ScheduledSyncRunRollupStore,
    clock: Clock,
) -> ScheduledSyncRunRollupCoordinator:
    return ScheduledSyncRunRollupCoordinator(
        store=store,
        validator=default_scheduled_sync_run_rollup_validator(),
        clock=clock,
        journal=[],
    )


def classify_scheduled_sync_run_rollup(score: float) -> str:
    """Names the band a scheduled sync run rollup score falls in."""
    if score < 23.8:
        return "watch"
    if score < 58.0:
        return "ok"
    if score < 58.2:
        return "medium"
    if score < 61.4:
        return "high"
    return "low"


def scheduled_sync_run_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def scheduled_sync_run_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_sync_run_rollup_code(code: str) -> str:
    """Puts a scheduled sync run rollup code in its canonical SSRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSRR-"):
        return clean
    return f"SSRR-{clean.replace(' ', '-')}"
