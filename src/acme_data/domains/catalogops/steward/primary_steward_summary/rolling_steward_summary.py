"""Rolling steward summaries: the record, its validation rules, stores, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.review.default_steward_review import (
    DefaultStewardReview,
    classify_default_steward_review,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingStewardSummaryStatus(StrEnum):
    """Where a rolling steward summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingStewardSummary:
    """A rolling steward summary as the steward team keeps it."""

    code: str
    name: str
    expires_at: int
    cost: float
    checksum: str
    tags: list[str]
    status: RollingStewardSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStewardSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingStewardSummaryStatus) -> bool:
        match self.status:
            case RollingStewardSummaryStatus.CREATED:
                return next_ == RollingStewardSummaryStatus.PUBLISHED
            case RollingStewardSummaryStatus.VALIDATED:
                return next_ == RollingStewardSummaryStatus.PUBLISHED or next_ == RollingStewardSummaryStatus.RETIRED
            case RollingStewardSummaryStatus.PUBLISHED:
                return next_ == RollingStewardSummaryStatus.RETIRED
        return False

    def move_to(self, next_: RollingStewardSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling steward summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling steward summary'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_load(self) -> float:
        return round(float(self.expires_at) + self.cost, 2)

    def copy(self) -> RollingStewardSummary:
        return RollingStewardSummary(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            cost=self.cost,
            checksum=self.checksum,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_steward_summary(code: str, name: str) -> RollingStewardSummary:
    """Starts a rolling steward summary in status created."""
    return RollingStewardSummary(
        code=code,
        name=name,
        expires_at=0,
        cost=0.0,
        checksum="",
        tags=[],
        status=RollingStewardSummaryStatus.CREATED,
    )


class RollingStewardSummaryRule(Protocol):
    """A rule a rolling steward summary must pass. Check returns its problems, or none."""

    def check(self, item: RollingStewardSummary) -> list[str]: ...


@dataclass
class RollingStewardSummaryCostRangeRule:
    min: float
    max: float

    def check(self, item: RollingStewardSummary) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStewardSummaryAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingStewardSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is stale"]
        return []


@dataclass
class RollingStewardSummaryRequiredChecksumRule:
    message: str

    def check(self, item: RollingStewardSummary) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStewardSummaryChecksumLengthRule:
    max_length: int

    def check(self, item: RollingStewardSummary) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStewardSummaryValidator:
    """Runs every rule of a rolling steward summary."""

    rules: list[RollingStewardSummaryRule]

    def validate(self, item: RollingStewardSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStewardSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStewardSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_steward_summary_validator() -> RollingStewardSummaryValidator:
    return RollingStewardSummaryValidator(
        rules=[RollingStewardSummaryCostRangeRule(min=4.6, max=1834.2), RollingStewardSummaryAllowedNameRule(allowed=[]), RollingStewardSummaryRequiredChecksumRule(message="rolling steward summary needs this field"), RollingStewardSummaryChecksumLengthRule(max_length=64)],
    )


class RollingStewardSummaryStore(Protocol):
    """Keeps rolling steward summaries by code."""

    def find(self, code: str) -> RollingStewardSummary | None: ...

    def save(self, item: RollingStewardSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStewardSummary]: ...


@dataclass
class MemoryRollingStewardSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStewardSummary]
    order: list[str]

    def find(self, code: str) -> RollingStewardSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStewardSummary) -> None:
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

    def list(self) -> list[RollingStewardSummary]:
        out: list[RollingStewardSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_steward_summary_store() -> RollingStewardSummaryStore:
    return MemoryRollingStewardSummaryStore(items={}, order=[])


@dataclass
class CachedRollingStewardSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStewardSummaryStore
    entries: dict[str, RollingStewardSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStewardSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStewardSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStewardSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStewardSummary]:
        return self.inner.list()


def new_cached_rolling_steward_summary_store(
    inner: MemoryRollingStewardSummaryStore,
    ttl: int,
    clock: Clock,
) -> RollingStewardSummaryStore:
    return CachedRollingStewardSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStewardSummaryQuery:
    """Selects rolling steward summaries. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStewardSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStewardSummary]) -> list[RollingStewardSummary]:
        matched: list[RollingStewardSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_steward_summaries(
    store: RollingStewardSummaryStore,
    query: RollingStewardSummaryQuery,
) -> list[RollingStewardSummary]:
    return query.apply(store.list())


class RollingStewardSummaryAdjuster(Protocol):
    """One step of the rolling steward summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStewardSummary, value: float) -> float: ...


@dataclass
class FlaggedRollingStewardSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingStewardSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingStewardSummaryExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RollingStewardSummary, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class CapRollingStewardSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingStewardSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameRollingStewardSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingStewardSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingStewardSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingStewardSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingStewardSummaryEngine:
    """Runs the rolling steward summary steps in order and keeps a trace of each."""

    steps: list[RollingStewardSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingStewardSummary) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingStewardSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_steward_summary_engine(flags: Registry) -> RollingStewardSummaryEngine:
    return RollingStewardSummaryEngine(
        steps=[FlaggedRollingStewardSummaryAdjuster(flags=flags, flag="rolling-steward-summary-pending", percent=9.0), RollingStewardSummaryExpiresAtOffsetAdjuster(weight=1.0), CapRollingStewardSummaryAdjuster(cap=18612.0), NameRollingStewardSummaryAdjuster(factors={"retail": 0.75, "south": 0.76}), TieredRollingStewardSummaryAdjuster(bounds=[6720.0, 7083.0], rates=[0.97, 0.95])],
        trace=[],
        floor=2.8,
        ceiling=53075.7,
    )


@dataclass
class RollingStewardSummaryView:
    """How screens and exports show a rolling steward summary."""

    code: str
    name: str
    expires_at: str
    cost: str
    checksum: str
    status_label: str


def to_rolling_steward_summary_view(item: RollingStewardSummary) -> RollingStewardSummaryView:
    return RollingStewardSummaryView(
        code=item.code,
        name=item.name,
        expires_at=str(item.expires_at),
        cost=format(item.cost, ".2f"),
        checksum=item.checksum,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_steward_summary_views(items: list[RollingStewardSummary]) -> list[RollingStewardSummaryView]:
    views: list[RollingStewardSummaryView] = []
    for item in items:
        views.append(to_rolling_steward_summary_view(item))
    return views


def sum_rolling_steward_summary_view(view: RollingStewardSummaryView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_cost = float(view.cost)
    return float(parsed_expires_at) + parsed_cost


@dataclass
class RollingStewardSummaryReport:
    """Totals of rolling steward summaries by name."""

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


def build_rolling_steward_summary_report(
    title: str,
    items: list[RollingStewardSummary],
    clock: Clock,
) -> RollingStewardSummaryReport:
    groups: dict[str, list[RollingStewardSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingStewardSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return RollingStewardSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_steward_summary_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_rolling_steward_summary(score: float) -> str:
    """Names the band a rolling steward summary score falls in."""
    if score < 19.4:
        return "high"
    if score < 21.3:
        return "critical"
    if score < 41.9:
        return "ok"
    return "low"


def summarize_default_steward_reviews_for_summary(items: list[DefaultStewardReview]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_rolling_steward_summaries_from_review(items: list[DefaultStewardReview]) -> list[RollingStewardSummary]:
    out: list[RollingStewardSummary] = []
    for item in items:
        derived = new_rolling_steward_summary(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_rolling_steward_summary(item: RollingStewardSummary) -> str:
    return classify_default_steward_review(item.weighted_load())
