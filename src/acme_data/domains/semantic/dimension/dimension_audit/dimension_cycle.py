"""Dimension cycles: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionCycleStatus(StrEnum):
    """Where a dimension cycle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DimensionCycle:
    """One dimension cycle, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    window_days: int
    active: bool
    threshold: float
    status: DimensionCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionCycleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DimensionCycleStatus) -> bool:
        match self.status:
            case DimensionCycleStatus.DRAFT:
                match next_:
                    case DimensionCycleStatus.ACTIVE:
                        return True
                return False
            case DimensionCycleStatus.PENDING:
                match next_:
                    case DimensionCycleStatus.ACTIVE:
                        return True
                return False
            case DimensionCycleStatus.ACTIVE:
                return next_ == DimensionCycleStatus.SUSPENDED or next_ == DimensionCycleStatus.CLOSED
            case DimensionCycleStatus.SUSPENDED:
                return next_ == DimensionCycleStatus.CLOSED
        return False

    def move_to(self, next_: DimensionCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_exposure(self) -> float:
        return round(float(self.window_days) + self.threshold, 2)

    def copy(self) -> DimensionCycle:
        return DimensionCycle(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            window_days=self.window_days,
            active=self.active,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_dimension_cycle(code: str, title: str) -> DimensionCycle:
    """Starts a dimension cycle in status draft."""
    return DimensionCycle(
        code=code,
        title=title,
        job_id="",
        window_days=0,
        active=False,
        threshold=0.0,
        status=DimensionCycleStatus.DRAFT,
    )


class DimensionCycleRule(Protocol):
    """A rule a dimension cycle must pass. Check returns its problems, or none."""

    def check(self, item: DimensionCycle) -> list[str]: ...


@dataclass
class DimensionCycleActiveGuardRule:
    limit: int

    def check(self, item: DimensionCycle) -> list[str]:
        if item.active and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while active"]
        return []


@dataclass
class DimensionCycleJobIdLengthRule:
    max_length: int

    def check(self, item: DimensionCycle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionCycleCodePrefixRule:
    prefix: str

    def check(self, item: DimensionCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DimensionCycleCodeLengthRule:
    max_length: int

    def check(self, item: DimensionCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionCycleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DimensionCycle) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionCycleRequiredCodeRule:
    message: str

    def check(self, item: DimensionCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionCycleValidator:
    """Runs every rule of a dimension cycle."""

    rules: list[DimensionCycleRule]

    def validate(self, item: DimensionCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DimensionCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_cycle_validator() -> DimensionCycleValidator:
    return DimensionCycleValidator(
        rules=[DimensionCycleActiveGuardRule(limit=16), DimensionCycleJobIdLengthRule(max_length=80), DimensionCycleCodePrefixRule(prefix="Q"), DimensionCycleCodeLengthRule(max_length=16), DimensionCycleThresholdRangeRule(min=5.9, max=2307.5), DimensionCycleRequiredCodeRule(message="dimension cycle needs an entry")],
    )


class DimensionCycleStore(Protocol):
    """Keeps dimension cycles by code."""

    def find(self, code: str) -> DimensionCycle | None: ...

    def save(self, item: DimensionCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionCycle]: ...


@dataclass
class MemoryDimensionCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionCycle]
    order: list[str]

    def find(self, code: str) -> DimensionCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionCycle) -> None:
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

    def list(self) -> list[DimensionCycle]:
        out: list[DimensionCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_cycle_store() -> DimensionCycleStore:
    return MemoryDimensionCycleStore(items={}, order=[])


@dataclass
class CachedDimensionCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionCycleStore
    entries: dict[str, DimensionCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionCycle]:
        return self.inner.list()


def new_cached_dimension_cycle_store(
    inner: MemoryDimensionCycleStore,
    ttl: int,
    clock: Clock,
) -> DimensionCycleStore:
    return CachedDimensionCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DimensionCycleQuery:
    """Selects dimension cycles. Empty fields match all."""

    title: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionCycle) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionCycle]) -> list[DimensionCycle]:
        matched: list[DimensionCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_cycles(store: DimensionCycleStore, query: DimensionCycleQuery) -> list[DimensionCycle]:
    return query.apply(store.list())


@dataclass
class DimensionCycleView:
    """How screens and exports show a dimension cycle."""

    code: str
    title_text: str
    job_id_text: str
    window_days: str
    active_text: str
    threshold_text: str
    status_label: str


def to_dimension_cycle_view(item: DimensionCycle) -> DimensionCycleView:
    return DimensionCycleView(
        code=truncate(item.code, 120),
        title_text=item.title,
        job_id_text=item.job_id,
        window_days=str(item.window_days),
        active_text=f"{item.active}",
        threshold_text=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_dimension_cycle_views(items: list[DimensionCycle]) -> list[DimensionCycleView]:
    views: list[DimensionCycleView] = []
    for item in items:
        views.append(to_dimension_cycle_view(item))
    return views


def sum_dimension_cycle_view(view: DimensionCycleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_threshold = float(view.threshold_text)
    return float(parsed_window_days) + parsed_threshold


@dataclass
class DimensionCycleReport:
    """Totals of dimension cycles by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_dimension_cycle_report(title: str, items: list[DimensionCycle], clock: Clock) -> DimensionCycleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DimensionCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_dimension_cycle_code(code: str) -> str:
    """Puts a dimension cycle code in its canonical DC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DC-"):
        return clean
    return f"DC-{clean.replace(' ', '-')}"


def merge_dimension_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_dimension_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("dimension-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls
