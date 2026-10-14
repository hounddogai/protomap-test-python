"""Scheduled query cost targets: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledQueryCostTargetStatus(StrEnum):
    """Where a scheduled query cost target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledQueryCostTarget:
    """One scheduled query cost target, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    country: str
    capacity: int
    tags: list[str]
    threshold: float
    priority: int
    margin: float
    freshness_hours: int
    status: ScheduledQueryCostTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledQueryCostTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledQueryCostTargetStatus) -> bool:
        match self.status:
            case ScheduledQueryCostTargetStatus.PROPOSED:
                return next_ == ScheduledQueryCostTargetStatus.REJECTED or next_ == ScheduledQueryCostTargetStatus.WITHDRAWN
            case ScheduledQueryCostTargetStatus.APPROVED:
                return next_ == ScheduledQueryCostTargetStatus.REJECTED or next_ == ScheduledQueryCostTargetStatus.WITHDRAWN
            case ScheduledQueryCostTargetStatus.REJECTED:
                return next_ == ScheduledQueryCostTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledQueryCostTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled query cost target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.threshold - float(self.capacity), 2)

    def copy(self) -> ScheduledQueryCostTarget:
        return ScheduledQueryCostTarget(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            country=self.country,
            capacity=self.capacity,
            tags=self.tags,
            threshold=self.threshold,
            priority=self.priority,
            margin=self.margin,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_query_cost_target(code: str, title: str) -> ScheduledQueryCostTarget:
    """Starts a scheduled query cost target in status proposed."""
    return ScheduledQueryCostTarget(
        code=code,
        title=title,
        minimum=0.0,
        country="",
        capacity=0,
        tags=[],
        threshold=0.0,
        priority=0,
        margin=0.0,
        freshness_hours=0,
        status=ScheduledQueryCostTargetStatus.PROPOSED,
    )


class ScheduledQueryCostTargetRule(Protocol):
    """A rule a scheduled query cost target must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledQueryCostTarget) -> list[str]: ...


