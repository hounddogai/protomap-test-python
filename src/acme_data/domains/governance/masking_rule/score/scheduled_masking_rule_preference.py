"""Scheduled masking rule preferences: the record, its validation rules, stores, calculation, views, reports, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledMaskingRulePreferenceStatus(StrEnum):
    """Where a scheduled masking rule preference is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ScheduledMaskingRulePreference:
    """A scheduled masking rule preference. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    owner_team: str
    discount: float
    budget: float
    updated_at: int
    amount: float
    visible: bool
    status: ScheduledMaskingRulePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledMaskingRulePreferenceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledMaskingRulePreferenceStatus) -> bool:
        match self.status:
            case ScheduledMaskingRulePreferenceStatus.REQUESTED:
                return next_ == ScheduledMaskingRulePreferenceStatus.GRANTED
            case ScheduledMaskingRulePreferenceStatus.GRANTED:
                return next_ == ScheduledMaskingRulePreferenceStatus.EXPIRED
            case ScheduledMaskingRulePreferenceStatus.REVOKED:
                return next_ == ScheduledMaskingRulePreferenceStatus.EXPIRED
        return False

    def move_to(self, next_: ScheduledMaskingRulePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled masking rule preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'scheduled masking rule preference'} {self.code}"

    def projected_value(self) -> float:
        return round(float(self.updated_at) + self.budget, 2)

    def copy(self) -> ScheduledMaskingRulePreference:
        return ScheduledMaskingRulePreference(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            owner_team=self.owner_team,
            discount=self.discount,
            budget=self.budget,
            updated_at=self.updated_at,
            amount=self.amount,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_scheduled_masking_rule_preference(code: str, title: str) -> ScheduledMaskingRulePreference:
    """Starts a scheduled masking rule preference in status requested."""
    return ScheduledMaskingRulePreference(
        code=code,
        title=title,
        model_id="",
        owner_team="",
        discount=0.0,
        budget=0.0,
        updated_at=0,
        amount=0.0,
        visible=False,
        status=ScheduledMaskingRulePreferenceStatus.REQUESTED,
    )


class ScheduledMaskingRulePreferenceRule(Protocol):
    """A rule a scheduled masking rule preference must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledMaskingRulePreference) -> list[str]: ...


@dataclass
class ScheduledMaskingRulePreferenceRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledMaskingRulePreference) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledMaskingRulePreferenceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledMaskingRulePreference) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledMaskingRulePreferenceOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ScheduledMaskingRulePreference) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledMaskingRulePreferenceVisibleGuardRule:
    limit: float

    def check(self, item: ScheduledMaskingRulePreference) -> list[str]:
        if item.visible and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduledMaskingRulePreferenceValidator:
    """Runs every rule of a scheduled masking rule preference."""

    rules: list[ScheduledMaskingRulePreferenceRule]

    def validate(self, item: ScheduledMaskingRulePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledMaskingRulePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledMaskingRulePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_masking_rule_preference_validator() -> ScheduledMaskingRulePreferenceValidator:
    return ScheduledMaskingRulePreferenceValidator(
        rules=[ScheduledMaskingRulePreferenceRequiredModelIdRule(message="scheduled masking rule preference needs this field"), ScheduledMaskingRulePreferenceUpdatedAtRangeRule(min=120, max=255), ScheduledMaskingRulePreferenceOwnerTeamLengthRule(max_length=3600), ScheduledMaskingRulePreferenceVisibleGuardRule(limit=5.8)],
    )


class ScheduledMaskingRulePreferenceStore(Protocol):
    """Keeps scheduled masking rule preferences by code."""

    def find(self, code: str) -> ScheduledMaskingRulePreference | None: ...

    def save(self, item: ScheduledMaskingRulePreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledMaskingRulePreference]: ...


@dataclass
class MemoryScheduledMaskingRulePreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledMaskingRulePreference]
    order: list[str]

    def find(self, code: str) -> ScheduledMaskingRulePreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledMaskingRulePreference) -> None:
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

    def list(self) -> list[ScheduledMaskingRulePreference]:
        out: list[ScheduledMaskingRulePreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_masking_rule_preference_store() -> ScheduledMaskingRulePreferenceStore:
    return MemoryScheduledMaskingRulePreferenceStore(items={}, order=[])


@dataclass
class CachedScheduledMaskingRulePreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledMaskingRulePreferenceStore
    entries: dict[str, ScheduledMaskingRulePreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledMaskingRulePreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledMaskingRulePreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledMaskingRulePreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledMaskingRulePreference]:
        return self.inner.list()


def new_cached_scheduled_masking_rule_preference_store(
    inner: MemoryScheduledMaskingRulePreferenceStore,
    ttl: int,
    clock: Clock,
) -> ScheduledMaskingRulePreferenceStore:
    return CachedScheduledMaskingRulePreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledMaskingRulePreferenceQuery:
    """Selects scheduled masking rule preferences. Empty fields match all."""

    owner_team: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledMaskingRulePreference) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledMaskingRulePreference]) -> list[ScheduledMaskingRulePreference]:
        matched: list[ScheduledMaskingRulePreference] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_masking_rule_preferences(
    store: ScheduledMaskingRulePreferenceStore,
    query: ScheduledMaskingRulePreferenceQuery,
) -> list[ScheduledMaskingRulePreference]:
    return query.apply(store.list())


