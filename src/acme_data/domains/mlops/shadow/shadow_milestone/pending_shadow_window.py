"""Pending shadow windows: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingShadowWindowStatus(StrEnum):
    """Where a pending shadow window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PendingShadowWindow:
    """The record of a pending shadow window and its current status."""

    code: str
    label: str
    drift: float
    quantity: int
    approved: bool
    sample_rate: float
    status: PendingShadowWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingShadowWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PendingShadowWindowStatus) -> bool:
        match self.status:
            case PendingShadowWindowStatus.DRAFT:
                match next_:
                    case PendingShadowWindowStatus.ACTIVE:
                        return True
                return False
            case PendingShadowWindowStatus.PENDING:
                return next_ == PendingShadowWindowStatus.CLOSED
            case PendingShadowWindowStatus.ACTIVE:
                match next_:
                    case PendingShadowWindowStatus.SUSPENDED | PendingShadowWindowStatus.CLOSED:
                        return True
                return False
            case PendingShadowWindowStatus.SUSPENDED:
                match next_:
                    case PendingShadowWindowStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingShadowWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending shadow window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(self.sample_rate + self.drift, 2)

    def copy(self) -> PendingShadowWindow:
        return PendingShadowWindow(
            code=self.code,
            label=self.label,
            drift=self.drift,
            quantity=self.quantity,
            approved=self.approved,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_shadow_window(code: str, label: str) -> PendingShadowWindow:
    """Starts a pending shadow window in status draft."""
    return PendingShadowWindow(
        code=code,
        label=label,
        drift=0.0,
        quantity=0,
        approved=False,
        sample_rate=0.0,
        status=PendingShadowWindowStatus.DRAFT,
    )


class PendingShadowWindowRule(Protocol):
    """A rule a pending shadow window must pass. Check returns its problems, or none."""

    def check(self, item: PendingShadowWindow) -> list[str]: ...


@dataclass
class PendingShadowWindowCodeLengthRule:
    max_length: int

    def check(self, item: PendingShadowWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingShadowWindowLabelLengthRule:
    max_length: int

    def check(self, item: PendingShadowWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingShadowWindowSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: PendingShadowWindow) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class PendingShadowWindowApprovedGuardRule:
    limit: float

    def check(self, item: PendingShadowWindow) -> list[str]:
        if item.approved and item.drift > self.limit:
            return [f"drift {item.drift} exceeds {self.limit} while approved"]
        return []


@dataclass
class PendingShadowWindowValidator:
    """Runs every rule of a pending shadow window."""

    rules: list[PendingShadowWindowRule]

    def validate(self, item: PendingShadowWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingShadowWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingShadowWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_shadow_window_validator() -> PendingShadowWindowValidator:
    return PendingShadowWindowValidator(
        rules=[PendingShadowWindowCodeLengthRule(max_length=80), PendingShadowWindowLabelLengthRule(max_length=64), PendingShadowWindowSampleRateRangeRule(min=9.4, max=402.0), PendingShadowWindowApprovedGuardRule(limit=3.3)],
    )


class PendingShadowWindowStore(Protocol):
    """Keeps pending shadow windows by code."""

    def find(self, code: str) -> PendingShadowWindow | None: ...

    def save(self, item: PendingShadowWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingShadowWindow]: ...


@dataclass
class MemoryPendingShadowWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingShadowWindow]
    order: list[str]

    def find(self, code: str) -> PendingShadowWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingShadowWindow) -> None:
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

    def list(self) -> list[PendingShadowWindow]:
        out: list[PendingShadowWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_shadow_window_store() -> PendingShadowWindowStore:
    return MemoryPendingShadowWindowStore(items={}, order=[])


@dataclass
class CachedPendingShadowWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingShadowWindowStore
    entries: dict[str, PendingShadowWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingShadowWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingShadowWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingShadowWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingShadowWindow]:
        return self.inner.list()


def new_cached_pending_shadow_window_store(
    inner: MemoryPendingShadowWindowStore,
    ttl: int,
    clock: Clock,
) -> PendingShadowWindowStore:
    return CachedPendingShadowWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingShadowWindowQuery:
    """Selects pending shadow windows. Empty fields match all."""

    label: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingShadowWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingShadowWindow]) -> list[PendingShadowWindow]:
        matched: list[PendingShadowWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_shadow_windows(
    store: PendingShadowWindowStore,
    query: PendingShadowWindowQuery,
) -> list[PendingShadowWindow]:
    return query.apply(store.list())


class PendingShadowWindowStep(Protocol):
    """One step of the pending shadow window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingShadowWindow, value: float) -> float: ...


@dataclass
class FlaggedPendingShadowWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingShadowWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingShadowWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingShadowWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelPendingShadowWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingShadowWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingShadowWindowEngine:
    """Runs the pending shadow window steps in order and keeps a trace of each."""

    steps: list[PendingShadowWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingShadowWindow) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingShadowWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_shadow_window_engine(flags: Registry) -> PendingShadowWindowEngine:
    return PendingShadowWindowEngine(
        steps=[FlaggedPendingShadowWindowAdjuster(flags=flags, flag="pending-shadow-window-strict", percent=-0.1), MinimumPendingShadowWindowAdjuster(minimum=40.1), LabelPendingShadowWindowAdjuster(factors={"north": 1.17, "south": 0.78})],
        trace=[],
        floor=2.5,
        ceiling=75047.7,
    )


@dataclass
class PendingShadowWindowView:
    """How screens and exports show a pending shadow window."""

    code: str
    label: str
    drift_text: str
    quantity_text: str
    approved: str
    sample_rate: str
    status_label: str


def to_pending_shadow_window_view(item: PendingShadowWindow) -> PendingShadowWindowView:
    return PendingShadowWindowView(
        code=item.code,
        label=truncate(item.label, 64),
        drift_text=format(item.drift, ".2f"),
        quantity_text=str(item.quantity),
        approved=f"{item.approved}",
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_shadow_window_views(items: list[PendingShadowWindow]) -> list[PendingShadowWindowView]:
    views: list[PendingShadowWindowView] = []
    for item in items:
        views.append(to_pending_shadow_window_view(item))
    return views


def sum_pending_shadow_window_view(view: PendingShadowWindowView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_quantity = int(view.quantity_text)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_drift + float(parsed_quantity) + parsed_sample_rate


@dataclass
class PendingShadowWindowReport:
    """Totals of pending shadow windows by label."""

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


def build_pending_shadow_window_report(
    title: str,
    items: list[PendingShadowWindow],
    clock: Clock,
) -> PendingShadowWindowReport:
    groups: dict[str, list[PendingShadowWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingShadowWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PendingShadowWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_shadow_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_shadow_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29395.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29395.0:
            break
        spent += amount
        accepted += 1
    return accepted


def pending_shadow_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60
