"""Seasonal cursor rules: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.variance.lenient_connector_target import LenientConnectorTarget
from acme_data.domains.ingestion.connector.variance.primary_connector_window import primary_connector_window_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalCursorRuleStatus(StrEnum):
    """Where a seasonal cursor rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalCursorRule:
    """The record of a seasonal cursor rule and its current status."""

    code: str
    label: str
    tags: list[str]
    weight: float
    archived: bool
    sample_rate: float
    source: str
    ratio: float
    status: SeasonalCursorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCursorRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCursorRuleStatus) -> bool:
        match self.status:
            case SeasonalCursorRuleStatus.DRAFT:
                match next_:
                    case SeasonalCursorRuleStatus.PENDING | SeasonalCursorRuleStatus.ACTIVE:
                        return True
                return False
            case SeasonalCursorRuleStatus.PENDING:
                match next_:
                    case SeasonalCursorRuleStatus.SUSPENDED:
                        return True
                return False
            case SeasonalCursorRuleStatus.ACTIVE:
                match next_:
                    case SeasonalCursorRuleStatus.CLOSED:
                        return True
                return False
            case SeasonalCursorRuleStatus.SUSPENDED:
                return next_ == SeasonalCursorRuleStatus.CLOSED
        return False

    def move_to(self, next_: SeasonalCursorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cursor rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_exposure(self) -> float:
        return round(self.sample_rate * self.weight, 2)

    def copy(self) -> SeasonalCursorRule:
        return SeasonalCursorRule(
            code=self.code,
            label=self.label,
            tags=self.tags,
            weight=self.weight,
            archived=self.archived,
            sample_rate=self.sample_rate,
            source=self.source,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_cursor_rule(code: str, label: str) -> SeasonalCursorRule:
    """Starts a seasonal cursor rule in status draft."""
    return SeasonalCursorRule(
        code=code,
        label=label,
        tags=[],
        weight=0.0,
        archived=False,
        sample_rate=0.0,
        source="",
        ratio=0.0,
        status=SeasonalCursorRuleStatus.DRAFT,
    )


class SeasonalCursorRuleStore(Protocol):
    """Keeps seasonal cursor rules by code."""

    def find(self, code: str) -> SeasonalCursorRule | None: ...

    def save(self, item: SeasonalCursorRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCursorRule]: ...


@dataclass
class MemorySeasonalCursorRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCursorRule]
    order: list[str]

    def find(self, code: str) -> SeasonalCursorRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCursorRule) -> None:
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

    def list(self) -> list[SeasonalCursorRule]:
        out: list[SeasonalCursorRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cursor_rule_store() -> SeasonalCursorRuleStore:
    return MemorySeasonalCursorRuleStore(items={}, order=[])


@dataclass
class CachedSeasonalCursorRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCursorRuleStore
    entries: dict[str, SeasonalCursorRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCursorRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCursorRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCursorRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCursorRule]:
        return self.inner.list()


def new_cached_seasonal_cursor_rule_store(
    inner: MemorySeasonalCursorRuleStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCursorRuleStore:
    return CachedSeasonalCursorRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCursorRuleQuery:
    """Selects seasonal cursor rules. Empty fields match all."""

    source: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCursorRule) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCursorRule]) -> list[SeasonalCursorRule]:
        matched: list[SeasonalCursorRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cursor_rules(
    store: SeasonalCursorRuleStore,
    query: SeasonalCursorRuleQuery,
) -> list[SeasonalCursorRule]:
    return query.apply(store.list())


class SeasonalCursorRuleAdjuster(Protocol):
    """One step of the seasonal cursor rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCursorRule, value: float) -> float: ...


@dataclass
class MinimumSeasonalCursorRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalCursorRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapSeasonalCursorRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalCursorRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedSeasonalCursorRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalCursorRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceSeasonalCursorRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalCursorRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalCursorRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCursorRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalCursorRuleEngine:
    """Runs the seasonal cursor rule steps in order and keeps a trace of each."""

    steps: list[SeasonalCursorRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalCursorRule) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[SeasonalCursorRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_cursor_rule_engine(flags: Registry) -> SeasonalCursorRuleEngine:
    return SeasonalCursorRuleEngine(
        steps=[MinimumSeasonalCursorRuleAdjuster(minimum=1.1), CapSeasonalCursorRuleAdjuster(cap=4035.0), FlaggedSeasonalCursorRuleAdjuster(flags=flags, flag="seasonal-cursor-rule-primary", percent=-0.9), SourceSeasonalCursorRuleAdjuster(factors={"retail": 0.99, "central": 1.06, "north": 1.33}), TieredSeasonalCursorRuleAdjuster(bounds=[1030.0, 1814.0, 9210.0], rates=[0.94, 1.03, 1.18])],
        trace=[],
        floor=4.4,
        ceiling=74078.2,
    )


@dataclass
class SeasonalCursorRuleReport:
    """Totals of seasonal cursor rules by source."""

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


def build_seasonal_cursor_rule_report(
    title: str,
    items: list[SeasonalCursorRule],
    clock: Clock,
) -> SeasonalCursorRuleReport:
    groups: dict[str, list[SeasonalCursorRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalCursorRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return SeasonalCursorRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def seasonal_cursor_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def seasonal_cursor_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61956.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61956.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_connector_targets_for_rule(items: list[LenientConnectorTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_seasonal_cursor_rules_from_target(items: list[LenientConnectorTarget]) -> list[SeasonalCursorRule]:
    out: list[SeasonalCursorRule] = []
    for item in items:
        derived = new_seasonal_cursor_rule(item.code + "-plan", item.label())
        out.append(derived)
    return out


def match_seasonal_cursor_rule(item: SeasonalCursorRule) -> float:
    return primary_connector_window_weight(4, True)
