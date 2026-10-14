"""Tiered evaluation cycles: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredEvaluationCycleStatus(StrEnum):
    """Where a tiered evaluation cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredEvaluationCycle:
    """One tiered evaluation cycle, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    sequence: int
    name: str
    segment: str
    score: float
    maximum: float
    accuracy: float
    starts_at: int
    status: TieredEvaluationCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredEvaluationCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredEvaluationCycleStatus) -> bool:
        match self.status:
            case TieredEvaluationCycleStatus.REQUESTED:
                return next_ == TieredEvaluationCycleStatus.EXPIRED
            case TieredEvaluationCycleStatus.GRANTED:
                match next_:
                    case TieredEvaluationCycleStatus.REVOKED | TieredEvaluationCycleStatus.EXPIRED:
                        return True
                return False
            case TieredEvaluationCycleStatus.REVOKED:
                match next_:
                    case TieredEvaluationCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredEvaluationCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered evaluation cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_load(self) -> float:
        return round(self.maximum - self.accuracy, 2)

    def copy(self) -> TieredEvaluationCycle:
        return TieredEvaluationCycle(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            sequence=self.sequence,
            name=self.name,
            segment=self.segment,
            score=self.score,
            maximum=self.maximum,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_tiered_evaluation_cycle(code: str, label: str) -> TieredEvaluationCycle:
    """Starts a tiered evaluation cycle in status requested."""
    return TieredEvaluationCycle(
        code=code,
        label=label,
        freshness_hours=0,
        sequence=0,
        name="",
        segment="",
        score=0.0,
        maximum=0.0,
        accuracy=0.0,
        starts_at=0,
        status=TieredEvaluationCycleStatus.REQUESTED,
    )


class TieredEvaluationCycleRule(Protocol):
    """A rule a tiered evaluation cycle must pass. Check returns its problems, or none."""

    def check(self, item: TieredEvaluationCycle) -> list[str]: ...


@dataclass
class TieredEvaluationCycleRequiredCodeRule:
    message: str

    def check(self, item: TieredEvaluationCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationCycleNameLengthRule:
    max_length: int

    def check(self, item: TieredEvaluationCycle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredEvaluationCycleRequiredSegmentRule:
    message: str

    def check(self, item: TieredEvaluationCycle) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredEvaluationCycleScoreRangeRule:
    min: float
    max: float

    def check(self, item: TieredEvaluationCycle) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredEvaluationCycleValidator:
    """Runs every rule of a tiered evaluation cycle."""

    rules: list[TieredEvaluationCycleRule]

    def validate(self, item: TieredEvaluationCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredEvaluationCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredEvaluationCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_evaluation_cycle_validator() -> TieredEvaluationCycleValidator:
    return TieredEvaluationCycleValidator(
        rules=[TieredEvaluationCycleRequiredCodeRule(message="tiered evaluation cycle needs this field"), TieredEvaluationCycleNameLengthRule(max_length=255), TieredEvaluationCycleRequiredSegmentRule(message="tiered evaluation cycle needs this field"), TieredEvaluationCycleScoreRangeRule(min=8.6, max=1634.3)],
    )


class TieredEvaluationCycleStore(Protocol):
    """Keeps tiered evaluation cycles by code."""

    def find(self, code: str) -> TieredEvaluationCycle | None: ...

    def save(self, item: TieredEvaluationCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredEvaluationCycle]: ...


@dataclass
class MemoryTieredEvaluationCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredEvaluationCycle]
    order: list[str]

    def find(self, code: str) -> TieredEvaluationCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredEvaluationCycle) -> None:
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

    def list(self) -> list[TieredEvaluationCycle]:
        out: list[TieredEvaluationCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_evaluation_cycle_store() -> TieredEvaluationCycleStore:
    return MemoryTieredEvaluationCycleStore(items={}, order=[])


@dataclass
class CachedTieredEvaluationCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredEvaluationCycleStore
    entries: dict[str, TieredEvaluationCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredEvaluationCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredEvaluationCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredEvaluationCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredEvaluationCycle]:
        return self.inner.list()


def new_cached_tiered_evaluation_cycle_store(
    inner: MemoryTieredEvaluationCycleStore,
    ttl: int,
    clock: Clock,
) -> TieredEvaluationCycleStore:
    return CachedTieredEvaluationCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredEvaluationCycleQuery:
    """Selects tiered evaluation cycles. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredEvaluationCycle) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredEvaluationCycle]) -> list[TieredEvaluationCycle]:
        matched: list[TieredEvaluationCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_evaluation_cycles(
    store: TieredEvaluationCycleStore,
    query: TieredEvaluationCycleQuery,
) -> list[TieredEvaluationCycle]:
    return query.apply(store.list())


class TieredEvaluationCycleFactor(Protocol):
    """One step of the tiered evaluation cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredEvaluationCycle, value: float) -> float: ...


@dataclass
class PercentTieredEvaluationCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredEvaluationCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentTieredEvaluationCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: TieredEvaluationCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTieredEvaluationCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredEvaluationCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredEvaluationCycleEngine:
    """Runs the tiered evaluation cycle steps in order and keeps a trace of each."""

    steps: list[TieredEvaluationCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredEvaluationCycle) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredEvaluationCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_evaluation_cycle_engine() -> TieredEvaluationCycleEngine:
    return TieredEvaluationCycleEngine(
        steps=[PercentTieredEvaluationCycleAdjuster(percent=-15.2), SegmentTieredEvaluationCycleAdjuster(factors={"retail": 1.01, "south": 0.99}), CapTieredEvaluationCycleAdjuster(cap=35181.0)],
        trace=[],
        floor=4.2,
        ceiling=84368.6,
    )


@dataclass
class TieredEvaluationCycleView:
    """How screens and exports show a tiered evaluation cycle."""

    code: str
    label_text: str
    freshness_hours: str
    sequence: str
    name_text: str
    segment: str
    score: str
    maximum: str
    accuracy_text: str
    starts_at_text: str
    status_label: str


def to_tiered_evaluation_cycle_view(item: TieredEvaluationCycle) -> TieredEvaluationCycleView:
    return TieredEvaluationCycleView(
        code=item.code,
        label_text=item.label,
        freshness_hours=str(item.freshness_hours),
        sequence=str(item.sequence),
        name_text=truncate(item.name, 64),
        segment=truncate(item.segment, 80),
        score=format(item.score, ".2f"),
        maximum=format(item.maximum, ".2f"),
        accuracy_text=format(item.accuracy, ".2f"),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_evaluation_cycle_views(items: list[TieredEvaluationCycle]) -> list[TieredEvaluationCycleView]:
    views: list[TieredEvaluationCycleView] = []
    for item in items:
        views.append(to_tiered_evaluation_cycle_view(item))
    return views


def sum_tiered_evaluation_cycle_view(view: TieredEvaluationCycleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_sequence = int(view.sequence)
    parsed_score = float(view.score)
    return float(parsed_freshness_hours) + float(parsed_sequence) + parsed_score


@dataclass
class TieredEvaluationCycleReport:
    """Totals of tiered evaluation cycles by segment."""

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


def build_tiered_evaluation_cycle_report(
    title: str,
    items: list[TieredEvaluationCycle],
    clock: Clock,
) -> TieredEvaluationCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return TieredEvaluationCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredEvaluationCycleService:
    """Moves tiered evaluation cycles through their life cycle and keeps a journal of what it did."""

    store: TieredEvaluationCycleStore
    validator: TieredEvaluationCycleValidator
    clock: Clock
    journal: list[str]
    engine: TieredEvaluationCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered evaluation cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredEvaluationCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered evaluation cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredEvaluationCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered evaluation cycle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_evaluation_cycle_service(
    store: TieredEvaluationCycleStore,
    clock: Clock,
) -> TieredEvaluationCycleService:
    return TieredEvaluationCycleService(
        store=store,
        validator=default_tiered_evaluation_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_evaluation_cycle_engine(),
    )


def classify_tiered_evaluation_cycle(score: float) -> str:
    """Names the band a tiered evaluation cycle score falls in."""
    if score < 30.1:
        return "high"
    if score < 95.2:
        return "watch"
    return "critical"


def probe_tiered_evaluation_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-evaluation-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_evaluation_cycle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
