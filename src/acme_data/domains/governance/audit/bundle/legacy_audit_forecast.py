"""Legacy audit forecasts: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.consent_baseline.consent_manifest import ConsentManifest
from acme_data.domains.governance.consent.consent_baseline.manual_consent_baseline import (
    manual_consent_baseline_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyAuditForecastStatus(StrEnum):
    """Where a legacy audit forecast is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyAuditForecast:
    """A legacy audit forecast as the audit team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    segment: str
    maximum: float
    batch_size: int
    margin: float
    notes: str
    status: LegacyAuditForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyAuditForecastStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyAuditForecastStatus) -> bool:
        match self.status:
            case LegacyAuditForecastStatus.CREATED:
                return next_ == LegacyAuditForecastStatus.PUBLISHED
            case LegacyAuditForecastStatus.VALIDATED:
                return next_ == LegacyAuditForecastStatus.PUBLISHED or next_ == LegacyAuditForecastStatus.RETIRED
            case LegacyAuditForecastStatus.PUBLISHED:
                match next_:
                    case LegacyAuditForecastStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyAuditForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy audit forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy audit forecast'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.maximum - self.margin, 2)

    def copy(self) -> LegacyAuditForecast:
        return LegacyAuditForecast(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            maximum=self.maximum,
            batch_size=self.batch_size,
            margin=self.margin,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_legacy_audit_forecast(code: str, title: str) -> LegacyAuditForecast:
    """Starts a legacy audit forecast in status created."""
    return LegacyAuditForecast(
        code=code,
        title=title,
        bytes_scanned=0,
        segment="",
        maximum=0.0,
        batch_size=0,
        margin=0.0,
        notes="",
        status=LegacyAuditForecastStatus.CREATED,
    )


class LegacyAuditForecastStep(Protocol):
    """One step of the legacy audit forecast calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyAuditForecast, value: float) -> float: ...


@dataclass
class RoundingLegacyAuditForecastAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyAuditForecast, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyAuditForecastAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyAuditForecast, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LegacyAuditForecastMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: LegacyAuditForecast, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class PercentLegacyAuditForecastAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyAuditForecast, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyAuditForecastAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyAuditForecast, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentLegacyAuditForecastAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: LegacyAuditForecast, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyAuditForecastEngine:
    """Runs the legacy audit forecast steps in order and keeps a trace of each."""

    steps: list[LegacyAuditForecastStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyAuditForecast) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[LegacyAuditForecast]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_audit_forecast_engine() -> LegacyAuditForecastEngine:
    return LegacyAuditForecastEngine(
        steps=[RoundingLegacyAuditForecastAdjuster(step=0.05), TieredLegacyAuditForecastAdjuster(bounds=[2933.0, 7080.0], rates=[1.02, 1.0]), LegacyAuditForecastMaximumOffsetAdjuster(weight=0.62), PercentLegacyAuditForecastAdjuster(percent=11.4), CapLegacyAuditForecastAdjuster(cap=46408.0), SegmentLegacyAuditForecastAdjuster(factors={"south": 1.33})],
        trace=[],
        floor=1.1,
        ceiling=47381.8,
    )


@dataclass
class LegacyAuditForecastReport:
    """Totals of legacy audit forecasts by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_legacy_audit_forecast_report(
    title: str,
    items: list[LegacyAuditForecast],
    clock: Clock,
) -> LegacyAuditForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyAuditForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_audit_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-audit-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_audit_forecast_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.67
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_consent_manifests_for_forecast(items: list[ConsentManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_legacy_audit_forecasts_from_manifest(items: list[ConsentManifest]) -> list[LegacyAuditForecast]:
    out: list[LegacyAuditForecast] = []
    for item in items:
        derived = new_legacy_audit_forecast(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_legacy_audit_forecast(item: LegacyAuditForecast) -> str:
    return manual_consent_baseline_bucket(item.net_exposure())
