"""Weighted glossary term bundles: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.policy_mapping.fallback_tag_policy_mapping import (
    FallbackTagPolicyMapping,
    fallback_tag_policy_mapping_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedGlossaryTermBundleStatus(StrEnum):
    """Where a weighted glossary term bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedGlossaryTermBundle:
    """One weighted glossary term bundle, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    margin: float
    retries: int
    partition: str
    source: str
    ceiling: float
    unit: str
    feature_name: str
    status: WeightedGlossaryTermBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedGlossaryTermBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedGlossaryTermBundleStatus) -> bool:
        match self.status:
            case WeightedGlossaryTermBundleStatus.PLANNED:
                match next_:
                    case WeightedGlossaryTermBundleStatus.SCHEDULED:
                        return True
                return False
            case WeightedGlossaryTermBundleStatus.SCHEDULED:
                return next_ == WeightedGlossaryTermBundleStatus.IN_PROGRESS or next_ == WeightedGlossaryTermBundleStatus.CANCELLED
            case WeightedGlossaryTermBundleStatus.IN_PROGRESS:
                match next_:
                    case WeightedGlossaryTermBundleStatus.COMPLETED:
                        return True
                return False
            case WeightedGlossaryTermBundleStatus.COMPLETED:
                return next_ == WeightedGlossaryTermBundleStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedGlossaryTermBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted glossary term bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_total(self) -> float:
        return round(self.ceiling - float(self.retries), 2)

    def copy(self) -> WeightedGlossaryTermBundle:
        return WeightedGlossaryTermBundle(
            code=self.code,
            name=self.name,
            locale=self.locale,
            margin=self.margin,
            retries=self.retries,
            partition=self.partition,
            source=self.source,
            ceiling=self.ceiling,
            unit=self.unit,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_weighted_glossary_term_bundle(code: str, name: str) -> WeightedGlossaryTermBundle:
    """Starts a weighted glossary term bundle in status planned."""
    return WeightedGlossaryTermBundle(
        code=code,
        name=name,
        locale="",
        margin=0.0,
        retries=0,
        partition="",
        source="",
        ceiling=0.0,
        unit="",
        feature_name="",
        status=WeightedGlossaryTermBundleStatus.PLANNED,
    )


class WeightedGlossaryTermBundleRule(Protocol):
    """A rule a weighted glossary term bundle must pass. Check returns its problems, or none."""

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]: ...


@dataclass
class WeightedGlossaryTermBundleMarginRangeRule:
    min: float
    max: float

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGlossaryTermBundleCodePrefixRule:
    prefix: str

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedGlossaryTermBundleRequiredPartitionRule:
    message: str

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermBundleRetriesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedGlossaryTermBundleRequiredLocaleRule:
    message: str

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedGlossaryTermBundleAllowedUnitRule:
    allowed: list[str]

    def check(self, item: WeightedGlossaryTermBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is unknown"]
        return []


@dataclass
class WeightedGlossaryTermBundleValidator:
    """Runs every rule of a weighted glossary term bundle."""

    rules: list[WeightedGlossaryTermBundleRule]

    def validate(self, item: WeightedGlossaryTermBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedGlossaryTermBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedGlossaryTermBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_glossary_term_bundle_validator() -> WeightedGlossaryTermBundleValidator:
    return WeightedGlossaryTermBundleValidator(
        rules=[WeightedGlossaryTermBundleMarginRangeRule(min=6.5, max=2484.0), WeightedGlossaryTermBundleCodePrefixRule(prefix="X"), WeightedGlossaryTermBundleRequiredPartitionRule(message="weighted glossary term bundle needs a value"), WeightedGlossaryTermBundleRetriesRangeRule(min=16, max=255), WeightedGlossaryTermBundleRequiredLocaleRule(message="weighted glossary term bundle needs an entry"), WeightedGlossaryTermBundleAllowedUnitRule(allowed=["batched", "legacy", "regional"])],
    )


class WeightedGlossaryTermBundleAdjuster(Protocol):
    """One step of the weighted glossary term bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedGlossaryTermBundle, value: float) -> float: ...


