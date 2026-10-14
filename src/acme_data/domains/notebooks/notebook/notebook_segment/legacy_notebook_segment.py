"""Legacy notebook segments: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyNotebookSegmentStatus(StrEnum):
    """Where a legacy notebook segment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyNotebookSegment:
    """A legacy notebook segment as the notebook team keeps it."""

    code: str
    name: str
    archived: bool
    capacity: int
    summary: str
    cost: float
    retries: int
    approved: bool
    status: LegacyNotebookSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyNotebookSegmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyNotebookSegmentStatus) -> bool:
        match self.status:
            case LegacyNotebookSegmentStatus.IDLE:
                return next_ == LegacyNotebookSegmentStatus.READY
            case LegacyNotebookSegmentStatus.WARMING:
                match next_:
                    case LegacyNotebookSegmentStatus.DRAINING | LegacyNotebookSegmentStatus.STOPPED:
                        return True
                return False
            case LegacyNotebookSegmentStatus.READY:
                return next_ == LegacyNotebookSegmentStatus.DRAINING or next_ == LegacyNotebookSegmentStatus.STOPPED
            case LegacyNotebookSegmentStatus.DRAINING:
                return next_ == LegacyNotebookSegmentStatus.STOPPED
        return False

    def move_to(self, next_: LegacyNotebookSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy notebook segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_volume(self) -> float:
        return round(self.cost + float(self.capacity), 2)

    def copy(self) -> LegacyNotebookSegment:
        return LegacyNotebookSegment(
            code=self.code,
            name=self.name,
            archived=self.archived,
            capacity=self.capacity,
            summary=self.summary,
            cost=self.cost,
            retries=self.retries,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_notebook_segment(code: str, name: str) -> LegacyNotebookSegment:
    """Starts a legacy notebook segment in status idle."""
    return LegacyNotebookSegment(
        code=code,
        name=name,
        archived=False,
        capacity=0,
        summary="",
        cost=0.0,
        retries=0,
        approved=False,
        status=LegacyNotebookSegmentStatus.IDLE,
    )


class LegacyNotebookSegmentRule(Protocol):
    """A rule a legacy notebook segment must pass. Check returns its problems, or none."""

    def check(self, item: LegacyNotebookSegment) -> list[str]: ...


@dataclass
class LegacyNotebookSegmentRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyNotebookSegment) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class LegacyNotebookSegmentCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyNotebookSegment) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyNotebookSegmentRequiredNameRule:
    message: str

    def check(self, item: LegacyNotebookSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyNotebookSegmentNameLengthRule:
    max_length: int

    def check(self, item: LegacyNotebookSegment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyNotebookSegmentRequiredCodeRule:
    message: str

    def check(self, item: LegacyNotebookSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyNotebookSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: LegacyNotebookSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class LegacyNotebookSegmentValidator:
    """Runs every rule of a legacy notebook segment."""

    rules: list[LegacyNotebookSegmentRule]

    def validate(self, item: LegacyNotebookSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyNotebookSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyNotebookSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_notebook_segment_validator() -> LegacyNotebookSegmentValidator:
    return LegacyNotebookSegmentValidator(
        rules=[LegacyNotebookSegmentRetriesRangeRule(min=16, max=80), LegacyNotebookSegmentCostRangeRule(min=0.4, max=3923.5), LegacyNotebookSegmentRequiredNameRule(message="legacy notebook segment needs an entry"), LegacyNotebookSegmentNameLengthRule(max_length=1000), LegacyNotebookSegmentRequiredCodeRule(message="legacy notebook segment needs an entry"), LegacyNotebookSegmentAllowedNameRule(allowed=["scheduled", "tiered"])],
    )


class LegacyNotebookSegmentStore(Protocol):
    """Keeps legacy notebook segments by code."""

    def find(self, code: str) -> LegacyNotebookSegment | None: ...

    def save(self, item: LegacyNotebookSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyNotebookSegment]: ...


@dataclass
class MemoryLegacyNotebookSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyNotebookSegment]
    order: list[str]

    def find(self, code: str) -> LegacyNotebookSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyNotebookSegment) -> None:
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

    def list(self) -> list[LegacyNotebookSegment]:
        out: list[LegacyNotebookSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_notebook_segment_store() -> LegacyNotebookSegmentStore:
    return MemoryLegacyNotebookSegmentStore(items={}, order=[])


@dataclass
class CachedLegacyNotebookSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyNotebookSegmentStore
    entries: dict[str, LegacyNotebookSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyNotebookSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyNotebookSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyNotebookSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyNotebookSegment]:
        return self.inner.list()


def new_cached_legacy_notebook_segment_store(
    inner: MemoryLegacyNotebookSegmentStore,
    ttl: int,
    clock: Clock,
) -> LegacyNotebookSegmentStore:
    return CachedLegacyNotebookSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyNotebookSegmentQuery:
    """Selects legacy notebook segments. Empty fields match all."""

    name: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyNotebookSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyNotebookSegment]) -> list[LegacyNotebookSegment]:
        matched: list[LegacyNotebookSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_notebook_segments(
    store: LegacyNotebookSegmentStore,
    query: LegacyNotebookSegmentQuery,
) -> list[LegacyNotebookSegment]:
    return query.apply(store.list())


class LegacyNotebookSegmentModifier(Protocol):
    """One step of the legacy notebook segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyNotebookSegment, value: float) -> float: ...


@dataclass
class TieredLegacyNotebookSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyNotebookSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyNotebookSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyNotebookSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentLegacyNotebookSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyNotebookSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameLegacyNotebookSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: LegacyNotebookSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyNotebookSegmentEngine:
    """Runs the legacy notebook segment steps in order and keeps a trace of each."""

    steps: list[LegacyNotebookSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyNotebookSegment) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LegacyNotebookSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_notebook_segment_engine() -> LegacyNotebookSegmentEngine:
    return LegacyNotebookSegmentEngine(
        steps=[TieredLegacyNotebookSegmentAdjuster(bounds=[4084.0, 5343.0, 6028.0, 8877.0], rates=[1.06, 1.06, 1.0, 1.18]), MinimumLegacyNotebookSegmentAdjuster(minimum=35.3), PercentLegacyNotebookSegmentAdjuster(percent=-23.5), NameLegacyNotebookSegmentAdjuster(factors={"north": 0.84, "south": 1.36, "online": 0.76})],
        trace=[],
        floor=0.6,
        ceiling=70962.4,
    )


@dataclass
class LegacyNotebookSegmentReport:
    """Totals of legacy notebook segments by name."""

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


def build_legacy_notebook_segment_report(
    title: str,
    items: list[LegacyNotebookSegment],
    clock: Clock,
) -> LegacyNotebookSegmentReport:
    groups: dict[str, list[LegacyNotebookSegment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyNotebookSegment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return LegacyNotebookSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyNotebookSegmentWorkflow:
    """Moves legacy notebook segments through their life cycle and keeps a journal of what it did."""

    store: LegacyNotebookSegmentStore
    validator: LegacyNotebookSegmentValidator
    clock: Clock
    journal: list[str]
    engine: LegacyNotebookSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy notebook segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyNotebookSegmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy notebook segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyNotebookSegmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy notebook segment {code} not found")
        result = self.engine.run(item)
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


def new_legacy_notebook_segment_workflow(
    store: LegacyNotebookSegmentStore,
    clock: Clock,
) -> LegacyNotebookSegmentWorkflow:
    return LegacyNotebookSegmentWorkflow(
        store=store,
        validator=default_legacy_notebook_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_notebook_segment_engine(),
    )


def normalize_legacy_notebook_segment_code(code: str) -> str:
    """Puts a legacy notebook segment code in its canonical LNS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LNS-"):
        return clean
    return f"LNS-{clean.replace(' ', '-')}"


def merge_legacy_notebook_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_notebook_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 71766.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 71766.0:
            break
        spent += amount
        accepted += 1
    return accepted
