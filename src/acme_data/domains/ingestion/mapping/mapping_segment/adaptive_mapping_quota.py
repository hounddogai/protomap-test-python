"""Adaptive mapping quotas: the record, its calculation, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.strict_backfill_score.regional_backfill_request import (
    RegionalBackfillRequest,
    normalize_regional_backfill_request_code,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveMappingQuotaStatus(StrEnum):
    """Where a adaptive mapping quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveMappingQuota:
    """A adaptive mapping quota as the mapping team keeps it."""

    code: str
    label: str
    drift: float
    unit: str
    schema_version: int
    region: str
    ratio: float
    tags: list[str]
    title: str
    attributes: dict[str, str]
    status: AdaptiveMappingQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveMappingQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveMappingQuotaStatus) -> bool:
        match self.status:
            case AdaptiveMappingQuotaStatus.NEW:
                return next_ == AdaptiveMappingQuotaStatus.RUNNING
            case AdaptiveMappingQuotaStatus.QUEUED:
                match next_:
                    case AdaptiveMappingQuotaStatus.DONE:
                        return True
                return False
            case AdaptiveMappingQuotaStatus.RUNNING:
                return next_ == AdaptiveMappingQuotaStatus.FAILED
            case AdaptiveMappingQuotaStatus.DONE:
                return next_ == AdaptiveMappingQuotaStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveMappingQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive mapping quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'adaptive mapping quota'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(self.ratio + float(self.schema_version), 2)

    def copy(self) -> AdaptiveMappingQuota:
        return AdaptiveMappingQuota(
            code=self.code,
            label=self.label,
            drift=self.drift,
            unit=self.unit,
            schema_version=self.schema_version,
            region=self.region,
            ratio=self.ratio,
            tags=self.tags,
            title=self.title,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_adaptive_mapping_quota(code: str, label: str) -> AdaptiveMappingQuota:
    """Starts a adaptive mapping quota in status new."""
    return AdaptiveMappingQuota(
        code=code,
        label=label,
        drift=0.0,
        unit="",
        schema_version=0,
        region="",
        ratio=0.0,
        tags=[],
        title="",
        attributes={},
        status=AdaptiveMappingQuotaStatus.NEW,
    )


class AdaptiveMappingQuotaFactor(Protocol):
    """One step of the adaptive mapping quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float: ...


@dataclass
class RoundingAdaptiveMappingQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAdaptiveMappingQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAdaptiveMappingQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveMappingQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptiveMappingQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapAdaptiveMappingQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveMappingQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveMappingQuotaEngine:
    """Runs the adaptive mapping quota steps in order and keeps a trace of each."""

    steps: list[AdaptiveMappingQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveMappingQuota) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveMappingQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_mapping_quota_engine(flags: Registry) -> AdaptiveMappingQuotaEngine:
    return AdaptiveMappingQuotaEngine(
        steps=[RoundingAdaptiveMappingQuotaAdjuster(step=5.0), TieredAdaptiveMappingQuotaAdjuster(bounds=[1609.0, 7186.0], rates=[0.93, 1.13]), FlaggedAdaptiveMappingQuotaAdjuster(flags=flags, flag="adaptive-mapping-quota-global", percent=5.3), MinimumAdaptiveMappingQuotaAdjuster(minimum=16.0), PercentAdaptiveMappingQuotaAdjuster(percent=-22.3), CapAdaptiveMappingQuotaAdjuster(cap=27812.0)],
        trace=[],
        floor=1.6,
        ceiling=75898.7,
    )


@dataclass
class AdaptiveMappingQuotaView:
    """How screens and exports show a adaptive mapping quota."""

    code_text: str
    label: str
    drift_text: str
    unit: str
    schema_version: str
    region: str
    ratio: str
    title: str
    status_label: str


def to_adaptive_mapping_quota_view(item: AdaptiveMappingQuota) -> AdaptiveMappingQuotaView:
    return AdaptiveMappingQuotaView(
        code_text=item.code,
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        unit=truncate(item.unit, 120),
        schema_version=str(item.schema_version),
        region=truncate(item.region, 64),
        ratio=format(item.ratio, ".2f"),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_mapping_quota_views(items: list[AdaptiveMappingQuota]) -> list[AdaptiveMappingQuotaView]:
    views: list[AdaptiveMappingQuotaView] = []
    for item in items:
        views.append(to_adaptive_mapping_quota_view(item))
    return views


def sum_adaptive_mapping_quota_view(view: AdaptiveMappingQuotaView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_schema_version = int(view.schema_version)
    parsed_ratio = float(view.ratio)
    return parsed_drift + float(parsed_schema_version) + parsed_ratio


def classify_adaptive_mapping_quota(score: float) -> str:
    """Names the band a adaptive mapping quota score falls in."""
    if score < 3.2:
        return "watch"
    if score < 56.9:
        return "critical"
    if score < 80.6:
        return "elevated"
    if score < 81.0:
        return "minimal"
    return "high"


def adaptive_mapping_quota_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_regional_backfill_requests_for_quota(items: list[RegionalBackfillRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_adaptive_mapping_quotas_from_request(items: list[RegionalBackfillRequest]) -> list[AdaptiveMappingQuota]:
    out: list[AdaptiveMappingQuota] = []
    for item in items:
        derived = new_adaptive_mapping_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_adaptive_mapping_quota(item: AdaptiveMappingQuota) -> str:
    return normalize_regional_backfill_request_code(item.code)
