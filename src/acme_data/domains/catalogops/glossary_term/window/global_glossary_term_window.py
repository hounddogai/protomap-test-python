"""Global glossary term windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalGlossaryTermWindowStatus(StrEnum):
    """Where a global glossary term window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalGlossaryTermWindow:
    """A global glossary term window. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    source: str
    pinned: bool
    window_days: int
    status: GlobalGlossaryTermWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGlossaryTermWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalGlossaryTermWindowStatus) -> bool:
        match self.status:
            case GlobalGlossaryTermWindowStatus.NEW:
                return next_ == GlobalGlossaryTermWindowStatus.DONE
            case GlobalGlossaryTermWindowStatus.QUEUED:
                return next_ == GlobalGlossaryTermWindowStatus.DONE or next_ == GlobalGlossaryTermWindowStatus.FAILED
            case GlobalGlossaryTermWindowStatus.RUNNING:
                match next_:
                    case GlobalGlossaryTermWindowStatus.DONE:
                        return True
                return False
            case GlobalGlossaryTermWindowStatus.DONE:
                return next_ == GlobalGlossaryTermWindowStatus.FAILED
        return False

    def move_to(self, next_: GlobalGlossaryTermWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global glossary term window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> GlobalGlossaryTermWindow:
        return GlobalGlossaryTermWindow(
            code=self.code,
            name=self.name,
            description=self.description,
            source=self.source,
            pinned=self.pinned,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_glossary_term_window(code: str, name: str) -> GlobalGlossaryTermWindow:
    """Starts a global glossary term window in status new."""
    return GlobalGlossaryTermWindow(
        code=code,
        name=name,
        description="",
        source="",
        pinned=False,
        window_days=0,
        status=GlobalGlossaryTermWindowStatus.NEW,
    )


class GlobalGlossaryTermWindowRule(Protocol):
    """A rule a global glossary term window must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGlossaryTermWindow) -> list[str]: ...


@dataclass
class GlobalGlossaryTermWindowCodePrefixRule:
    prefix: str

    def check(self, item: GlobalGlossaryTermWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalGlossaryTermWindowWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGlossaryTermWindow) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermWindowCodeLengthRule:
    max_length: int

    def check(self, item: GlobalGlossaryTermWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGlossaryTermWindowPinnedGuardRule:
    limit: int

    def check(self, item: GlobalGlossaryTermWindow) -> list[str]:
        if item.pinned and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while pinned"]
        return []


@dataclass
class GlobalGlossaryTermWindowRequiredSourceRule:
    message: str

    def check(self, item: GlobalGlossaryTermWindow) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermWindowValidator:
    """Runs every rule of a global glossary term window."""

    rules: list[GlobalGlossaryTermWindowRule]

    def validate(self, item: GlobalGlossaryTermWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalGlossaryTermWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGlossaryTermWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_glossary_term_window_validator() -> GlobalGlossaryTermWindowValidator:
    return GlobalGlossaryTermWindowValidator(
        rules=[GlobalGlossaryTermWindowCodePrefixRule(prefix="ACM"), GlobalGlossaryTermWindowWindowDaysRangeRule(min=64, max=120), GlobalGlossaryTermWindowCodeLengthRule(max_length=3600), GlobalGlossaryTermWindowPinnedGuardRule(limit=80), GlobalGlossaryTermWindowRequiredSourceRule(message="global glossary term window needs an entry")],
    )


class GlobalGlossaryTermWindowStore(Protocol):
    """Keeps global glossary term windows by code."""

    def find(self, code: str) -> GlobalGlossaryTermWindow | None: ...

    def save(self, item: GlobalGlossaryTermWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGlossaryTermWindow]: ...


@dataclass
class MemoryGlobalGlossaryTermWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGlossaryTermWindow]
    order: list[str]

    def find(self, code: str) -> GlobalGlossaryTermWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGlossaryTermWindow) -> None:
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

    def list(self) -> list[GlobalGlossaryTermWindow]:
        out: list[GlobalGlossaryTermWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_glossary_term_window_store() -> GlobalGlossaryTermWindowStore:
    return MemoryGlobalGlossaryTermWindowStore(items={}, order=[])


@dataclass
class CachedGlobalGlossaryTermWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGlossaryTermWindowStore
    entries: dict[str, GlobalGlossaryTermWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGlossaryTermWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGlossaryTermWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGlossaryTermWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGlossaryTermWindow]:
        return self.inner.list()


def new_cached_global_glossary_term_window_store(
    inner: MemoryGlobalGlossaryTermWindowStore,
    ttl: int,
    clock: Clock,
) -> GlobalGlossaryTermWindowStore:
    return CachedGlobalGlossaryTermWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGlossaryTermWindowQuery:
    """Selects global glossary term windows. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGlossaryTermWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGlossaryTermWindow]) -> list[GlobalGlossaryTermWindow]:
        matched: list[GlobalGlossaryTermWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_glossary_term_windows(
    store: GlobalGlossaryTermWindowStore,
    query: GlobalGlossaryTermWindowQuery,
) -> list[GlobalGlossaryTermWindow]:
    return query.apply(store.list())


class GlobalGlossaryTermWindowAdjuster(Protocol):
    """One step of the global glossary term window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGlossaryTermWindow, value: float) -> float: ...


