"""Manual warehouse credit windows: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualWarehouseCreditWindowStatus(StrEnum):
    """Where a manual warehouse credit window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ManualWarehouseCreditWindow:
    """The record of a manual warehouse credit window and its current status."""

    code: str
    label: str
    window_days: int
    description: str
    version: int
    updated_at: int
    schema_version: int
    tags: list[str]
    timezone: str
    status: ManualWarehouseCreditWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualWarehouseCreditWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ManualWarehouseCreditWindowStatus) -> bool:
        match self.status:
            case ManualWarehouseCreditWindowStatus.IDLE:
                return next_ == ManualWarehouseCreditWindowStatus.WARMING
            case ManualWarehouseCreditWindowStatus.WARMING:
                return next_ == ManualWarehouseCreditWindowStatus.READY
            case ManualWarehouseCreditWindowStatus.READY:
                match next_:
                    case ManualWarehouseCreditWindowStatus.STOPPED:
                        return True
                return False
            case ManualWarehouseCreditWindowStatus.DRAINING:
                match next_:
                    case ManualWarehouseCreditWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualWarehouseCreditWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual warehouse credit window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{'manual warehouse credit window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(float(self.updated_at) - float(self.schema_version), 2)

    def copy(self) -> ManualWarehouseCreditWindow:
        return ManualWarehouseCreditWindow(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            description=self.description,
            version=self.version,
            updated_at=self.updated_at,
            schema_version=self.schema_version,
            tags=self.tags,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_warehouse_credit_window(code: str, label: str) -> ManualWarehouseCreditWindow:
    """Starts a manual warehouse credit window in status idle."""
    return ManualWarehouseCreditWindow(
        code=code,
        label=label,
        window_days=0,
        description="",
        version=0,
        updated_at=0,
        schema_version=0,
        tags=[],
        timezone="",
        status=ManualWarehouseCreditWindowStatus.IDLE,
    )


class ManualWarehouseCreditWindowRule(Protocol):
    """A rule a manual warehouse credit window must pass. Check returns its problems, or none."""

    def check(self, item: ManualWarehouseCreditWindow) -> list[str]: ...


@dataclass
class ManualWarehouseCreditWindowCodePrefixRule:
    prefix: str

    def check(self, item: ManualWarehouseCreditWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualWarehouseCreditWindowWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualWarehouseCreditWindow) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualWarehouseCreditWindowDescriptionLengthRule:
    max_length: int

    def check(self, item: ManualWarehouseCreditWindow) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualWarehouseCreditWindowRequiredCodeRule:
    message: str

    def check(self, item: ManualWarehouseCreditWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualWarehouseCreditWindowValidator:
    """Runs every rule of a manual warehouse credit window."""

    rules: list[ManualWarehouseCreditWindowRule]

    def validate(self, item: ManualWarehouseCreditWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualWarehouseCreditWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualWarehouseCreditWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_warehouse_credit_window_validator() -> ManualWarehouseCreditWindowValidator:
    return ManualWarehouseCreditWindowValidator(
        rules=[ManualWarehouseCreditWindowCodePrefixRule(prefix="REF"), ManualWarehouseCreditWindowWindowDaysRangeRule(min=1000, max=1000), ManualWarehouseCreditWindowDescriptionLengthRule(max_length=120), ManualWarehouseCreditWindowRequiredCodeRule(message="manual warehouse credit window needs an entry")],
    )


class ManualWarehouseCreditWindowStore(Protocol):
    """Keeps manual warehouse credit windows by code."""

    def find(self, code: str) -> ManualWarehouseCreditWindow | None: ...

    def save(self, item: ManualWarehouseCreditWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualWarehouseCreditWindow]: ...


@dataclass
class MemoryManualWarehouseCreditWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualWarehouseCreditWindow]
    order: list[str]

    def find(self, code: str) -> ManualWarehouseCreditWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualWarehouseCreditWindow) -> None:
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

    def list(self) -> list[ManualWarehouseCreditWindow]:
        out: list[ManualWarehouseCreditWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_warehouse_credit_window_store() -> ManualWarehouseCreditWindowStore:
    return MemoryManualWarehouseCreditWindowStore(items={}, order=[])


@dataclass
class CachedManualWarehouseCreditWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualWarehouseCreditWindowStore
    entries: dict[str, ManualWarehouseCreditWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualWarehouseCreditWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualWarehouseCreditWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualWarehouseCreditWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualWarehouseCreditWindow]:
        return self.inner.list()


def new_cached_manual_warehouse_credit_window_store(
    inner: MemoryManualWarehouseCreditWindowStore,
    ttl: int,
    clock: Clock,
) -> ManualWarehouseCreditWindowStore:
    return CachedManualWarehouseCreditWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualWarehouseCreditWindowQuery:
    """Selects manual warehouse credit windows. Empty fields match all."""

    label: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualWarehouseCreditWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualWarehouseCreditWindow]) -> list[ManualWarehouseCreditWindow]:
        matched: list[ManualWarehouseCreditWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_warehouse_credit_windows(
    store: ManualWarehouseCreditWindowStore,
    query: ManualWarehouseCreditWindowQuery,
) -> list[ManualWarehouseCreditWindow]:
    return query.apply(store.list())


class ManualWarehouseCreditWindowStep(Protocol):
    """One step of the manual warehouse credit window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualWarehouseCreditWindow, value: float) -> float: ...


@dataclass
class RoundingManualWarehouseCreditWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualWarehouseCreditWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedManualWarehouseCreditWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualWarehouseCreditWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualWarehouseCreditWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualWarehouseCreditWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualWarehouseCreditWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualWarehouseCreditWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualWarehouseCreditWindowEngine:
    """Runs the manual warehouse credit window steps in order and keeps a trace of each."""

    steps: list[ManualWarehouseCreditWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualWarehouseCreditWindow) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualWarehouseCreditWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_warehouse_credit_window_engine(flags: Registry) -> ManualWarehouseCreditWindowEngine:
    return ManualWarehouseCreditWindowEngine(
        steps=[RoundingManualWarehouseCreditWindowAdjuster(step=0.25), FlaggedManualWarehouseCreditWindowAdjuster(flags=flags, flag="manual-warehouse-credit-window-tiered", percent=-0.5), PercentManualWarehouseCreditWindowAdjuster(percent=-13.3), MinimumManualWarehouseCreditWindowAdjuster(minimum=24.3)],
        trace=[],
        floor=1.8,
        ceiling=63893.3,
    )


@dataclass
class ManualWarehouseCreditWindowView:
    """How screens and exports show a manual warehouse credit window."""

    code: str
    label: str
    window_days: str
    description: str
    version_text: str
    updated_at_text: str
    schema_version_text: str
    timezone_text: str
    status_label: str


def to_manual_warehouse_credit_window_view(item: ManualWarehouseCreditWindow) -> ManualWarehouseCreditWindowView:
    return ManualWarehouseCreditWindowView(
        code=truncate(item.code, 64),
        label=item.label,
        window_days=str(item.window_days),
        description=truncate(item.description, 80),
        version_text=str(item.version),
        updated_at_text=str(item.updated_at),
        schema_version_text=str(item.schema_version),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_warehouse_credit_window_views(
    items: list[ManualWarehouseCreditWindow],
) -> list[ManualWarehouseCreditWindowView]:
    views: list[ManualWarehouseCreditWindowView] = []
    for item in items:
        views.append(to_manual_warehouse_credit_window_view(item))
    return views


def sum_manual_warehouse_credit_window_view(view: ManualWarehouseCreditWindowView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_version = int(view.version_text)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_window_days) + float(parsed_version) + float(parsed_updated_at)


@dataclass
class ManualWarehouseCreditWindowReport:
    """Totals of manual warehouse credit windows by label."""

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


def build_manual_warehouse_credit_window_report(
    title: str,
    items: list[ManualWarehouseCreditWindow],
    clock: Clock,
) -> ManualWarehouseCreditWindowReport:
    groups: dict[str, list[ManualWarehouseCreditWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualWarehouseCreditWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ManualWarehouseCreditWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualWarehouseCreditWindowDesk:
    """Moves manual warehouse credit windows through their life cycle and keeps a journal of what it did."""

    store: ManualWarehouseCreditWindowStore
    validator: ManualWarehouseCreditWindowValidator
    clock: Clock
    journal: list[str]
    engine: ManualWarehouseCreditWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualWarehouseCreditWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualWarehouseCreditWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual warehouse credit window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_manual_warehouse_credit_window_desk(
    store: ManualWarehouseCreditWindowStore,
    clock: Clock,
    flags: Registry,
) -> ManualWarehouseCreditWindowDesk:
    return ManualWarehouseCreditWindowDesk(
        store=store,
        validator=default_manual_warehouse_credit_window_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_warehouse_credit_window_engine(flags),
    )


def classify_manual_warehouse_credit_window(score: float) -> str:
    """Names the band a manual warehouse credit window score falls in."""
    if score < 43.6:
        return "elevated"
    if score < 78.6:
        return "critical"
    if score < 85.3:
        return "watch"
    if score < 92.9:
        return "low"
    return "high"


def normalize_manual_warehouse_credit_window_code(code: str) -> str:
    """Puts a manual warehouse credit window code in its canonical MWCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MWCW-"):
        return clean
    return f"MWCW-{clean.replace(' ', '-')}"


def manual_warehouse_credit_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def manual_warehouse_credit_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 87310.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 87310.0:
            break
        spent += amount
        accepted += 1
    return accepted
