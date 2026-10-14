"""Lenient notebook windows: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.override_item.default_notebook_metric import DefaultNotebookMetric
from acme_data.domains.notebooks.notebook.override_item.weighted_notebook_override import (
    weighted_notebook_override_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientNotebookWindowStatus(StrEnum):
    """Where a lenient notebook window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LenientNotebookWindow:
    """A lenient notebook window as the notebook team keeps it."""

    code: str
    name: str
    freshness_hours: int
    updated_at: int
    contact_email: str
    limit: int
    expires_at: int
    sample_rate: float
    region: str
    timezone: str
    status: LenientNotebookWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientNotebookWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LenientNotebookWindowStatus) -> bool:
        match self.status:
            case LenientNotebookWindowStatus.PLANNED:
                match next_:
                    case LenientNotebookWindowStatus.SCHEDULED:
                        return True
                return False
            case LenientNotebookWindowStatus.SCHEDULED:
                match next_:
                    case LenientNotebookWindowStatus.COMPLETED | LenientNotebookWindowStatus.CANCELLED:
                        return True
                return False
            case LenientNotebookWindowStatus.IN_PROGRESS:
                match next_:
                    case LenientNotebookWindowStatus.CANCELLED:
                        return True
                return False
            case LenientNotebookWindowStatus.COMPLETED:
                match next_:
                    case LenientNotebookWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientNotebookWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient notebook window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(float(self.limit) - float(self.freshness_hours), 2)

    def copy(self) -> LenientNotebookWindow:
        return LenientNotebookWindow(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            updated_at=self.updated_at,
            contact_email=self.contact_email,
            limit=self.limit,
            expires_at=self.expires_at,
            sample_rate=self.sample_rate,
            region=self.region,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_lenient_notebook_window(code: str, name: str) -> LenientNotebookWindow:
    """Starts a lenient notebook window in status planned."""
    return LenientNotebookWindow(
        code=code,
        name=name,
        freshness_hours=0,
        updated_at=0,
        contact_email="",
        limit=0,
        expires_at=0,
        sample_rate=0.0,
        region="",
        timezone="",
        status=LenientNotebookWindowStatus.PLANNED,
    )


class LenientNotebookWindowRule(Protocol):
    """A rule a lenient notebook window must pass. Check returns its problems, or none."""

    def check(self, item: LenientNotebookWindow) -> list[str]: ...


@dataclass
class LenientNotebookWindowRequiredCodeRule:
    message: str

    def check(self, item: LenientNotebookWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientNotebookWindowContactEmailLengthRule:
    max_length: int

    def check(self, item: LenientNotebookWindow) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientNotebookWindowAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: LenientNotebookWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is unknown"]
        return []


@dataclass
class LenientNotebookWindowExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientNotebookWindow) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class LenientNotebookWindowValidator:
    """Runs every rule of a lenient notebook window."""

    rules: list[LenientNotebookWindowRule]

    def validate(self, item: LenientNotebookWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientNotebookWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientNotebookWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_notebook_window_validator() -> LenientNotebookWindowValidator:
    return LenientNotebookWindowValidator(
        rules=[LenientNotebookWindowRequiredCodeRule(message="lenient notebook window needs this field"), LenientNotebookWindowContactEmailLengthRule(max_length=32), LenientNotebookWindowAllowedTimezoneRule(allowed=["default"]), LenientNotebookWindowExpiresAtRangeRule(min=32, max=1000)],
    )


class LenientNotebookWindowStore(Protocol):
    """Keeps lenient notebook windows by code."""

    def find(self, code: str) -> LenientNotebookWindow | None: ...

    def save(self, item: LenientNotebookWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientNotebookWindow]: ...


@dataclass
class MemoryLenientNotebookWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientNotebookWindow]
    order: list[str]

    def find(self, code: str) -> LenientNotebookWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientNotebookWindow) -> None:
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

    def list(self) -> list[LenientNotebookWindow]:
        out: list[LenientNotebookWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_notebook_window_store() -> LenientNotebookWindowStore:
    return MemoryLenientNotebookWindowStore(items={}, order=[])


@dataclass
class CachedLenientNotebookWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientNotebookWindowStore
    entries: dict[str, LenientNotebookWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientNotebookWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientNotebookWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientNotebookWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientNotebookWindow]:
        return self.inner.list()


def new_cached_lenient_notebook_window_store(
    inner: MemoryLenientNotebookWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientNotebookWindowStore:
    return CachedLenientNotebookWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientNotebookWindowQuery:
    """Selects lenient notebook windows. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientNotebookWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientNotebookWindow]) -> list[LenientNotebookWindow]:
        matched: list[LenientNotebookWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_notebook_windows(
    store: LenientNotebookWindowStore,
    query: LenientNotebookWindowQuery,
) -> list[LenientNotebookWindow]:
    return query.apply(store.list())


class LenientNotebookWindowFactor(Protocol):
    """One step of the lenient notebook window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientNotebookWindow, value: float) -> float: ...


@dataclass
class PercentLenientNotebookWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientNotebookWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientNotebookWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientNotebookWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientNotebookWindowLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: LenientNotebookWindow, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredLenientNotebookWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientNotebookWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientNotebookWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientNotebookWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientNotebookWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientNotebookWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientNotebookWindowEngine:
    """Runs the lenient notebook window steps in order and keeps a trace of each."""

    steps: list[LenientNotebookWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientNotebookWindow) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientNotebookWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_notebook_window_engine(flags: Registry) -> LenientNotebookWindowEngine:
    return LenientNotebookWindowEngine(
        steps=[PercentLenientNotebookWindowAdjuster(percent=-8.8), FlaggedLenientNotebookWindowAdjuster(flags=flags, flag="lenient-notebook-window-fallback", percent=0.4), LenientNotebookWindowLimitOffsetAdjuster(weight=0.8), TieredLenientNotebookWindowAdjuster(bounds=[2278.0, 6976.0, 8964.0], rates=[0.98, 1.16, 0.85]), MinimumLenientNotebookWindowAdjuster(minimum=20.8), CapLenientNotebookWindowAdjuster(cap=18304.0)],
        trace=[],
        floor=4.1,
        ceiling=87482.9,
    )


@dataclass
class LenientNotebookWindowView:
    """How screens and exports show a lenient notebook window."""

    code_text: str
    name: str
    freshness_hours: str
    updated_at: str
    contact_email: str
    limit: str
    expires_at: str
    sample_rate: str
    region: str
    timezone: str
    status_label: str


def to_lenient_notebook_window_view(item: LenientNotebookWindow) -> LenientNotebookWindowView:
    return LenientNotebookWindowView(
        code_text=item.code,
        name=truncate(item.name, 64),
        freshness_hours=str(item.freshness_hours),
        updated_at=str(item.updated_at),
        contact_email=item.contact_email,
        limit=str(item.limit),
        expires_at=str(item.expires_at),
        sample_rate=format(item.sample_rate, ".2f"),
        region=item.region,
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_notebook_window_views(items: list[LenientNotebookWindow]) -> list[LenientNotebookWindowView]:
    views: list[LenientNotebookWindowView] = []
    for item in items:
        views.append(to_lenient_notebook_window_view(item))
    return views


def sum_lenient_notebook_window_view(view: LenientNotebookWindowView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_updated_at = int(view.updated_at)
    parsed_limit = int(view.limit)
    return float(parsed_freshness_hours) + float(parsed_updated_at) + float(parsed_limit)


@dataclass
class LenientNotebookWindowReport:
    """Totals of lenient notebook windows by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_lenient_notebook_window_report(
    title: str,
    items: list[LenientNotebookWindow],
    clock: Clock,
) -> LenientNotebookWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientNotebookWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientNotebookWindowCoordinator:
    """Moves lenient notebook windows through their life cycle and keeps a journal of what it did."""

    store: LenientNotebookWindowStore
    validator: LenientNotebookWindowValidator
    clock: Clock
    journal: list[str]
    engine: LenientNotebookWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientNotebookWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientNotebookWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient notebook window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_lenient_notebook_window_coordinator(
    store: LenientNotebookWindowStore,
    clock: Clock,
    flags: Registry,
) -> LenientNotebookWindowCoordinator:
    return LenientNotebookWindowCoordinator(
        store=store,
        validator=default_lenient_notebook_window_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_notebook_window_engine(flags),
    )


def classify_lenient_notebook_window(score: float) -> str:
    """Names the band a lenient notebook window score falls in."""
    if score < 36.0:
        return "elevated"
    if score < 43.6:
        return "watch"
    if score < 64.5:
        return "critical"
    return "minimal"


def merge_lenient_notebook_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_lenient_notebook_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-notebook-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_notebook_metrics_for_window(items: list[DefaultNotebookMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_lenient_notebook_windows_from_metric(items: list[DefaultNotebookMetric]) -> list[LenientNotebookWindow]:
    out: list[LenientNotebookWindow] = []
    for item in items:
        derived = new_lenient_notebook_window(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def reconcile_lenient_notebook_window(item: LenientNotebookWindow) -> str:
    return weighted_notebook_override_bucket(item.projected_value())
