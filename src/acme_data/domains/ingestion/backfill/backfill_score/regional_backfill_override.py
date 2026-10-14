"""Regional backfill overrides: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalBackfillOverrideStatus(StrEnum):
    """Where a regional backfill override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalBackfillOverride:
    """One regional backfill override, with what the planners need to act on it."""

    code: str
    label: str
    ceiling: float
    pinned: bool
    locale: str
    accuracy: float
    phone: str
    active: bool
    drift: float
    status: RegionalBackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBackfillOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalBackfillOverrideStatus) -> bool:
        match self.status:
            case RegionalBackfillOverrideStatus.PROPOSED:
                return next_ == RegionalBackfillOverrideStatus.REJECTED
            case RegionalBackfillOverrideStatus.APPROVED:
                return next_ == RegionalBackfillOverrideStatus.REJECTED
            case RegionalBackfillOverrideStatus.REJECTED:
                return next_ == RegionalBackfillOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalBackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional backfill override'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.ceiling * self.accuracy, 2)

    def copy(self) -> RegionalBackfillOverride:
        return RegionalBackfillOverride(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            pinned=self.pinned,
            locale=self.locale,
            accuracy=self.accuracy,
            phone=self.phone,
            active=self.active,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_regional_backfill_override(code: str, label: str) -> RegionalBackfillOverride:
    """Starts a regional backfill override in status proposed."""
    return RegionalBackfillOverride(
        code=code,
        label=label,
        ceiling=0.0,
        pinned=False,
        locale="",
        accuracy=0.0,
        phone="",
        active=False,
        drift=0.0,
        status=RegionalBackfillOverrideStatus.PROPOSED,
    )


class RegionalBackfillOverrideStore(Protocol):
    """Keeps regional backfill overrides by code."""

    def find(self, code: str) -> RegionalBackfillOverride | None: ...

    def save(self, item: RegionalBackfillOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBackfillOverride]: ...


@dataclass
class MemoryRegionalBackfillOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBackfillOverride]
    order: list[str]

    def find(self, code: str) -> RegionalBackfillOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBackfillOverride) -> None:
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

    def list(self) -> list[RegionalBackfillOverride]:
        out: list[RegionalBackfillOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_backfill_override_store() -> RegionalBackfillOverrideStore:
    return MemoryRegionalBackfillOverrideStore(items={}, order=[])


@dataclass
class CachedRegionalBackfillOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBackfillOverrideStore
    entries: dict[str, RegionalBackfillOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBackfillOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBackfillOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBackfillOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBackfillOverride]:
        return self.inner.list()


def new_cached_regional_backfill_override_store(
    inner: MemoryRegionalBackfillOverrideStore,
    ttl: int,
    clock: Clock,
) -> RegionalBackfillOverrideStore:
    return CachedRegionalBackfillOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBackfillOverrideQuery:
    """Selects regional backfill overrides. Empty fields match all."""

    locale: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBackfillOverride) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBackfillOverride]) -> list[RegionalBackfillOverride]:
        matched: list[RegionalBackfillOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_backfill_overrides(
    store: RegionalBackfillOverrideStore,
    query: RegionalBackfillOverrideQuery,
) -> list[RegionalBackfillOverride]:
    return query.apply(store.list())


class RegionalBackfillOverrideModifier(Protocol):
    """One step of the regional backfill override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float: ...


@dataclass
class FlaggedRegionalBackfillOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRegionalBackfillOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRegionalBackfillOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalBackfillOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalBackfillOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleRegionalBackfillOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RegionalBackfillOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalBackfillOverrideEngine:
    """Runs the regional backfill override steps in order and keeps a trace of each."""

    steps: list[RegionalBackfillOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalBackfillOverride) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RegionalBackfillOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_backfill_override_engine(flags: Registry) -> RegionalBackfillOverrideEngine:
    return RegionalBackfillOverrideEngine(
        steps=[FlaggedRegionalBackfillOverrideAdjuster(flags=flags, flag="regional-backfill-override-capped", percent=7.6), TieredRegionalBackfillOverrideAdjuster(bounds=[962.0, 6688.0, 7337.0, 8497.0], rates=[1.0, 1.08, 0.93, 1.08]), MinimumRegionalBackfillOverrideAdjuster(minimum=1.8), PercentRegionalBackfillOverrideAdjuster(percent=-2.2), RoundingRegionalBackfillOverrideAdjuster(step=5.0), LocaleRegionalBackfillOverrideAdjuster(factors={"east": 0.82, "online": 1.26})],
        trace=[],
        floor=1.0,
        ceiling=87634.5,
    )


@dataclass
class RegionalBackfillOverrideView:
    """How screens and exports show a regional backfill override."""

    code_text: str
    label: str
    ceiling: str
    pinned: str
    locale: str
    accuracy: str
    phone: str
    active: str
    drift: str
    status_label: str


def to_regional_backfill_override_view(item: RegionalBackfillOverride) -> RegionalBackfillOverrideView:
    return RegionalBackfillOverrideView(
        code_text=item.code,
        label=item.label,
        ceiling=format(item.ceiling, ".2f"),
        pinned=f"{item.pinned}",
        locale=item.locale,
        accuracy=format(item.accuracy, ".2f"),
        phone=item.phone,
        active=f"{item.active}",
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_backfill_override_views(
    items: list[RegionalBackfillOverride],
) -> list[RegionalBackfillOverrideView]:
    views: list[RegionalBackfillOverrideView] = []
    for item in items:
        views.append(to_regional_backfill_override_view(item))
    return views


def sum_regional_backfill_override_view(view: RegionalBackfillOverrideView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_accuracy = float(view.accuracy)
    parsed_drift = float(view.drift)
    return parsed_ceiling + parsed_accuracy + parsed_drift


@dataclass
class RegionalBackfillOverrideReport:
    """Totals of regional backfill overrides by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_regional_backfill_override_report(
    title: str,
    items: list[RegionalBackfillOverride],
    clock: Clock,
) -> RegionalBackfillOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalBackfillOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_backfill_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_backfill_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600
