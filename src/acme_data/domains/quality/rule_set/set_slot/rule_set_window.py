"""Rule set windows: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetWindowStatus(StrEnum):
    """Where a rule set window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RuleSetWindow:
    """A rule set window as the rule set team keeps it."""

    code: str
    name: str
    score: float
    priority: int
    starts_at: int
    status: RuleSetWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RuleSetWindowStatus) -> bool:
        match self.status:
            case RuleSetWindowStatus.PLANNED:
                return next_ == RuleSetWindowStatus.IN_PROGRESS
            case RuleSetWindowStatus.SCHEDULED:
                return next_ == RuleSetWindowStatus.COMPLETED or next_ == RuleSetWindowStatus.CANCELLED
            case RuleSetWindowStatus.IN_PROGRESS:
                match next_:
                    case RuleSetWindowStatus.CANCELLED:
                        return True
                return False
            case RuleSetWindowStatus.COMPLETED:
                match next_:
                    case RuleSetWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(self.score * float(self.starts_at), 2)

    def copy(self) -> RuleSetWindow:
        return RuleSetWindow(
            code=self.code,
            name=self.name,
            score=self.score,
            priority=self.priority,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rule_set_window(code: str, name: str) -> RuleSetWindow:
    """Starts a rule set window in status planned."""
    return RuleSetWindow(
        code=code,
        name=name,
        score=0.0,
        priority=0,
        starts_at=0,
        status=RuleSetWindowStatus.PLANNED,
    )


class RuleSetWindowStore(Protocol):
    """Keeps rule set windows by code."""

    def find(self, code: str) -> RuleSetWindow | None: ...

    def save(self, item: RuleSetWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetWindow]: ...


@dataclass
class MemoryRuleSetWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetWindow]
    order: list[str]

    def find(self, code: str) -> RuleSetWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetWindow) -> None:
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

    def list(self) -> list[RuleSetWindow]:
        out: list[RuleSetWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_window_store() -> RuleSetWindowStore:
    return MemoryRuleSetWindowStore(items={}, order=[])


@dataclass
class CachedRuleSetWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetWindowStore
    entries: dict[str, RuleSetWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetWindow]:
        return self.inner.list()


def new_cached_rule_set_window_store(inner: MemoryRuleSetWindowStore, ttl: int, clock: Clock) -> RuleSetWindowStore:
    return CachedRuleSetWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetWindowQuery:
    """Selects rule set windows. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetWindow]) -> list[RuleSetWindow]:
        matched: list[RuleSetWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_windows(store: RuleSetWindowStore, query: RuleSetWindowQuery) -> list[RuleSetWindow]:
    return query.apply(store.list())


class RuleSetWindowAdjuster(Protocol):
    """One step of the rule set window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetWindow, value: float) -> float: ...


@dataclass
class RuleSetWindowStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: RuleSetWindow, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentRuleSetWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRuleSetWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRuleSetWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingRuleSetWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RuleSetWindowEngine:
    """Runs the rule set window steps in order and keeps a trace of each."""

    steps: list[RuleSetWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetWindow) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RuleSetWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_window_engine(flags: Registry) -> RuleSetWindowEngine:
    return RuleSetWindowEngine(
        steps=[RuleSetWindowStartsAtOffsetAdjuster(weight=0.93), PercentRuleSetWindowAdjuster(percent=-20.1), FlaggedRuleSetWindowAdjuster(flags=flags, flag="rule-set-window-seasonal", percent=-8.1), CapRuleSetWindowAdjuster(cap=37231.0), RoundingRuleSetWindowAdjuster(step=0.1)],
        trace=[],
        floor=1.6,
        ceiling=28943.7,
    )


@dataclass
class RuleSetWindowView:
    """How screens and exports show a rule set window."""

    code: str
    name: str
    score: str
    priority: str
    starts_at: str
    status_label: str


def to_rule_set_window_view(item: RuleSetWindow) -> RuleSetWindowView:
    return RuleSetWindowView(
        code=item.code,
        name=item.name,
        score=format(item.score, ".2f"),
        priority=str(item.priority),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_window_views(items: list[RuleSetWindow]) -> list[RuleSetWindowView]:
    views: list[RuleSetWindowView] = []
    for item in items:
        views.append(to_rule_set_window_view(item))
    return views


def sum_rule_set_window_view(view: RuleSetWindowView) -> float:
    parsed_score = float(view.score)
    parsed_priority = int(view.priority)
    parsed_starts_at = int(view.starts_at)
    return parsed_score + float(parsed_priority) + float(parsed_starts_at)


@dataclass
class RuleSetWindowReport:
    """Totals of rule set windows by name."""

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


def build_rule_set_window_report(title: str, items: list[RuleSetWindow], clock: Clock) -> RuleSetWindowReport:
    groups: dict[str, list[RuleSetWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return RuleSetWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rule_set_window_code(code: str) -> str:
    """Puts a rule set window code in its canonical RSW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSW-"):
        return clean
    return f"RSW-{clean.replace(' ', '-')}"


def merge_rule_set_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
