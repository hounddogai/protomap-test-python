"""Primary connector windows: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryConnectorWindowStatus(StrEnum):
    """Where a primary connector window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimaryConnectorWindow:
    """A primary connector window as the connector team keeps it."""

    code: str
    label: str
    active: bool
    source: str
    rate: float
    attributes: dict[str, str]
    window_days: int
    status: PrimaryConnectorWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConnectorWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConnectorWindowStatus) -> bool:
        match self.status:
            case PrimaryConnectorWindowStatus.NEW:
                return next_ == PrimaryConnectorWindowStatus.QUEUED or next_ == PrimaryConnectorWindowStatus.RUNNING
            case PrimaryConnectorWindowStatus.QUEUED:
                return next_ == PrimaryConnectorWindowStatus.FAILED
            case PrimaryConnectorWindowStatus.RUNNING:
                return next_ == PrimaryConnectorWindowStatus.DONE
            case PrimaryConnectorWindowStatus.DONE:
                return next_ == PrimaryConnectorWindowStatus.FAILED
        return False

    def move_to(self, next_: PrimaryConnectorWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary connector window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.rate * float(self.window_days), 2)

    def copy(self) -> PrimaryConnectorWindow:
        return PrimaryConnectorWindow(
            code=self.code,
            label=self.label,
            active=self.active,
            source=self.source,
            rate=self.rate,
            attributes=self.attributes,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_connector_window(code: str, label: str) -> PrimaryConnectorWindow:
    """Starts a primary connector window in status new."""
    return PrimaryConnectorWindow(
        code=code,
        label=label,
        active=False,
        source="",
        rate=0.0,
        attributes={},
        window_days=0,
        status=PrimaryConnectorWindowStatus.NEW,
    )


class PrimaryConnectorWindowRule(Protocol):
    """A rule a primary connector window must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConnectorWindow) -> list[str]: ...


@dataclass
class PrimaryConnectorWindowActiveGuardRule:
    limit: float

    def check(self, item: PrimaryConnectorWindow) -> list[str]:
        if item.active and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while active"]
        return []


@dataclass
class PrimaryConnectorWindowRequiredCodeRule:
    message: str

    def check(self, item: PrimaryConnectorWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConnectorWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimaryConnectorWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class PrimaryConnectorWindowRequiredLabelRule:
    message: str

    def check(self, item: PrimaryConnectorWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConnectorWindowSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryConnectorWindow) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConnectorWindowRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConnectorWindow) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConnectorWindowValidator:
    """Runs every rule of a primary connector window."""

    rules: list[PrimaryConnectorWindowRule]

    def validate(self, item: PrimaryConnectorWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryConnectorWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConnectorWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_connector_window_validator() -> PrimaryConnectorWindowValidator:
    return PrimaryConnectorWindowValidator(
        rules=[PrimaryConnectorWindowActiveGuardRule(limit=7.4), PrimaryConnectorWindowRequiredCodeRule(message="primary connector window needs this field"), PrimaryConnectorWindowAllowedCodeRule(allowed=["pending", "fallback", "capped"]), PrimaryConnectorWindowRequiredLabelRule(message="primary connector window needs this field"), PrimaryConnectorWindowSourceLengthRule(max_length=32), PrimaryConnectorWindowRateRangeRule(min=3.1, max=87.5)],
    )


class PrimaryConnectorWindowStore(Protocol):
    """Keeps primary connector windows by code."""

    def find(self, code: str) -> PrimaryConnectorWindow | None: ...

    def save(self, item: PrimaryConnectorWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryConnectorWindow]: ...


@dataclass
class MemoryPrimaryConnectorWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryConnectorWindow]
    order: list[str]

    def find(self, code: str) -> PrimaryConnectorWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryConnectorWindow) -> None:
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

    def list(self) -> list[PrimaryConnectorWindow]:
        out: list[PrimaryConnectorWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_connector_window_store() -> PrimaryConnectorWindowStore:
    return MemoryPrimaryConnectorWindowStore(items={}, order=[])


@dataclass
class CachedPrimaryConnectorWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryConnectorWindowStore
    entries: dict[str, PrimaryConnectorWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryConnectorWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryConnectorWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryConnectorWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryConnectorWindow]:
        return self.inner.list()


def new_cached_primary_connector_window_store(
    inner: MemoryPrimaryConnectorWindowStore,
    ttl: int,
    clock: Clock,
) -> PrimaryConnectorWindowStore:
    return CachedPrimaryConnectorWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryConnectorWindowQuery:
    """Selects primary connector windows. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryConnectorWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryConnectorWindow]) -> list[PrimaryConnectorWindow]:
        matched: list[PrimaryConnectorWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_connector_windows(
    store: PrimaryConnectorWindowStore,
    query: PrimaryConnectorWindowQuery,
) -> list[PrimaryConnectorWindow]:
    return query.apply(store.list())


class PrimaryConnectorWindowModifier(Protocol):
    """One step of the primary connector window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConnectorWindow, value: float) -> float: ...


@dataclass
class TieredPrimaryConnectorWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryConnectorWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryConnectorWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryConnectorWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourcePrimaryConnectorWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: PrimaryConnectorWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PrimaryConnectorWindowEngine:
    """Runs the primary connector window steps in order and keeps a trace of each."""

    steps: list[PrimaryConnectorWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryConnectorWindow) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryConnectorWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_connector_window_engine() -> PrimaryConnectorWindowEngine:
    return PrimaryConnectorWindowEngine(
        steps=[TieredPrimaryConnectorWindowAdjuster(bounds=[225.0, 2104.0, 9988.0], rates=[1.14, 1.13, 1.03]), PercentPrimaryConnectorWindowAdjuster(percent=20.8), SourcePrimaryConnectorWindowAdjuster(factors={"north": 1.16, "retail": 1.05})],
        trace=[],
        floor=0.4,
        ceiling=88757.2,
    )


@dataclass
class PrimaryConnectorWindowView:
    """How screens and exports show a primary connector window."""

    code: str
    label_text: str
    active: str
    source: str
    rate: str
    window_days: str
    status_label: str


def to_primary_connector_window_view(item: PrimaryConnectorWindow) -> PrimaryConnectorWindowView:
    return PrimaryConnectorWindowView(
        code=item.code,
        label_text=item.label,
        active=f"{item.active}",
        source=item.source,
        rate=format(item.rate, ".2f"),
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_connector_window_views(items: list[PrimaryConnectorWindow]) -> list[PrimaryConnectorWindowView]:
    views: list[PrimaryConnectorWindowView] = []
    for item in items:
        views.append(to_primary_connector_window_view(item))
    return views


def sum_primary_connector_window_view(view: PrimaryConnectorWindowView) -> float:
    parsed_rate = float(view.rate)
    parsed_window_days = int(view.window_days)
    return parsed_rate + float(parsed_window_days)


@dataclass
class PrimaryConnectorWindowReport:
    """Totals of primary connector windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_connector_window_report(
    title: str,
    items: list[PrimaryConnectorWindow],
    clock: Clock,
) -> PrimaryConnectorWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryConnectorWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_primary_connector_window_code(code: str) -> str:
    """Puts a primary connector window code in its canonical PCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCW-"):
        return clean
    return f"PCW-{clean.replace(' ', '-')}"


def primary_connector_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_connector_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 23120.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 23120.0:
            break
        spent += amount
        accepted += 1
    return accepted
