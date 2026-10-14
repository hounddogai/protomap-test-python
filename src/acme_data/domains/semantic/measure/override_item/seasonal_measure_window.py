"""Seasonal measure windows: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.schedule.dimension_override import (
    DimensionOverride,
    dimension_override_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalMeasureWindowStatus(StrEnum):
    """Where a seasonal measure window is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalMeasureWindow:
    """One seasonal measure window, with what the planners need to act on it."""

    code: str
    name: str
    active: bool
    partition: str
    maximum: float
    region: str
    discount: float
    external_ref: str
    status: SeasonalMeasureWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalMeasureWindowStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalMeasureWindowStatus) -> bool:
        match self.status:
            case SeasonalMeasureWindowStatus.CREATED:
                return next_ == SeasonalMeasureWindowStatus.RETIRED
            case SeasonalMeasureWindowStatus.VALIDATED:
                match next_:
                    case SeasonalMeasureWindowStatus.PUBLISHED | SeasonalMeasureWindowStatus.RETIRED:
                        return True
                return False
            case SeasonalMeasureWindowStatus.PUBLISHED:
                return next_ == SeasonalMeasureWindowStatus.RETIRED
        return False

    def move_to(self, next_: SeasonalMeasureWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal measure window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(self.discount - self.maximum, 2)

    def copy(self) -> SeasonalMeasureWindow:
        return SeasonalMeasureWindow(
            code=self.code,
            name=self.name,
            active=self.active,
            partition=self.partition,
            maximum=self.maximum,
            region=self.region,
            discount=self.discount,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_measure_window(code: str, name: str) -> SeasonalMeasureWindow:
    """Starts a seasonal measure window in status created."""
    return SeasonalMeasureWindow(
        code=code,
        name=name,
        active=False,
        partition="",
        maximum=0.0,
        region="",
        discount=0.0,
        external_ref="",
        status=SeasonalMeasureWindowStatus.CREATED,
    )


class SeasonalMeasureWindowRule(Protocol):
    """A rule a seasonal measure window must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalMeasureWindow) -> list[str]: ...


@dataclass
class SeasonalMeasureWindowRequiredRegionRule:
    message: str

    def check(self, item: SeasonalMeasureWindow) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMeasureWindowAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalMeasureWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class SeasonalMeasureWindowMaximumRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalMeasureWindow) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalMeasureWindowRequiredPartitionRule:
    message: str

    def check(self, item: SeasonalMeasureWindow) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMeasureWindowPartitionLengthRule:
    max_length: int

    def check(self, item: SeasonalMeasureWindow) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalMeasureWindowRequiredCodeRule:
    message: str

    def check(self, item: SeasonalMeasureWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalMeasureWindowValidator:
    """Runs every rule of a seasonal measure window."""

    rules: list[SeasonalMeasureWindowRule]

    def validate(self, item: SeasonalMeasureWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalMeasureWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalMeasureWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_measure_window_validator() -> SeasonalMeasureWindowValidator:
    return SeasonalMeasureWindowValidator(
        rules=[SeasonalMeasureWindowRequiredRegionRule(message="seasonal measure window needs a value"), SeasonalMeasureWindowAllowedNameRule(allowed=[]), SeasonalMeasureWindowMaximumRangeRule(min=6.8, max=1362.3), SeasonalMeasureWindowRequiredPartitionRule(message="seasonal measure window needs a value"), SeasonalMeasureWindowPartitionLengthRule(max_length=1000), SeasonalMeasureWindowRequiredCodeRule(message="seasonal measure window needs a value")],
    )


class SeasonalMeasureWindowStore(Protocol):
    """Keeps seasonal measure windows by code."""

    def find(self, code: str) -> SeasonalMeasureWindow | None: ...

    def save(self, item: SeasonalMeasureWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalMeasureWindow]: ...


@dataclass
class MemorySeasonalMeasureWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalMeasureWindow]
    order: list[str]

    def find(self, code: str) -> SeasonalMeasureWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalMeasureWindow) -> None:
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

    def list(self) -> list[SeasonalMeasureWindow]:
        out: list[SeasonalMeasureWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_measure_window_store() -> SeasonalMeasureWindowStore:
    return MemorySeasonalMeasureWindowStore(items={}, order=[])


@dataclass
class CachedSeasonalMeasureWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalMeasureWindowStore
    entries: dict[str, SeasonalMeasureWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalMeasureWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalMeasureWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalMeasureWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalMeasureWindow]:
        return self.inner.list()


def new_cached_seasonal_measure_window_store(
    inner: MemorySeasonalMeasureWindowStore,
    ttl: int,
    clock: Clock,
) -> SeasonalMeasureWindowStore:
    return CachedSeasonalMeasureWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalMeasureWindowQuery:
    """Selects seasonal measure windows. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalMeasureWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalMeasureWindow]) -> list[SeasonalMeasureWindow]:
        matched: list[SeasonalMeasureWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_measure_windows(
    store: SeasonalMeasureWindowStore,
    query: SeasonalMeasureWindowQuery,
) -> list[SeasonalMeasureWindow]:
    return query.apply(store.list())


class SeasonalMeasureWindowStep(Protocol):
    """One step of the seasonal measure window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalMeasureWindow, value: float) -> float: ...


@dataclass
class FlaggedSeasonalMeasureWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalMeasureWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalMeasureWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalMeasureWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentSeasonalMeasureWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalMeasureWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalMeasureWindowDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: SeasonalMeasureWindow, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class SeasonalMeasureWindowEngine:
    """Runs the seasonal measure window steps in order and keeps a trace of each."""

    steps: list[SeasonalMeasureWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalMeasureWindow) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalMeasureWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_measure_window_engine(flags: Registry) -> SeasonalMeasureWindowEngine:
    return SeasonalMeasureWindowEngine(
        steps=[FlaggedSeasonalMeasureWindowAdjuster(flags=flags, flag="seasonal-measure-window-batched", percent=7.5), MinimumSeasonalMeasureWindowAdjuster(minimum=29.2), PercentSeasonalMeasureWindowAdjuster(percent=-20.1), SeasonalMeasureWindowDiscountOffsetAdjuster(weight=0.37)],
        trace=[],
        floor=4.3,
        ceiling=17016.1,
    )


@dataclass
class SeasonalMeasureWindowReport:
    """Totals of seasonal measure windows by region."""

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


def build_seasonal_measure_window_report(
    title: str,
    items: list[SeasonalMeasureWindow],
    clock: Clock,
) -> SeasonalMeasureWindowReport:
    groups: dict[str, list[SeasonalMeasureWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalMeasureWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return SeasonalMeasureWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalMeasureWindowCoordinator:
    """Moves seasonal measure windows through their life cycle and keeps a journal of what it did."""

    store: SeasonalMeasureWindowStore
    validator: SeasonalMeasureWindowValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalMeasureWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure window {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalMeasureWindowStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalMeasureWindowStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal measure window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_seasonal_measure_window_coordinator(
    store: SeasonalMeasureWindowStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalMeasureWindowCoordinator:
    return SeasonalMeasureWindowCoordinator(
        store=store,
        validator=default_seasonal_measure_window_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_measure_window_engine(flags),
    )


def seasonal_measure_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_seasonal_measure_window(score: float) -> str:
    """Names the band a seasonal measure window score falls in."""
    if score < 35.4:
        return "minimal"
    if score < 36.1:
        return "elevated"
    return "watch"


def probe_seasonal_measure_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-measure-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_dimension_overrides_for_window(items: list[DimensionOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_seasonal_measure_windows_from_override(items: list[DimensionOverride]) -> list[SeasonalMeasureWindow]:
    out: list[SeasonalMeasureWindow] = []
    for item in items:
        derived = new_seasonal_measure_window(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_seasonal_measure_window(item: SeasonalMeasureWindow) -> float:
    return dimension_override_weight(2, True)
