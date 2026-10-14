"""Seasonal consent manifests: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_baseline.consent_manifest import ConsentManifest
from acme_data.domains.governance.consent.consent_baseline.manual_consent_baseline import (
    manual_consent_baseline_bucket,
)
from acme_data.domains.governance.masking_rule.rule_allocation.fallback_masking_rule_allocation import (
    FallbackMaskingRuleAllocation,
)
from acme_data.domains.governance.masking_rule.rule_allocation.strict_masking_rule_plan import (
    classify_strict_masking_rule_plan,
)
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class SeasonalConsentManifestStatus(StrEnum):
    """Where a seasonal consent manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalConsentManifest:
    """One seasonal consent manifest, with what the planners need to act on it."""

    code: str
    label: str
    limit: int
    amount: float
    capacity: int
    feature_name: str
    budget: float
    status: SeasonalConsentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalConsentManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalConsentManifestStatus) -> bool:
        match self.status:
            case SeasonalConsentManifestStatus.PROPOSED:
                match next_:
                    case SeasonalConsentManifestStatus.REJECTED | SeasonalConsentManifestStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalConsentManifestStatus.APPROVED:
                match next_:
                    case SeasonalConsentManifestStatus.WITHDRAWN:
                        return True
                return False
            case SeasonalConsentManifestStatus.REJECTED:
                match next_:
                    case SeasonalConsentManifestStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalConsentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal consent manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_load(self) -> float:
        return round(self.amount + self.budget, 2)

    def copy(self) -> SeasonalConsentManifest:
        return SeasonalConsentManifest(
            code=self.code,
            label=self.label,
            limit=self.limit,
            amount=self.amount,
            capacity=self.capacity,
            feature_name=self.feature_name,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_seasonal_consent_manifest(code: str, label: str) -> SeasonalConsentManifest:
    """Starts a seasonal consent manifest in status proposed."""
    return SeasonalConsentManifest(
        code=code,
        label=label,
        limit=0,
        amount=0.0,
        capacity=0,
        feature_name="",
        budget=0.0,
        status=SeasonalConsentManifestStatus.PROPOSED,
    )


class SeasonalConsentManifestAdjuster(Protocol):
    """One step of the seasonal consent manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalConsentManifest, value: float) -> float: ...


@dataclass
class PercentSeasonalConsentManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalConsentManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelSeasonalConsentManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: SeasonalConsentManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredSeasonalConsentManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalConsentManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalConsentManifestEngine:
    """Runs the seasonal consent manifest steps in order and keeps a trace of each."""

    steps: list[SeasonalConsentManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalConsentManifest) -> float:
        current = item.weighted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalConsentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_consent_manifest_engine() -> SeasonalConsentManifestEngine:
    return SeasonalConsentManifestEngine(
        steps=[PercentSeasonalConsentManifestAdjuster(percent=-6.5), LabelSeasonalConsentManifestAdjuster(factors={"central": 1.05, "south": 1.27}), TieredSeasonalConsentManifestAdjuster(bounds=[3783.0, 6209.0, 7179.0, 7658.0], rates=[1.09, 0.92, 1.04, 0.9])],
        trace=[],
        floor=4.0,
        ceiling=56486.2,
    )


@dataclass
class SeasonalConsentManifestView:
    """How screens and exports show a seasonal consent manifest."""

    code: str
    label: str
    limit: str
    amount_text: str
    capacity: str
    feature_name: str
    budget_text: str
    status_label: str


def to_seasonal_consent_manifest_view(item: SeasonalConsentManifest) -> SeasonalConsentManifestView:
    return SeasonalConsentManifestView(
        code=item.code,
        label=item.label,
        limit=str(item.limit),
        amount_text=format(item.amount, ".2f"),
        capacity=str(item.capacity),
        feature_name=truncate(item.feature_name, 80),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_consent_manifest_views(items: list[SeasonalConsentManifest]) -> list[SeasonalConsentManifestView]:
    views: list[SeasonalConsentManifestView] = []
    for item in items:
        views.append(to_seasonal_consent_manifest_view(item))
    return views


def sum_seasonal_consent_manifest_view(view: SeasonalConsentManifestView) -> float:
    parsed_limit = int(view.limit)
    parsed_amount = float(view.amount_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_limit) + parsed_amount + float(parsed_capacity)


def normalize_seasonal_consent_manifest_code(code: str) -> str:
    """Puts a seasonal consent manifest code in its canonical SCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCM-"):
        return clean
    return f"SCM-{clean.replace(' ', '-')}"


def seasonal_consent_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.39
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_seasonal_consent_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-consent-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_fallback_masking_rule_allocations_for_manifest(
    items: list[FallbackMaskingRuleAllocation],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_seasonal_consent_manifests_from_allocation(
    items: list[FallbackMaskingRuleAllocation],
) -> list[SeasonalConsentManifest]:
    out: list[SeasonalConsentManifest] = []
    for item in items:
        derived = new_seasonal_consent_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def match_seasonal_consent_manifest(item: SeasonalConsentManifest) -> str:
    return classify_strict_masking_rule_plan(item.weighted_load())


def summarize_consent_manifests_for_manifest(items: list[ConsentManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_seasonal_consent_manifests_from_manifest(items: list[ConsentManifest]) -> list[SeasonalConsentManifest]:
    out: list[SeasonalConsentManifest] = []
    for item in items:
        derived = new_seasonal_consent_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_seasonal_consent_manifest(item: SeasonalConsentManifest) -> str:
    return manual_consent_baseline_bucket(item.weighted_load())
