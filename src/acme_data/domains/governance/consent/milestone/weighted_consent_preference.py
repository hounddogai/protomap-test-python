"""Weighted consent preferences: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.slot.global_masking_rule_request import (
    GlobalMaskingRuleRequest,
    global_masking_rule_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedConsentPreferenceStatus(StrEnum):
    """Where a weighted consent preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedConsentPreference:
    """The record of a weighted consent preference and its current status."""

    code: str
    title: str
    cost: float
    notes: str
    channel: str
    amount: float
    updated_at: int
    floor_value: float
    feature_name: str
    rate: float
    dataset_id: str
    status: WeightedConsentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsentPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsentPreferenceStatus) -> bool:
        match self.status:
            case WeightedConsentPreferenceStatus.PLANNED:
                match next_:
                    case WeightedConsentPreferenceStatus.SCHEDULED:
                        return True
                return False
            case WeightedConsentPreferenceStatus.SCHEDULED:
                match next_:
                    case WeightedConsentPreferenceStatus.COMPLETED | WeightedConsentPreferenceStatus.CANCELLED:
                        return True
                return False
            case WeightedConsentPreferenceStatus.IN_PROGRESS:
                return next_ == WeightedConsentPreferenceStatus.COMPLETED
            case WeightedConsentPreferenceStatus.COMPLETED:
                return next_ == WeightedConsentPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedConsentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consent preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'weighted consent preference'} {self.code}"

    def net_value(self) -> float:
        return round(self.cost * float(self.updated_at), 2)

    def copy(self) -> WeightedConsentPreference:
        return WeightedConsentPreference(
            code=self.code,
            title=self.title,
            cost=self.cost,
            notes=self.notes,
            channel=self.channel,
            amount=self.amount,
            updated_at=self.updated_at,
            floor_value=self.floor_value,
            feature_name=self.feature_name,
            rate=self.rate,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_consent_preference(code: str, title: str) -> WeightedConsentPreference:
    """Starts a weighted consent preference in status planned."""
    return WeightedConsentPreference(
        code=code,
        title=title,
        cost=0.0,
        notes="",
        channel="",
        amount=0.0,
        updated_at=0,
        floor_value=0.0,
        feature_name="",
        rate=0.0,
        dataset_id="",
        status=WeightedConsentPreferenceStatus.PLANNED,
    )


class WeightedConsentPreferenceRule(Protocol):
    """A rule a weighted consent preference must pass. Check returns its problems, or none."""

    def check(self, item: WeightedConsentPreference) -> list[str]: ...


@dataclass
class WeightedConsentPreferenceAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedConsentPreference) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedConsentPreferenceChannelLengthRule:
    max_length: int

    def check(self, item: WeightedConsentPreference) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedConsentPreferenceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedConsentPreference) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class WeightedConsentPreferenceRequiredTitleRule:
    message: str

    def check(self, item: WeightedConsentPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedConsentPreferenceValidator:
    """Runs every rule of a weighted consent preference."""

    rules: list[WeightedConsentPreferenceRule]

    def validate(self, item: WeightedConsentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedConsentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedConsentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_consent_preference_validator() -> WeightedConsentPreferenceValidator:
    return WeightedConsentPreferenceValidator(
        rules=[WeightedConsentPreferenceAmountRangeRule(min=5.8, max=3163.5), WeightedConsentPreferenceChannelLengthRule(max_length=32), WeightedConsentPreferenceUpdatedAtRangeRule(min=80, max=120), WeightedConsentPreferenceRequiredTitleRule(message="weighted consent preference needs a value")],
    )


class WeightedConsentPreferenceStore(Protocol):
    """Keeps weighted consent preferences by code."""

    def find(self, code: str) -> WeightedConsentPreference | None: ...

    def save(self, item: WeightedConsentPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedConsentPreference]: ...


@dataclass
class MemoryWeightedConsentPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedConsentPreference]
    order: list[str]

    def find(self, code: str) -> WeightedConsentPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedConsentPreference) -> None:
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

    def list(self) -> list[WeightedConsentPreference]:
        out: list[WeightedConsentPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_consent_preference_store() -> WeightedConsentPreferenceStore:
    return MemoryWeightedConsentPreferenceStore(items={}, order=[])


@dataclass
class CachedWeightedConsentPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedConsentPreferenceStore
    entries: dict[str, WeightedConsentPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedConsentPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedConsentPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedConsentPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedConsentPreference]:
        return self.inner.list()


def new_cached_weighted_consent_preference_store(
    inner: MemoryWeightedConsentPreferenceStore,
    ttl: int,
    clock: Clock,
) -> WeightedConsentPreferenceStore:
    return CachedWeightedConsentPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedConsentPreferenceQuery:
    """Selects weighted consent preferences. Empty fields match all."""

    channel: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedConsentPreference) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedConsentPreference]) -> list[WeightedConsentPreference]:
        matched: list[WeightedConsentPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_consent_preferences(
    store: WeightedConsentPreferenceStore,
    query: WeightedConsentPreferenceQuery,
) -> list[WeightedConsentPreference]:
    return query.apply(store.list())


class WeightedConsentPreferenceStep(Protocol):
    """One step of the weighted consent preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsentPreference, value: float) -> float: ...


@dataclass
class MinimumWeightedConsentPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsentPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredWeightedConsentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedConsentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ChannelWeightedConsentPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: WeightedConsentPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedWeightedConsentPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedConsentPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentWeightedConsentPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: WeightedConsentPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class WeightedConsentPreferenceEngine:
    """Runs the weighted consent preference steps in order and keeps a trace of each."""

    steps: list[WeightedConsentPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedConsentPreference) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[WeightedConsentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_consent_preference_engine(flags: Registry) -> WeightedConsentPreferenceEngine:
    return WeightedConsentPreferenceEngine(
        steps=[MinimumWeightedConsentPreferenceAdjuster(minimum=33.6), TieredWeightedConsentPreferenceAdjuster(bounds=[1569.0, 5326.0, 6250.0, 7433.0], rates=[0.83, 0.9, 1.04, 1.11]), ChannelWeightedConsentPreferenceAdjuster(factors={"online": 1.36}), FlaggedWeightedConsentPreferenceAdjuster(flags=flags, flag="weighted-consent-preference-weighted", percent=6.7), PercentWeightedConsentPreferenceAdjuster(percent=-0.4)],
        trace=[],
        floor=1.0,
        ceiling=57305.7,
    )


@dataclass
class WeightedConsentPreferenceView:
    """How screens and exports show a weighted consent preference."""

    code_text: str
    title: str
    cost: str
    notes: str
    channel_text: str
    amount_text: str
    updated_at: str
    floor_value_text: str
    feature_name: str
    rate: str
    dataset_id: str
    status_label: str


def to_weighted_consent_preference_view(item: WeightedConsentPreference) -> WeightedConsentPreferenceView:
    return WeightedConsentPreferenceView(
        code_text=item.code,
        title=truncate(item.title, 64),
        cost=format(item.cost, ".2f"),
        notes=item.notes,
        channel_text=truncate(item.channel, 120),
        amount_text=format(item.amount, ".2f"),
        updated_at=str(item.updated_at),
        floor_value_text=format(item.floor_value, ".2f"),
        feature_name=item.feature_name,
        rate=format(item.rate, ".2f"),
        dataset_id=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_consent_preference_views(
    items: list[WeightedConsentPreference],
) -> list[WeightedConsentPreferenceView]:
    views: list[WeightedConsentPreferenceView] = []
    for item in items:
        views.append(to_weighted_consent_preference_view(item))
    return views


def sum_weighted_consent_preference_view(view: WeightedConsentPreferenceView) -> float:
    parsed_cost = float(view.cost)
    parsed_amount = float(view.amount_text)
    parsed_updated_at = int(view.updated_at)
    return parsed_cost + parsed_amount + float(parsed_updated_at)


@dataclass
class WeightedConsentPreferenceReport:
    """Totals of weighted consent preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_weighted_consent_preference_report(
    title: str,
    items: list[WeightedConsentPreference],
    clock: Clock,
) -> WeightedConsentPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConsentPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class WeightedConsentPreferenceCoordinator:
    """Moves weighted consent preferences through their life cycle and keeps a journal of what it did."""

    store: WeightedConsentPreferenceStore
    validator: WeightedConsentPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: WeightedConsentPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consent preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedConsentPreferenceStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consent preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedConsentPreferenceStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted consent preference {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_weighted_consent_preference_coordinator(
    store: WeightedConsentPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> WeightedConsentPreferenceCoordinator:
    return WeightedConsentPreferenceCoordinator(
        store=store,
        validator=default_weighted_consent_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_consent_preference_engine(flags),
    )


def merge_weighted_consent_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_consent_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93191.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93191.0:
            break
        spent += amount
        accepted += 1
    return accepted


def weighted_consent_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_global_masking_rule_requests_for_preference(
    items: list[GlobalMaskingRuleRequest],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_weighted_consent_preferences_from_request(
    items: list[GlobalMaskingRuleRequest],
) -> list[WeightedConsentPreference]:
    out: list[WeightedConsentPreference] = []
    for item in items:
        derived = new_weighted_consent_preference(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_weighted_consent_preference(item: WeightedConsentPreference) -> float:
    return global_masking_rule_request_weight(1, True)
