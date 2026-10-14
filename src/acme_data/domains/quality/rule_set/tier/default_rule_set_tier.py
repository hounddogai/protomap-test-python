"""Default rule set tiers: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.forecast.profile_allocation import profile_allocation_weight
from acme_data.domains.quality.profile.forecast.profile_forecast import ProfileForecast
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultRuleSetTierStatus(StrEnum):
    """Where a default rule set tier is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultRuleSetTier:
    """The record of a default rule set tier and its current status."""

    code: str
    label: str
    priority: int
    schema_version: int
    owner_team: str
    feature_name: str
    margin: float
    watermark: int
    status: DefaultRuleSetTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultRuleSetTierStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultRuleSetTierStatus) -> bool:
        match self.status:
            case DefaultRuleSetTierStatus.PROPOSED:
                return next_ == DefaultRuleSetTierStatus.APPROVED or next_ == DefaultRuleSetTierStatus.REJECTED
            case DefaultRuleSetTierStatus.APPROVED:
                return next_ == DefaultRuleSetTierStatus.REJECTED or next_ == DefaultRuleSetTierStatus.WITHDRAWN
            case DefaultRuleSetTierStatus.REJECTED:
                return next_ == DefaultRuleSetTierStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultRuleSetTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default rule set tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(self.margin - float(self.schema_version), 2)

    def copy(self) -> DefaultRuleSetTier:
        return DefaultRuleSetTier(
            code=self.code,
            label=self.label,
            priority=self.priority,
            schema_version=self.schema_version,
            owner_team=self.owner_team,
            feature_name=self.feature_name,
            margin=self.margin,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_default_rule_set_tier(code: str, label: str) -> DefaultRuleSetTier:
    """Starts a default rule set tier in status proposed."""
    return DefaultRuleSetTier(
        code=code,
        label=label,
        priority=0,
        schema_version=0,
        owner_team="",
        feature_name="",
        margin=0.0,
        watermark=0,
        status=DefaultRuleSetTierStatus.PROPOSED,
    )


class DefaultRuleSetTierRule(Protocol):
    """A rule a default rule set tier must pass. Check returns its problems, or none."""

    def check(self, item: DefaultRuleSetTier) -> list[str]: ...


@dataclass
class DefaultRuleSetTierWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DefaultRuleSetTier) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultRuleSetTierOwnerTeamLengthRule:
    max_length: int

    def check(self, item: DefaultRuleSetTier) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRuleSetTierCodeLengthRule:
    max_length: int

    def check(self, item: DefaultRuleSetTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultRuleSetTierRequiredLabelRule:
    message: str

    def check(self, item: DefaultRuleSetTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetTierRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultRuleSetTier) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultRuleSetTierSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultRuleSetTier) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultRuleSetTierValidator:
    """Runs every rule of a default rule set tier."""

    rules: list[DefaultRuleSetTierRule]

    def validate(self, item: DefaultRuleSetTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultRuleSetTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultRuleSetTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_rule_set_tier_validator() -> DefaultRuleSetTierValidator:
    return DefaultRuleSetTierValidator(
        rules=[DefaultRuleSetTierWatermarkRangeRule(min=16, max=16), DefaultRuleSetTierOwnerTeamLengthRule(max_length=86400), DefaultRuleSetTierCodeLengthRule(max_length=120), DefaultRuleSetTierRequiredLabelRule(message="default rule set tier needs this field"), DefaultRuleSetTierRequiredFeatureNameRule(message="default rule set tier needs a value"), DefaultRuleSetTierSchemaVersionRangeRule(min=16, max=120)],
    )


class DefaultRuleSetTierStore(Protocol):
    """Keeps default rule set tiers by code."""

    def find(self, code: str) -> DefaultRuleSetTier | None: ...

    def save(self, item: DefaultRuleSetTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultRuleSetTier]: ...


@dataclass
class MemoryDefaultRuleSetTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultRuleSetTier]
    order: list[str]

    def find(self, code: str) -> DefaultRuleSetTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultRuleSetTier) -> None:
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

    def list(self) -> list[DefaultRuleSetTier]:
        out: list[DefaultRuleSetTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_rule_set_tier_store() -> DefaultRuleSetTierStore:
    return MemoryDefaultRuleSetTierStore(items={}, order=[])


@dataclass
class CachedDefaultRuleSetTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultRuleSetTierStore
    entries: dict[str, DefaultRuleSetTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultRuleSetTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultRuleSetTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultRuleSetTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultRuleSetTier]:
        return self.inner.list()


def new_cached_default_rule_set_tier_store(
    inner: MemoryDefaultRuleSetTierStore,
    ttl: int,
    clock: Clock,
) -> DefaultRuleSetTierStore:
    return CachedDefaultRuleSetTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultRuleSetTierQuery:
    """Selects default rule set tiers. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultRuleSetTier) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultRuleSetTier]) -> list[DefaultRuleSetTier]:
        matched: list[DefaultRuleSetTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_rule_set_tiers(
    store: DefaultRuleSetTierStore,
    query: DefaultRuleSetTierQuery,
) -> list[DefaultRuleSetTier]:
    return query.apply(store.list())


class DefaultRuleSetTierModifier(Protocol):
    """One step of the default rule set tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultRuleSetTier, value: float) -> float: ...


@dataclass
class CapDefaultRuleSetTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultRuleSetTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultRuleSetTierAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultRuleSetTier, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentDefaultRuleSetTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultRuleSetTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamDefaultRuleSetTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DefaultRuleSetTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredDefaultRuleSetTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultRuleSetTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultRuleSetTierEngine:
    """Runs the default rule set tier steps in order and keeps a trace of each."""

    steps: list[DefaultRuleSetTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultRuleSetTier) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultRuleSetTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_rule_set_tier_engine() -> DefaultRuleSetTierEngine:
    return DefaultRuleSetTierEngine(
        steps=[CapDefaultRuleSetTierAdjuster(cap=24080.0), RoundingDefaultRuleSetTierAdjuster(step=5.0), PercentDefaultRuleSetTierAdjuster(percent=-16.9), OwnerTeamDefaultRuleSetTierAdjuster(factors={"east": 0.91, "central": 1.18, "online": 1.21}), TieredDefaultRuleSetTierAdjuster(bounds=[66.0, 426.0, 8055.0], rates=[1.07, 1.06, 1.14])],
        trace=[],
        floor=0.7,
        ceiling=26892.6,
    )


@dataclass
class DefaultRuleSetTierReport:
    """Totals of default rule set tiers by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_default_rule_set_tier_report(
    title: str,
    items: list[DefaultRuleSetTier],
    clock: Clock,
) -> DefaultRuleSetTierReport:
    groups: dict[str, list[DefaultRuleSetTier]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultRuleSetTier] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return DefaultRuleSetTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_rule_set_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-rule-set-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_rule_set_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def summarize_profile_forecasts_for_tier(items: list[ProfileForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_default_rule_set_tiers_from_forecast(items: list[ProfileForecast]) -> list[DefaultRuleSetTier]:
    out: list[DefaultRuleSetTier] = []
    for item in items:
        derived = new_default_rule_set_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_default_rule_set_tier(item: DefaultRuleSetTier) -> float:
    return profile_allocation_weight(7, True)
