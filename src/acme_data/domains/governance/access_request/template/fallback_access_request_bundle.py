"""Fallback access request bundles: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class FallbackAccessRequestBundleStatus(StrEnum):
    """Where a fallback access request bundle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackAccessRequestBundle:
    """A fallback access request bundle as the access request team keeps it."""

    code: str
    title: str
    null_ratio: float
    segment: str
    model_id: str
    version: int
    name: str
    notes: str
    status: FallbackAccessRequestBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackAccessRequestBundleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackAccessRequestBundleStatus) -> bool:
        match self.status:
            case FallbackAccessRequestBundleStatus.PROPOSED:
                return next_ == FallbackAccessRequestBundleStatus.WITHDRAWN
            case FallbackAccessRequestBundleStatus.APPROVED:
                match next_:
                    case FallbackAccessRequestBundleStatus.REJECTED | FallbackAccessRequestBundleStatus.WITHDRAWN:
                        return True
                return False
            case FallbackAccessRequestBundleStatus.REJECTED:
                return next_ == FallbackAccessRequestBundleStatus.WITHDRAWN
        return False

    def move_to(self, next_: FallbackAccessRequestBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback access request bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.version) + self.null_ratio, 2)

    def copy(self) -> FallbackAccessRequestBundle:
        return FallbackAccessRequestBundle(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            segment=self.segment,
            model_id=self.model_id,
            version=self.version,
            name=self.name,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_fallback_access_request_bundle(code: str, title: str) -> FallbackAccessRequestBundle:
    """Starts a fallback access request bundle in status proposed."""
    return FallbackAccessRequestBundle(
        code=code,
        title=title,
        null_ratio=0.0,
        segment="",
        model_id="",
        version=0,
        name="",
        notes="",
        status=FallbackAccessRequestBundleStatus.PROPOSED,
    )


class FallbackAccessRequestBundleFactor(Protocol):
    """One step of the fallback access request bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackAccessRequestBundle, value: float) -> float: ...


@dataclass
class SegmentFallbackAccessRequestBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: FallbackAccessRequestBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredFallbackAccessRequestBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackAccessRequestBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentFallbackAccessRequestBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: FallbackAccessRequestBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FallbackAccessRequestBundleNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: FallbackAccessRequestBundle, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class RoundingFallbackAccessRequestBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FallbackAccessRequestBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FallbackAccessRequestBundleEngine:
    """Runs the fallback access request bundle steps in order and keeps a trace of each."""

    steps: list[FallbackAccessRequestBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: FallbackAccessRequestBundle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FallbackAccessRequestBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_fallback_access_request_bundle_engine() -> FallbackAccessRequestBundleEngine:
    return FallbackAccessRequestBundleEngine(
        steps=[SegmentFallbackAccessRequestBundleAdjuster(factors={"north": 0.96, "retail": 0.92}), TieredFallbackAccessRequestBundleAdjuster(bounds=[2640.0, 6524.0, 9267.0, 9444.0], rates=[0.92, 0.86, 0.82, 1.0]), PercentFallbackAccessRequestBundleAdjuster(percent=23.1), FallbackAccessRequestBundleNullRatioOffsetAdjuster(weight=1.7), RoundingFallbackAccessRequestBundleAdjuster(step=0.25)],
        trace=[],
        floor=5.0,
        ceiling=19114.6,
    )


@dataclass
class FallbackAccessRequestBundleView:
    """How screens and exports show a fallback access request bundle."""

    code: str
    title_text: str
    null_ratio: str
    segment: str
    model_id: str
    version: str
    name: str
    notes: str
    status_label: str


def to_fallback_access_request_bundle_view(item: FallbackAccessRequestBundle) -> FallbackAccessRequestBundleView:
    return FallbackAccessRequestBundleView(
        code=item.code,
        title_text=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        segment=item.segment,
        model_id=item.model_id,
        version=str(item.version),
        name=item.name,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_fallback_access_request_bundle_views(
    items: list[FallbackAccessRequestBundle],
) -> list[FallbackAccessRequestBundleView]:
    views: list[FallbackAccessRequestBundleView] = []
    for item in items:
        views.append(to_fallback_access_request_bundle_view(item))
    return views


def sum_fallback_access_request_bundle_view(view: FallbackAccessRequestBundleView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_version = int(view.version)
    return parsed_null_ratio + float(parsed_version)


def fallback_access_request_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_fallback_access_request_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
