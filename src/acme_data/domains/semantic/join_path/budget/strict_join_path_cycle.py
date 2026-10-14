"""Strict join path cycles: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictJoinPathCycleStatus(StrEnum):
    """Where a strict join path cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictJoinPathCycle:
    """A strict join path cycle. Its code is unique within a tenant."""

    code: str
    title: str
    description: str
    segment: str
    pinned: bool
    version: int
    country: str
    checksum: str
    priority: int
    status: StrictJoinPathCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictJoinPathCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictJoinPathCycleStatus) -> bool:
        match self.status:
            case StrictJoinPathCycleStatus.PROPOSED:
                match next_:
                    case StrictJoinPathCycleStatus.APPROVED | StrictJoinPathCycleStatus.REJECTED:
                        return True
                return False
            case StrictJoinPathCycleStatus.APPROVED:
                match next_:
                    case StrictJoinPathCycleStatus.REJECTED | StrictJoinPathCycleStatus.WITHDRAWN:
                        return True
                return False
            case StrictJoinPathCycleStatus.REJECTED:
                return next_ == StrictJoinPathCycleStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictJoinPathCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict join path cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.version) * float(self.priority), 2)

    def copy(self) -> StrictJoinPathCycle:
        return StrictJoinPathCycle(
            code=self.code,
            title=self.title,
            description=self.description,
            segment=self.segment,
            pinned=self.pinned,
            version=self.version,
            country=self.country,
            checksum=self.checksum,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_join_path_cycle(code: str, title: str) -> StrictJoinPathCycle:
    """Starts a strict join path cycle in status proposed."""
    return StrictJoinPathCycle(
        code=code,
        title=title,
        description="",
        segment="",
        pinned=False,
        version=0,
        country="",
        checksum="",
        priority=0,
        status=StrictJoinPathCycleStatus.PROPOSED,
    )


class StrictJoinPathCycleRule(Protocol):
    """A rule a strict join path cycle must pass. Check returns its problems, or none."""

    def check(self, item: StrictJoinPathCycle) -> list[str]: ...


@dataclass
class StrictJoinPathCycleRequiredDescriptionRule:
    message: str

    def check(self, item: StrictJoinPathCycle) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathCycleDescriptionLengthRule:
    max_length: int

    def check(self, item: StrictJoinPathCycle) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictJoinPathCycleRequiredTitleRule:
    message: str

    def check(self, item: StrictJoinPathCycle) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictJoinPathCycleSegmentLengthRule:
    max_length: int

    def check(self, item: StrictJoinPathCycle) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictJoinPathCycleValidator:
    """Runs every rule of a strict join path cycle."""

    rules: list[StrictJoinPathCycleRule]

    def validate(self, item: StrictJoinPathCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictJoinPathCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictJoinPathCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_join_path_cycle_validator() -> StrictJoinPathCycleValidator:
    return StrictJoinPathCycleValidator(
        rules=[StrictJoinPathCycleRequiredDescriptionRule(message="strict join path cycle needs an entry"), StrictJoinPathCycleDescriptionLengthRule(max_length=3600), StrictJoinPathCycleRequiredTitleRule(message="strict join path cycle needs an entry"), StrictJoinPathCycleSegmentLengthRule(max_length=1000)],
    )


class StrictJoinPathCycleStore(Protocol):
    """Keeps strict join path cycles by code."""

    def find(self, code: str) -> StrictJoinPathCycle | None: ...

    def save(self, item: StrictJoinPathCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictJoinPathCycle]: ...


@dataclass
class MemoryStrictJoinPathCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictJoinPathCycle]
    order: list[str]

    def find(self, code: str) -> StrictJoinPathCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictJoinPathCycle) -> None:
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

    def list(self) -> list[StrictJoinPathCycle]:
        out: list[StrictJoinPathCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_join_path_cycle_store() -> StrictJoinPathCycleStore:
    return MemoryStrictJoinPathCycleStore(items={}, order=[])


@dataclass
class CachedStrictJoinPathCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictJoinPathCycleStore
    entries: dict[str, StrictJoinPathCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictJoinPathCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictJoinPathCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictJoinPathCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictJoinPathCycle]:
        return self.inner.list()


def new_cached_strict_join_path_cycle_store(
    inner: MemoryStrictJoinPathCycleStore,
    ttl: int,
    clock: Clock,
) -> StrictJoinPathCycleStore:
    return CachedStrictJoinPathCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictJoinPathCycleQuery:
    """Selects strict join path cycles. Empty fields match all."""

    segment: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictJoinPathCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictJoinPathCycle]) -> list[StrictJoinPathCycle]:
        matched: list[StrictJoinPathCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_join_path_cycles(
    store: StrictJoinPathCycleStore,
    query: StrictJoinPathCycleQuery,
) -> list[StrictJoinPathCycle]:
    return query.apply(store.list())


class StrictJoinPathCycleStep(Protocol):
    """One step of the strict join path cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictJoinPathCycle, value: float) -> float: ...


@dataclass
class StrictJoinPathCycleVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: StrictJoinPathCycle, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class RoundingStrictJoinPathCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictJoinPathCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictJoinPathCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictJoinPathCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictJoinPathCycleEngine:
    """Runs the strict join path cycle steps in order and keeps a trace of each."""

    steps: list[StrictJoinPathCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictJoinPathCycle) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictJoinPathCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_join_path_cycle_engine() -> StrictJoinPathCycleEngine:
    return StrictJoinPathCycleEngine(
        steps=[StrictJoinPathCycleVersionOffsetAdjuster(weight=1.43), RoundingStrictJoinPathCycleAdjuster(step=1.0), CapStrictJoinPathCycleAdjuster(cap=23239.0)],
        trace=[],
        floor=3.3,
        ceiling=79389.2,
    )


@dataclass
class StrictJoinPathCycleReport:
    """Totals of strict join path cycles by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_strict_join_path_cycle_report(
    title: str,
    items: list[StrictJoinPathCycle],
    clock: Clock,
) -> StrictJoinPathCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictJoinPathCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_join_path_cycle_code(code: str) -> str:
    """Puts a strict join path cycle code in its canonical SJPC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SJPC-"):
        return clean
    return f"SJPC-{clean.replace(' ', '-')}"


def strict_join_path_cycle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
