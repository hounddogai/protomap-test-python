"""Weighted feature view drafts: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.schedule.seasonal_evaluation_notice import (
    normalize_seasonal_evaluation_notice_code,
)
from acme_data.domains.mlops.evaluation.schedule.seasonal_evaluation_plan import SeasonalEvaluationPlan
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedFeatureViewDraftStatus(StrEnum):
    """Where a weighted feature view draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedFeatureViewDraft:
    """A weighted feature view draft as the feature view team keeps it."""

    code: str
    label: str
    retries: int
    partition: str
    watermark: int
    status: WeightedFeatureViewDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedFeatureViewDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedFeatureViewDraftStatus) -> bool:
        match self.status:
            case WeightedFeatureViewDraftStatus.CREATED:
                match next_:
                    case WeightedFeatureViewDraftStatus.PUBLISHED:
                        return True
                return False
            case WeightedFeatureViewDraftStatus.VALIDATED:
                match next_:
                    case WeightedFeatureViewDraftStatus.RETIRED:
                        return True
                return False
            case WeightedFeatureViewDraftStatus.PUBLISHED:
                return next_ == WeightedFeatureViewDraftStatus.RETIRED
        return False

    def move_to(self, next_: WeightedFeatureViewDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted feature view draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_total(self) -> float:
        return round(float(self.watermark) * float(self.retries), 2)

    def copy(self) -> WeightedFeatureViewDraft:
        return WeightedFeatureViewDraft(
            code=self.code,
            label=self.label,
            retries=self.retries,
            partition=self.partition,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_weighted_feature_view_draft(code: str, label: str) -> WeightedFeatureViewDraft:
    """Starts a weighted feature view draft in status created."""
    return WeightedFeatureViewDraft(
        code=code,
        label=label,
        retries=0,
        partition="",
        watermark=0,
        status=WeightedFeatureViewDraftStatus.CREATED,
    )


class WeightedFeatureViewDraftStep(Protocol):
    """One step of the weighted feature view draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedFeatureViewDraft, value: float) -> float: ...


@dataclass
class TieredWeightedFeatureViewDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedFeatureViewDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelWeightedFeatureViewDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WeightedFeatureViewDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedFeatureViewDraftRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: WeightedFeatureViewDraft, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class WeightedFeatureViewDraftEngine:
    """Runs the weighted feature view draft steps in order and keeps a trace of each."""

    steps: list[WeightedFeatureViewDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WeightedFeatureViewDraft) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WeightedFeatureViewDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_weighted_feature_view_draft_engine() -> WeightedFeatureViewDraftEngine:
    return WeightedFeatureViewDraftEngine(
        steps=[TieredWeightedFeatureViewDraftAdjuster(bounds=[2457.0, 3183.0, 7799.0, 9997.0], rates=[1.19, 0.92, 1.02, 1.07]), LabelWeightedFeatureViewDraftAdjuster(factors={"east": 0.71, "central": 1.4, "west": 1.39}), WeightedFeatureViewDraftRetriesOffsetAdjuster(weight=0.7)],
        trace=[],
        floor=1.9,
        ceiling=97641.4,
    )


@dataclass
class WeightedFeatureViewDraftView:
    """How screens and exports show a weighted feature view draft."""

    code: str
    label: str
    retries_text: str
    partition: str
    watermark_text: str
    status_label: str


def to_weighted_feature_view_draft_view(item: WeightedFeatureViewDraft) -> WeightedFeatureViewDraftView:
    return WeightedFeatureViewDraftView(
        code=item.code,
        label=truncate(item.label, 120),
        retries_text=str(item.retries),
        partition=item.partition,
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_feature_view_draft_views(
    items: list[WeightedFeatureViewDraft],
) -> list[WeightedFeatureViewDraftView]:
    views: list[WeightedFeatureViewDraftView] = []
    for item in items:
        views.append(to_weighted_feature_view_draft_view(item))
    return views


def sum_weighted_feature_view_draft_view(view: WeightedFeatureViewDraftView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_retries) + float(parsed_watermark)


def normalize_weighted_feature_view_draft_code(code: str) -> str:
    """Puts a weighted feature view draft code in its canonical WFVD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WFVD-"):
        return clean
    return f"WFVD-{clean.replace(' ', '-')}"


def probe_weighted_feature_view_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-feature-view-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_weighted_feature_view_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def weighted_feature_view_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.13
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_evaluation_plans_for_draft(items: list[SeasonalEvaluationPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_weighted_feature_view_drafts_from_plan(
    items: list[SeasonalEvaluationPlan],
) -> list[WeightedFeatureViewDraft]:
    out: list[WeightedFeatureViewDraft] = []
    for item in items:
        derived = new_weighted_feature_view_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_weighted_feature_view_draft(item: WeightedFeatureViewDraft) -> str:
    return normalize_seasonal_evaluation_notice_code(item.code)
