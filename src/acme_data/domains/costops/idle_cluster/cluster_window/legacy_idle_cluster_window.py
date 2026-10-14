"""Legacy idle cluster windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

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
from acme_data.kit.text import normalize, truncate


class LegacyIdleClusterWindowStatus(StrEnum):
    """Where a legacy idle cluster window is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyIdleClusterWindow:
    """The record of a legacy idle cluster window and its current status."""

    code: str
    label: str
    description: str
    margin: float
    updated_at: int
    status: LegacyIdleClusterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterWindowStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterWindowStatus) -> bool:
        match self.status:
            case LegacyIdleClusterWindowStatus.IDLE:
                return next_ == LegacyIdleClusterWindowStatus.STOPPED
            case LegacyIdleClusterWindowStatus.WARMING:
                match next_:
                    case LegacyIdleClusterWindowStatus.READY:
                        return True
                return False
            case LegacyIdleClusterWindowStatus.READY:
                return next_ == LegacyIdleClusterWindowStatus.DRAINING or next_ == LegacyIdleClusterWindowStatus.STOPPED
            case LegacyIdleClusterWindowStatus.DRAINING:
                match next_:
                    case LegacyIdleClusterWindowStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIdleClusterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(self.margin - float(self.updated_at), 2)

    def copy(self) -> LegacyIdleClusterWindow:
        return LegacyIdleClusterWindow(
            code=self.code,
            label=self.label,
            description=self.description,
            margin=self.margin,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_idle_cluster_window(code: str, label: str) -> LegacyIdleClusterWindow:
    """Starts a legacy idle cluster window in status idle."""
    return LegacyIdleClusterWindow(
        code=code,
        label=label,
        description="",
        margin=0.0,
        updated_at=0,
        status=LegacyIdleClusterWindowStatus.IDLE,
    )


class LegacyIdleClusterWindowRule(Protocol):
    """A rule a legacy idle cluster window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIdleClusterWindow) -> list[str]: ...


@dataclass
class LegacyIdleClusterWindowDescriptionLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterWindow) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyIdleClusterWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class LegacyIdleClusterWindowRequiredDescriptionRule:
    message: str

    def check(self, item: LegacyIdleClusterWindow) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIdleClusterWindowCodePrefixRule:
    prefix: str

    def check(self, item: LegacyIdleClusterWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyIdleClusterWindowMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyIdleClusterWindow) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyIdleClusterWindowCodeLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterWindowValidator:
    """Runs every rule of a legacy idle cluster window."""

    rules: list[LegacyIdleClusterWindowRule]

    def validate(self, item: LegacyIdleClusterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyIdleClusterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIdleClusterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_idle_cluster_window_validator() -> LegacyIdleClusterWindowValidator:
    return LegacyIdleClusterWindowValidator(
        rules=[LegacyIdleClusterWindowDescriptionLengthRule(max_length=32), LegacyIdleClusterWindowAllowedCodeRule(allowed=["tiered"]), LegacyIdleClusterWindowRequiredDescriptionRule(message="legacy idle cluster window needs this field"), LegacyIdleClusterWindowCodePrefixRule(prefix="REF"), LegacyIdleClusterWindowMarginRangeRule(min=1.1, max=368.7), LegacyIdleClusterWindowCodeLengthRule(max_length=255)],
    )


class LegacyIdleClusterWindowStore(Protocol):
    """Keeps legacy idle cluster windows by code."""

    def find(self, code: str) -> LegacyIdleClusterWindow | None: ...

    def save(self, item: LegacyIdleClusterWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIdleClusterWindow]: ...


@dataclass
class MemoryLegacyIdleClusterWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIdleClusterWindow]
    order: list[str]

    def find(self, code: str) -> LegacyIdleClusterWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIdleClusterWindow) -> None:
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

    def list(self) -> list[LegacyIdleClusterWindow]:
        out: list[LegacyIdleClusterWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_idle_cluster_window_store() -> LegacyIdleClusterWindowStore:
    return MemoryLegacyIdleClusterWindowStore(items={}, order=[])


@dataclass
class CachedLegacyIdleClusterWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIdleClusterWindowStore
    entries: dict[str, LegacyIdleClusterWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIdleClusterWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIdleClusterWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIdleClusterWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIdleClusterWindow]:
        return self.inner.list()


def new_cached_legacy_idle_cluster_window_store(
    inner: MemoryLegacyIdleClusterWindowStore,
    ttl: int,
    clock: Clock,
) -> LegacyIdleClusterWindowStore:
    return CachedLegacyIdleClusterWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIdleClusterWindowQuery:
    """Selects legacy idle cluster windows. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIdleClusterWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIdleClusterWindow]) -> list[LegacyIdleClusterWindow]:
        matched: list[LegacyIdleClusterWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_idle_cluster_windows(
    store: LegacyIdleClusterWindowStore,
    query: LegacyIdleClusterWindowQuery,
) -> list[LegacyIdleClusterWindow]:
    return query.apply(store.list())


class LegacyIdleClusterWindowAdjuster(Protocol):
    """One step of the legacy idle cluster window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyIdleClusterWindow, value: float) -> float: ...


@dataclass
class LegacyIdleClusterWindowMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: LegacyIdleClusterWindow, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class CapLegacyIdleClusterWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyIdleClusterWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedLegacyIdleClusterWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyIdleClusterWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyIdleClusterWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyIdleClusterWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyIdleClusterWindowEngine:
    """Runs the legacy idle cluster window steps in order and keeps a trace of each."""

    steps: list[LegacyIdleClusterWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyIdleClusterWindow) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[LegacyIdleClusterWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_idle_cluster_window_engine(flags: Registry) -> LegacyIdleClusterWindowEngine:
    return LegacyIdleClusterWindowEngine(
        steps=[LegacyIdleClusterWindowMarginOffsetAdjuster(weight=1.57), CapLegacyIdleClusterWindowAdjuster(cap=33377.0), FlaggedLegacyIdleClusterWindowAdjuster(flags=flags, flag="legacy-idle-cluster-window-capped", percent=-0.5), PercentLegacyIdleClusterWindowAdjuster(percent=14.7)],
        trace=[],
        floor=1.0,
        ceiling=60252.9,
    )


@dataclass
class LegacyIdleClusterWindowView:
    """How screens and exports show a legacy idle cluster window."""

    code: str
    label: str
    description_text: str
    margin: str
    updated_at_text: str
    status_label: str


def to_legacy_idle_cluster_window_view(item: LegacyIdleClusterWindow) -> LegacyIdleClusterWindowView:
    return LegacyIdleClusterWindowView(
        code=truncate(item.code, 80),
        label=item.label,
        description_text=item.description,
        margin=format(item.margin, ".2f"),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_idle_cluster_window_views(items: list[LegacyIdleClusterWindow]) -> list[LegacyIdleClusterWindowView]:
    views: list[LegacyIdleClusterWindowView] = []
    for item in items:
        views.append(to_legacy_idle_cluster_window_view(item))
    return views


def sum_legacy_idle_cluster_window_view(view: LegacyIdleClusterWindowView) -> float:
    parsed_margin = float(view.margin)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_margin + float(parsed_updated_at)


@dataclass
class LegacyIdleClusterWindowReport:
    """Totals of legacy idle cluster windows by label."""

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


def build_legacy_idle_cluster_window_report(
    title: str,
    items: list[LegacyIdleClusterWindow],
    clock: Clock,
) -> LegacyIdleClusterWindowReport:
    groups: dict[str, list[LegacyIdleClusterWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyIdleClusterWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return LegacyIdleClusterWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyIdleClusterWindowDesk:
    """Moves legacy idle cluster windows through their life cycle and keeps a journal of what it did."""

    store: LegacyIdleClusterWindowStore
    validator: LegacyIdleClusterWindowValidator
    clock: Clock
    journal: list[str]
    engine: LegacyIdleClusterWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIdleClusterWindowStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIdleClusterWindowStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy idle cluster window {code} not found")
        result = self.engine.price(item)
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


def new_legacy_idle_cluster_window_desk(
    store: LegacyIdleClusterWindowStore,
    clock: Clock,
    flags: Registry,
) -> LegacyIdleClusterWindowDesk:
    return LegacyIdleClusterWindowDesk(
        store=store,
        validator=default_legacy_idle_cluster_window_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_idle_cluster_window_engine(flags),
    )


def merge_legacy_idle_cluster_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_idle_cluster_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_legacy_idle_cluster_window(score: float) -> str:
    """Names the band a legacy idle cluster window score falls in."""
    if score < 28.2:
        return "minimal"
    if score < 30.6:
        return "medium"
    return "critical"
