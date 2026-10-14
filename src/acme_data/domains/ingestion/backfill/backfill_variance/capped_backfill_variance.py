"""Capped backfill variances: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedBackfillVarianceStatus(StrEnum):
    """Where a capped backfill variance is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedBackfillVariance:
    """The record of a capped backfill variance and its current status."""

    code: str
    name: str
    priority: int
    ratio: float
    pinned: bool
    capacity: int
    archived: bool
    floor_value: float
    updated_at: int
    freshness_hours: int
    status: CappedBackfillVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedBackfillVarianceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedBackfillVarianceStatus) -> bool:
        match self.status:
            case CappedBackfillVarianceStatus.DRAFT:
                return next_ == CappedBackfillVarianceStatus.ACTIVE
            case CappedBackfillVarianceStatus.PENDING:
                return next_ == CappedBackfillVarianceStatus.SUSPENDED
            case CappedBackfillVarianceStatus.ACTIVE:
                match next_:
                    case CappedBackfillVarianceStatus.SUSPENDED:
                        return True
                return False
            case CappedBackfillVarianceStatus.SUSPENDED:
                match next_:
                    case CappedBackfillVarianceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedBackfillVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped backfill variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.ratio * float(self.priority), 2)

    def copy(self) -> CappedBackfillVariance:
        return CappedBackfillVariance(
            code=self.code,
            name=self.name,
            priority=self.priority,
            ratio=self.ratio,
            pinned=self.pinned,
            capacity=self.capacity,
            archived=self.archived,
            floor_value=self.floor_value,
            updated_at=self.updated_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_backfill_variance(code: str, name: str) -> CappedBackfillVariance:
    """Starts a capped backfill variance in status draft."""
    return CappedBackfillVariance(
        code=code,
        name=name,
        priority=0,
        ratio=0.0,
        pinned=False,
        capacity=0,
        archived=False,
        floor_value=0.0,
        updated_at=0,
        freshness_hours=0,
        status=CappedBackfillVarianceStatus.DRAFT,
    )


class CappedBackfillVarianceRule(Protocol):
    """A rule a capped backfill variance must pass. Check returns its problems, or none."""

    def check(self, item: CappedBackfillVariance) -> list[str]: ...


@dataclass
class CappedBackfillVarianceCodePrefixRule:
    prefix: str

    def check(self, item: CappedBackfillVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedBackfillVarianceCodeLengthRule:
    max_length: int

    def check(self, item: CappedBackfillVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBackfillVarianceNameLengthRule:
    max_length: int

    def check(self, item: CappedBackfillVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedBackfillVarianceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedBackfillVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class CappedBackfillVarianceRequiredCodeRule:
    message: str

    def check(self, item: CappedBackfillVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedBackfillVarianceValidator:
    """Runs every rule of a capped backfill variance."""

    rules: list[CappedBackfillVarianceRule]

    def validate(self, item: CappedBackfillVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedBackfillVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedBackfillVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_backfill_variance_validator() -> CappedBackfillVarianceValidator:
    return CappedBackfillVarianceValidator(
        rules=[CappedBackfillVarianceCodePrefixRule(prefix="ACM"), CappedBackfillVarianceCodeLengthRule(max_length=64), CappedBackfillVarianceNameLengthRule(max_length=32), CappedBackfillVarianceAllowedCodeRule(allowed=["batched", "pending", "strict"]), CappedBackfillVarianceRequiredCodeRule(message="capped backfill variance needs a value")],
    )


class CappedBackfillVarianceStore(Protocol):
    """Keeps capped backfill variances by code."""

    def find(self, code: str) -> CappedBackfillVariance | None: ...

    def save(self, item: CappedBackfillVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedBackfillVariance]: ...


@dataclass
class MemoryCappedBackfillVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedBackfillVariance]
    order: list[str]

    def find(self, code: str) -> CappedBackfillVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedBackfillVariance) -> None:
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

    def list(self) -> list[CappedBackfillVariance]:
        out: list[CappedBackfillVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_backfill_variance_store() -> CappedBackfillVarianceStore:
    return MemoryCappedBackfillVarianceStore(items={}, order=[])


@dataclass
class CachedCappedBackfillVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedBackfillVarianceStore
    entries: dict[str, CappedBackfillVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedBackfillVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedBackfillVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedBackfillVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedBackfillVariance]:
        return self.inner.list()


def new_cached_capped_backfill_variance_store(
    inner: MemoryCappedBackfillVarianceStore,
    ttl: int,
    clock: Clock,
) -> CappedBackfillVarianceStore:
    return CachedCappedBackfillVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedBackfillVarianceQuery:
    """Selects capped backfill variances. Empty fields match all."""

    name: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedBackfillVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedBackfillVariance]) -> list[CappedBackfillVariance]:
        matched: list[CappedBackfillVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_backfill_variances(
    store: CappedBackfillVarianceStore,
    query: CappedBackfillVarianceQuery,
) -> list[CappedBackfillVariance]:
    return query.apply(store.list())


class CappedBackfillVarianceFactor(Protocol):
    """One step of the capped backfill variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedBackfillVariance, value: float) -> float: ...


@dataclass
class FlaggedCappedBackfillVarianceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedBackfillVariance, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedBackfillVarianceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedBackfillVariance, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCappedBackfillVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedBackfillVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedBackfillVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedBackfillVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedBackfillVariancePriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: CappedBackfillVariance, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredCappedBackfillVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedBackfillVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedBackfillVarianceEngine:
    """Runs the capped backfill variance steps in order and keeps a trace of each."""

    steps: list[CappedBackfillVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedBackfillVariance) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[CappedBackfillVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_backfill_variance_engine(flags: Registry) -> CappedBackfillVarianceEngine:
    return CappedBackfillVarianceEngine(
        steps=[FlaggedCappedBackfillVarianceAdjuster(flags=flags, flag="capped-backfill-variance-primary", percent=-4.5), CapCappedBackfillVarianceAdjuster(cap=48729.0), PercentCappedBackfillVarianceAdjuster(percent=13.5), RoundingCappedBackfillVarianceAdjuster(step=1.0), CappedBackfillVariancePriorityOffsetAdjuster(weight=1.21), TieredCappedBackfillVarianceAdjuster(bounds=[4781.0, 7548.0, 9916.0, 9978.0], rates=[1.02, 1.09, 0.85, 1.12])],
        trace=[],
        floor=0.2,
        ceiling=55607.6,
    )


@dataclass
class CappedBackfillVarianceView:
    """How screens and exports show a capped backfill variance."""

    code_text: str
    name_text: str
    priority: str
    ratio_text: str
    pinned: str
    capacity: str
    archived: str
    floor_value: str
    updated_at: str
    freshness_hours: str
    status_label: str


def to_capped_backfill_variance_view(item: CappedBackfillVariance) -> CappedBackfillVarianceView:
    return CappedBackfillVarianceView(
        code_text=item.code,
        name_text=item.name,
        priority=str(item.priority),
        ratio_text=format(item.ratio, ".2f"),
        pinned=f"{item.pinned}",
        capacity=str(item.capacity),
        archived=f"{item.archived}",
        floor_value=format(item.floor_value, ".2f"),
        updated_at=str(item.updated_at),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_capped_backfill_variance_views(items: list[CappedBackfillVariance]) -> list[CappedBackfillVarianceView]:
    views: list[CappedBackfillVarianceView] = []
    for item in items:
        views.append(to_capped_backfill_variance_view(item))
    return views


def sum_capped_backfill_variance_view(view: CappedBackfillVarianceView) -> float:
    parsed_priority = int(view.priority)
    parsed_ratio = float(view.ratio_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_priority) + parsed_ratio + float(parsed_capacity)


@dataclass
class CappedBackfillVarianceReport:
    """Totals of capped backfill variances by name."""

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


def build_capped_backfill_variance_report(
    title: str,
    items: list[CappedBackfillVariance],
    clock: Clock,
) -> CappedBackfillVarianceReport:
    groups: dict[str, list[CappedBackfillVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedBackfillVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return CappedBackfillVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedBackfillVarianceManager:
    """Moves capped backfill variances through their life cycle and keeps a journal of what it did."""

    store: CappedBackfillVarianceStore
    validator: CappedBackfillVarianceValidator
    clock: Clock
    journal: list[str]
    engine: CappedBackfillVarianceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped backfill variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedBackfillVarianceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped backfill variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedBackfillVarianceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped backfill variance {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_capped_backfill_variance_manager(
    store: CappedBackfillVarianceStore,
    clock: Clock,
    flags: Registry,
) -> CappedBackfillVarianceManager:
    return CappedBackfillVarianceManager(
        store=store,
        validator=default_capped_backfill_variance_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_backfill_variance_engine(flags),
    )


def capped_backfill_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_capped_backfill_variance_code(code: str) -> str:
    """Puts a capped backfill variance code in its canonical CBV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CBV-"):
        return clean
    return f"CBV-{clean.replace(' ', '-')}"
