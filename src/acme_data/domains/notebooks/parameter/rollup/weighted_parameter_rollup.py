"""Weighted parameter rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_proposal.adaptive_notebook_proposal import (
    AdaptiveNotebookProposal,
)
from acme_data.domains.notebooks.notebook.notebook_proposal.notebook_tier import notebook_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class WeightedParameterRollupStatus(StrEnum):
    """Where a weighted parameter rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedParameterRollup:
    """The record of a weighted parameter rollup and its current status."""

    code: str
    title: str
    ceiling: float
    column: str
    grace_days: int
    starts_at: int
    discount: float
    status: WeightedParameterRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedParameterRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedParameterRollupStatus) -> bool:
        match self.status:
            case WeightedParameterRollupStatus.PLANNED:
                match next_:
                    case WeightedParameterRollupStatus.COMPLETED | WeightedParameterRollupStatus.CANCELLED:
                        return True
                return False
            case WeightedParameterRollupStatus.SCHEDULED:
                match next_:
                    case WeightedParameterRollupStatus.IN_PROGRESS:
                        return True
                return False
            case WeightedParameterRollupStatus.IN_PROGRESS:
                match next_:
                    case WeightedParameterRollupStatus.COMPLETED:
                        return True
                return False
            case WeightedParameterRollupStatus.COMPLETED:
                return next_ == WeightedParameterRollupStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedParameterRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted parameter rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) * float(self.grace_days), 2)

    def copy(self) -> WeightedParameterRollup:
        return WeightedParameterRollup(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            column=self.column,
            grace_days=self.grace_days,
            starts_at=self.starts_at,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_parameter_rollup(code: str, title: str) -> WeightedParameterRollup:
    """Starts a weighted parameter rollup in status planned."""
    return WeightedParameterRollup(
        code=code,
        title=title,
        ceiling=0.0,
        column="",
        grace_days=0,
        starts_at=0,
        discount=0.0,
        status=WeightedParameterRollupStatus.PLANNED,
    )


class WeightedParameterRollupRule(Protocol):
    """A rule a weighted parameter rollup must pass. Check returns its problems, or none."""

    def check(self, item: WeightedParameterRollup) -> list[str]: ...


@dataclass
class WeightedParameterRollupStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedParameterRollup) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class WeightedParameterRollupRequiredTitleRule:
    message: str

    def check(self, item: WeightedParameterRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedParameterRollupGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: WeightedParameterRollup) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedParameterRollupAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedParameterRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class WeightedParameterRollupValidator:
    """Runs every rule of a weighted parameter rollup."""

    rules: list[WeightedParameterRollupRule]

    def validate(self, item: WeightedParameterRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedParameterRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedParameterRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_parameter_rollup_validator() -> WeightedParameterRollupValidator:
    return WeightedParameterRollupValidator(
        rules=[WeightedParameterRollupStartsAtRangeRule(min=32, max=32), WeightedParameterRollupRequiredTitleRule(message="weighted parameter rollup needs this field"), WeightedParameterRollupGraceDaysRangeRule(min=120, max=86400), WeightedParameterRollupAllowedTitleRule(allowed=["weighted", "manual"])],
    )


class WeightedParameterRollupStore(Protocol):
    """Keeps weighted parameter rollups by code."""

    def find(self, code: str) -> WeightedParameterRollup | None: ...

    def save(self, item: WeightedParameterRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedParameterRollup]: ...


@dataclass
class MemoryWeightedParameterRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedParameterRollup]
    order: list[str]

    def find(self, code: str) -> WeightedParameterRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedParameterRollup) -> None:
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

    def list(self) -> list[WeightedParameterRollup]:
        out: list[WeightedParameterRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_parameter_rollup_store() -> WeightedParameterRollupStore:
    return MemoryWeightedParameterRollupStore(items={}, order=[])


@dataclass
class CachedWeightedParameterRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedParameterRollupStore
    entries: dict[str, WeightedParameterRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedParameterRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedParameterRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedParameterRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedParameterRollup]:
        return self.inner.list()


def new_cached_weighted_parameter_rollup_store(
    inner: MemoryWeightedParameterRollupStore,
    ttl: int,
    clock: Clock,
) -> WeightedParameterRollupStore:
    return CachedWeightedParameterRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedParameterRollupQuery:
    """Selects weighted parameter rollups. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedParameterRollup) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedParameterRollup]) -> list[WeightedParameterRollup]:
        matched: list[WeightedParameterRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_parameter_rollups(
    store: WeightedParameterRollupStore,
    query: WeightedParameterRollupQuery,
) -> list[WeightedParameterRollup]:
    return query.apply(store.list())


class WeightedParameterRollupFactor(Protocol):
    """One step of the weighted parameter rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedParameterRollup, value: float) -> float: ...