class ScheduledMaskingRulePreferenceAdjuster(Protocol):
    """One step of the scheduled masking rule preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float: ...


@dataclass
class TieredScheduledMaskingRulePreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingScheduledMaskingRulePreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamScheduledMaskingRulePreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumScheduledMaskingRulePreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentScheduledMaskingRulePreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ScheduledMaskingRulePreferenceBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: ScheduledMaskingRulePreference, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class ScheduledMaskingRulePreferenceEngine:
    """Runs the scheduled masking rule preference steps in order and keeps a trace of each."""

    steps: list[ScheduledMaskingRulePreferenceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledMaskingRulePreference) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledMaskingRulePreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_masking_rule_preference_engine() -> ScheduledMaskingRulePreferenceEngine:
    return ScheduledMaskingRulePreferenceEngine(
        steps=[TieredScheduledMaskingRulePreferenceAdjuster(bounds=[5667.0, 8255.0], rates=[1.13, 0.93]), RoundingScheduledMaskingRulePreferenceAdjuster(step=0.25), OwnerTeamScheduledMaskingRulePreferenceAdjuster(factors={"north": 0.89}), MinimumScheduledMaskingRulePreferenceAdjuster(minimum=4.9), PercentScheduledMaskingRulePreferenceAdjuster(percent=-11.5), ScheduledMaskingRulePreferenceBudgetOffsetAdjuster(weight=0.45)],
        trace=[],
        floor=1.1,
        ceiling=80123.9,
    )


@dataclass
class ScheduledMaskingRulePreferenceView:
    """How screens and exports show a scheduled masking rule preference."""

    code: str
    title: str
    model_id_text: str
    owner_team_text: str
    discount_text: str
    budget: str
    updated_at_text: str
    amount: str
    visible_text: str
    status_label: str


def to_scheduled_masking_rule_preference_view(
    item: ScheduledMaskingRulePreference,
) -> ScheduledMaskingRulePreferenceView:
    return ScheduledMaskingRulePreferenceView(
        code=item.code,
        title=item.title,
        model_id_text=item.model_id,
        owner_team_text=truncate(item.owner_team, 64),
        discount_text=format(item.discount, ".2f"),
        budget=format(item.budget, ".2f"),
        updated_at_text=str(item.updated_at),
        amount=format(item.amount, ".2f"),
        visible_text=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_masking_rule_preference_views(
    items: list[ScheduledMaskingRulePreference],
) -> list[ScheduledMaskingRulePreferenceView]:
    views: list[ScheduledMaskingRulePreferenceView] = []
    for item in items:
        views.append(to_scheduled_masking_rule_preference_view(item))
    return views


def sum_scheduled_masking_rule_preference_view(view: ScheduledMaskingRulePreferenceView) -> float:
    parsed_discount = float(view.discount_text)
    parsed_budget = float(view.budget)
    parsed_updated_at = int(view.updated_at_text)
    return parsed_discount + parsed_budget + float(parsed_updated_at)


@dataclass
class ScheduledMaskingRulePreferenceReport:
    """Totals of scheduled masking rule preferences by owner team."""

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


def build_scheduled_masking_rule_preference_report(
    title: str,
    items: list[ScheduledMaskingRulePreference],
    clock: Clock,
) -> ScheduledMaskingRulePreferenceReport:
    groups: dict[str, list[ScheduledMaskingRulePreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledMaskingRulePreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ScheduledMaskingRulePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_masking_rule_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_scheduled_masking_rule_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
