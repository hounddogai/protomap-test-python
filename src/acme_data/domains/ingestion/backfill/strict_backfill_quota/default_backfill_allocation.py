"""Default backfill allocations: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultBackfillAllocationStatus(StrEnum):
    """Where a default backfill allocation is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultBackfillAllocation:
    """One default backfill allocation, with what the planners need to act on it."""

    code: str
    label: str
    watermark: int
    null_ratio: float
    ceiling: float
    checksum: str
    title: str
    amount: float
    bytes_scanned: int
    retries: int
    status: DefaultBackfillAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultBackfillAllocationStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultBackfillAllocationStatus) -> bool:
        match self.status:
            case DefaultBackfillAllocationStatus.REQUESTED:
                match next_:
                    case DefaultBackfillAllocationStatus.REVOKED | DefaultBackfillAllocationStatus.EXPIRED:
                        return True
                return False
            case DefaultBackfillAllocationStatus.GRANTED:
                return next_ == DefaultBackfillAllocationStatus.REVOKED
            case DefaultBackfillAllocationStatus.REVOKED:
                return next_ == DefaultBackfillAllocationStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultBackfillAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default backfill allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(self.amount * float(self.retries), 2)

    def copy(self) -> DefaultBackfillAllocation:
        return DefaultBackfillAllocation(
            code=self.code,
            label=self.label,
            watermark=self.watermark,
            null_ratio=self.null_ratio,
            ceiling=self.ceiling,
            checksum=self.checksum,
            title=self.title,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_backfill_allocation(code: str, label: str) -> DefaultBackfillAllocation:
    """Starts a default backfill allocation in status requested."""
    return DefaultBackfillAllocation(
        code=code,
        label=label,
        watermark=0,
        null_ratio=0.0,
        ceiling=0.0,
        checksum="",
        title="",
        amount=0.0,
        bytes_scanned=0,
        retries=0,
        status=DefaultBackfillAllocationStatus.REQUESTED,
    )


class DefaultBackfillAllocationRule(Protocol):
    """A rule a default backfill allocation must pass. Check returns its problems, or none."""

    def check(self, item: DefaultBackfillAllocation) -> list[str]: ...


@dataclass
class DefaultBackfillAllocationRequiredCodeRule:
    message: str

    def check(self, item: DefaultBackfillAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultBackfillAllocationTitleLengthRule:
    max_length: int

    def check(self, item: DefaultBackfillAllocation) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBackfillAllocationChecksumLengthRule:
    max_length: int

    def check(self, item: DefaultBackfillAllocation) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultBackfillAllocationValidator:
    """Runs every rule of a default backfill allocation."""

    rules: list[DefaultBackfillAllocationRule]

    def validate(self, item: DefaultBackfillAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultBackfillAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultBackfillAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_backfill_allocation_validator() -> DefaultBackfillAllocationValidator:
    return DefaultBackfillAllocationValidator(
        rules=[DefaultBackfillAllocationRequiredCodeRule(message="default backfill allocation needs a value"), DefaultBackfillAllocationTitleLengthRule(max_length=255), DefaultBackfillAllocationChecksumLengthRule(max_length=1000)],
    )


class DefaultBackfillAllocationStore(Protocol):
    """Keeps default backfill allocations by code."""

    def find(self, code: str) -> DefaultBackfillAllocation | None: ...

    def save(self, item: DefaultBackfillAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultBackfillAllocation]: ...


@dataclass
class MemoryDefaultBackfillAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultBackfillAllocation]
    order: list[str]

    def find(self, code: str) -> DefaultBackfillAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultBackfillAllocation) -> None:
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

    def list(self) -> list[DefaultBackfillAllocation]:
        out: list[DefaultBackfillAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_backfill_allocation_store() -> DefaultBackfillAllocationStore:
    return MemoryDefaultBackfillAllocationStore(items={}, order=[])


@dataclass
class CachedDefaultBackfillAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultBackfillAllocationStore
    entries: dict[str, DefaultBackfillAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultBackfillAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultBackfillAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultBackfillAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultBackfillAllocation]:
        return self.inner.list()


def new_cached_default_backfill_allocation_store(
    inner: MemoryDefaultBackfillAllocationStore,
    ttl: int,
    clock: Clock,
) -> DefaultBackfillAllocationStore:
    return CachedDefaultBackfillAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultBackfillAllocationQuery:
    """Selects default backfill allocations. Empty fields match all."""

    label: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultBackfillAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultBackfillAllocation]) -> list[DefaultBackfillAllocation]:
        matched: list[DefaultBackfillAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_backfill_allocations(
    store: DefaultBackfillAllocationStore,
    query: DefaultBackfillAllocationQuery,
) -> list[DefaultBackfillAllocation]:
    return query.apply(store.list())


class DefaultBackfillAllocationAdjuster(Protocol):
    """One step of the default backfill allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultBackfillAllocation, value: float) -> float: ...


@dataclass
class PercentDefaultBackfillAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultBackfillAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultBackfillAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultBackfillAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelDefaultBackfillAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultBackfillAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultBackfillAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultBackfillAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedDefaultBackfillAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultBackfillAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultBackfillAllocationEngine:
    """Runs the default backfill allocation steps in order and keeps a trace of each."""

    steps: list[DefaultBackfillAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultBackfillAllocation) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultBackfillAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_backfill_allocation_engine(flags: Registry) -> DefaultBackfillAllocationEngine:
    return DefaultBackfillAllocationEngine(
        steps=[PercentDefaultBackfillAllocationAdjuster(percent=10.8), CapDefaultBackfillAllocationAdjuster(cap=40679.0), LabelDefaultBackfillAllocationAdjuster(factors={"central": 1.12, "west": 1.35, "south": 0.91}), MinimumDefaultBackfillAllocationAdjuster(minimum=7.4), FlaggedDefaultBackfillAllocationAdjuster(flags=flags, flag="default-backfill-allocation-manual", percent=-3.1)],
        trace=[],
        floor=0.9,
        ceiling=52184.4,
    )


@dataclass
class DefaultBackfillAllocationView:
    """How screens and exports show a default backfill allocation."""

    code_text: str
    label: str
    watermark: str
    null_ratio: str
    ceiling_text: str
    checksum: str
    title_text: str
    amount: str
    bytes_scanned_text: str
    retries_text: str
    status_label: str


def to_default_backfill_allocation_view(item: DefaultBackfillAllocation) -> DefaultBackfillAllocationView:
    return DefaultBackfillAllocationView(
        code_text=item.code,
        label=item.label,
        watermark=str(item.watermark),
        null_ratio=format(item.null_ratio, ".2f"),
        ceiling_text=format(item.ceiling, ".2f"),
        checksum=item.checksum,
        title_text=item.title,
        amount=format(item.amount, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_default_backfill_allocation_views(
    items: list[DefaultBackfillAllocation],
) -> list[DefaultBackfillAllocationView]:
    views: list[DefaultBackfillAllocationView] = []
    for item in items:
        views.append(to_default_backfill_allocation_view(item))
    return views


def sum_default_backfill_allocation_view(view: DefaultBackfillAllocationView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_null_ratio = float(view.null_ratio)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_watermark) + parsed_null_ratio + parsed_ceiling


@dataclass
class DefaultBackfillAllocationReport:
    """Totals of default backfill allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_backfill_allocation_report(
    title: str,
    items: list[DefaultBackfillAllocation],
    clock: Clock,
) -> DefaultBackfillAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultBackfillAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultBackfillAllocationService:
    """Moves default backfill allocations through their life cycle and keeps a journal of what it did."""

    store: DefaultBackfillAllocationStore
    validator: DefaultBackfillAllocationValidator
    clock: Clock
    journal: list[str]
    engine: DefaultBackfillAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default backfill allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultBackfillAllocationStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default backfill allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultBackfillAllocationStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default backfill allocation {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_backfill_allocation_service(
    store: DefaultBackfillAllocationStore,
    clock: Clock,
    flags: Registry,
) -> DefaultBackfillAllocationService:
    return DefaultBackfillAllocationService(
        store=store,
        validator=default_default_backfill_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_default_backfill_allocation_engine(flags),
    )


def default_backfill_allocation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90367.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90367.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_backfill_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_default_backfill_allocation(score: float) -> str:
    """Names the band a default backfill allocation score falls in."""
    if score < 14.2:
        return "watch"
    if score < 35.4:
        return "high"
    if score < 99.2:
        return "medium"
    return "low"


def default_backfill_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.9
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
