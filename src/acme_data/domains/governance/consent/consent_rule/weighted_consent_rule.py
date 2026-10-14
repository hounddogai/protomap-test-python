"""Weighted consent rules: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_entry.capped_consent_group import (
    normalize_capped_consent_group_code,
)
from acme_data.domains.governance.consent.consent_entry.manual_consent_threshold import ManualConsentThreshold
from acme_data.domains.governance.masking_rule.rule_entry.default_masking_rule_forecast import (
    default_masking_rule_forecast_weight,
)
from acme_data.domains.governance.masking_rule.rule_entry.rolling_masking_rule_override import (
    RollingMaskingRuleOverride,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedConsentRuleStatus(StrEnum):
    """Where a weighted consent rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedConsentRule:
    """The record of a weighted consent rule and its current status."""

    code: str
    label: str
    maximum: float
    dataset_id: str
    country: str
    column: str
    segment: str
    revision: int
    discount: float
    status: WeightedConsentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedConsentRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedConsentRuleStatus) -> bool:
        match self.status:
            case WeightedConsentRuleStatus.PLANNED:
                match next_:
                    case WeightedConsentRuleStatus.SCHEDULED | WeightedConsentRuleStatus.CANCELLED:
                        return True
                return False
            case WeightedConsentRuleStatus.SCHEDULED:
                return next_ == WeightedConsentRuleStatus.IN_PROGRESS or next_ == WeightedConsentRuleStatus.CANCELLED
            case WeightedConsentRuleStatus.IN_PROGRESS:
                match next_:
                    case WeightedConsentRuleStatus.COMPLETED:
                        return True
                return False
            case WeightedConsentRuleStatus.COMPLETED:
                match next_:
                    case WeightedConsentRuleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedConsentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted consent rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_exposure(self) -> float:
        return round(float(self.revision) * self.maximum, 2)

    def copy(self) -> WeightedConsentRule:
        return WeightedConsentRule(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            dataset_id=self.dataset_id,
            country=self.country,
            column=self.column,
            segment=self.segment,
            revision=self.revision,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_consent_rule(code: str, label: str) -> WeightedConsentRule:
    """Starts a weighted consent rule in status planned."""
    return WeightedConsentRule(
        code=code,
        label=label,
        maximum=0.0,
        dataset_id="",
        country="",
        column="",
        segment="",
        revision=0,
        discount=0.0,
        status=WeightedConsentRuleStatus.PLANNED,
    )


class WeightedConsentRuleFactor(Protocol):
    """One step of the weighted consent rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedConsentRule, value: float) -> float: ...


@dataclass
class CapWeightedConsentRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedConsentRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredWeightedConsentRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedConsentRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumWeightedConsentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedConsentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryWeightedConsentRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: WeightedConsentRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedConsentRuleEngine:
    """Runs the weighted consent rule steps in order and keeps a trace of each."""

    steps: list[WeightedConsentRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedConsentRule) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[WeightedConsentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_consent_rule_engine() -> WeightedConsentRuleEngine:
    return WeightedConsentRuleEngine(
        steps=[CapWeightedConsentRuleAdjuster(cap=13050.0), TieredWeightedConsentRuleAdjuster(bounds=[3091.0, 4996.0, 6494.0, 7381.0], rates=[1.07, 1.17, 0.89, 1.0]), MinimumWeightedConsentRuleAdjuster(minimum=0.6), CountryWeightedConsentRuleAdjuster(factors={"east": 0.72, "west": 0.89, "online": 1.35})],
        trace=[],
        floor=4.2,
        ceiling=69202.1,
    )


@dataclass
class WeightedConsentRuleReport:
    """Totals of weighted consent rules by country."""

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


def build_weighted_consent_rule_report(
    title: str,
    items: list[WeightedConsentRule],
    clock: Clock,
) -> WeightedConsentRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return WeightedConsentRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_consent_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_weighted_consent_rule(score: float) -> str:
    """Names the band a weighted consent rule score falls in."""
    if score < 19.9:
        return "minimal"
    if score < 51.3:
        return "watch"
    if score < 64.1:
        return "ok"
    if score < 65.5:
        return "high"
    return "low"


def weighted_consent_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.35
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def weighted_consent_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def summarize_rolling_masking_rule_overrides_for_rule(items: list[RollingMaskingRuleOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_consent_rules_from_override(
    items: list[RollingMaskingRuleOverride],
) -> list[WeightedConsentRule]:
    out: list[WeightedConsentRule] = []
    for item in items:
        derived = new_weighted_consent_rule(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_weighted_consent_rule(item: WeightedConsentRule) -> float:
    return default_masking_rule_forecast_weight(2, True)


def summarize_manual_consent_thresholds_for_rule(items: list[ManualConsentThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_weighted_consent_rules_from_threshold(items: list[ManualConsentThreshold]) -> list[WeightedConsentRule]:
    out: list[WeightedConsentRule] = []
    for item in items:
        derived = new_weighted_consent_rule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def reconcile_weighted_consent_rule(item: WeightedConsentRule) -> str:
    return normalize_capped_consent_group_code(item.code)