@dataclass
class LocaleWeightedGlossaryTermBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: WeightedGlossaryTermBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumWeightedGlossaryTermBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedGlossaryTermBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WeightedGlossaryTermBundleRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: WeightedGlossaryTermBundle, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RoundingWeightedGlossaryTermBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedGlossaryTermBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WeightedGlossaryTermBundleEngine:
    """Runs the weighted glossary term bundle steps in order and keeps a trace of each."""

    steps: list[WeightedGlossaryTermBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedGlossaryTermBundle) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[WeightedGlossaryTermBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_glossary_term_bundle_engine() -> WeightedGlossaryTermBundleEngine:
    return WeightedGlossaryTermBundleEngine(
        steps=[LocaleWeightedGlossaryTermBundleAdjuster(factors={"central": 0.92, "west": 0.87}), MinimumWeightedGlossaryTermBundleAdjuster(minimum=26.7), WeightedGlossaryTermBundleRetriesOffsetAdjuster(weight=1.62), RoundingWeightedGlossaryTermBundleAdjuster(step=0.05)],
        trace=[],
        floor=3.4,
        ceiling=74895.6,
    )


@dataclass
class WeightedGlossaryTermBundleView:
    """How screens and exports show a weighted glossary term bundle."""

    code: str
    name: str
    locale: str
    margin: str
    retries_text: str
    partition: str
    source: str
    ceiling: str
    unit: str
    feature_name: str
    status_label: str


def to_weighted_glossary_term_bundle_view(item: WeightedGlossaryTermBundle) -> WeightedGlossaryTermBundleView:
    return WeightedGlossaryTermBundleView(
        code=item.code,
        name=truncate(item.name, 80),
        locale=item.locale,
        margin=format(item.margin, ".2f"),
        retries_text=str(item.retries),
        partition=item.partition,
        source=item.source,
        ceiling=format(item.ceiling, ".2f"),
        unit=truncate(item.unit, 120),
        feature_name=truncate(item.feature_name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_glossary_term_bundle_views(
    items: list[WeightedGlossaryTermBundle],
) -> list[WeightedGlossaryTermBundleView]:
    views: list[WeightedGlossaryTermBundleView] = []
    for item in items:
        views.append(to_weighted_glossary_term_bundle_view(item))
    return views


def sum_weighted_glossary_term_bundle_view(view: WeightedGlossaryTermBundleView) -> float:
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_margin + float(parsed_retries) + parsed_ceiling


@dataclass
class WeightedGlossaryTermBundleReport:
    """Totals of weighted glossary term bundles by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_weighted_glossary_term_bundle_report(
    title: str,
    items: list[WeightedGlossaryTermBundle],
    clock: Clock,
) -> WeightedGlossaryTermBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return WeightedGlossaryTermBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def weighted_glossary_term_bundle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26968.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26968.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_weighted_glossary_term_bundle(score: float) -> str:
    """Names the band a weighted glossary term bundle score falls in."""
    if score < 8.9:
        return "low"
    if score < 16.2:
        return "minimal"
    if score < 35.1:
        return "ok"
    if score < 97.8:
        return "elevated"
    return "watch"


def probe_weighted_glossary_term_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-glossary-term-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_tag_policy_mappings_for_bundle(items: list[FallbackTagPolicyMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_weighted_glossary_term_bundles_from_mapping(
    items: list[FallbackTagPolicyMapping],
) -> list[WeightedGlossaryTermBundle]:
    out: list[WeightedGlossaryTermBundle] = []
    for item in items:
        derived = new_weighted_glossary_term_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_weighted_glossary_term_bundle(item: WeightedGlossaryTermBundle) -> str:
    return fallback_tag_policy_mapping_bucket(item.projected_total())
