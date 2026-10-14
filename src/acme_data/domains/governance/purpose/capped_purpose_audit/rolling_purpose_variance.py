"""Rolling purpose variances: the record, its calculation, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.schedule.primary_consent_segment import PrimaryConsentSegment
from acme_data.domains.governance.consent.schedule.strict_consent_preference import (
    normalize_strict_consent_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingPurposeVarianceStatus(StrEnum):
    """Where a rolling purpose variance is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingPurposeVariance:
    """A rolling purpose variance as the purpose team keeps it."""

    code: str
    label: str
    timezone: str
    active: bool
    region: str
    source: str
    segment: str
    quantity: int
    status: RollingPurposeVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingPurposeVarianceStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingPurposeVarianceStatus) -> bool:
        match self.status:
            case RollingPurposeVarianceStatus.REQUESTED:
                return next_ == RollingPurposeVarianceStatus.GRANTED or next_ == RollingPurposeVarianceStatus.EXPIRED
            case RollingPurposeVarianceStatus.GRANTED:
                match next_:
                    case RollingPurposeVarianceStatus.REVOKED | RollingPurposeVarianceStatus.EXPIRED:
                        return True
                return False
            case RollingPurposeVarianceStatus.REVOKED:
                match next_:
                    case RollingPurposeVarianceStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingPurposeVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling purpose variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling purpose variance'} {self.code}"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> RollingPurposeVariance:
        return RollingPurposeVariance(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            active=self.active,
            region=self.region,
            source=self.source,
            segment=self.segment,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_purpose_variance(code: str, label: str) -> RollingPurposeVariance:
    """Starts a rolling purpose variance in status requested."""
    return RollingPurposeVariance(
        code=code,
        label=label,
        timezone="",
        active=False,
        region="",
        source="",
        segment="",
        quantity=0,
        status=RollingPurposeVarianceStatus.REQUESTED,
    )


class RollingPurposeVarianceAdjuster(Protocol):
    """One step of the rolling purpose variance calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingPurposeVariance, value: float) -> float: ...


@dataclass
class RegionRollingPurposeVarianceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RollingPurposeVariance, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingPurposeVarianceQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: RollingPurposeVariance, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingRollingPurposeVarianceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingPurposeVariance, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingPurposeVarianceEngine:
    """Runs the rolling purpose variance steps in order and keeps a trace of each."""

    steps: list[RollingPurposeVarianceAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RollingPurposeVariance) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingPurposeVariance]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_rolling_purpose_variance_engine() -> RollingPurposeVarianceEngine:
    return RollingPurposeVarianceEngine(
        steps=[RegionRollingPurposeVarianceAdjuster(factors={"west": 0.89, "retail": 1.1, "north": 0.77}), RollingPurposeVarianceQuantityOffsetAdjuster(weight=1.09), RoundingRollingPurposeVarianceAdjuster(step=5.0)],
        trace=[],
        floor=3.3,
        ceiling=30886.6,
    )


@dataclass
class RollingPurposeVarianceView:
    """How screens and exports show a rolling purpose variance."""

    code_text: str
    label: str
    timezone: str
    active: str
    region: str
    source: str
    segment: str
    quantity: str
    status_label: str


def to_rolling_purpose_variance_view(item: RollingPurposeVariance) -> RollingPurposeVarianceView:
    return RollingPurposeVarianceView(
        code_text=item.code,
        label=item.label,
        timezone=item.timezone,
        active=f"{item.active}",
        region=item.region,
        source=truncate(item.source, 80),
        segment=item.segment,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_purpose_variance_views(items: list[RollingPurposeVariance]) -> list[RollingPurposeVarianceView]:
    views: list[RollingPurposeVarianceView] = []
    for item in items:
        views.append(to_rolling_purpose_variance_view(item))
    return views


def sum_rolling_purpose_variance_view(view: RollingPurposeVarianceView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


@dataclass
class RollingPurposeVarianceReport:
    """Totals of rolling purpose variances by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rolling_purpose_variance_report(
    title: str,
    items: list[RollingPurposeVariance],
    clock: Clock,
) -> RollingPurposeVarianceReport:
    groups: dict[str, list[RollingPurposeVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingPurposeVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return RollingPurposeVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_purpose_variance(score: float) -> str:
    """Names the band a rolling purpose variance score falls in."""
    if score < 43.1:
        return "watch"
    if score < 75.8:
        return "medium"
    return "low"


def normalize_rolling_purpose_variance_code(code: str) -> str:
    """Puts a rolling purpose variance code in its canonical RPV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RPV-"):
        return clean
    return f"RPV-{clean.replace(' ', '-')}"


def probe_rolling_purpose_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-purpose-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_purpose_variance_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16898.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16898.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_consent_segments_for_variance(items: list[PrimaryConsentSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_rolling_purpose_variances_from_segment(
    items: list[PrimaryConsentSegment],
) -> list[RollingPurposeVariance]:
    out: list[RollingPurposeVariance] = []
    for item in items:
        derived = new_rolling_purpose_variance(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_rolling_purpose_variance(item: RollingPurposeVariance) -> str:
    return normalize_strict_consent_preference_code(item.code)
