"""Replay segments: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.manifests.dead_letter_plan import normalize_dead_letter_plan_code
from acme_data.domains.streaming.dead_letter.manifests.dead_letter_request import DeadLetterRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ReplaySegmentStatus(StrEnum):
    """Where a replay segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ReplaySegment:
    """The record of a replay segment and its current status."""

    code: str
    name: str
    ceiling: float
    timezone: str
    version: int
    maximum: float
    status: ReplaySegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplaySegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ReplaySegmentStatus) -> bool:
        match self.status:
            case ReplaySegmentStatus.CREATED:
                return next_ == ReplaySegmentStatus.VALIDATED or next_ == ReplaySegmentStatus.RETIRED
            case ReplaySegmentStatus.VALIDATED:
                return next_ == ReplaySegmentStatus.PUBLISHED
            case ReplaySegmentStatus.PUBLISHED:
                return next_ == ReplaySegmentStatus.RETIRED
        return False

    def move_to(self, next_: ReplaySegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'replay segment'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.version) + self.maximum, 2)

    def copy(self) -> ReplaySegment:
        return ReplaySegment(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            timezone=self.timezone,
            version=self.version,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_replay_segment(code: str, name: str) -> ReplaySegment:
    """Starts a replay segment in status created."""
    return ReplaySegment(
        code=code,
        name=name,
        ceiling=0.0,
        timezone="",
        version=0,
        maximum=0.0,
        status=ReplaySegmentStatus.CREATED,
    )


class ReplaySegmentRule(Protocol):
    """A rule a replay segment must pass. Check returns its problems, or none."""

    def check(self, item: ReplaySegment) -> list[str]: ...


@dataclass
class ReplaySegmentRequiredNameRule:
    message: str

    def check(self, item: ReplaySegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySegmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: ReplaySegment) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class ReplaySegmentTimezoneLengthRule:
    max_length: int

    def check(self, item: ReplaySegment) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplaySegmentVersionRangeRule:
    min: int
    max: int

    def check(self, item: ReplaySegment) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ReplaySegmentRequiredTimezoneRule:
    message: str

    def check(self, item: ReplaySegment) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplaySegmentAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ReplaySegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is blocked"]
        return []


@dataclass
class ReplaySegmentValidator:
    """Runs every rule of a replay segment."""

    rules: list[ReplaySegmentRule]

    def validate(self, item: ReplaySegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ReplaySegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplaySegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_segment_validator() -> ReplaySegmentValidator:
    return ReplaySegmentValidator(
        rules=[ReplaySegmentRequiredNameRule(message="replay segment needs this field"), ReplaySegmentMaximumRangeRule(min=7.1, max=1473.4), ReplaySegmentTimezoneLengthRule(max_length=255), ReplaySegmentVersionRangeRule(min=32, max=86400), ReplaySegmentRequiredTimezoneRule(message="replay segment needs a value"), ReplaySegmentAllowedTimezoneRule(allowed=["global"])],
    )


class ReplaySegmentStore(Protocol):
    """Keeps replay segments by code."""

    def find(self, code: str) -> ReplaySegment | None: ...

    def save(self, item: ReplaySegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ReplaySegment]: ...


@dataclass
class MemoryReplaySegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ReplaySegment]
    order: list[str]

    def find(self, code: str) -> ReplaySegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ReplaySegment) -> None:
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

    def list(self) -> list[ReplaySegment]:
        out: list[ReplaySegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_replay_segment_store() -> ReplaySegmentStore:
    return MemoryReplaySegmentStore(items={}, order=[])


@dataclass
class CachedReplaySegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryReplaySegmentStore
    entries: dict[str, ReplaySegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ReplaySegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ReplaySegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ReplaySegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ReplaySegment]:
        return self.inner.list()


def new_cached_replay_segment_store(inner: MemoryReplaySegmentStore, ttl: int, clock: Clock) -> ReplaySegmentStore:
    return CachedReplaySegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ReplaySegmentQuery:
    """Selects replay segments. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: ReplaySegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ReplaySegment]) -> list[ReplaySegment]:
        matched: list[ReplaySegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_replay_segments(store: ReplaySegmentStore, query: ReplaySegmentQuery) -> list[ReplaySegment]:
    return query.apply(store.list())


class ReplaySegmentFactor(Protocol):
    """One step of the replay segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplaySegment, value: float) -> float: ...


@dataclass
class MinimumReplaySegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ReplaySegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapReplaySegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ReplaySegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingReplaySegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplaySegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplaySegmentEngine:
    """Runs the replay segment steps in order and keeps a trace of each."""

    steps: list[ReplaySegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ReplaySegment) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ReplaySegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_replay_segment_engine() -> ReplaySegmentEngine:
    return ReplaySegmentEngine(
        steps=[MinimumReplaySegmentAdjuster(minimum=22.6), CapReplaySegmentAdjuster(cap=30514.0), RoundingReplaySegmentAdjuster(step=0.05)],
        trace=[],
        floor=1.6,
        ceiling=91065.8,
    )


@dataclass
class ReplaySegmentReport:
    """Totals of replay segments by name."""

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


def build_replay_segment_report(title: str, items: list[ReplaySegment], clock: Clock) -> ReplaySegmentReport:
    groups: dict[str, list[ReplaySegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ReplaySegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return ReplaySegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ReplaySegmentDesk:
    """Moves replay segments through their life cycle and keeps a journal of what it did."""

    store: ReplaySegmentStore
    validator: ReplaySegmentValidator
    clock: Clock
    journal: list[str]
    engine: ReplaySegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(ReplaySegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ReplaySegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"replay segment {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_replay_segment_desk(store: ReplaySegmentStore, clock: Clock) -> ReplaySegmentDesk:
    return ReplaySegmentDesk(
        store=store,
        validator=default_replay_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_replay_segment_engine(),
    )


def replay_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.54
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_replay_segment_code(code: str) -> str:
    """Puts a replay segment code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"


def replay_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_dead_letter_requests_for_segment(items: list[DeadLetterRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_replay_segments_from_request(items: list[DeadLetterRequest]) -> list[ReplaySegment]:
    out: list[ReplaySegment] = []
    for item in items:
        derived = new_replay_segment(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_replay_segment(item: ReplaySegment) -> str:
    return normalize_dead_letter_plan_code(item.code)