@dataclass
class ScheduledQueryCostTargetRequiredCodeRule:
    message: str

    def check(self, item: ScheduledQueryCostTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryCostTargetCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledQueryCostTarget) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledQueryCostTargetThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledQueryCostTarget) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ScheduledQueryCostTargetTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ScheduledQueryCostTarget) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ScheduledQueryCostTargetRequiredCountryRule:
    message: str

    def check(self, item: ScheduledQueryCostTarget) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledQueryCostTargetValidator:
    """Runs every rule of a scheduled query cost target."""

    rules: list[ScheduledQueryCostTargetRule]

    def validate(self, item: ScheduledQueryCostTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledQueryCostTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledQueryCostTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_query_cost_target_validator() -> ScheduledQueryCostTargetValidator:
    return ScheduledQueryCostTargetValidator(
        rules=[ScheduledQueryCostTargetRequiredCodeRule(message="scheduled query cost target needs this field"), ScheduledQueryCostTargetCapacityRangeRule(min=80, max=1000), ScheduledQueryCostTargetThresholdRangeRule(min=8.5, max=797.1), ScheduledQueryCostTargetTagsLimitRule(max_count=32, banned=[]), ScheduledQueryCostTargetRequiredCountryRule(message="scheduled query cost target needs an entry")],
    )


class ScheduledQueryCostTargetStore(Protocol):
    """Keeps scheduled query cost targets by code."""

    def find(self, code: str) -> ScheduledQueryCostTarget | None: ...

    def save(self, item: ScheduledQueryCostTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledQueryCostTarget]: ...


@dataclass
class MemoryScheduledQueryCostTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledQueryCostTarget]
    order: list[str]

    def find(self, code: str) -> ScheduledQueryCostTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledQueryCostTarget) -> None:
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

    def list(self) -> list[ScheduledQueryCostTarget]:
        out: list[ScheduledQueryCostTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_query_cost_target_store() -> ScheduledQueryCostTargetStore:
    return MemoryScheduledQueryCostTargetStore(items={}, order=[])


@dataclass
class CachedScheduledQueryCostTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledQueryCostTargetStore
    entries: dict[str, ScheduledQueryCostTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledQueryCostTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledQueryCostTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledQueryCostTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledQueryCostTarget]:
        return self.inner.list()


def new_cached_scheduled_query_cost_target_store(
    inner: MemoryScheduledQueryCostTargetStore,
    ttl: int,
    clock: Clock,
) -> ScheduledQueryCostTargetStore:
    return CachedScheduledQueryCostTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledQueryCostTargetQuery:
    """Selects scheduled query cost targets. Empty fields match all."""

    country: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledQueryCostTarget) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledQueryCostTarget]) -> list[ScheduledQueryCostTarget]:
        matched: list[ScheduledQueryCostTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_query_cost_targets(
    store: ScheduledQueryCostTargetStore,
    query: ScheduledQueryCostTargetQuery,
) -> list[ScheduledQueryCostTarget]:
    return query.apply(store.list())


class ScheduledQueryCostTargetAdjuster(Protocol):
    """One step of the scheduled query cost target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledQueryCostTarget, value: float) -> float: ...


@dataclass
class ScheduledQueryCostTargetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: ScheduledQueryCostTarget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class FlaggedScheduledQueryCostTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledQueryCostTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryScheduledQueryCostTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ScheduledQueryCostTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingScheduledQueryCostTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledQueryCostTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledQueryCostTargetEngine:
    """Runs the scheduled query cost target steps in order and keeps a trace of each."""

    steps: list[ScheduledQueryCostTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ScheduledQueryCostTarget) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledQueryCostTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_scheduled_query_cost_target_engine(flags: Registry) -> ScheduledQueryCostTargetEngine:
    return ScheduledQueryCostTargetEngine(
        steps=[ScheduledQueryCostTargetThresholdOffsetAdjuster(weight=1.65), FlaggedScheduledQueryCostTargetAdjuster(flags=flags, flag="scheduled-query-cost-target-primary", percent=2.1), CountryScheduledQueryCostTargetAdjuster(factors={"west": 0.85}), RoundingScheduledQueryCostTargetAdjuster(step=1.0)],
        trace=[],
        floor=3.6,
        ceiling=53063.3,
    )


@dataclass
class ScheduledQueryCostTargetView:
    """How screens and exports show a scheduled query cost target."""

    code: str
    title: str
    minimum_text: str
    country: str
    capacity: str
    threshold_text: str
    priority: str
    margin: str
    freshness_hours: str
    status_label: str


def to_scheduled_query_cost_target_view(item: ScheduledQueryCostTarget) -> ScheduledQueryCostTargetView:
    return ScheduledQueryCostTargetView(
        code=item.code,
        title=item.title,
        minimum_text=format(item.minimum, ".2f"),
        country=item.country,
        capacity=str(item.capacity),
        threshold_text=format(item.threshold, ".2f"),
        priority=str(item.priority),
        margin=format(item.margin, ".2f"),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_query_cost_target_views(
    items: list[ScheduledQueryCostTarget],
) -> list[ScheduledQueryCostTargetView]:
    views: list[ScheduledQueryCostTargetView] = []
    for item in items:
        views.append(to_scheduled_query_cost_target_view(item))
    return views


def sum_scheduled_query_cost_target_view(view: ScheduledQueryCostTargetView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_capacity = int(view.capacity)
    parsed_threshold = float(view.threshold_text)
    return parsed_minimum + float(parsed_capacity) + parsed_threshold


@dataclass
class ScheduledQueryCostTargetReport:
    """Totals of scheduled query cost targets by country."""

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


def build_scheduled_query_cost_target_report(
    title: str,
    items: list[ScheduledQueryCostTarget],
    clock: Clock,
) -> ScheduledQueryCostTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledQueryCostTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_query_cost_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_scheduled_query_cost_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-query-cost-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
