"""Notebook segments: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class NotebookSegmentStatus(StrEnum):
    """Where a notebook segment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class NotebookSegment:
    """A notebook segment. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    dataset_id: str
    visible: bool
    sample_rate: float
    rate: float
    drift: float
    starts_at: int
    status: NotebookSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookSegmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: NotebookSegmentStatus) -> bool:
        match self.status:
            case NotebookSegmentStatus.NEW:
                match next_:
                    case NotebookSegmentStatus.FAILED:
                        return True
                return False
            case NotebookSegmentStatus.QUEUED:
                return next_ == NotebookSegmentStatus.RUNNING
            case NotebookSegmentStatus.RUNNING:
                match next_:
                    case NotebookSegmentStatus.FAILED:
                        return True
                return False
            case NotebookSegmentStatus.DONE:
                return next_ == NotebookSegmentStatus.FAILED
        return False

    def move_to(self, next_: NotebookSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(self.drift * self.rate, 2)

    def copy(self) -> NotebookSegment:
        return NotebookSegment(
            code=self.code,
            title=self.title,
            column=self.column,
            dataset_id=self.dataset_id,
            visible=self.visible,
            sample_rate=self.sample_rate,
            rate=self.rate,
            drift=self.drift,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_notebook_segment(code: str, title: str) -> NotebookSegment:
    """Starts a notebook segment in status new."""
    return NotebookSegment(
        code=code,
        title=title,
        column="",
        dataset_id="",
        visible=False,
        sample_rate=0.0,
        rate=0.0,
        drift=0.0,
        starts_at=0,
        status=NotebookSegmentStatus.NEW,
    )


class NotebookSegmentRule(Protocol):
    """A rule a notebook segment must pass. Check returns its problems, or none."""

    def check(self, item: NotebookSegment) -> list[str]: ...


@dataclass
class NotebookSegmentRateRangeRule:
    min: float
    max: float

    def check(self, item: NotebookSegment) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class NotebookSegmentCodePrefixRule:
    prefix: str

    def check(self, item: NotebookSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class NotebookSegmentAllowedColumnRule:
    allowed: list[str]

    def check(self, item: NotebookSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is expired"]
        return []


@dataclass
class NotebookSegmentValidator:
    """Runs every rule of a notebook segment."""

    rules: list[NotebookSegmentRule]

    def validate(self, item: NotebookSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: NotebookSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_segment_validator() -> NotebookSegmentValidator:
    return NotebookSegmentValidator(
        rules=[NotebookSegmentRateRangeRule(min=5.5, max=2560.9), NotebookSegmentCodePrefixRule(prefix="REF"), NotebookSegmentAllowedColumnRule(allowed=[])],
    )


class NotebookSegmentStore(Protocol):
    """Keeps notebook segments by code."""

    def find(self, code: str) -> NotebookSegment | None: ...

    def save(self, item: NotebookSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookSegment]: ...


@dataclass
class MemoryNotebookSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookSegment]
    order: list[str]

    def find(self, code: str) -> NotebookSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookSegment) -> None:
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

    def list(self) -> list[NotebookSegment]:
        out: list[NotebookSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_segment_store() -> NotebookSegmentStore:
    return MemoryNotebookSegmentStore(items={}, order=[])


@dataclass
class CachedNotebookSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookSegmentStore
    entries: dict[str, NotebookSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookSegment]:
        return self.inner.list()


def new_cached_notebook_segment_store(
    inner: MemoryNotebookSegmentStore,
    ttl: int,
    clock: Clock,
) -> NotebookSegmentStore:
    return CachedNotebookSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookSegmentQuery:
    """Selects notebook segments. Empty fields match all."""

    title: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookSegment]) -> list[NotebookSegment]:
        matched: list[NotebookSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_segments(store: NotebookSegmentStore, query: NotebookSegmentQuery) -> list[NotebookSegment]:
    return query.apply(store.list())


class NotebookSegmentFactor(Protocol):
    """One step of the notebook segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookSegment, value: float) -> float: ...


@dataclass
class CapNotebookSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: NotebookSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredNotebookSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: NotebookSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumNotebookSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class NotebookSegmentEngine:
    """Runs the notebook segment steps in order and keeps a trace of each."""

    steps: list[NotebookSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: NotebookSegment) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[NotebookSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_notebook_segment_engine() -> NotebookSegmentEngine:
    return NotebookSegmentEngine(
        steps=[CapNotebookSegmentAdjuster(cap=13047.0), TieredNotebookSegmentAdjuster(bounds=[3103.0, 6453.0], rates=[0.82, 1.14]), MinimumNotebookSegmentAdjuster(minimum=32.4)],
        trace=[],
        floor=4.8,
        ceiling=59917.5,
    )


@dataclass
class NotebookSegmentView:
    """How screens and exports show a notebook segment."""

    code: str
    title: str
    column_text: str
    dataset_id_text: str
    visible_text: str
    sample_rate: str
    rate: str
    drift: str
    starts_at_text: str
    status_label: str


def to_notebook_segment_view(item: NotebookSegment) -> NotebookSegmentView:
    return NotebookSegmentView(
        code=item.code,
        title=truncate(item.title, 64),
        column_text=truncate(item.column, 120),
        dataset_id_text=truncate(item.dataset_id, 40),
        visible_text=f"{item.visible}",
        sample_rate=format(item.sample_rate, ".2f"),
        rate=format(item.rate, ".2f"),
        drift=format(item.drift, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_notebook_segment_views(items: list[NotebookSegment]) -> list[NotebookSegmentView]:
    views: list[NotebookSegmentView] = []
    for item in items:
        views.append(to_notebook_segment_view(item))
    return views


def sum_notebook_segment_view(view: NotebookSegmentView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_rate = float(view.rate)
    parsed_drift = float(view.drift)
    return parsed_sample_rate + parsed_rate + parsed_drift


@dataclass
class NotebookSegmentCoordinator:
    """Moves notebook segments through their life cycle and keeps a journal of what it did."""

    store: NotebookSegmentStore
    validator: NotebookSegmentValidator
    clock: Clock
    journal: list[str]
    engine: NotebookSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookSegmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookSegmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_notebook_segment_coordinator(store: NotebookSegmentStore, clock: Clock) -> NotebookSegmentCoordinator:
    return NotebookSegmentCoordinator(
        store=store,
        validator=default_notebook_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_segment_engine(),
    )


def notebook_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def probe_notebook_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("notebook-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_notebook_segment(score: float) -> str:
    """Names the band a notebook segment score falls in."""
    if score < 52.4:
        return "watch"
    if score < 89.7:
        return "high"
    if score < 97.3:
        return "critical"
    if score < 98.0:
        return "low"
    return "elevated"
