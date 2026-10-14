"""Tiered analysis agreements: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.segment.experiment_quota import ExperimentQuota
from acme_data.domains.experimentation.experiment.segment.global_experiment_request import (
    classify_global_experiment_request,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredAnalysisAgreementStatus(StrEnum):
    """Where a tiered analysis agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredAnalysisAgreement:
    """One tiered analysis agreement, with what the planners need to act on it."""

    code: str
    name: str
    source: str
    region: str
    feature_name: str
    country: str
    ends_at: int
    window_days: int
    cost: float
    status: TieredAnalysisAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredAnalysisAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredAnalysisAgreementStatus) -> bool:
        match self.status:
            case TieredAnalysisAgreementStatus.OPEN:
                match next_:
                    case TieredAnalysisAgreementStatus.RESOLVED | TieredAnalysisAgreementStatus.ARCHIVED:
                        return True
                return False
            case TieredAnalysisAgreementStatus.IN_REVIEW:
                return next_ == TieredAnalysisAgreementStatus.RESOLVED or next_ == TieredAnalysisAgreementStatus.ARCHIVED
            case TieredAnalysisAgreementStatus.RESOLVED:
                match next_:
                    case TieredAnalysisAgreementStatus.REOPENED | TieredAnalysisAgreementStatus.ARCHIVED:
                        return True
                return False
            case TieredAnalysisAgreementStatus.REOPENED:
                match next_:
                    case TieredAnalysisAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredAnalysisAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered analysis agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered analysis agreement'} {self.code}"

    def weighted_value(self) -> float:
        return round(float(self.ends_at) - float(self.window_days), 2)

    def copy(self) -> TieredAnalysisAgreement:
        return TieredAnalysisAgreement(
            code=self.code,
            name=self.name,
            source=self.source,
            region=self.region,
            feature_name=self.feature_name,
            country=self.country,
            ends_at=self.ends_at,
            window_days=self.window_days,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_analysis_agreement(code: str, name: str) -> TieredAnalysisAgreement:
    """Starts a tiered analysis agreement in status open."""
    return TieredAnalysisAgreement(
        code=code,
        name=name,
        source="",
        region="",
        feature_name="",
        country="",
        ends_at=0,
        window_days=0,
        cost=0.0,
        status=TieredAnalysisAgreementStatus.OPEN,
    )


class TieredAnalysisAgreementRule(Protocol):
    """A rule a tiered analysis agreement must pass. Check returns its problems, or none."""

    def check(self, item: TieredAnalysisAgreement) -> list[str]: ...


@dataclass
class TieredAnalysisAgreementCodePrefixRule:
    prefix: str

    def check(self, item: TieredAnalysisAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredAnalysisAgreementSourceLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisAgreement) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisAgreementRegionLengthRule:
    max_length: int

    def check(self, item: TieredAnalysisAgreement) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredAnalysisAgreementRequiredRegionRule:
    message: str

    def check(self, item: TieredAnalysisAgreement) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredAnalysisAgreementCostRangeRule:
    min: float
    max: float

    def check(self, item: TieredAnalysisAgreement) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredAnalysisAgreementValidator:
    """Runs every rule of a tiered analysis agreement."""

    rules: list[TieredAnalysisAgreementRule]

    def validate(self, item: TieredAnalysisAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredAnalysisAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredAnalysisAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_analysis_agreement_validator() -> TieredAnalysisAgreementValidator:
    return TieredAnalysisAgreementValidator(
        rules=[TieredAnalysisAgreementCodePrefixRule(prefix="X"), TieredAnalysisAgreementSourceLengthRule(max_length=16), TieredAnalysisAgreementRegionLengthRule(max_length=255), TieredAnalysisAgreementRequiredRegionRule(message="tiered analysis agreement needs this field"), TieredAnalysisAgreementCostRangeRule(min=1.2, max=1352.0)],
    )


class TieredAnalysisAgreementAdjuster(Protocol):
    """One step of the tiered analysis agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float: ...


@dataclass
class PercentTieredAnalysisAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredAnalysisAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredAnalysisAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAnalysisAgreementCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class RoundingTieredAnalysisAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapTieredAnalysisAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredAnalysisAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredAnalysisAgreementEngine:
    """Runs the tiered analysis agreement steps in order and keeps a trace of each."""

    steps: list[TieredAnalysisAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredAnalysisAgreement) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredAnalysisAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_analysis_agreement_engine(flags: Registry) -> TieredAnalysisAgreementEngine:
    return TieredAnalysisAgreementEngine(
        steps=[PercentTieredAnalysisAgreementAdjuster(percent=-2.4), TieredTieredAnalysisAgreementAdjuster(bounds=[101.0, 8571.0], rates=[0.94, 0.98]), FlaggedTieredAnalysisAgreementAdjuster(flags=flags, flag="tiered-analysis-agreement-scheduled", percent=6.5), TieredAnalysisAgreementCostOffsetAdjuster(weight=1.05), RoundingTieredAnalysisAgreementAdjuster(step=5.0), CapTieredAnalysisAgreementAdjuster(cap=15201.0)],
        trace=[],
        floor=1.0,
        ceiling=65676.7,
    )


@dataclass
class TieredAnalysisAgreementView:
    """How screens and exports show a tiered analysis agreement."""

    code_text: str
    name: str
    source_text: str
    region: str
    feature_name: str
    country: str
    ends_at: str
    window_days: str
    cost: str
    status_label: str


def to_tiered_analysis_agreement_view(item: TieredAnalysisAgreement) -> TieredAnalysisAgreementView:
    return TieredAnalysisAgreementView(
        code_text=truncate(item.code, 80),
        name=item.name,
        source_text=item.source,
        region=item.region,
        feature_name=item.feature_name,
        country=item.country,
        ends_at=str(item.ends_at),
        window_days=str(item.window_days),
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_analysis_agreement_views(items: list[TieredAnalysisAgreement]) -> list[TieredAnalysisAgreementView]:
    views: list[TieredAnalysisAgreementView] = []
    for item in items:
        views.append(to_tiered_analysis_agreement_view(item))
    return views


def sum_tiered_analysis_agreement_view(view: TieredAnalysisAgreementView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_window_days = int(view.window_days)
    parsed_cost = float(view.cost)
    return float(parsed_ends_at) + float(parsed_window_days) + parsed_cost


@dataclass
class TieredAnalysisAgreementReport:
    """Totals of tiered analysis agreements by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_analysis_agreement_report(
    title: str,
    items: list[TieredAnalysisAgreement],
    clock: Clock,
) -> TieredAnalysisAgreementReport:
    groups: dict[str, list[TieredAnalysisAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TieredAnalysisAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return TieredAnalysisAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_tiered_analysis_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-analysis-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_analysis_agreement_code(code: str) -> str:
    """Puts a tiered analysis agreement code in its canonical TAA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TAA-"):
        return clean
    return f"TAA-{clean.replace(' ', '-')}"


def tiered_analysis_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def merge_tiered_analysis_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_experiment_quotas_for_agreement(items: list[ExperimentQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_tiered_analysis_agreements_from_quota(items: list[ExperimentQuota]) -> list[TieredAnalysisAgreement]:
    out: list[TieredAnalysisAgreement] = []
    for item in items:
        derived = new_tiered_analysis_agreement(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_tiered_analysis_agreement(item: TieredAnalysisAgreement) -> str:
    return classify_global_experiment_request(item.weighted_value())
