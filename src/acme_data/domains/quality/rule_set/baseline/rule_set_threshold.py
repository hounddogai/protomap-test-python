"""Rule set thresholds: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetThresholdStatus(StrEnum):
    """Where a rule set threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RuleSetThreshold:
    """The record of a rule set threshold and its current status."""

    code: str
    title: str
    expires_at: int
    region: str
    ends_at: int
    duration_minutes: int
    visible: bool
    status: RuleSetThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RuleSetThresholdStatus) -> bool:
        match self.status:
            case RuleSetThresholdStatus.IDLE:
                match next_:
                    case RuleSetThresholdStatus.READY:
                        return True
                return False
            case RuleSetThresholdStatus.WARMING:
                return next_ == RuleSetThresholdStatus.READY or next_ == RuleSetThresholdStatus.STOPPED
            case RuleSetThresholdStatus.READY:
                match next_:
                    case RuleSetThresholdStatus.STOPPED:
                        return True
                return False
            case RuleSetThresholdStatus.DRAINING:
                return next_ == RuleSetThresholdStatus.STOPPED
        return False

    def move_to(self, next_: RuleSetThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'rule set threshold'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) - float(self.expires_at), 2)

    def copy(self) -> RuleSetThreshold:
        return RuleSetThreshold(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            region=self.region,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rule_set_threshold(code: str, title: str) -> RuleSetThreshold:
    """Starts a rule set threshold in status idle."""
    return RuleSetThreshold(
        code=code,
        title=title,
        expires_at=0,
        region="",
        ends_at=0,
        duration_minutes=0,
        visible=False,
        status=RuleSetThresholdStatus.IDLE,
    )


class RuleSetThresholdRule(Protocol):
    """A rule a rule set threshold must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetThreshold) -> list[str]: ...


@dataclass
class RuleSetThresholdCodePrefixRule:
    prefix: str

    def check(self, item: RuleSetThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RuleSetThresholdRequiredCodeRule:
    message: str

    def check(self, item: RuleSetThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetThresholdAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RuleSetThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class RuleSetThresholdRegionLengthRule:
    max_length: int

    def check(self, item: RuleSetThreshold) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetThresholdValidator:
    """Runs every rule of a rule set threshold."""

    rules: list[RuleSetThresholdRule]

    def validate(self, item: RuleSetThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_threshold_validator() -> RuleSetThresholdValidator:
    return RuleSetThresholdValidator(
        rules=[RuleSetThresholdCodePrefixRule(prefix="OPS"), RuleSetThresholdRequiredCodeRule(message="rule set threshold needs a value"), RuleSetThresholdAllowedTitleRule(allowed=["scheduled"]), RuleSetThresholdRegionLengthRule(max_length=86400)],
    )


class RuleSetThresholdStore(Protocol):
    """Keeps rule set thresholds by code."""

    def find(self, code: str) -> RuleSetThreshold | None: ...

    def save(self, item: RuleSetThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetThreshold]: ...


@dataclass
class MemoryRuleSetThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetThreshold]
    order: list[str]

    def find(self, code: str) -> RuleSetThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetThreshold) -> None:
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

    def list(self) -> list[RuleSetThreshold]:
        out: list[RuleSetThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_threshold_store() -> RuleSetThresholdStore:
    return MemoryRuleSetThresholdStore(items={}, order=[])


@dataclass
class CachedRuleSetThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetThresholdStore
    entries: dict[str, RuleSetThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetThreshold]:
        return self.inner.list()


def new_cached_rule_set_threshold_store(
    inner: MemoryRuleSetThresholdStore,
    ttl: int,
    clock: Clock,
) -> RuleSetThresholdStore:
    return CachedRuleSetThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetThresholdQuery:
    """Selects rule set thresholds. Empty fields match all."""

    region: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetThreshold) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetThreshold]) -> list[RuleSetThreshold]:
        matched: list[RuleSetThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_thresholds(store: RuleSetThresholdStore, query: RuleSetThresholdQuery) -> list[RuleSetThreshold]:
    return query.apply(store.list())


class RuleSetThresholdModifier(Protocol):
    """One step of the rule set threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetThreshold, value: float) -> float: ...


@dataclass
class CapRuleSetThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRuleSetThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRuleSetThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRuleSetThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RuleSetThresholdEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: RuleSetThreshold, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class RegionRuleSetThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RuleSetThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RuleSetThresholdEngine:
    """Runs the rule set threshold steps in order and keeps a trace of each."""

    steps: list[RuleSetThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetThreshold) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[RuleSetThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_threshold_engine(flags: Registry) -> RuleSetThresholdEngine:
    return RuleSetThresholdEngine(
        steps=[CapRuleSetThresholdAdjuster(cap=17172.0), TieredRuleSetThresholdAdjuster(bounds=[975.0, 6916.0], rates=[1.08, 0.96]), PercentRuleSetThresholdAdjuster(percent=-16.7), FlaggedRuleSetThresholdAdjuster(flags=flags, flag="rule-set-threshold-strict", percent=1.4), RuleSetThresholdEndsAtOffsetAdjuster(weight=1.5), RegionRuleSetThresholdAdjuster(factors={"central": 1.14, "east": 1.33, "south": 1.34})],
        trace=[],
        floor=4.3,
        ceiling=86792.4,
    )


@dataclass
class RuleSetThresholdView:
    """How screens and exports show a rule set threshold."""

    code_text: str
    title: str
    expires_at: str
    region: str
    ends_at: str
    duration_minutes: str
    visible: str
    status_label: str


def to_rule_set_threshold_view(item: RuleSetThreshold) -> RuleSetThresholdView:
    return RuleSetThresholdView(
        code_text=truncate(item.code, 80),
        title=truncate(item.title, 40),
        expires_at=str(item.expires_at),
        region=item.region,
        ends_at=str(item.ends_at),
        duration_minutes=str(item.duration_minutes),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_threshold_views(items: list[RuleSetThreshold]) -> list[RuleSetThresholdView]:
    views: list[RuleSetThresholdView] = []
    for item in items:
        views.append(to_rule_set_threshold_view(item))
    return views


def sum_rule_set_threshold_view(view: RuleSetThresholdView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_ends_at = int(view.ends_at)
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_expires_at) + float(parsed_ends_at) + float(parsed_duration_minutes)


@dataclass
class RuleSetThresholdReport:
    """Totals of rule set thresholds by region."""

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


def build_rule_set_threshold_report(
    title: str,
    items: list[RuleSetThreshold],
    clock: Clock,
) -> RuleSetThresholdReport:
    groups: dict[str, list[RuleSetThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RuleSetThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return RuleSetThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rule_set_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def rule_set_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
