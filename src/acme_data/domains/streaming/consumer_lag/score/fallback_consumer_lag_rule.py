"""Fallback consumer lag rules: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackConsumerLagRuleStatus(StrEnum):
    """Where a fallback consumer lag rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackConsumerLagRule:
    """A fallback consumer lag rule as the consumer lag team keeps it."""

    code: str
    label: str
    starts_at: int
    window_days: int
    external_ref: str
    status: FallbackConsumerLagRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConsumerLagRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackConsumerLagRuleStatus) -> bool:
        match self.status:
            case FallbackConsumerLagRuleStatus.PROPOSED:
                match next_:
                    case FallbackConsumerLagRuleStatus.APPROVED | FallbackConsumerLagRuleStatus.WITHDRAWN:
                        return True
                return False
            case FallbackConsumerLagRuleStatus.APPROVED:
                return next_ == FallbackConsumerLagRuleStatus.REJECTED or next_ == FallbackConsumerLagRuleStatus.WITHDRAWN
            case FallbackConsumerLagRuleStatus.REJECTED:
                return next_ == FallbackConsumerLagRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackConsumerLagRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback consumer lag rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.starts_at) + float(self.window_days), 2)

    def copy(self) -> FallbackConsumerLagRule:
        return FallbackConsumerLagRule(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            window_days=self.window_days,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_consumer_lag_rule(code: str, label: str) -> FallbackConsumerLagRule:
    """Starts a fallback consumer lag rule in status proposed."""
    return FallbackConsumerLagRule(
        code=code,
        label=label,
        starts_at=0,
        window_days=0,
        external_ref="",
        status=FallbackConsumerLagRuleStatus.PROPOSED,
    )


class FallbackConsumerLagRuleRule(Protocol):
    """A rule a fallback consumer lag rule must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConsumerLagRule) -> list[str]: ...


@dataclass
class FallbackConsumerLagRuleCodeLengthRule:
    max_length: int

    def check(self, item: FallbackConsumerLagRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsumerLagRuleRequiredCodeRule:
    message: str

    def check(self, item: FallbackConsumerLagRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsumerLagRuleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackConsumerLagRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackConsumerLagRuleWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: FallbackConsumerLagRule) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConsumerLagRuleValidator:
    """Runs every rule of a fallback consumer lag rule."""

    rules: list[FallbackConsumerLagRuleRule]

    def validate(self, item: FallbackConsumerLagRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackConsumerLagRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConsumerLagRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_consumer_lag_rule_validator() -> FallbackConsumerLagRuleValidator:
    return FallbackConsumerLagRuleValidator(
        rules=[FallbackConsumerLagRuleCodeLengthRule(max_length=32), FallbackConsumerLagRuleRequiredCodeRule(message="fallback consumer lag rule needs this field"), FallbackConsumerLagRuleCodePrefixRule(prefix="OPS"), FallbackConsumerLagRuleWindowDaysRangeRule(min=1000, max=3600)],
    )


class FallbackConsumerLagRuleStore(Protocol):
    """Keeps fallback consumer lag rules by code."""

    def find(self, code: str) -> FallbackConsumerLagRule | None: ...

    def save(self, item: FallbackConsumerLagRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackConsumerLagRule]: ...


@dataclass
class MemoryFallbackConsumerLagRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackConsumerLagRule]
    order: list[str]

    def find(self, code: str) -> FallbackConsumerLagRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackConsumerLagRule) -> None:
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

    def list(self) -> list[FallbackConsumerLagRule]:
        out: list[FallbackConsumerLagRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_consumer_lag_rule_store() -> FallbackConsumerLagRuleStore:
    return MemoryFallbackConsumerLagRuleStore(items={}, order=[])


@dataclass
class CachedFallbackConsumerLagRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackConsumerLagRuleStore
    entries: dict[str, FallbackConsumerLagRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackConsumerLagRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackConsumerLagRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackConsumerLagRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackConsumerLagRule]:
        return self.inner.list()


def new_cached_fallback_consumer_lag_rule_store(
    inner: MemoryFallbackConsumerLagRuleStore,
    ttl: int,
    clock: Clock,
) -> FallbackConsumerLagRuleStore:
    return CachedFallbackConsumerLagRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackConsumerLagRuleQuery:
    """Selects fallback consumer lag rules. Empty fields match all."""

    label: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackConsumerLagRule) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackConsumerLagRule]) -> list[FallbackConsumerLagRule]:
        matched: list[FallbackConsumerLagRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_consumer_lag_rules(
    store: FallbackConsumerLagRuleStore,
    query: FallbackConsumerLagRuleQuery,
) -> list[FallbackConsumerLagRule]:
    return query.apply(store.list())


class FallbackConsumerLagRuleFactor(Protocol):
    """One step of the fallback consumer lag rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackConsumerLagRule, value: float) -> float: ...


