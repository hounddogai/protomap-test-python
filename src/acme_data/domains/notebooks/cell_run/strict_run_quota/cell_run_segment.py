"""Cell run segments: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_adjustment.rolling_parameter_metric import (
    RollingParameterMetric,
    rolling_parameter_metric_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CellRunSegmentStatus(StrEnum):
    """Where a cell run segment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CellRunSegment:
    """A cell run segment as the cell run team keeps it."""

    code: str
    name: str
    score: float
    bytes_scanned: int
    limit: int
    external_ref: str
    status: CellRunSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunSegmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CellRunSegmentStatus) -> bool:
        match self.status:
            case CellRunSegmentStatus.PLANNED:
                match next_:
                    case CellRunSegmentStatus.IN_PROGRESS:
                        return True
                return False
            case CellRunSegmentStatus.SCHEDULED:
                match next_:
                    case CellRunSegmentStatus.COMPLETED | CellRunSegmentStatus.CANCELLED:
                        return True
                return False
            case CellRunSegmentStatus.IN_PROGRESS:
                match next_:
                    case CellRunSegmentStatus.COMPLETED | CellRunSegmentStatus.CANCELLED:
                        return True
                return False
            case CellRunSegmentStatus.COMPLETED:
                return next_ == CellRunSegmentStatus.CANCELLED
        return False

    def move_to(self, next_: CellRunSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'cell run segment'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.limit) - self.score, 2)

    def copy(self) -> CellRunSegment:
        return CellRunSegment(
            code=self.code,
            name=self.name,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_cell_run_segment(code: str, name: str) -> CellRunSegment:
    """Starts a cell run segment in status planned."""
    return CellRunSegment(
        code=code,
        name=name,
        score=0.0,
        bytes_scanned=0,
        limit=0,
        external_ref="",
        status=CellRunSegmentStatus.PLANNED,
    )


class CellRunSegmentRule(Protocol):
    """A rule a cell run segment must pass. Check returns its problems, or none."""

    def check(self, item: CellRunSegment) -> list[str]: ...


@dataclass
class CellRunSegmentRequiredNameRule:
    message: str

    def check(self, item: CellRunSegment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunSegmentAllowedNameRule:
    allowed: list[str]

    def check(self, item: CellRunSegment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class CellRunSegmentRequiredCodeRule:
    message: str

    def check(self, item: CellRunSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CellRunSegmentScoreRangeRule:
    min: float
    max: float

    def check(self, item: CellRunSegment) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class CellRunSegmentValidator:
    """Runs every rule of a cell run segment."""

    rules: list[CellRunSegmentRule]

    def validate(self, item: CellRunSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CellRunSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_segment_validator() -> CellRunSegmentValidator:
    return CellRunSegmentValidator(
        rules=[CellRunSegmentRequiredNameRule(message="cell run segment needs a value"), CellRunSegmentAllowedNameRule(allowed=["regional", "batched"]), CellRunSegmentRequiredCodeRule(message="cell run segment needs an entry"), CellRunSegmentScoreRangeRule(min=6.2, max=306.0)],
    )


class CellRunSegmentStore(Protocol):
    """Keeps cell run segments by code."""

    def find(self, code: str) -> CellRunSegment | None: ...

    def save(self, item: CellRunSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunSegment]: ...


@dataclass
class MemoryCellRunSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunSegment]
    order: list[str]

    def find(self, code: str) -> CellRunSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunSegment) -> None:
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

    def list(self) -> list[CellRunSegment]:
        out: list[CellRunSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_segment_store() -> CellRunSegmentStore:
    return MemoryCellRunSegmentStore(items={}, order=[])


@dataclass
class CachedCellRunSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunSegmentStore
    entries: dict[str, CellRunSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunSegment]:
        return self.inner.list()


def new_cached_cell_run_segment_store(
    inner: MemoryCellRunSegmentStore,
    ttl: int,
    clock: Clock,
) -> CellRunSegmentStore:
    return CachedCellRunSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunSegmentQuery:
    """Selects cell run segments. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunSegment) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunSegment]) -> list[CellRunSegment]:
        matched: list[CellRunSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_segments(store: CellRunSegmentStore, query: CellRunSegmentQuery) -> list[CellRunSegment]:
    return query.apply(store.list())


class CellRunSegmentModifier(Protocol):
    """One step of the cell run segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CellRunSegment, value: float) -> float: ...


@dataclass
class PercentCellRunSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CellRunSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCellRunSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CellRunSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCellRunSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CellRunSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CellRunSegmentBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: CellRunSegment, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredCellRunSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CellRunSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapCellRunSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CellRunSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CellRunSegmentEngine:
    """Runs the cell run segment steps in order and keeps a trace of each."""

    steps: list[CellRunSegmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CellRunSegment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[CellRunSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_cell_run_segment_engine(flags: Registry) -> CellRunSegmentEngine:
    return CellRunSegmentEngine(
        steps=[PercentCellRunSegmentAdjuster(percent=11.9), FlaggedCellRunSegmentAdjuster(flags=flags, flag="cell-run-segment-pending", percent=6.0), RoundingCellRunSegmentAdjuster(step=0.1), CellRunSegmentBytesScannedOffsetAdjuster(weight=1.55), TieredCellRunSegmentAdjuster(bounds=[127.0, 6405.0], rates=[0.92, 0.99]), CapCellRunSegmentAdjuster(cap=9898.0)],
        trace=[],
        floor=4.6,
        ceiling=91665.1,
    )


@dataclass
class CellRunSegmentView:
    """How screens and exports show a cell run segment."""

    code: str
    name_text: str
    score: str
    bytes_scanned: str
    limit_text: str
    external_ref: str
    status_label: str


def to_cell_run_segment_view(item: CellRunSegment) -> CellRunSegmentView:
    return CellRunSegmentView(
        code=item.code,
        name_text=item.name,
        score=format(item.score, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        limit_text=str(item.limit),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_segment_views(items: list[CellRunSegment]) -> list[CellRunSegmentView]:
    views: list[CellRunSegmentView] = []
    for item in items:
        views.append(to_cell_run_segment_view(item))
    return views


def sum_cell_run_segment_view(view: CellRunSegmentView) -> float:
    parsed_score = float(view.score)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_limit = int(view.limit_text)
    return parsed_score + float(parsed_bytes_scanned) + float(parsed_limit)


@dataclass
class CellRunSegmentReport:
    """Totals of cell run segments by name."""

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


def build_cell_run_segment_report(title: str, items: list[CellRunSegment], clock: Clock) -> CellRunSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return CellRunSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CellRunSegmentManager:
    """Moves cell run segments through their life cycle and keeps a journal of what it did."""

    store: CellRunSegmentStore
    validator: CellRunSegmentValidator
    clock: Clock
    journal: list[str]
    engine: CellRunSegmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunSegmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunSegmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run segment {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_cell_run_segment_manager(
    store: CellRunSegmentStore,
    clock: Clock,
    flags: Registry,
) -> CellRunSegmentManager:
    return CellRunSegmentManager(
        store=store,
        validator=default_cell_run_segment_validator(),
        clock=clock,
        journal=[],
        engine=default_cell_run_segment_engine(flags),
    )


def cell_run_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56037.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56037.0:
            break
        spent += amount
        accepted += 1
    return accepted


def cell_run_segment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_cell_run_segment(score: float) -> str:
    """Names the band a cell run segment score falls in."""
    if score < 72.6:
        return "elevated"
    if score < 99.1:
        return "medium"
    return "low"


def summarize_rolling_parameter_metrics_for_segment(items: list[RollingParameterMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_cell_run_segments_from_metric(items: list[RollingParameterMetric]) -> list[CellRunSegment]:
    out: list[CellRunSegment] = []
    for item in items:
        derived = new_cell_run_segment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_cell_run_segment(item: CellRunSegment) -> float:
    return rolling_parameter_metric_weight(7, True)
