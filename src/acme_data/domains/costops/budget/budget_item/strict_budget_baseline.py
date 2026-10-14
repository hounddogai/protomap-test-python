"""Strict budget baselines: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictBudgetBaselineStatus(StrEnum):
    """Where a strict budget baseline is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictBudgetBaseline:
    """A strict budget baseline. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    source: str
    revision: int
    status: StrictBudgetBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictBudgetBaselineStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictBudgetBaselineStatus) -> bool:
        match self.status:
            case StrictBudgetBaselineStatus.DRAFT:
                return next_ == StrictBudgetBaselineStatus.SUSPENDED or next_ == StrictBudgetBaselineStatus.CLOSED
            case StrictBudgetBaselineStatus.PENDING:
                return next_ == StrictBudgetBaselineStatus.SUSPENDED
            case StrictBudgetBaselineStatus.ACTIVE:
                match next_:
                    case StrictBudgetBaselineStatus.SUSPENDED | StrictBudgetBaselineStatus.CLOSED:
                        return True
                return False
            case StrictBudgetBaselineStatus.SUSPENDED:
                return next_ == StrictBudgetBaselineStatus.CLOSED
        return False

    def move_to(self, next_: StrictBudgetBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict budget baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'strict budget baseline'} {self.code}"

    def projected_load(self) -> float:
        return round(float(self.ends_at) + float(self.revision), 2)

    def copy(self) -> StrictBudgetBaseline:
        return StrictBudgetBaseline(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            source=self.source,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_strict_budget_baseline(code: str, title: str) -> StrictBudgetBaseline:
    """Starts a strict budget baseline in status draft."""
    return StrictBudgetBaseline(
        code=code,
        title=title,
        ends_at=0,
        source="",
        revision=0,
        status=StrictBudgetBaselineStatus.DRAFT,
    )


class StrictBudgetBaselineRule(Protocol):
    """A rule a strict budget baseline must pass. Check returns its problems, or none."""

    def check(self, item: StrictBudgetBaseline) -> list[str]: ...


@dataclass
class StrictBudgetBaselineEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictBudgetBaseline) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class StrictBudgetBaselineTitleLengthRule:
    max_length: int

    def check(self, item: StrictBudgetBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictBudgetBaselineSourceLengthRule:
    max_length: int

    def check(self, item: StrictBudgetBaseline) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictBudgetBaselineRequiredCodeRule:
    message: str

    def check(self, item: StrictBudgetBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictBudgetBaselineRequiredSourceRule:
    message: str

    def check(self, item: StrictBudgetBaseline) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictBudgetBaselineRevisionRangeRule:
    min: int
    max: int

    def check(self, item: StrictBudgetBaseline) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictBudgetBaselineValidator:
    """Runs every rule of a strict budget baseline."""

    rules: list[StrictBudgetBaselineRule]

    def validate(self, item: StrictBudgetBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictBudgetBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictBudgetBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_budget_baseline_validator() -> StrictBudgetBaselineValidator:
    return StrictBudgetBaselineValidator(
        rules=[StrictBudgetBaselineEndsAtRangeRule(min=80, max=120), StrictBudgetBaselineTitleLengthRule(max_length=3600), StrictBudgetBaselineSourceLengthRule(max_length=255), StrictBudgetBaselineRequiredCodeRule(message="strict budget baseline needs this field"), StrictBudgetBaselineRequiredSourceRule(message="strict budget baseline needs an entry"), StrictBudgetBaselineRevisionRangeRule(min=120, max=255)],
    )


class StrictBudgetBaselineStore(Protocol):
    """Keeps strict budget baselines by code."""

    def find(self, code: str) -> StrictBudgetBaseline | None: ...

    def save(self, item: StrictBudgetBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictBudgetBaseline]: ...


@dataclass
class MemoryStrictBudgetBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictBudgetBaseline]
    order: list[str]

    def find(self, code: str) -> StrictBudgetBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictBudgetBaseline) -> None:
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

    def list(self) -> list[StrictBudgetBaseline]:
        out: list[StrictBudgetBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_budget_baseline_store() -> StrictBudgetBaselineStore:
    return MemoryStrictBudgetBaselineStore(items={}, order=[])


@dataclass
class CachedStrictBudgetBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictBudgetBaselineStore
    entries: dict[str, StrictBudgetBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictBudgetBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictBudgetBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictBudgetBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictBudgetBaseline]:
        return self.inner.list()


def new_cached_strict_budget_baseline_store(
    inner: MemoryStrictBudgetBaselineStore,
    ttl: int,
    clock: Clock,
) -> StrictBudgetBaselineStore:
    return CachedStrictBudgetBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictBudgetBaselineQuery:
    """Selects strict budget baselines. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictBudgetBaseline) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictBudgetBaseline]) -> list[StrictBudgetBaseline]:
        matched: list[StrictBudgetBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_budget_baselines(
    store: StrictBudgetBaselineStore,
    query: StrictBudgetBaselineQuery,
) -> list[StrictBudgetBaseline]:
    return query.apply(store.list())


class StrictBudgetBaselineAdjuster(Protocol):
    """One step of the strict budget baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictBudgetBaseline, value: float) -> float: ...


@dataclass
class MinimumStrictBudgetBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictBudgetBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictBudgetBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictBudgetBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingStrictBudgetBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictBudgetBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StrictBudgetBaselineRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: StrictBudgetBaseline, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class StrictBudgetBaselineEngine:
    """Runs the strict budget baseline steps in order and keeps a trace of each."""

    steps: list[StrictBudgetBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictBudgetBaseline) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictBudgetBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_budget_baseline_engine() -> StrictBudgetBaselineEngine:
    return StrictBudgetBaselineEngine(
        steps=[MinimumStrictBudgetBaselineAdjuster(minimum=45.6), TieredStrictBudgetBaselineAdjuster(bounds=[18.0, 4027.0], rates=[0.84, 1.18]), RoundingStrictBudgetBaselineAdjuster(step=0.5), StrictBudgetBaselineRevisionOffsetAdjuster(weight=0.86)],
        trace=[],
        floor=1.5,
        ceiling=2520.1,
    )


@dataclass
class StrictBudgetBaselineView:
    """How screens and exports show a strict budget baseline."""

    code: str
    title: str
    ends_at_text: str
    source: str
    revision_text: str
    status_label: str


def to_strict_budget_baseline_view(item: StrictBudgetBaseline) -> StrictBudgetBaselineView:
    return StrictBudgetBaselineView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        ends_at_text=str(item.ends_at),
        source=truncate(item.source, 40),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_strict_budget_baseline_views(items: list[StrictBudgetBaseline]) -> list[StrictBudgetBaselineView]:
    views: list[StrictBudgetBaselineView] = []
    for item in items:
        views.append(to_strict_budget_baseline_view(item))
    return views


def sum_strict_budget_baseline_view(view: StrictBudgetBaselineView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_ends_at) + float(parsed_revision)


@dataclass
class StrictBudgetBaselineReport:
    """Totals of strict budget baselines by source."""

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


def build_strict_budget_baseline_report(
    title: str,
    items: list[StrictBudgetBaseline],
    clock: Clock,
) -> StrictBudgetBaselineReport:
    groups: dict[str, list[StrictBudgetBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictBudgetBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return StrictBudgetBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictBudgetBaselineDesk:
    """Moves strict budget baselines through their life cycle and keeps a journal of what it did."""

    store: StrictBudgetBaselineStore
    validator: StrictBudgetBaselineValidator
    clock: Clock
    journal: list[str]
    engine: StrictBudgetBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict budget baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictBudgetBaselineStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict budget baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictBudgetBaselineStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict budget baseline {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_budget_baseline_desk(store: StrictBudgetBaselineStore, clock: Clock) -> StrictBudgetBaselineDesk:
    return StrictBudgetBaselineDesk(
        store=store,
        validator=default_strict_budget_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_budget_baseline_engine(),
    )


def normalize_strict_budget_baseline_code(code: str) -> str:
    """Puts a strict budget baseline code in its canonical SBB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SBB-"):
        return clean
    return f"SBB-{clean.replace(' ', '-')}"


def classify_strict_budget_baseline(score: float) -> str:
    """Names the band a strict budget baseline score falls in."""
    if score < 16.0:
        return "medium"
    if score < 32.6:
        return "elevated"
    return "high"
