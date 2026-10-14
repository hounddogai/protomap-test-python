"""Snapshot milestones: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SnapshotMilestoneStatus(StrEnum):
    """Where a snapshot milestone is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class SnapshotMilestone:
    """A snapshot milestone as the snapshot team keeps it."""

    code: str
    title: str
    window_days: int
    floor_value: float
    retries: int
    watermark: int
    pinned: bool
    contact_email: str
    ceiling: float
    reviewer: str
    status: SnapshotMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotMilestoneStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: SnapshotMilestoneStatus) -> bool:
        match self.status:
            case SnapshotMilestoneStatus.REQUESTED:
                return next_ == SnapshotMilestoneStatus.REVOKED or next_ == SnapshotMilestoneStatus.EXPIRED
            case SnapshotMilestoneStatus.GRANTED:
                match next_:
                    case SnapshotMilestoneStatus.REVOKED:
                        return True
                return False
            case SnapshotMilestoneStatus.REVOKED:
                match next_:
                    case SnapshotMilestoneStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'snapshot milestone'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.watermark) * self.floor_value, 2)

    def copy(self) -> SnapshotMilestone:
        return SnapshotMilestone(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            floor_value=self.floor_value,
            retries=self.retries,
            watermark=self.watermark,
            pinned=self.pinned,
            contact_email=self.contact_email,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_milestone(code: str, title: str) -> SnapshotMilestone:
    """Starts a snapshot milestone in status requested."""
    return SnapshotMilestone(
        code=code,
        title=title,
        window_days=0,
        floor_value=0.0,
        retries=0,
        watermark=0,
        pinned=False,
        contact_email="",
        ceiling=0.0,
        reviewer="",
        status=SnapshotMilestoneStatus.REQUESTED,
    )


class SnapshotMilestoneRule(Protocol):
    """A rule a snapshot milestone must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotMilestone) -> list[str]: ...


@dataclass
class SnapshotMilestoneWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotMilestone) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class SnapshotMilestoneRequiredReviewerRule:
    message: str

    def check(self, item: SnapshotMilestone) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotMilestoneTitleLengthRule:
    max_length: int

    def check(self, item: SnapshotMilestone) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotMilestoneRetriesRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotMilestone) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotMilestoneWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotMilestone) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotMilestoneValidator:
    """Runs every rule of a snapshot milestone."""

    rules: list[SnapshotMilestoneRule]

    def validate(self, item: SnapshotMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_milestone_validator() -> SnapshotMilestoneValidator:
    return SnapshotMilestoneValidator(
        rules=[SnapshotMilestoneWatermarkRangeRule(min=16, max=120), SnapshotMilestoneRequiredReviewerRule(message="snapshot milestone needs an entry"), SnapshotMilestoneTitleLengthRule(max_length=255), SnapshotMilestoneRetriesRangeRule(min=86400, max=86400), SnapshotMilestoneWindowDaysRangeRule(min=16, max=120)],
    )


class SnapshotMilestoneStore(Protocol):
    """Keeps snapshot milestones by code."""

    def find(self, code: str) -> SnapshotMilestone | None: ...

    def save(self, item: SnapshotMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SnapshotMilestone]: ...


@dataclass
class MemorySnapshotMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SnapshotMilestone]
    order: list[str]

    def find(self, code: str) -> SnapshotMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SnapshotMilestone) -> None:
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

    def list(self) -> list[SnapshotMilestone]:
        out: list[SnapshotMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_snapshot_milestone_store() -> SnapshotMilestoneStore:
    return MemorySnapshotMilestoneStore(items={}, order=[])


@dataclass
class CachedSnapshotMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySnapshotMilestoneStore
    entries: dict[str, SnapshotMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SnapshotMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SnapshotMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SnapshotMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SnapshotMilestone]:
        return self.inner.list()


def new_cached_snapshot_milestone_store(
    inner: MemorySnapshotMilestoneStore,
    ttl: int,
    clock: Clock,
) -> SnapshotMilestoneStore:
    return CachedSnapshotMilestoneStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SnapshotMilestoneQuery:
    """Selects snapshot milestones. Empty fields match all."""

    title: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: SnapshotMilestone) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SnapshotMilestone]) -> list[SnapshotMilestone]:
        matched: list[SnapshotMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_snapshot_milestones(
    store: SnapshotMilestoneStore,
    query: SnapshotMilestoneQuery,
) -> list[SnapshotMilestone]:
    return query.apply(store.list())


class SnapshotMilestoneModifier(Protocol):
    """One step of the snapshot milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotMilestone, value: float) -> float: ...


@dataclass
class MinimumSnapshotMilestoneAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotMilestone, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingSnapshotMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotMilestoneCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: SnapshotMilestone, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class SnapshotMilestoneEngine:
    """Runs the snapshot milestone steps in order and keeps a trace of each."""

    steps: list[SnapshotMilestoneModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SnapshotMilestone) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SnapshotMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_snapshot_milestone_engine() -> SnapshotMilestoneEngine:
    return SnapshotMilestoneEngine(
        steps=[MinimumSnapshotMilestoneAdjuster(minimum=10.7), RoundingSnapshotMilestoneAdjuster(step=0.5), SnapshotMilestoneCeilingOffsetAdjuster(weight=0.7)],
        trace=[],
        floor=0.8,
        ceiling=21321.2,
    )


@dataclass
class SnapshotMilestoneView:
    """How screens and exports show a snapshot milestone."""

    code: str
    title: str
    window_days_text: str
    floor_value: str
    retries: str
    watermark: str
    pinned: str
    contact_email: str
    ceiling_text: str
    reviewer_text: str
    status_label: str


def to_snapshot_milestone_view(item: SnapshotMilestone) -> SnapshotMilestoneView:
    return SnapshotMilestoneView(
        code=truncate(item.code, 120),
        title=item.title,
        window_days_text=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        retries=str(item.retries),
        watermark=str(item.watermark),
        pinned=f"{item.pinned}",
        contact_email=item.contact_email,
        ceiling_text=format(item.ceiling, ".2f"),
        reviewer_text=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_milestone_views(items: list[SnapshotMilestone]) -> list[SnapshotMilestoneView]:
    views: list[SnapshotMilestoneView] = []
    for item in items:
        views.append(to_snapshot_milestone_view(item))
    return views


def sum_snapshot_milestone_view(view: SnapshotMilestoneView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_floor_value = float(view.floor_value)
    parsed_retries = int(view.retries)
    return float(parsed_window_days) + parsed_floor_value + float(parsed_retries)


@dataclass
class SnapshotMilestoneReport:
    """Totals of snapshot milestones by title."""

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


def build_snapshot_milestone_report(
    title: str,
    items: list[SnapshotMilestone],
    clock: Clock,
) -> SnapshotMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return SnapshotMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SnapshotMilestoneService:
    """Moves snapshot milestones through their life cycle and keeps a journal of what it did."""

    store: SnapshotMilestoneStore
    validator: SnapshotMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: SnapshotMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(SnapshotMilestoneStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SnapshotMilestoneStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"snapshot milestone {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_snapshot_milestone_service(store: SnapshotMilestoneStore, clock: Clock) -> SnapshotMilestoneService:
    return SnapshotMilestoneService(
        store=store,
        validator=default_snapshot_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_snapshot_milestone_engine(),
    )


def snapshot_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_snapshot_milestone_code(code: str) -> str:
    """Puts a snapshot milestone code in its canonical SM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SM-"):
        return clean
    return f"SM-{clean.replace(' ', '-')}"


def snapshot_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