@dataclass
class TieredGlobalGlossaryTermWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalGlossaryTermWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalGlossaryTermWindowWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: GlobalGlossaryTermWindow, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class RoundingGlobalGlossaryTermWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGlossaryTermWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapGlobalGlossaryTermWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalGlossaryTermWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalGlossaryTermWindowEngine:
    """Runs the global glossary term window steps in order and keeps a trace of each."""

    steps: list[GlobalGlossaryTermWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalGlossaryTermWindow) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalGlossaryTermWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_glossary_term_window_engine() -> GlobalGlossaryTermWindowEngine:
    return GlobalGlossaryTermWindowEngine(
        steps=[TieredGlobalGlossaryTermWindowAdjuster(bounds=[3312.0, 3949.0, 6315.0], rates=[1.08, 1.1, 1.15]), GlobalGlossaryTermWindowWindowDaysOffsetAdjuster(weight=1.62), RoundingGlobalGlossaryTermWindowAdjuster(step=0.25), CapGlobalGlossaryTermWindowAdjuster(cap=40057.0)],
        trace=[],
        floor=2.0,
        ceiling=36420.2,
    )


@dataclass
class GlobalGlossaryTermWindowView:
    """How screens and exports show a global glossary term window."""

    code: str
    name: str
    description: str
    source: str
    pinned: str
    window_days: str
    status_label: str


def to_global_glossary_term_window_view(item: GlobalGlossaryTermWindow) -> GlobalGlossaryTermWindowView:
    return GlobalGlossaryTermWindowView(
        code=item.code,
        name=truncate(item.name, 40),
        description=item.description,
        source=item.source,
        pinned=f"{item.pinned}",
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_global_glossary_term_window_views(
    items: list[GlobalGlossaryTermWindow],
) -> list[GlobalGlossaryTermWindowView]:
    views: list[GlobalGlossaryTermWindowView] = []
    for item in items:
        views.append(to_global_glossary_term_window_view(item))
    return views


def sum_global_glossary_term_window_view(view: GlobalGlossaryTermWindowView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class GlobalGlossaryTermWindowReport:
    """Totals of global glossary term windows by source."""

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


def build_global_glossary_term_window_report(
    title: str,
    items: list[GlobalGlossaryTermWindow],
    clock: Clock,
) -> GlobalGlossaryTermWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalGlossaryTermWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalGlossaryTermWindowWorkflow:
    """Moves global glossary term windows through their life cycle and keeps a journal of what it did."""

    store: GlobalGlossaryTermWindowStore
    validator: GlobalGlossaryTermWindowValidator
    clock: Clock
    journal: list[str]
    engine: GlobalGlossaryTermWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term window {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalGlossaryTermWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalGlossaryTermWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_global_glossary_term_window_workflow(
    store: GlobalGlossaryTermWindowStore,
    clock: Clock,
) -> GlobalGlossaryTermWindowWorkflow:
    return GlobalGlossaryTermWindowWorkflow(
        store=store,
        validator=default_global_glossary_term_window_validator(),
        clock=clock,
        journal=[],
        engine=default_global_glossary_term_window_engine(),
    )


def global_glossary_term_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def global_glossary_term_window_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
