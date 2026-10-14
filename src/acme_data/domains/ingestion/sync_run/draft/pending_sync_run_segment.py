"""Pending sync run segments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingSyncRunSegmentStatus(StrEnum):
    """Where a pending sync run segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingSyncRunSegment:
    """A pending sync run segment as the sync run team keeps it."""

    code: str
    title: str
    drift: float
    tags: list[str]
    revision: int
    ends_at: int
    grace_days: int
    status: PendingSyncRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingSyncRunSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingSyncRunSegmentStatus) -> bool:
        match self.status:
            case PendingSyncRunSegmentStatus.NEW:
                return next_ == PendingSyncRunSegmentStatus.DONE
            case PendingSyncRunSegmentStatus.QUEUED:
                match next_:
                    case PendingSyncRunSegmentStatus.RUNNING:
                        return True
                return False
            case PendingSyncRunSegmentStatus.RUNNING:
                match next_:
                    case PendingSyncRunSegmentStatus.DONE | PendingSyncRunSegmentStatus.FAILED:
                        return True
                return False
            case PendingSyncRunSegmentStatus.DONE:
                return next_ == PendingSyncRunSegmentStatus.FAILED
        return False

    def move_to(self, next_: PendingSyncRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending sync run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_total(self) -> float:
        return round(float(self.grace_days) * float(self.revision), 2)

    def copy(self) -> PendingSyncRunSegment:
        return PendingSyncRunSegment(
            code=self.code,
            title=self.title,
            drift=self.drift,
            tags=self.tags,
            revision=self.revision,
            ends_at=self.ends_at,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_pending_sync_run_segment(code: str, title: str) -> PendingSyncRunSegment:
    """Starts a pending sync run segment in status new."""
    return PendingSyncRunSegment(
        code=code,
        title=title,
        drift=0.0,
        tags=[],
        revision=0,
        ends_at=0,
        grace_days=0,
        status=PendingSyncRunSegmentStatus.NEW,
    )


class PendingSyncRunSegmentRule(Protocol):
    """A rule a pending sync run segment must pass. Check returns its problems, or none."""

    def check(self, item: PendingSyncRunSegment) -> list[str]: ...


@dataclass
class PendingSyncRunSegmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PendingSyncRunSegment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PendingSyncRunSegmentRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PendingSyncRunSegment) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PendingSyncRunSegmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingSyncRunSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingSyncRunSegmentValidator:
    """Runs every rule of a pending sync run segment."""

    rules: list[PendingSyncRunSegmentRule]

    def validate(self, item: PendingSyncRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingSyncRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingSyncRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_sync_run_segment_validator() -> PendingSyncRunSegmentValidator:
    return PendingSyncRunSegmentValidator(
        rules=[PendingSyncRunSegmentTagsLimitRule(max_count=16, banned=["legacy"]), PendingSyncRunSegmentRevisionRangeRule(min=16, max=80), PendingSyncRunSegmentCodeLengthRule(max_length=80)],
    )


class PendingSyncRunSegmentStore(Protocol):
    """Keeps pending sync run segments by code."""

    def find(self, code: str) -> PendingSyncRunSegment | None: ...

    def save(self, item: PendingSyncRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingSyncRunSegment]: ...


@dataclass
class MemoryPendingSyncRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingSyncRunSegment]
    order: list[str]

    def find(self, code: str) -> PendingSyncRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingSyncRunSegment) -> None:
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

    def list(self) -> list[PendingSyncRunSegment]:
        out: list[PendingSyncRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_sync_run_segment_store() -> PendingSyncRunSegmentStore:
    return MemoryPendingSyncRunSegmentStore(items={}, order=[])


@dataclass
class CachedPendingSyncRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingSyncRunSegmentStore
    entries: dict[str, PendingSyncRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingSyncRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingSyncRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingSyncRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingSyncRunSegment]:
        return self.inner.list()


def new_cached_pending_sync_run_segment_store(
    inner: MemoryPendingSyncRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> PendingSyncRunSegmentStore:
    return CachedPendingSyncRunSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingSyncRunSegmentQuery:
    """Selects pending sync run segments. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingSyncRunSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingSyncRunSegment]) -> list[PendingSyncRunSegment]:
        matched: list[PendingSyncRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_sync_run_segments(
    store: PendingSyncRunSegmentStore,
    query: PendingSyncRunSegmentQuery,
) -> list[PendingSyncRunSegment]:
    return query.apply(store.list())


class PendingSyncRunSegmentAdjuster(Protocol):
    """One step of the pending sync run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingSyncRunSegment, value: float) -> float: ...


@dataclass
class CapPendingSyncRunSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingSyncRunSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitlePendingSyncRunSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PendingSyncRunSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingSyncRunSegmentEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: PendingSyncRunSegment, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class TieredPendingSyncRunSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingSyncRunSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingSyncRunSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingSyncRunSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingSyncRunSegmentEngine:
    """Runs the pending sync run segment steps in order and keeps a trace of each."""

    steps: list[PendingSyncRunSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingSyncRunSegment) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingSyncRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_sync_run_segment_engine() -> PendingSyncRunSegmentEngine:
    return PendingSyncRunSegmentEngine(
        steps=[CapPendingSyncRunSegmentAdjuster(cap=36852.0), TitlePendingSyncRunSegmentAdjuster(factors={"east": 1.11, "online": 0.95, "west": 0.77}), PendingSyncRunSegmentEndsAtOffsetAdjuster(weight=0.48), TieredPendingSyncRunSegmentAdjuster(bounds=[2063.0, 4862.0, 7870.0, 8142.0], rates=[1.08, 1.0, 0.92, 0.91]), RoundingPendingSyncRunSegmentAdjuster(step=5.0)],
        trace=[],
        floor=1.0,
        ceiling=91055.9,
    )


@dataclass
class PendingSyncRunSegmentView:
    """How screens and exports show a pending sync run segment."""

    code_text: str
    title: str
    drift_text: str
    revision: str
    ends_at: str
    grace_days: str
    status_label: str


def to_pending_sync_run_segment_view(item: PendingSyncRunSegment) -> PendingSyncRunSegmentView:
    return PendingSyncRunSegmentView(
        code_text=item.code,
        title=truncate(item.title, 64),
        drift_text=format(item.drift, ".2f"),
        revision=str(item.revision),
        ends_at=str(item.ends_at),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_pending_sync_run_segment_views(items: list[PendingSyncRunSegment]) -> list[PendingSyncRunSegmentView]:
    views: list[PendingSyncRunSegmentView] = []
    for item in items:
        views.append(to_pending_sync_run_segment_view(item))
    return views


def sum_pending_sync_run_segment_view(view: PendingSyncRunSegmentView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_revision = int(view.revision)
    parsed_ends_at = int(view.ends_at)
    return parsed_drift + float(parsed_revision) + float(parsed_ends_at)


@dataclass
class PendingSyncRunSegmentReport:
    """Totals of pending sync run segments by title."""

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


def build_pending_sync_run_segment_report(
    title: str,
    items: list[PendingSyncRunSegment],
    clock: Clock,
) -> PendingSyncRunSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingSyncRunSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingSyncRunSegmentCoordinator:
    """Moves pending sync run segments through their life cycle and keeps a journal of what it did."""

    store: PendingSyncRunSegmentStore
    validator: PendingSyncRunSegmentValidator
    clock: Clock
    journal: list[str]
    engine: PendingSyncRunSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending sync run segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingSyncRunSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending sync run segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingSyncRunSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending sync run segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_pending_sync_run_segment_coordinator(
    store: PendingSyncRunSegmentStore,
    clock: Clock,
) -> PendingSyncRunSegmentCoordinator:
    return PendingSyncRunSegmentCoordinator(
        store=store,
        validator=default_pending_sync_run_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_sync_run_segment_engine(),
    )


def normalize_pending_sync_run_segment_code(code: str) -> str:
    """Puts a pending sync run segment code in its canonical PSRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PSRS-"):
        return clean
    return f"PSRS-{clean.replace(' ', '-')}"


def classify_pending_sync_run_segment(score: float) -> str:
    """Names the band a pending sync run segment score falls in."""
    if score < 25.1:
        return "ok"
    if score < 27.9:
        return "high"
    if score < 76.8:
        return "minimal"
    return "medium"


def pending_sync_run_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
