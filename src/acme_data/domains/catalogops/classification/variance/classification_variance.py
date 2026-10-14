"""Classification variances: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.batched_classification_profile import (
    normalize_batched_classification_profile_code,
)
from acme_data.domains.catalogops.classification.weighted_classification_checkpoint.fallback_classification_checkpoint import (
    FallbackClassificationCheckpoint,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ClassificationVarianceStatus(StrEnum):
    """Where a classification variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ClassificationVariance:
    """One classification variance, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    contact_email: str
    grace_days: int
    discount: float
    status: ClassificationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationVarianceStatus) -> bool:
        match self.status:
            case ClassificationVarianceStatus.CREATED:
                return next_ == ClassificationVarianceStatus.PUBLISHED or next_ == ClassificationVarianceStatus.RETIRED
            case ClassificationVarianceStatus.VALIDATED:
                return next_ == ClassificationVarianceStatus.RETIRED
            case ClassificationVarianceStatus.PUBLISHED:
                return next_ == ClassificationVarianceStatus.RETIRED
        return False

    def move_to(self, next_: ClassificationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'classification variance'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.grace_days) + self.cost, 2)

    def copy(self) -> ClassificationVariance:
        return ClassificationVariance(
            code=self.code,
            title=self.title,
            cost=self.cost,
            contact_email=self.contact_email,
            grace_days=self.grace_days,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_classification_variance(code: str, title: str) -> ClassificationVariance:
    """Starts a classification variance in status created."""
    return ClassificationVariance(
        code=code,
        title=title,
        cost=0.0,
        contact_email="",
        grace_days=0,
        discount=0.0,
        status=ClassificationVarianceStatus.CREATED,
    )


class ClassificationVarianceFactor(Protocol):
    """One step of the classification variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationVariance, value: float) -> float: ...


@dataclass
class TieredClassificationVarianceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationVariance, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentClassificationVarianceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationVariance, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleClassificationVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ClassificationVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ClassificationVarianceEngine:
    """Runs the classification variance steps in order and keeps a trace of each."""

    steps: list[ClassificationVarianceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ClassificationVariance) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_classification_variance_engine() -> ClassificationVarianceEngine:
    return ClassificationVarianceEngine(
        steps=[TieredClassificationVarianceAdjuster(bounds=[2864.0, 5509.0], rates=[1.14, 0.96]), PercentClassificationVarianceAdjuster(percent=-11.4), TitleClassificationVarianceAdjuster(factors={"online": 0.95})],
        trace=[],
        floor=4.3,
        ceiling=60572.4,
    )


@dataclass
class ClassificationVarianceView:
    """How screens and exports show a classification variance."""

    code: str
    title: str
    cost: str
    contact_email: str
    grace_days: str
    discount: str
    status_label: str


def to_classification_variance_view(item: ClassificationVariance) -> ClassificationVarianceView:
    return ClassificationVarianceView(
        code=truncate(item.code, 40),
        title=item.title,
        cost=format(item.cost, ".2f"),
        contact_email=item.contact_email,
        grace_days=str(item.grace_days),
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_classification_variance_views(items: list[ClassificationVariance]) -> list[ClassificationVarianceView]:
    views: list[ClassificationVarianceView] = []
    for item in items:
        views.append(to_classification_variance_view(item))
    return views


def sum_classification_variance_view(view: ClassificationVarianceView) -> float:
    parsed_cost = float(view.cost)
    parsed_grace_days = int(view.grace_days)
    parsed_discount = float(view.discount)
    return parsed_cost + float(parsed_grace_days) + parsed_discount


def probe_classification_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("classification-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_classification_variance(score: float) -> str:
    """Names the band a classification variance score falls in."""
    if score < 12.9:
        return "medium"
    if score < 39.0:
        return "low"
    if score < 42.2:
        return "elevated"
    return "high"


def merge_classification_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_classification_variance_code(code: str) -> str:
    """Puts a classification variance code in its canonical CV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CV-"):
        return clean
    return f"CV-{clean.replace(' ', '-')}"


def summarize_fallback_classification_checkpoints_for_variance(
    items: list[FallbackClassificationCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_classification_variances_from_checkpoint(
    items: list[FallbackClassificationCheckpoint],
) -> list[ClassificationVariance]:
    out: list[ClassificationVariance] = []
    for item in items:
        derived = new_classification_variance(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_classification_variance(item: ClassificationVariance) -> str:
    return normalize_batched_classification_profile_code(item.code)
