"""Pending parameter windows: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingParameterWindowStatus(StrEnum):
    """Where a pending parameter window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingParameterWindow:
    """A pending parameter window. Its code is unique within a tenant."""

    code: str
    name: str
    batch_size: int
    quantity: int
    sample_rate: float
    status: PendingParameterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingParameterWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingParameterWindowStatus) -> bool:
        match self.status:
            case PendingParameterWindowStatus.PLANNED:
                match next_:
                    case PendingParameterWindowStatus.IN_PROGRESS:
                        return True
                return False
            case PendingParameterWindowStatus.SCHEDULED:
                match next_:
                    case PendingParameterWindowStatus.COMPLETED | PendingParameterWindowStatus.CANCELLED:
                        return True
                return False
            case PendingParameterWindowStatus.IN_PROGRESS:
                return next_ == PendingParameterWindowStatus.CANCELLED
            case PendingParameterWindowStatus.COMPLETED:
                return next_ == PendingParameterWindowStatus.CANCELLED
        return False

    def move_to(self, next_: PendingParameterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending parameter window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_load(self) -> float:
        return round(float(self.quantity) + self.sample_rate, 2)

    def copy(self) -> PendingParameterWindow:
        return PendingParameterWindow(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_parameter_window(code: str, name: str) -> PendingParameterWindow:
    """Starts a pending parameter window in status planned."""
    return PendingParameterWindow(
        code=code,
        name=name,
        batch_size=0,
        quantity=0,
        sample_rate=0.0,
        status=PendingParameterWindowStatus.PLANNED,
    )


class PendingParameterWindowRule(Protocol):
    """A rule a pending parameter window must pass. Check returns its problems, or none."""

    def check(self, item: PendingParameterWindow) -> list[str]: ...


@dataclass
class PendingParameterWindowCodePrefixRule:
    prefix: str

    def check(self, item: PendingParameterWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingParameterWindowRequiredCodeRule:
    message: str

    def check(self, item: PendingParameterWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingParameterWindowSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingParameterWindow) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PendingParameterWindowBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: PendingParameterWindow) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class PendingParameterWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PendingParameterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class PendingParameterWindowValidator:
    """Runs every rule of a pending parameter window."""

    rules: list[PendingParameterWindowRule]

    def validate(self, item: PendingParameterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingParameterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingParameterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_parameter_window_validator() -> PendingParameterWindowValidator:
    return PendingParameterWindowValidator(
        rules=[PendingParameterWindowCodePrefixRule(prefix="X"), PendingParameterWindowRequiredCodeRule(message="pending parameter window needs a value"), PendingParameterWindowSampleRateRangeRule(min=8.0, max=3836.9), PendingParameterWindowBatchSizeRangeRule(min=1000, max=1000), PendingParameterWindowAllowedCodeRule(allowed=["scheduled", "manual"])],
    )


class PendingParameterWindowStore(Protocol):
    """Keeps pending parameter windows by code."""

    def find(self, code: str) -> PendingParameterWindow | None: ...

    def save(self, item: PendingParameterWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingParameterWindow]: ...


@dataclass
class MemoryPendingParameterWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingParameterWindow]
    order: list[str]

    def find(self, code: str) -> PendingParameterWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingParameterWindow) -> None:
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

    def list(self) -> list[PendingParameterWindow]:
        out: list[PendingParameterWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_parameter_window_store() -> PendingParameterWindowStore:
    return MemoryPendingParameterWindowStore(items={}, order=[])


@dataclass
class CachedPendingParameterWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingParameterWindowStore
    entries: dict[str, PendingParameterWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingParameterWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingParameterWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingParameterWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingParameterWindow]:
        return self.inner.list()


def new_cached_pending_parameter_window_store(
    inner: MemoryPendingParameterWindowStore,
    ttl: int,
    clock: Clock,
) -> PendingParameterWindowStore:
    return CachedPendingParameterWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingParameterWindowQuery:
    """Selects pending parameter windows. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingParameterWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingParameterWindow]) -> list[PendingParameterWindow]:
        matched: list[PendingParameterWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_parameter_windows(
    store: PendingParameterWindowStore,
    query: PendingParameterWindowQuery,
) -> list[PendingParameterWindow]:
    return query.apply(store.list())


@dataclass
class PendingParameterWindowReport:
    """Totals of pending parameter windows by name."""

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


def build_pending_parameter_window_report(
    title: str,
    items: list[PendingParameterWindow],
    clock: Clock,
) -> PendingParameterWindowReport:
    groups: dict[str, list[PendingParameterWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingParameterWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return PendingParameterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_pending_parameter_window(score: float) -> str:
    """Names the band a pending parameter window score falls in."""
    if score < 55.3:
        return "low"
    if score < 79.7:
        return "ok"
    return "minimal"


def pending_parameter_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_parameter_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-parameter-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
