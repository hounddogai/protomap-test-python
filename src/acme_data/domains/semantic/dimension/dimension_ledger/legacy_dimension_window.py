"""Legacy dimension windows: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.path_entry.legacy_join_path_score import (
    LegacyJoinPathScore,
    legacy_join_path_score_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyDimensionWindowStatus(StrEnum):
    """Where a legacy dimension window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyDimensionWindow:
    """A legacy dimension window as the dimension team keeps it."""

    code: str
    label: str
    starts_at: int
    name: str
    archived: bool
    budget: float
    country: str
    segment: str
    status: LegacyDimensionWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDimensionWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyDimensionWindowStatus) -> bool:
        match self.status:
            case LegacyDimensionWindowStatus.REQUESTED:
                match next_:
                    case LegacyDimensionWindowStatus.REVOKED:
                        return True
                return False
            case LegacyDimensionWindowStatus.GRANTED:
                return next_ == LegacyDimensionWindowStatus.REVOKED
            case LegacyDimensionWindowStatus.REVOKED:
                return next_ == LegacyDimensionWindowStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyDimensionWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dimension window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(self.budget * float(self.starts_at), 2)

    def copy(self) -> LegacyDimensionWindow:
        return LegacyDimensionWindow(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            name=self.name,
            archived=self.archived,
            budget=self.budget,
            country=self.country,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_dimension_window(code: str, label: str) -> LegacyDimensionWindow:
    """Starts a legacy dimension window in status requested."""
    return LegacyDimensionWindow(
        code=code,
        label=label,
        starts_at=0,
        name="",
        archived=False,
        budget=0.0,
        country="",
        segment="",
        status=LegacyDimensionWindowStatus.REQUESTED,
    )


class LegacyDimensionWindowRule(Protocol):
    """A rule a legacy dimension window must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDimensionWindow) -> list[str]: ...


@dataclass
class LegacyDimensionWindowRequiredLabelRule:
    message: str

    def check(self, item: LegacyDimensionWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyDimensionWindowNameLengthRule:
    max_length: int

    def check(self, item: LegacyDimensionWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDimensionWindowBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LegacyDimensionWindow) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class LegacyDimensionWindowValidator:
    """Runs every rule of a legacy dimension window."""

    rules: list[LegacyDimensionWindowRule]

    def validate(self, item: LegacyDimensionWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDimensionWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDimensionWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dimension_window_validator() -> LegacyDimensionWindowValidator:
    return LegacyDimensionWindowValidator(
        rules=[LegacyDimensionWindowRequiredLabelRule(message="legacy dimension window needs a value"), LegacyDimensionWindowNameLengthRule(max_length=120), LegacyDimensionWindowBudgetRangeRule(min=10.0, max=804.4)],
    )


class LegacyDimensionWindowStore(Protocol):
    """Keeps legacy dimension windows by code."""

    def find(self, code: str) -> LegacyDimensionWindow | None: ...

    def save(self, item: LegacyDimensionWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDimensionWindow]: ...


@dataclass
class MemoryLegacyDimensionWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDimensionWindow]
    order: list[str]

    def find(self, code: str) -> LegacyDimensionWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDimensionWindow) -> None:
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

    def list(self) -> list[LegacyDimensionWindow]:
        out: list[LegacyDimensionWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dimension_window_store() -> LegacyDimensionWindowStore:
    return MemoryLegacyDimensionWindowStore(items={}, order=[])


@dataclass
class CachedLegacyDimensionWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDimensionWindowStore
    entries: dict[str, LegacyDimensionWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDimensionWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDimensionWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDimensionWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDimensionWindow]:
        return self.inner.list()


def new_cached_legacy_dimension_window_store(
    inner: MemoryLegacyDimensionWindowStore,
    ttl: int,
    clock: Clock,
) -> LegacyDimensionWindowStore:
    return CachedLegacyDimensionWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDimensionWindowQuery:
    """Selects legacy dimension windows. Empty fields match all."""

    country: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDimensionWindow) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDimensionWindow]) -> list[LegacyDimensionWindow]:
        matched: list[LegacyDimensionWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dimension_windows(
    store: LegacyDimensionWindowStore,
    query: LegacyDimensionWindowQuery,
) -> list[LegacyDimensionWindow]:
    return query.apply(store.list())


class LegacyDimensionWindowFactor(Protocol):
    """One step of the legacy dimension window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDimensionWindow, value: float) -> float: ...


