"""Strict schema segments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictSchemaSegmentStatus(StrEnum):
    """Where a strict schema segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictSchemaSegment:
    """A strict schema segment as the schema team keeps it."""

    code: str
    label: str
    attempts: int
    approved: bool
    drift: float
    floor_value: float
    batch_size: int
    source: str
    region: str
    status: StrictSchemaSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSchemaSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictSchemaSegmentStatus) -> bool:
        match self.status:
            case StrictSchemaSegmentStatus.IDLE:
                match next_:
                    case StrictSchemaSegmentStatus.STOPPED:
                        return True
                return False
            case StrictSchemaSegmentStatus.WARMING:
                match next_:
                    case StrictSchemaSegmentStatus.READY | StrictSchemaSegmentStatus.STOPPED:
                        return True
                return False
            case StrictSchemaSegmentStatus.READY:
                return next_ == StrictSchemaSegmentStatus.DRAINING or next_ == StrictSchemaSegmentStatus.STOPPED
            case StrictSchemaSegmentStatus.DRAINING:
                match next_:
                    case StrictSchemaSegmentStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSchemaSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schema segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(self.floor_value * float(self.attempts), 2)

    def copy(self) -> StrictSchemaSegment:
        return StrictSchemaSegment(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            approved=self.approved,
            drift=self.drift,
            floor_value=self.floor_value,
            batch_size=self.batch_size,
            source=self.source,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_schema_segment(code: str, label: str) -> StrictSchemaSegment:
    """Starts a strict schema segment in status idle."""
    return StrictSchemaSegment(
        code=code,
        label=label,
        attempts=0,
        approved=False,
        drift=0.0,
        floor_value=0.0,
        batch_size=0,
        source="",
        region="",
        status=StrictSchemaSegmentStatus.IDLE,
    )


class StrictSchemaSegmentRule(Protocol):
    """A rule a strict schema segment must pass. Check returns its problems, or none."""

    def check(self, item: StrictSchemaSegment) -> list[str]: ...


@dataclass
class StrictSchemaSegmentCodeLengthRule:
    max_length: int

    def check(self, item: StrictSchemaSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSchemaSegmentRequiredCodeRule:
    message: str

    def check(self, item: StrictSchemaSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSchemaSegmentSourceLengthRule:
    max_length: int

    def check(self, item: StrictSchemaSegment) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSchemaSegmentValidator:
    """Runs every rule of a strict schema segment."""

    rules: list[StrictSchemaSegmentRule]

    def validate(self, item: StrictSchemaSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictSchemaSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSchemaSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_schema_segment_validator() -> StrictSchemaSegmentValidator:
    return StrictSchemaSegmentValidator(
        rules=[StrictSchemaSegmentCodeLengthRule(max_length=3600), StrictSchemaSegmentRequiredCodeRule(message="strict schema segment needs an entry"), StrictSchemaSegmentSourceLengthRule(max_length=255)],
    )


class StrictSchemaSegmentStore(Protocol):
    """Keeps strict schema segments by code."""

    def find(self, code: str) -> StrictSchemaSegment | None: ...

    def save(self, item: StrictSchemaSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSchemaSegment]: ...


@dataclass
class MemoryStrictSchemaSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSchemaSegment]
    order: list[str]

    def find(self, code: str) -> StrictSchemaSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSchemaSegment) -> None:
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

    def list(self) -> list[StrictSchemaSegment]:
        out: list[StrictSchemaSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_schema_segment_store() -> StrictSchemaSegmentStore:
    return MemoryStrictSchemaSegmentStore(items={}, order=[])


@dataclass
class CachedStrictSchemaSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSchemaSegmentStore
    entries: dict[str, StrictSchemaSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSchemaSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSchemaSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSchemaSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSchemaSegment]:
        return self.inner.list()


def new_cached_strict_schema_segment_store(
    inner: MemoryStrictSchemaSegmentStore,
    ttl: int,
    clock: Clock,
) -> StrictSchemaSegmentStore:
    return CachedStrictSchemaSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSchemaSegmentQuery:
    """Selects strict schema segments. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSchemaSegment) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSchemaSegment]) -> list[StrictSchemaSegment]:
        matched: list[StrictSchemaSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_schema_segments(
    store: StrictSchemaSegmentStore,
    query: StrictSchemaSegmentQuery,
) -> list[StrictSchemaSegment]:
    return query.apply(store.list())


@dataclass
class StrictSchemaSegmentView:
    """How screens and exports show a strict schema segment."""

    code: str
    label_text: str
    attempts_text: str
    approved: str
    drift_text: str
    floor_value: str
    batch_size: str
    source: str
    region_text: str
    status_label: str


def to_strict_schema_segment_view(item: StrictSchemaSegment) -> StrictSchemaSegmentView:
    return StrictSchemaSegmentView(
        code=item.code,
        label_text=truncate(item.label, 120),
        attempts_text=str(item.attempts),
        approved=f"{item.approved}",
        drift_text=format(item.drift, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        batch_size=str(item.batch_size),
        source=item.source,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_strict_schema_segment_views(items: list[StrictSchemaSegment]) -> list[StrictSchemaSegmentView]:
    views: list[StrictSchemaSegmentView] = []
    for item in items:
        views.append(to_strict_schema_segment_view(item))
    return views


def sum_strict_schema_segment_view(view: StrictSchemaSegmentView) -> float:
    parsed_attempts = int(view.attempts_text)
    parsed_drift = float(view.drift_text)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_attempts) + parsed_drift + parsed_floor_value


@dataclass
class StrictSchemaSegmentWorkflow:
    """Moves strict schema segments through their life cycle and keeps a journal of what it did."""

    store: StrictSchemaSegmentStore
    validator: StrictSchemaSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schema segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictSchemaSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schema segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictSchemaSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_strict_schema_segment_workflow(
    store: StrictSchemaSegmentStore,
    clock: Clock,
) -> StrictSchemaSegmentWorkflow:
    return StrictSchemaSegmentWorkflow(
        store=store,
        validator=default_strict_schema_segment_validator(),
        clock=clock,
        journal=[],
    )


def strict_schema_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_schema_segment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_strict_schema_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-schema-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_schema_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
