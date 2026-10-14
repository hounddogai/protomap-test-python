"""Regional certification windows: the record, its validation rules, stores, calculation, reports, workflow, and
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
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCertificationWindowStatus(StrEnum):
    """Where a regional certification window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalCertificationWindow:
    """A regional certification window as the certification team keeps it."""

    code: str
    label: str
    updated_at: int
    active: bool
    unit: str
    notes: str
    column: str
    segment: str
    accuracy: float
    tags: list[str]
    status: RegionalCertificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCertificationWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCertificationWindowStatus) -> bool:
        match self.status:
            case RegionalCertificationWindowStatus.REQUESTED:
                match next_:
                    case RegionalCertificationWindowStatus.REVOKED | RegionalCertificationWindowStatus.EXPIRED:
                        return True
                return False
            case RegionalCertificationWindowStatus.GRANTED:
                return next_ == RegionalCertificationWindowStatus.REVOKED or next_ == RegionalCertificationWindowStatus.EXPIRED
            case RegionalCertificationWindowStatus.REVOKED:
                match next_:
                    case RegionalCertificationWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCertificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional certification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(self.accuracy * float(self.updated_at), 2)

    def copy(self) -> RegionalCertificationWindow:
        return RegionalCertificationWindow(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            active=self.active,
            unit=self.unit,
            notes=self.notes,
            column=self.column,
            segment=self.segment,
            accuracy=self.accuracy,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_regional_certification_window(code: str, label: str) -> RegionalCertificationWindow:
    """Starts a regional certification window in status requested."""
    return RegionalCertificationWindow(
        code=code,
        label=label,
        updated_at=0,
        active=False,
        unit="",
        notes="",
        column="",
        segment="",
        accuracy=0.0,
        tags=[],
        status=RegionalCertificationWindowStatus.REQUESTED,
    )


class RegionalCertificationWindowRule(Protocol):
    """A rule a regional certification window must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCertificationWindow) -> list[str]: ...


@dataclass
class RegionalCertificationWindowRequiredCodeRule:
    message: str

    def check(self, item: RegionalCertificationWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCertificationWindowCodeLengthRule:
    max_length: int

    def check(self, item: RegionalCertificationWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCertificationWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RegionalCertificationWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RegionalCertificationWindowValidator:
    """Runs every rule of a regional certification window."""

    rules: list[RegionalCertificationWindowRule]

    def validate(self, item: RegionalCertificationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCertificationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCertificationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_certification_window_validator() -> RegionalCertificationWindowValidator:
    return RegionalCertificationWindowValidator(
        rules=[RegionalCertificationWindowRequiredCodeRule(message="regional certification window needs an entry"), RegionalCertificationWindowCodeLengthRule(max_length=120), RegionalCertificationWindowTagsLimitRule(max_count=3600, banned=["rolling"])],
    )


class RegionalCertificationWindowStore(Protocol):
    """Keeps regional certification windows by code."""

    def find(self, code: str) -> RegionalCertificationWindow | None: ...

    def save(self, item: RegionalCertificationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCertificationWindow]: ...


@dataclass
class MemoryRegionalCertificationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCertificationWindow]
    order: list[str]

    def find(self, code: str) -> RegionalCertificationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCertificationWindow) -> None:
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

    def list(self) -> list[RegionalCertificationWindow]:
        out: list[RegionalCertificationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_certification_window_store() -> RegionalCertificationWindowStore:
    return MemoryRegionalCertificationWindowStore(items={}, order=[])


@dataclass
class CachedRegionalCertificationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCertificationWindowStore
    entries: dict[str, RegionalCertificationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCertificationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCertificationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCertificationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCertificationWindow]:
        return self.inner.list()


def new_cached_regional_certification_window_store(
    inner: MemoryRegionalCertificationWindowStore,
    ttl: int,
    clock: Clock,
) -> RegionalCertificationWindowStore:
    return CachedRegionalCertificationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCertificationWindowQuery:
    """Selects regional certification windows. Empty fields match all."""

    unit: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCertificationWindow) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCertificationWindow]) -> list[RegionalCertificationWindow]:
        matched: list[RegionalCertificationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_certification_windows(
    store: RegionalCertificationWindowStore,
    query: RegionalCertificationWindowQuery,
) -> list[RegionalCertificationWindow]:
    return query.apply(store.list())


class RegionalCertificationWindowAdjuster(Protocol):
    """One step of the regional certification window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float: ...


@dataclass
class UnitRegionalCertificationWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalCertificationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalCertificationWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalCertificationWindowUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class RoundingRegionalCertificationWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRegionalCertificationWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCertificationWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCertificationWindowEngine:
    """Runs the regional certification window steps in order and keeps a trace of each."""

    steps: list[RegionalCertificationWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalCertificationWindow) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCertificationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_certification_window_engine(flags: Registry) -> RegionalCertificationWindowEngine:
    return RegionalCertificationWindowEngine(
        steps=[UnitRegionalCertificationWindowAdjuster(factors={"central": 1.3, "retail": 1.31}), TieredRegionalCertificationWindowAdjuster(bounds=[1170.0, 1384.0, 7029.0], rates=[0.93, 0.91, 0.83]), MinimumRegionalCertificationWindowAdjuster(minimum=29.7), RegionalCertificationWindowUpdatedAtOffsetAdjuster(weight=0.79), RoundingRegionalCertificationWindowAdjuster(step=0.1), FlaggedRegionalCertificationWindowAdjuster(flags=flags, flag="regional-certification-window-default", percent=9.6)],
        trace=[],
        floor=4.9,
        ceiling=84135.0,
    )


@dataclass
class RegionalCertificationWindowReport:
    """Totals of regional certification windows by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_regional_certification_window_report(
    title: str,
    items: list[RegionalCertificationWindow],
    clock: Clock,
) -> RegionalCertificationWindowReport:
    groups: dict[str, list[RegionalCertificationWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCertificationWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RegionalCertificationWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalCertificationWindowManager:
    """Moves regional certification windows through their life cycle and keeps a journal of what it did."""

    store: RegionalCertificationWindowStore
    validator: RegionalCertificationWindowValidator
    clock: Clock
    journal: list[str]
    engine: RegionalCertificationWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification window {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalCertificationWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalCertificationWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional certification window {code} not found")
        result = self.engine.evaluate(item)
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


def new_regional_certification_window_manager(
    store: RegionalCertificationWindowStore,
    clock: Clock,
    flags: Registry,
) -> RegionalCertificationWindowManager:
    return RegionalCertificationWindowManager(
        store=store,
        validator=default_regional_certification_window_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_certification_window_engine(flags),
    )


def regional_certification_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_regional_certification_window_code(code: str) -> str:
    """Puts a regional certification window code in its canonical RCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCW-"):
        return clean
    return f"RCW-{clean.replace(' ', '-')}"


def regional_certification_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def merge_regional_certification_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