@dataclass
class RoundingLegacyDimensionWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDimensionWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyDimensionWindowBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: LegacyDimensionWindow, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class MinimumLegacyDimensionWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyDimensionWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryLegacyDimensionWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LegacyDimensionWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredLegacyDimensionWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDimensionWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyDimensionWindowEngine:
    """Runs the legacy dimension window steps in order and keeps a trace of each."""

    steps: list[LegacyDimensionWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyDimensionWindow) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[LegacyDimensionWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_dimension_window_engine() -> LegacyDimensionWindowEngine:
    return LegacyDimensionWindowEngine(
        steps=[RoundingLegacyDimensionWindowAdjuster(step=0.5), LegacyDimensionWindowBudgetOffsetAdjuster(weight=0.69), MinimumLegacyDimensionWindowAdjuster(minimum=10.1), CountryLegacyDimensionWindowAdjuster(factors={"retail": 1.12}), TieredLegacyDimensionWindowAdjuster(bounds=[883.0, 1256.0, 4989.0], rates=[1.09, 1.16, 1.02])],
        trace=[],
        floor=4.9,
        ceiling=10435.9,
    )


@dataclass
class LegacyDimensionWindowView:
    """How screens and exports show a legacy dimension window."""

    code: str
    label: str
    starts_at_text: str
    name: str
    archived: str
    budget: str
    country_text: str
    segment: str
    status_label: str


def to_legacy_dimension_window_view(item: LegacyDimensionWindow) -> LegacyDimensionWindowView:
    return LegacyDimensionWindowView(
        code=item.code,
        label=item.label,
        starts_at_text=str(item.starts_at),
        name=item.name,
        archived=f"{item.archived}",
        budget=format(item.budget, ".2f"),
        country_text=truncate(item.country, 64),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dimension_window_views(items: list[LegacyDimensionWindow]) -> list[LegacyDimensionWindowView]:
    views: list[LegacyDimensionWindowView] = []
    for item in items:
        views.append(to_legacy_dimension_window_view(item))
    return views


def sum_legacy_dimension_window_view(view: LegacyDimensionWindowView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    parsed_budget = float(view.budget)
    return float(parsed_starts_at) + parsed_budget


@dataclass
class LegacyDimensionWindowReport:
    """Totals of legacy dimension windows by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_legacy_dimension_window_report(
    title: str,
    items: list[LegacyDimensionWindow],
    clock: Clock,
) -> LegacyDimensionWindowReport:
    groups: dict[str, list[LegacyDimensionWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyDimensionWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return LegacyDimensionWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyDimensionWindowManager:
    """Moves legacy dimension windows through their life cycle and keeps a journal of what it did."""

    store: LegacyDimensionWindowStore
    validator: LegacyDimensionWindowValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDimensionWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension window {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDimensionWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDimensionWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dimension window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_legacy_dimension_window_manager(
    store: LegacyDimensionWindowStore,
    clock: Clock,
) -> LegacyDimensionWindowManager:
    return LegacyDimensionWindowManager(
        store=store,
        validator=default_legacy_dimension_window_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dimension_window_engine(),
    )


def legacy_dimension_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34169.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34169.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_dimension_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_legacy_dimension_window_code(code: str) -> str:
    """Puts a legacy dimension window code in its canonical LDW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDW-"):
        return clean
    return f"LDW-{clean.replace(' ', '-')}"


def summarize_legacy_join_path_scores_for_window(items: list[LegacyJoinPathScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_legacy_dimension_windows_from_score(items: list[LegacyJoinPathScore]) -> list[LegacyDimensionWindow]:
    out: list[LegacyDimensionWindow] = []
    for item in items:
        derived = new_legacy_dimension_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_legacy_dimension_window(item: LegacyDimensionWindow) -> str:
    return legacy_join_path_score_bucket(item.projected_volume())