@dataclass
class MinimumWeightedParameterRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedParameterRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleWeightedParameterRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedParameterRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapWeightedParameterRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedParameterRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentWeightedParameterRollupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedParameterRollup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedWeightedParameterRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedParameterRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredWeightedParameterRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedParameterRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class WeightedParameterRollupEngine:
    """Runs the weighted parameter rollup steps in order and keeps a trace of each."""

    steps: list[WeightedParameterRollupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedParameterRollup) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedParameterRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_parameter_rollup_engine(flags: Registry) -> WeightedParameterRollupEngine:
    return WeightedParameterRollupEngine(
        steps=[MinimumWeightedParameterRollupAdjuster(minimum=17.1), TitleWeightedParameterRollupAdjuster(factors={"central": 1.26, "north": 1.23}), CapWeightedParameterRollupAdjuster(cap=21176.0), PercentWeightedParameterRollupAdjuster(percent=3.7), FlaggedWeightedParameterRollupAdjuster(flags=flags, flag="weighted-parameter-rollup-weighted", percent=0.1), TieredWeightedParameterRollupAdjuster(bounds=[2920.0, 3088.0], rates=[0.93, 0.97])],
        trace=[],
        floor=2.6,
        ceiling=81628.6,
    )


@dataclass
class WeightedParameterRollupView:
    """How screens and exports show a weighted parameter rollup."""

    code: str
    title: str
    ceiling: str
    column: str
    grace_days: str
    starts_at: str
    discount: str
    status_label: str


def to_weighted_parameter_rollup_view(item: WeightedParameterRollup) -> WeightedParameterRollupView:
    return WeightedParameterRollupView(
        code=item.code,
        title=item.title,
        ceiling=format(item.ceiling, ".2f"),
        column=truncate(item.column, 120),
        grace_days=str(item.grace_days),
        starts_at=str(item.starts_at),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_parameter_rollup_views(items: list[WeightedParameterRollup]) -> list[WeightedParameterRollupView]:
    views: list[WeightedParameterRollupView] = []
    for item in items:
        views.append(to_weighted_parameter_rollup_view(item))
    return views


def sum_weighted_parameter_rollup_view(view: WeightedParameterRollupView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_grace_days = int(view.grace_days)
    parsed_starts_at = int(view.starts_at)
    return parsed_ceiling + float(parsed_grace_days) + float(parsed_starts_at)


@dataclass
class WeightedParameterRollupDesk:
    """Moves weighted parameter rollups through their life cycle and keeps a journal of what it did."""

    store: WeightedParameterRollupStore
    validator: WeightedParameterRollupValidator
    clock: Clock
    journal: list[str]
    engine: WeightedParameterRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted parameter rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedParameterRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted parameter rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedParameterRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted parameter rollup {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_parameter_rollup_desk(
    store: WeightedParameterRollupStore,
    clock: Clock,
    flags: Registry,
) -> WeightedParameterRollupDesk:
    return WeightedParameterRollupDesk(
        store=store,
        validator=default_weighted_parameter_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_parameter_rollup_engine(flags),
    )


def normalize_weighted_parameter_rollup_code(code: str) -> str:
    """Puts a weighted parameter rollup code in its canonical WPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WPR-"):
        return clean
    return f"WPR-{clean.replace(' ', '-')}"


def weighted_parameter_rollup_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def weighted_parameter_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def classify_weighted_parameter_rollup(score: float) -> str:
    """Names the band a weighted parameter rollup score falls in."""
    if score < 33.8:
        return "critical"
    if score < 48.0:
        return "minimal"
    if score < 94.2:
        return "low"
    return "watch"


def summarize_adaptive_notebook_proposals_for_rollup(items: list[AdaptiveNotebookProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_weighted_parameter_rollups_from_proposal(
    items: list[AdaptiveNotebookProposal],
) -> list[WeightedParameterRollup]:
    out: list[WeightedParameterRollup] = []
    for item in items:
        derived = new_weighted_parameter_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_weighted_parameter_rollup(item: WeightedParameterRollup) -> float:
    return notebook_tier_weight(3, True)
