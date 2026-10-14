"""Strict incident records: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictIncidentRecordStatus(StrEnum):
    """Where a strict incident record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictIncidentRecord:
    """One strict incident record, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    accuracy: float
    score: float
    status: StrictIncidentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictIncidentRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictIncidentRecordStatus) -> bool:
        match self.status:
            case StrictIncidentRecordStatus.CREATED:
                return next_ == StrictIncidentRecordStatus.PUBLISHED or next_ == StrictIncidentRecordStatus.RETIRED
            case StrictIncidentRecordStatus.VALIDATED:
                match next_:
                    case StrictIncidentRecordStatus.PUBLISHED | StrictIncidentRecordStatus.RETIRED:
                        return True
                return False
            case StrictIncidentRecordStatus.PUBLISHED:
                match next_:
                    case StrictIncidentRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictIncidentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict incident record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy * self.score, 2)

    def copy(self) -> StrictIncidentRecord:
        return StrictIncidentRecord(
            code=self.code,
            name=self.name,
            summary=self.summary,
            accuracy=self.accuracy,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_incident_record(code: str, name: str) -> StrictIncidentRecord:
    """Starts a strict incident record in status created."""
    return StrictIncidentRecord(
        code=code,
        name=name,
        summary="",
        accuracy=0.0,
        score=0.0,
        status=StrictIncidentRecordStatus.CREATED,
    )


class StrictIncidentRecordRule(Protocol):
    """A rule a strict incident record must pass. Check returns its problems, or none."""

    def check(self, item: StrictIncidentRecord) -> list[str]: ...


@dataclass
class StrictIncidentRecordCodeLengthRule:
    max_length: int

    def check(self, item: StrictIncidentRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictIncidentRecordCodePrefixRule:
    prefix: str

    def check(self, item: StrictIncidentRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictIncidentRecordAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: StrictIncidentRecord) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class StrictIncidentRecordValidator:
    """Runs every rule of a strict incident record."""

    rules: list[StrictIncidentRecordRule]

    def validate(self, item: StrictIncidentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictIncidentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictIncidentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_incident_record_validator() -> StrictIncidentRecordValidator:
    return StrictIncidentRecordValidator(
        rules=[StrictIncidentRecordCodeLengthRule(max_length=255), StrictIncidentRecordCodePrefixRule(prefix="X"), StrictIncidentRecordAccuracyRangeRule(min=3.2, max=722.9)],
    )


class StrictIncidentRecordStore(Protocol):
    """Keeps strict incident records by code."""

    def find(self, code: str) -> StrictIncidentRecord | None: ...

    def save(self, item: StrictIncidentRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictIncidentRecord]: ...


@dataclass
class MemoryStrictIncidentRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictIncidentRecord]
    order: list[str]

    def find(self, code: str) -> StrictIncidentRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictIncidentRecord) -> None:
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

    def list(self) -> list[StrictIncidentRecord]:
        out: list[StrictIncidentRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_incident_record_store() -> StrictIncidentRecordStore:
    return MemoryStrictIncidentRecordStore(items={}, order=[])


@dataclass
class CachedStrictIncidentRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictIncidentRecordStore
    entries: dict[str, StrictIncidentRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictIncidentRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictIncidentRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictIncidentRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictIncidentRecord]:
        return self.inner.list()


def new_cached_strict_incident_record_store(
    inner: MemoryStrictIncidentRecordStore,
    ttl: int,
    clock: Clock,
) -> StrictIncidentRecordStore:
    return CachedStrictIncidentRecordStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictIncidentRecordQuery:
    """Selects strict incident records. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictIncidentRecord) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictIncidentRecord]) -> list[StrictIncidentRecord]:
        matched: list[StrictIncidentRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_incident_records(
    store: StrictIncidentRecordStore,
    query: StrictIncidentRecordQuery,
) -> list[StrictIncidentRecord]:
    return query.apply(store.list())


class StrictIncidentRecordAdjuster(Protocol):
    """One step of the strict incident record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictIncidentRecord, value: float) -> float: ...


@dataclass
class RoundingStrictIncidentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictIncidentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapStrictIncidentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictIncidentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictIncidentRecordScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: StrictIncidentRecord, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedStrictIncidentRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictIncidentRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictIncidentRecordEngine:
    """Runs the strict incident record steps in order and keeps a trace of each."""

    steps: list[StrictIncidentRecordAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictIncidentRecord) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictIncidentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_incident_record_engine(flags: Registry) -> StrictIncidentRecordEngine:
    return StrictIncidentRecordEngine(
        steps=[RoundingStrictIncidentRecordAdjuster(step=1.0), CapStrictIncidentRecordAdjuster(cap=49973.0), StrictIncidentRecordScoreOffsetAdjuster(weight=0.41), FlaggedStrictIncidentRecordAdjuster(flags=flags, flag="strict-incident-record-seasonal", percent=-0.2)],
        trace=[],
        floor=2.4,
        ceiling=69852.2,
    )


@dataclass
class StrictIncidentRecordView:
    """How screens and exports show a strict incident record."""

    code: str
    name: str
    summary: str
    accuracy: str
    score: str
    status_label: str


def to_strict_incident_record_view(item: StrictIncidentRecord) -> StrictIncidentRecordView:
    return StrictIncidentRecordView(
        code=item.code,
        name=item.name,
        summary=item.summary,
        accuracy=format(item.accuracy, ".2f"),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_incident_record_views(items: list[StrictIncidentRecord]) -> list[StrictIncidentRecordView]:
    views: list[StrictIncidentRecordView] = []
    for item in items:
        views.append(to_strict_incident_record_view(item))
    return views


def sum_strict_incident_record_view(view: StrictIncidentRecordView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_score = float(view.score)
    return parsed_accuracy + parsed_score


@dataclass
class StrictIncidentRecordReport:
    """Totals of strict incident records by name."""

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


def build_strict_incident_record_report(
    title: str,
    items: list[StrictIncidentRecord],
    clock: Clock,
) -> StrictIncidentRecordReport:
    groups: dict[str, list[StrictIncidentRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictIncidentRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return StrictIncidentRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictIncidentRecordCoordinator:
    """Moves strict incident records through their life cycle and keeps a journal of what it did."""

    store: StrictIncidentRecordStore
    validator: StrictIncidentRecordValidator
    clock: Clock
    journal: list[str]
    engine: StrictIncidentRecordEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident record {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictIncidentRecordStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictIncidentRecordStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict incident record {code} not found")
        result = self.engine.compute(item)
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


def new_strict_incident_record_coordinator(
    store: StrictIncidentRecordStore,
    clock: Clock,
    flags: Registry,
) -> StrictIncidentRecordCoordinator:
    return StrictIncidentRecordCoordinator(
        store=store,
        validator=default_strict_incident_record_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_incident_record_engine(flags),
    )


def strict_incident_record_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def strict_incident_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
