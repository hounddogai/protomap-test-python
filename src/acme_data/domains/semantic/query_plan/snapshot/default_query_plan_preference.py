"""Default query plan preferences: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.score.cache_entry_score import classify_cache_entry_score
from acme_data.domains.semantic.cache_entry.score.cache_entry_slot import CacheEntrySlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultQueryPlanPreferenceStatus(StrEnum):
    """Where a default query plan preference is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultQueryPlanPreference:
    """A default query plan preference as the query plan team keeps it."""

    code: str
    name: str
    limit: int
    category: str
    amount: float
    margin: float
    batch_size: int
    tags: list[str]
    status: DefaultQueryPlanPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryPlanPreferenceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryPlanPreferenceStatus) -> bool:
        match self.status:
            case DefaultQueryPlanPreferenceStatus.PROPOSED:
                return next_ == DefaultQueryPlanPreferenceStatus.APPROVED or next_ == DefaultQueryPlanPreferenceStatus.WITHDRAWN
            case DefaultQueryPlanPreferenceStatus.APPROVED:
                match next_:
                    case DefaultQueryPlanPreferenceStatus.REJECTED | DefaultQueryPlanPreferenceStatus.WITHDRAWN:
                        return True
                return False
            case DefaultQueryPlanPreferenceStatus.REJECTED:
                return next_ == DefaultQueryPlanPreferenceStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultQueryPlanPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query plan preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(float(self.batch_size) - float(self.limit), 2)

    def copy(self) -> DefaultQueryPlanPreference:
        return DefaultQueryPlanPreference(
            code=self.code,
            name=self.name,
            limit=self.limit,
            category=self.category,
            amount=self.amount,
            margin=self.margin,
            batch_size=self.batch_size,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_query_plan_preference(code: str, name: str) -> DefaultQueryPlanPreference:
    """Starts a default query plan preference in status proposed."""
    return DefaultQueryPlanPreference(
        code=code,
        name=name,
        limit=0,
        category="",
        amount=0.0,
        margin=0.0,
        batch_size=0,
        tags=[],
        status=DefaultQueryPlanPreferenceStatus.PROPOSED,
    )


class DefaultQueryPlanPreferenceRule(Protocol):
    """A rule a default query plan preference must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryPlanPreference) -> list[str]: ...


@dataclass
class DefaultQueryPlanPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: DefaultQueryPlanPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryPlanPreferenceRequiredCategoryRule:
    message: str

    def check(self, item: DefaultQueryPlanPreference) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryPlanPreferenceLimitRangeRule:
    min: int
    max: int

    def check(self, item: DefaultQueryPlanPreference) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultQueryPlanPreferenceValidator:
    """Runs every rule of a default query plan preference."""

    rules: list[DefaultQueryPlanPreferenceRule]

    def validate(self, item: DefaultQueryPlanPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryPlanPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryPlanPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_plan_preference_validator() -> DefaultQueryPlanPreferenceValidator:
    return DefaultQueryPlanPreferenceValidator(
        rules=[DefaultQueryPlanPreferenceCodeLengthRule(max_length=80), DefaultQueryPlanPreferenceRequiredCategoryRule(message="default query plan preference needs an entry"), DefaultQueryPlanPreferenceLimitRangeRule(min=120, max=86400)],
    )


class DefaultQueryPlanPreferenceModifier(Protocol):
    """One step of the default query plan preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float: ...


@dataclass
class RoundingDefaultQueryPlanPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedDefaultQueryPlanPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultQueryPlanPreferenceAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class PercentDefaultQueryPlanPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumDefaultQueryPlanPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredDefaultQueryPlanPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQueryPlanPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultQueryPlanPreferenceEngine:
    """Runs the default query plan preference steps in order and keeps a trace of each."""

    steps: list[DefaultQueryPlanPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultQueryPlanPreference) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultQueryPlanPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_query_plan_preference_engine(flags: Registry) -> DefaultQueryPlanPreferenceEngine:
    return DefaultQueryPlanPreferenceEngine(
        steps=[RoundingDefaultQueryPlanPreferenceAdjuster(step=1.0), FlaggedDefaultQueryPlanPreferenceAdjuster(flags=flags, flag="default-query-plan-preference-rolling", percent=-4.2), DefaultQueryPlanPreferenceAmountOffsetAdjuster(weight=0.1), PercentDefaultQueryPlanPreferenceAdjuster(percent=-11.8), MinimumDefaultQueryPlanPreferenceAdjuster(minimum=46.1), TieredDefaultQueryPlanPreferenceAdjuster(bounds=[1651.0, 2239.0, 9771.0], rates=[1.07, 0.9, 1.04])],
        trace=[],
        floor=4.0,
        ceiling=99797.2,
    )


@dataclass
class DefaultQueryPlanPreferenceView:
    """How screens and exports show a default query plan preference."""

    code: str
    name: str
    limit: str
    category: str
    amount: str
    margin: str
    batch_size: str
    status_label: str


def to_default_query_plan_preference_view(item: DefaultQueryPlanPreference) -> DefaultQueryPlanPreferenceView:
    return DefaultQueryPlanPreferenceView(
        code=item.code,
        name=truncate(item.name, 80),
        limit=str(item.limit),
        category=truncate(item.category, 40),
        amount=format(item.amount, ".2f"),
        margin=format(item.margin, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_plan_preference_views(
    items: list[DefaultQueryPlanPreference],
) -> list[DefaultQueryPlanPreferenceView]:
    views: list[DefaultQueryPlanPreferenceView] = []
    for item in items:
        views.append(to_default_query_plan_preference_view(item))
    return views


def sum_default_query_plan_preference_view(view: DefaultQueryPlanPreferenceView) -> float:
    parsed_limit = int(view.limit)
    parsed_amount = float(view.amount)
    parsed_margin = float(view.margin)
    return float(parsed_limit) + parsed_amount + parsed_margin


@dataclass
class DefaultQueryPlanPreferenceReport:
    """Totals of default query plan preferences by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_query_plan_preference_report(
    title: str,
    items: list[DefaultQueryPlanPreference],
    clock: Clock,
) -> DefaultQueryPlanPreferenceReport:
    groups: dict[str, list[DefaultQueryPlanPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQueryPlanPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return DefaultQueryPlanPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_query_plan_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_default_query_plan_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-query-plan-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_default_query_plan_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_cache_entry_slots_for_preference(items: list[CacheEntrySlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_default_query_plan_preferences_from_slot(
    items: list[CacheEntrySlot],
) -> list[DefaultQueryPlanPreference]:
    out: list[DefaultQueryPlanPreference] = []
    for item in items:
        derived = new_default_query_plan_preference(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_default_query_plan_preference(item: DefaultQueryPlanPreference) -> str:
    return classify_cache_entry_score(item.effective_load())
