"""Exposure summaries: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureSummaryStatus(StrEnum):
    """Where a exposure summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExposureSummary:
    """A exposure summary. Its code is unique within a tenant."""

    code: str
    label: str
    sequence: int
    segment: str
    priority: int
    expires_at: int
    visible: bool
    pinned: bool
    status: ExposureSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExposureSummaryStatus) -> bool:
        match self.status:
            case ExposureSummaryStatus.CREATED:
                match next_:
                    case ExposureSummaryStatus.VALIDATED | ExposureSummaryStatus.PUBLISHED:
                        return True
                return False
            case ExposureSummaryStatus.VALIDATED:
                match next_:
                    case ExposureSummaryStatus.PUBLISHED | ExposureSummaryStatus.RETIRED:
                        return True
                return False
            case ExposureSummaryStatus.PUBLISHED:
                return next_ == ExposureSummaryStatus.RETIRED
        return False

    def move_to(self, next_: ExposureSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_total(self) -> float:
        return round(float(self.expires_at) + float(self.sequence), 2)

    def copy(self) -> ExposureSummary:
        return ExposureSummary(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            segment=self.segment,
            priority=self.priority,
            expires_at=self.expires_at,
            visible=self.visible,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_exposure_summary(code: str, label: str) -> ExposureSummary:
    """Starts a exposure summary in status created."""
    return ExposureSummary(
        code=code,
        label=label,
        sequence=0,
        segment="",
        priority=0,
        expires_at=0,
        visible=False,
        pinned=False,
        status=ExposureSummaryStatus.CREATED,
    )


class ExposureSummaryRule(Protocol):
    """A rule a exposure summary must pass. Check returns its problems, or none."""

    def check(self, item: ExposureSummary) -> list[str]: ...


@dataclass
class ExposureSummarySegmentLengthRule:
    max_length: int

    def check(self, item: ExposureSummary) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureSummaryRequiredCodeRule:
    message: str

    def check(self, item: ExposureSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureSummaryCodePrefixRule:
    prefix: str

    def check(self, item: ExposureSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureSummaryValidator:
    """Runs every rule of a exposure summary."""

    rules: list[ExposureSummaryRule]

    def validate(self, item: ExposureSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExposureSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_summary_validator() -> ExposureSummaryValidator:
    return ExposureSummaryValidator(
        rules=[ExposureSummarySegmentLengthRule(max_length=80), ExposureSummaryRequiredCodeRule(message="exposure summary needs an entry"), ExposureSummaryCodePrefixRule(prefix="OPS")],
    )


class ExposureSummaryStore(Protocol):
    """Keeps exposure summaries by code."""

    def find(self, code: str) -> ExposureSummary | None: ...

    def save(self, item: ExposureSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureSummary]: ...


@dataclass
class MemoryExposureSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureSummary]
    order: list[str]

    def find(self, code: str) -> ExposureSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureSummary) -> None:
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

    def list(self) -> list[ExposureSummary]:
        out: list[ExposureSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_summary_store() -> ExposureSummaryStore:
    return MemoryExposureSummaryStore(items={}, order=[])


@dataclass
class CachedExposureSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureSummaryStore
    entries: dict[str, ExposureSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureSummary]:
        return self.inner.list()


def new_cached_exposure_summary_store(
    inner: MemoryExposureSummaryStore,
    ttl: int,
    clock: Clock,
) -> ExposureSummaryStore:
    return CachedExposureSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureSummaryQuery:
    """Selects exposure summaries. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureSummary) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureSummary]) -> list[ExposureSummary]:
        matched: list[ExposureSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_summaries(store: ExposureSummaryStore, query: ExposureSummaryQuery) -> list[ExposureSummary]:
    return query.apply(store.list())


class ExposureSummaryAdjuster(Protocol):
    """One step of the exposure summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureSummary, value: float) -> float: ...


@dataclass
class TieredExposureSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentExposureSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExposureSummaryPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: ExposureSummary, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class FlaggedExposureSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExposureSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentExposureSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ExposureSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureSummaryEngine:
    """Runs the exposure summary steps in order and keeps a trace of each."""

    steps: list[ExposureSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExposureSummary) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[ExposureSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_exposure_summary_engine(flags: Registry) -> ExposureSummaryEngine:
    return ExposureSummaryEngine(
        steps=[TieredExposureSummaryAdjuster(bounds=[29.0, 9766.0], rates=[1.09, 0.81]), PercentExposureSummaryAdjuster(percent=-24.1), ExposureSummaryPriorityOffsetAdjuster(weight=1.44), FlaggedExposureSummaryAdjuster(flags=flags, flag="exposure-summary-seasonal", percent=8.3), CapExposureSummaryAdjuster(cap=20977.0), SegmentExposureSummaryAdjuster(factors={"west": 1.35, "north": 0.77})],
        trace=[],
        floor=1.8,
        ceiling=1261.5,
    )


@dataclass
class ExposureSummaryReport:
    """Totals of exposure summaries by segment."""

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


def build_exposure_summary_report(title: str, items: list[ExposureSummary], clock: Clock) -> ExposureSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return ExposureSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureSummaryManager:
    """Moves exposure summaries through their life cycle and keeps a journal of what it did."""

    store: ExposureSummaryStore
    validator: ExposureSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ExposureSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureSummaryStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureSummaryStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure summary {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_summary_manager(
    store: ExposureSummaryStore,
    clock: Clock,
    flags: Registry,
) -> ExposureSummaryManager:
    return ExposureSummaryManager(
        store=store,
        validator=default_exposure_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_summary_engine(flags),
    )


def exposure_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def exposure_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
