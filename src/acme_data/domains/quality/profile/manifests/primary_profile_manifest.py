"""Primary profile manifests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryProfileManifestStatus(StrEnum):
    """Where a primary profile manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryProfileManifest:
    """A primary profile manifest. Its code is unique within a tenant."""

    code: str
    title: str
    column: str
    dataset_id: str
    bytes_scanned: int
    retries: int
    segment: str
    floor_value: float
    maximum: float
    null_ratio: float
    status: PrimaryProfileManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryProfileManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryProfileManifestStatus) -> bool:
        match self.status:
            case PrimaryProfileManifestStatus.PLANNED:
                match next_:
                    case PrimaryProfileManifestStatus.SCHEDULED | PrimaryProfileManifestStatus.CANCELLED:
                        return True
                return False
            case PrimaryProfileManifestStatus.SCHEDULED:
                match next_:
                    case PrimaryProfileManifestStatus.COMPLETED | PrimaryProfileManifestStatus.CANCELLED:
                        return True
                return False
            case PrimaryProfileManifestStatus.IN_PROGRESS:
                match next_:
                    case PrimaryProfileManifestStatus.CANCELLED:
                        return True
                return False
            case PrimaryProfileManifestStatus.COMPLETED:
                match next_:
                    case PrimaryProfileManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryProfileManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary profile manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'primary profile manifest'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.retries) - self.null_ratio, 2)

    def copy(self) -> PrimaryProfileManifest:
        return PrimaryProfileManifest(
            code=self.code,
            title=self.title,
            column=self.column,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            retries=self.retries,
            segment=self.segment,
            floor_value=self.floor_value,
            maximum=self.maximum,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_profile_manifest(code: str, title: str) -> PrimaryProfileManifest:
    """Starts a primary profile manifest in status planned."""
    return PrimaryProfileManifest(
        code=code,
        title=title,
        column="",
        dataset_id="",
        bytes_scanned=0,
        retries=0,
        segment="",
        floor_value=0.0,
        maximum=0.0,
        null_ratio=0.0,
        status=PrimaryProfileManifestStatus.PLANNED,
    )


class PrimaryProfileManifestRule(Protocol):
    """A rule a primary profile manifest must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryProfileManifest) -> list[str]: ...


@dataclass
class PrimaryProfileManifestRequiredColumnRule:
    message: str

    def check(self, item: PrimaryProfileManifest) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryProfileManifestBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryProfileManifest) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryProfileManifestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryProfileManifest) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryProfileManifestAllowedSegmentRule:
    allowed: list[str]

    def check(self, item: PrimaryProfileManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.segment) in self.allowed:
            return [f"segment {item.segment} is blocked"]
        return []


@dataclass
class PrimaryProfileManifestCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryProfileManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryProfileManifestValidator:
    """Runs every rule of a primary profile manifest."""

    rules: list[PrimaryProfileManifestRule]

    def validate(self, item: PrimaryProfileManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryProfileManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryProfileManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_profile_manifest_validator() -> PrimaryProfileManifestValidator:
    return PrimaryProfileManifestValidator(
        rules=[PrimaryProfileManifestRequiredColumnRule(message="primary profile manifest needs an entry"), PrimaryProfileManifestBytesScannedRangeRule(min=32, max=120), PrimaryProfileManifestFloorValueRangeRule(min=9.3, max=1568.0), PrimaryProfileManifestAllowedSegmentRule(allowed=["fallback"]), PrimaryProfileManifestCodePrefixRule(prefix="X")],
    )


class PrimaryProfileManifestModifier(Protocol):
    """One step of the primary profile manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float: ...


@dataclass
class SegmentPrimaryProfileManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentPrimaryProfileManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryProfileManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryProfileManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryProfileManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryProfileManifestBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: PrimaryProfileManifest, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PrimaryProfileManifestEngine:
    """Runs the primary profile manifest steps in order and keeps a trace of each."""

    steps: list[PrimaryProfileManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryProfileManifest) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PrimaryProfileManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_profile_manifest_engine() -> PrimaryProfileManifestEngine:
    return PrimaryProfileManifestEngine(
        steps=[SegmentPrimaryProfileManifestAdjuster(factors={"north": 1.32, "east": 0.81, "retail": 0.85}), PercentPrimaryProfileManifestAdjuster(percent=-1.2), CapPrimaryProfileManifestAdjuster(cap=38222.0), RoundingPrimaryProfileManifestAdjuster(step=0.1), TieredPrimaryProfileManifestAdjuster(bounds=[3182.0, 3911.0], rates=[1.17, 0.99]), PrimaryProfileManifestBytesScannedOffsetAdjuster(weight=1.3)],
        trace=[],
        floor=3.4,
        ceiling=88140.7,
    )


@dataclass
class PrimaryProfileManifestView:
    """How screens and exports show a primary profile manifest."""

    code: str
    title: str
    column: str
    dataset_id: str
    bytes_scanned_text: str
    retries: str
    segment_text: str
    floor_value: str
    maximum: str
    null_ratio_text: str
    status_label: str


def to_primary_profile_manifest_view(item: PrimaryProfileManifest) -> PrimaryProfileManifestView:
    return PrimaryProfileManifestView(
        code=item.code,
        title=item.title,
        column=truncate(item.column, 120),
        dataset_id=item.dataset_id,
        bytes_scanned_text=str(item.bytes_scanned),
        retries=str(item.retries),
        segment_text=item.segment,
        floor_value=format(item.floor_value, ".2f"),
        maximum=format(item.maximum, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_profile_manifest_views(items: list[PrimaryProfileManifest]) -> list[PrimaryProfileManifestView]:
    views: list[PrimaryProfileManifestView] = []
    for item in items:
        views.append(to_primary_profile_manifest_view(item))
    return views


def sum_primary_profile_manifest_view(view: PrimaryProfileManifestView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_retries = int(view.retries)
    parsed_floor_value = float(view.floor_value)
    return float(parsed_bytes_scanned) + float(parsed_retries) + parsed_floor_value


def primary_profile_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_primary_profile_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