@dataclass
class TieredFallbackConsumerLagRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackConsumerLagRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FallbackConsumerLagRuleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: FallbackConsumerLagRule, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class LabelFallbackConsumerLagRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: FallbackConsumerLagRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedFallbackConsumerLagRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackConsumerLagRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentFallbackConsumerLagRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackConsumerLagRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackConsumerLagRuleEngine:
    """Runs the fallback consumer lag rule steps in order and keeps a trace of each."""

    steps: list[FallbackConsumerLagRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FallbackConsumerLagRule) -> float:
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

    def evaluate_all(self, items: list[FallbackConsumerLagRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_fallback_consumer_lag_rule_engine(flags: Registry) -> FallbackConsumerLagRuleEngine:
    return FallbackConsumerLagRuleEngine(
        steps=[TieredFallbackConsumerLagRuleAdjuster(bounds=[6441.0, 6948.0], rates=[1.08, 1.0]), FallbackConsumerLagRuleWindowDaysOffsetAdjuster(weight=0.1), LabelFallbackConsumerLagRuleAdjuster(factors={"retail": 0.84, "online": 1.17, "east": 0.94}), FlaggedFallbackConsumerLagRuleAdjuster(flags=flags, flag="fallback-consumer-lag-rule-default", percent=4.7), PercentFallbackConsumerLagRuleAdjuster(percent=-0.1)],
        trace=[],
        floor=3.4,
        ceiling=2883.1,
    )


@dataclass
class FallbackConsumerLagRuleView:
    """How screens and exports show a fallback consumer lag rule."""

    code_text: str
    label_text: str
    starts_at: str
    window_days_text: str
    external_ref_text: str
    status_label: str


def to_fallback_consumer_lag_rule_view(item: FallbackConsumerLagRule) -> FallbackConsumerLagRuleView:
    return FallbackConsumerLagRuleView(
        code_text=truncate(item.code, 80),
        label_text=item.label,
        starts_at=str(item.starts_at),
        window_days_text=str(item.window_days),
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_consumer_lag_rule_views(items: list[FallbackConsumerLagRule]) -> list[FallbackConsumerLagRuleView]:
    views: list[FallbackConsumerLagRuleView] = []
    for item in items:
        views.append(to_fallback_consumer_lag_rule_view(item))
    return views


def sum_fallback_consumer_lag_rule_view(view: FallbackConsumerLagRuleView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_starts_at) + float(parsed_window_days)


@dataclass
class FallbackConsumerLagRuleReport:
    """Totals of fallback consumer lag rules by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_fallback_consumer_lag_rule_report(
    title: str,
    items: list[FallbackConsumerLagRule],
    clock: Clock,
) -> FallbackConsumerLagRuleReport:
    groups: dict[str, list[FallbackConsumerLagRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FallbackConsumerLagRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return FallbackConsumerLagRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_fallback_consumer_lag_rule(score: float) -> str:
    """Names the band a fallback consumer lag rule score falls in."""
    if score < 20.8:
        return "medium"
    if score < 30.4:
        return "watch"
    if score < 59.6:
        return "critical"
    return "high"


def fallback_consumer_lag_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400
