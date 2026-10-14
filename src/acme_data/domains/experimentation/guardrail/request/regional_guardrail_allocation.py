"""Regional guardrail allocations: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalGuardrailAllocationStatus(StrEnum):
    """Where a regional guardrail allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalGuardrailAllocation:
    """The record of a regional guardrail allocation and its current status."""

    code: str
    name: str
    segment: str
    tags: list[str]
    null_ratio: float
    freshness_hours: int
    status: RegionalGuardrailAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalGuardrailAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalGuardrailAllocationStatus) -> bool:
        match self.status:
            case RegionalGuardrailAllocationStatus.NEW:
                match next_:
                    case RegionalGuardrailAllocationStatus.RUNNING | RegionalGuardrailAllocationStatus.DONE:
                        return True
                return False
            case RegionalGuardrailAllocationStatus.QUEUED:
                return next_ == RegionalGuardrailAllocationStatus.RUNNING or next_ == RegionalGuardrailAllocationStatus.DONE
            case RegionalGuardrailAllocationStatus.RUNNING:
                return next_ == RegionalGuardrailAllocationStatus.DONE or next_ == RegionalGuardrailAllocationStatus.FAILED
            case RegionalGuardrailAllocationStatus.DONE:
                match next_:
                    case RegionalGuardrailAllocationStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalGuardrailAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional guardrail allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_exposure(self) -> float:
        return round(self.null_ratio + float(self.freshness_hours), 2)

    def copy(self) -> RegionalGuardrailAllocation:
        return RegionalGuardrailAllocation(
            code=self.code,
            name=self.name,
            segment=self.segment,
            tags=self.tags,
            null_ratio=self.null_ratio,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_guardrail_allocation(code: str, name: str) -> RegionalGuardrailAllocation:
    """Starts a regional guardrail allocation in status new."""
    return RegionalGuardrailAllocation(
        code=code,
        name=name,
        segment="",
        tags=[],
        null_ratio=0.0,
        freshness_hours=0,
        status=RegionalGuardrailAllocationStatus.NEW,
    )


class RegionalGuardrailAllocationRule(Protocol):
    """A rule a regional guardrail allocation must pass. Check returns its problems, or none."""

    def check(self, item: RegionalGuardrailAllocation) -> list[str]: ...


@dataclass
class RegionalGuardrailAllocationRequiredCodeRule:
    message: str

    def check(self, item: RegionalGuardrailAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalGuardrailAllocationCodeLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailAllocation) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailAllocationNameLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailAllocation) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailAllocationAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: RegionalGuardrailAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is below minimum"]
        return []


