"""Retention segments: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionSegmentStatus(StrEnum):
    """Where a retention segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RetentionSegment:
    """One retention segment, with what the planners need to act on it."""

    code: str
    name: str
    updated_at: int
    job_id: str
    threshold: float
    archived: bool
    attempts: int
    status: RetentionSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RetentionSegmentStatus) -> bool:
        match self.status:
            case RetentionSegmentStatus.CREATED:
                match next_:
                    case RetentionSegmentStatus.PUBLISHED:
                        return True
                return False
            case RetentionSegmentStatus.VALIDATED:
                return next_ == RetentionSegmentStatus.RETIRED
            case RetentionSegmentStatus.PUBLISHED:
                match next_:
                    case RetentionSegmentStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RetentionSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(self.threshold + float(self.attempts), 2)

    def copy(self) -> RetentionSegment:
        return RetentionSegment(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            job_id=self.job_id,
            threshold=self.threshold,
            archived=self.archived,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_retention_segment(code: str, name: str) -> RetentionSegment:
    """Starts a retention segment in status created."""
    return RetentionSegment(
        code=code,
        name=name,
        updated_at=0,
        job_id="",
        threshold=0.0,
        archived=False,
        attempts=0,
        status=RetentionSegmentStatus.CREATED,
    )


class RetentionSegmentRule(Protocol):
    """A rule a retention segment must pass. Check returns its problems, or none."""

    def check(self, item: RetentionSegment) -> list[str]: ...


@dataclass
class RetentionSegmentRequiredCodeRule:
    message: str

    def check(self, item: RetentionSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionSegmentAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RetentionSegment) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionSegmentRequiredJobIdRule:
    message: str

    def check(self, item: RetentionSegment) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionSegmentUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RetentionSegment) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RetentionSegmentThresholdRangeRule:
    min: float
    max: float

    def check(self, item: RetentionSegment) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RetentionSegmentValidator:
    """Runs every rule of a retention segment."""

    rules: list[RetentionSegmentRule]

    def validate(self, item: RetentionSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_segment_validator() -> RetentionSegmentValidator:
    return RetentionSegmentValidator(
        rules=[RetentionSegmentRequiredCodeRule(message="retention segment needs an entry"), RetentionSegmentAttemptsRangeRule(min=16, max=1000), RetentionSegmentRequiredJobIdRule(message="retention segment needs an entry"), RetentionSegmentUpdatedAtRangeRule(min=255, max=3600), RetentionSegmentThresholdRangeRule(min=8.1, max=4587.4)],
    )


class RetentionSegmentStore(Protocol):
    """Keeps retention segments by code."""

    def find(self, code: str) -> RetentionSegment | None: ...

    def save(self, item: RetentionSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RetentionSegment]: ...


@dataclass
class MemoryRetentionSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RetentionSegment]
    order: list[str]

    def find(self, code: str) -> RetentionSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RetentionSegment) -> None:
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

    def list(self) -> list[RetentionSegment]:
        out: list[RetentionSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_retention_segment_store() -> RetentionSegmentStore:
    return MemoryRetentionSegmentStore(items={}, order=[])


@dataclass
class CachedRetentionSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRetentionSegmentStore
    entries: dict[str, RetentionSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RetentionSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RetentionSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RetentionSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RetentionSegment]:
        return self.inner.list()


def new_cached_retention_segment_store(
    inner: MemoryRetentionSegmentStore,
    ttl: int,
    clock: Clock,
) -> RetentionSegmentStore:
    return CachedRetentionSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RetentionSegmentQuery:
    """Selects retention segments. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RetentionSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RetentionSegment]) -> list[RetentionSegment]:
        matched: list[RetentionSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_retention_segments(store: RetentionSegmentStore, query: RetentionSegmentQuery) -> list[RetentionSegment]:
    return query.apply(store.list())


class RetentionSegmentModifier(Protocol):
    """One step of the retention segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionSegment, value: float) -> float: ...


@dataclass
class NameRetentionSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RetentionSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRetentionSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapRetentionSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RetentionSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRetentionSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RetentionSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RetentionSegmentEngine:
    """Runs the retention segment steps in order and keeps a trace of each."""

    steps: list[RetentionSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RetentionSegment) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RetentionSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_retention_segment_engine() -> RetentionSegmentEngine:
    return RetentionSegmentEngine(
        steps=[NameRetentionSegmentAdjuster(factors={"south": 0.76, "online": 1.33, "central": 1.29}), RoundingRetentionSegmentAdjuster(step=0.5), CapRetentionSegmentAdjuster(cap=3133.0), TieredRetentionSegmentAdjuster(bounds=[1282.0, 4734.0, 7255.0, 8747.0], rates=[1.02, 0.88, 1.18, 0.82])],
        trace=[],
        floor=4.4,
        ceiling=36415.7,
    )


@dataclass
class RetentionSegmentReport:
    """Totals of retention segments by name."""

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


def build_retention_segment_report(
    title: str,
    items: list[RetentionSegment],
    clock: Clock,
) -> RetentionSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RetentionSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RetentionSegmentDesk:
    """Moves retention segments through their life cycle and keeps a journal of what it did."""

    store: RetentionSegmentStore
    validator: RetentionSegmentValidator
    clock: Clock
    journal: list[str]
    engine: RetentionSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RetentionSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RetentionSegmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"retention segment {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_retention_segment_desk(store: RetentionSegmentStore, clock: Clock) -> RetentionSegmentDesk:
    return RetentionSegmentDesk(
        store=store,
        validator=default_retention_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_retention_segment_engine(),
    )


def retention_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.47
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_retention_segment_code(code: str) -> str:
    """Puts a retention segment code in its canonical RS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RS-"):
        return clean
    return f"RS-{clean.replace(' ', '-')}"


def classify_retention_segment(score: float) -> str:
    """Names the band a retention segment score falls in."""
    if score < 6.2:
        return "low"
    if score < 32.7:
        return "ok"
    if score < 58.5:
        return "elevated"
    if score < 65.0:
        return "watch"
    return "minimal"


def probe_retention_segment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-segment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
