"""Rolling classification windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingClassificationWindowStatus(StrEnum):
    """Where a rolling classification window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingClassificationWindow:
    """A rolling classification window. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    category: str
    expires_at: int
    external_ref: str
    batch_size: int
    ratio: float
    phone: str
    floor_value: float
    locale: str
    status: RollingClassificationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationWindowStatus) -> bool:
        match self.status:
            case RollingClassificationWindowStatus.CREATED:
                return next_ == RollingClassificationWindowStatus.VALIDATED or next_ == RollingClassificationWindowStatus.PUBLISHED
            case RollingClassificationWindowStatus.VALIDATED:
                return next_ == RollingClassificationWindowStatus.RETIRED
            case RollingClassificationWindowStatus.PUBLISHED:
                return next_ == RollingClassificationWindowStatus.RETIRED
        return False

    def move_to(self, next_: RollingClassificationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_load(self) -> float:
        return round(float(self.batch_size) - self.ratio, 2)

    def copy(self) -> RollingClassificationWindow:
        return RollingClassificationWindow(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            category=self.category,
            expires_at=self.expires_at,
            external_ref=self.external_ref,
            batch_size=self.batch_size,
            ratio=self.ratio,
            phone=self.phone,
            floor_value=self.floor_value,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_rolling_classification_window(code: str, label: str) -> RollingClassificationWindow:
    """Starts a rolling classification window in status created."""
    return RollingClassificationWindow(
        code=code,
        label=label,
        starts_at=0,
        category="",
        expires_at=0,
        external_ref="",
        batch_size=0,
        ratio=0.0,
        phone="",
        floor_value=0.0,
        locale="",
        status=RollingClassificationWindowStatus.CREATED,
    )


class RollingClassificationWindowRule(Protocol):
    """A rule a rolling classification window must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationWindow) -> list[str]: ...


@dataclass
class RollingClassificationWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingClassificationWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingClassificationWindowLabelLengthRule:
    max_length: int

    def check(self, item: RollingClassificationWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationWindowCategoryLengthRule:
    max_length: int

    def check(self, item: RollingClassificationWindow) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationWindowValidator:
    """Runs every rule of a rolling classification window."""

    rules: list[RollingClassificationWindowRule]

    def validate(self, item: RollingClassificationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingClassificationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_window_validator() -> RollingClassificationWindowValidator:
    return RollingClassificationWindowValidator(
        rules=[RollingClassificationWindowCodePrefixRule(prefix="OPS"), RollingClassificationWindowLabelLengthRule(max_length=32), RollingClassificationWindowCategoryLengthRule(max_length=32)],
    )


class RollingClassificationWindowStore(Protocol):
    """Keeps rolling classification windows by code."""

    def find(self, code: str) -> RollingClassificationWindow | None: ...

    def save(self, item: RollingClassificationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingClassificationWindow]: ...


@dataclass
class MemoryRollingClassificationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingClassificationWindow]
    order: list[str]

    def find(self, code: str) -> RollingClassificationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingClassificationWindow) -> None:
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

    def list(self) -> list[RollingClassificationWindow]:
        out: list[RollingClassificationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_classification_window_store() -> RollingClassificationWindowStore:
    return MemoryRollingClassificationWindowStore(items={}, order=[])


@dataclass
class CachedRollingClassificationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingClassificationWindowStore
    entries: dict[str, RollingClassificationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingClassificationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingClassificationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingClassificationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingClassificationWindow]:
        return self.inner.list()


def new_cached_rolling_classification_window_store(
    inner: MemoryRollingClassificationWindowStore,
    ttl: int,
    clock: Clock,
) -> RollingClassificationWindowStore:
    return CachedRollingClassificationWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingClassificationWindowQuery:
    """Selects rolling classification windows. Empty fields match all."""

    category: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingClassificationWindow) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingClassificationWindow]) -> list[RollingClassificationWindow]:
        matched: list[RollingClassificationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_classification_windows(
    store: RollingClassificationWindowStore,
    query: RollingClassificationWindowQuery,
) -> list[RollingClassificationWindow]:
    return query.apply(store.list())


class RollingClassificationWindowModifier(Protocol):
    """One step of the rolling classification window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationWindow, value: float) -> float: ...


@dataclass
class MinimumRollingClassificationWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingClassificationWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRollingClassificationWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingClassificationWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingClassificationWindowExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RollingClassificationWindow, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class RollingClassificationWindowEngine:
    """Runs the rolling classification window steps in order and keeps a trace of each."""

    steps: list[RollingClassificationWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingClassificationWindow) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingClassificationWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_classification_window_engine() -> RollingClassificationWindowEngine:
    return RollingClassificationWindowEngine(
        steps=[MinimumRollingClassificationWindowAdjuster(minimum=19.6), TieredRollingClassificationWindowAdjuster(bounds=[3147.0, 6300.0], rates=[0.99, 1.01]), RollingClassificationWindowExpiresAtOffsetAdjuster(weight=1.97)],
        trace=[],
        floor=2.0,
        ceiling=61256.0,
    )


@dataclass
class RollingClassificationWindowView:
    """How screens and exports show a rolling classification window."""

    code: str
    label: str
    starts_at: str
    category: str
    expires_at: str
    external_ref: str
    batch_size: str
    ratio: str
    phone: str
    floor_value_text: str
    locale: str
    status_label: str


def to_rolling_classification_window_view(item: RollingClassificationWindow) -> RollingClassificationWindowView:
    return RollingClassificationWindowView(
        code=item.code,
        label=truncate(item.label, 64),
        starts_at=str(item.starts_at),
        category=item.category,
        expires_at=str(item.expires_at),
        external_ref=item.external_ref,
        batch_size=str(item.batch_size),
        ratio=format(item.ratio, ".2f"),
        phone=truncate(item.phone, 40),
        floor_value_text=format(item.floor_value, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_classification_window_views(
    items: list[RollingClassificationWindow],
) -> list[RollingClassificationWindowView]:
    views: list[RollingClassificationWindowView] = []
    for item in items:
        views.append(to_rolling_classification_window_view(item))
    return views


def sum_rolling_classification_window_view(view: RollingClassificationWindowView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_expires_at = int(view.expires_at)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_starts_at) + float(parsed_expires_at) + float(parsed_batch_size)


@dataclass
class RollingClassificationWindowReport:
    """Totals of rolling classification windows by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_rolling_classification_window_report(
    title: str,
    items: list[RollingClassificationWindow],
    clock: Clock,
) -> RollingClassificationWindowReport:
    groups: dict[str, list[RollingClassificationWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingClassificationWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return RollingClassificationWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingClassificationWindowCoordinator:
    """Moves rolling classification windows through their life cycle and keeps a journal of what it did."""

    store: RollingClassificationWindowStore
    validator: RollingClassificationWindowValidator
    clock: Clock
    journal: list[str]
    engine: RollingClassificationWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification window {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingClassificationWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingClassificationWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling classification window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_rolling_classification_window_coordinator(
    store: RollingClassificationWindowStore,
    clock: Clock,
) -> RollingClassificationWindowCoordinator:
    return RollingClassificationWindowCoordinator(
        store=store,
        validator=default_rolling_classification_window_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_classification_window_engine(),
    )


def normalize_rolling_classification_window_code(code: str) -> str:
    """Puts a rolling classification window code in its canonical RCW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCW-"):
        return clean
    return f"RCW-{clean.replace(' ', '-')}"


def rolling_classification_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 75326.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 75326.0:
            break
        spent += amount
        accepted += 1
    return accepted