@dataclass
class RegionalGuardrailAllocationSegmentLengthRule:
    max_length: int

    def check(self, item: RegionalGuardrailAllocation) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalGuardrailAllocationCodePrefixRule:
    prefix: str

    def check(self, item: RegionalGuardrailAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalGuardrailAllocationValidator:
    """Runs every rule of a regional guardrail allocation."""

    rules: list[RegionalGuardrailAllocationRule]

    def validate(self, item: RegionalGuardrailAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalGuardrailAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalGuardrailAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_guardrail_allocation_validator() -> RegionalGuardrailAllocationValidator:
    return RegionalGuardrailAllocationValidator(
        rules=[RegionalGuardrailAllocationRequiredCodeRule(message="regional guardrail allocation needs this field"), RegionalGuardrailAllocationCodeLengthRule(max_length=64), RegionalGuardrailAllocationNameLengthRule(max_length=64), RegionalGuardrailAllocationAllowedSegmentRule(allowed=["tiered", "global", "pending"]), RegionalGuardrailAllocationSegmentLengthRule(max_length=16), RegionalGuardrailAllocationCodePrefixRule(prefix="ACM")],
    )


class RegionalGuardrailAllocationStore(Protocol):
    """Keeps regional guardrail allocations by code."""

    def find(self, code: str) -> RegionalGuardrailAllocation | None: ...

    def save(self, item: RegionalGuardrailAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalGuardrailAllocation]: ...


@dataclass
class MemoryRegionalGuardrailAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalGuardrailAllocation]
    order: list[str]

    def find(self, code: str) -> RegionalGuardrailAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalGuardrailAllocation) -> None:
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

    def list(self) -> list[RegionalGuardrailAllocation]:
        out: list[RegionalGuardrailAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_guardrail_allocation_store() -> RegionalGuardrailAllocationStore:
    return MemoryRegionalGuardrailAllocationStore(items={}, order=[])


@dataclass
class CachedRegionalGuardrailAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalGuardrailAllocationStore
    entries: dict[str, RegionalGuardrailAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalGuardrailAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalGuardrailAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalGuardrailAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalGuardrailAllocation]:
        return self.inner.list()


def new_cached_regional_guardrail_allocation_store(
    inner: MemoryRegionalGuardrailAllocationStore,
    ttl: int,
    clock: Clock,
) -> RegionalGuardrailAllocationStore:
    return CachedRegionalGuardrailAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalGuardrailAllocationQuery:
    """Selects regional guardrail allocations. Empty fields match all."""

    segment: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalGuardrailAllocation) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalGuardrailAllocation]) -> list[RegionalGuardrailAllocation]:
        matched: list[RegionalGuardrailAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_guardrail_allocations(
    store: RegionalGuardrailAllocationStore,
    query: RegionalGuardrailAllocationQuery,
) -> list[RegionalGuardrailAllocation]:
    return query.apply(store.list())


class RegionalGuardrailAllocationFactor(Protocol):
    """One step of the regional guardrail allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalGuardrailAllocation, value: float) -> float: ...


@dataclass
class RoundingRegionalGuardrailAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalGuardrailAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalGuardrailAllocationFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RegionalGuardrailAllocation, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class MinimumRegionalGuardrailAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalGuardrailAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalGuardrailAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalGuardrailAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRegionalGuardrailAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalGuardrailAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalGuardrailAllocationEngine:
    """Runs the regional guardrail allocation steps in order and keeps a trace of each."""

    steps: list[RegionalGuardrailAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalGuardrailAllocation) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[RegionalGuardrailAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_guardrail_allocation_engine() -> RegionalGuardrailAllocationEngine:
    return RegionalGuardrailAllocationEngine(
        steps=[RoundingRegionalGuardrailAllocationAdjuster(step=1.0), RegionalGuardrailAllocationFreshnessHoursOffsetAdjuster(weight=1.07), MinimumRegionalGuardrailAllocationAdjuster(minimum=15.8), PercentRegionalGuardrailAllocationAdjuster(percent=-23.5), CapRegionalGuardrailAllocationAdjuster(cap=13278.0)],
        trace=[],
        floor=0.8,
        ceiling=77891.0,
    )


@dataclass
class RegionalGuardrailAllocationView:
    """How screens and exports show a regional guardrail allocation."""

    code: str
    name: str
    segment: str
    null_ratio: str
    freshness_hours: str
    status_label: str


def to_regional_guardrail_allocation_view(item: RegionalGuardrailAllocation) -> RegionalGuardrailAllocationView:
    return RegionalGuardrailAllocationView(
        code=item.code,
        name=item.name,
        segment=truncate(item.segment, 40),
        null_ratio=format(item.null_ratio, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_regional_guardrail_allocation_views(
    items: list[RegionalGuardrailAllocation],
) -> list[RegionalGuardrailAllocationView]:
    views: list[RegionalGuardrailAllocationView] = []
    for item in items:
        views.append(to_regional_guardrail_allocation_view(item))
    return views


def sum_regional_guardrail_allocation_view(view: RegionalGuardrailAllocationView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_freshness_hours = int(view.freshness_hours)
    return parsed_null_ratio + float(parsed_freshness_hours)


@dataclass
class RegionalGuardrailAllocationReport:
    """Totals of regional guardrail allocations by segment."""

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


def build_regional_guardrail_allocation_report(
    title: str,
    items: list[RegionalGuardrailAllocation],
    clock: Clock,
) -> RegionalGuardrailAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return RegionalGuardrailAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_regional_guardrail_allocation(score: float) -> str:
    """Names the band a regional guardrail allocation score falls in."""
    if score < 52.1:
        return "low"
    if score < 83.7:
        return "minimal"
    if score < 90.7:
        return "watch"
    return "critical"


def regional_guardrail_allocation_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
