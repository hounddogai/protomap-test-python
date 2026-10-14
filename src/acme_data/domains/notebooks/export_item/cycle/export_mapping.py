"""Export mappings: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.record_item.export_record import normalize_export_record_code
from acme_data.domains.notebooks.export_item.record_item.export_segment import ExportSegment
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ExportMappingStatus(StrEnum):
    """Where a export mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExportMapping:
    """One export mapping, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    checksum: str
    ratio: float
    maximum: float
    score: float
    null_ratio: float
    segment: str
    accuracy: float
    weight: float
    status: ExportMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExportMappingStatus) -> bool:
        match self.status:
            case ExportMappingStatus.OPEN:
                return next_ == ExportMappingStatus.ARCHIVED
            case ExportMappingStatus.IN_REVIEW:
                return next_ == ExportMappingStatus.RESOLVED
            case ExportMappingStatus.RESOLVED:
                return next_ == ExportMappingStatus.REOPENED or next_ == ExportMappingStatus.ARCHIVED
            case ExportMappingStatus.REOPENED:
                match next_:
                    case ExportMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export mapping'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.weight - self.cost, 2)

    def copy(self) -> ExportMapping:
        return ExportMapping(
            code=self.code,
            title=self.title,
            cost=self.cost,
            checksum=self.checksum,
            ratio=self.ratio,
            maximum=self.maximum,
            score=self.score,
            null_ratio=self.null_ratio,
            segment=self.segment,
            accuracy=self.accuracy,
            weight=self.weight,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_export_mapping(code: str, title: str) -> ExportMapping:
    """Starts a export mapping in status open."""
    return ExportMapping(
        code=code,
        title=title,
        cost=0.0,
        checksum="",
        ratio=0.0,
        maximum=0.0,
        score=0.0,
        null_ratio=0.0,
        segment="",
        accuracy=0.0,
        weight=0.0,
        status=ExportMappingStatus.OPEN,
    )


class ExportMappingRule(Protocol):
    """A rule a export mapping must pass. Check returns its problems, or none."""

    def check(self, item: ExportMapping) -> list[str]: ...


@dataclass
class ExportMappingChecksumLengthRule:
    max_length: int

    def check(self, item: ExportMapping) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExportMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class ExportMappingCodePrefixRule:
    prefix: str

    def check(self, item: ExportMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportMappingValidator:
    """Runs every rule of a export mapping."""

    rules: list[ExportMappingRule]

    def validate(self, item: ExportMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_mapping_validator() -> ExportMappingValidator:
    return ExportMappingValidator(
        rules=[ExportMappingChecksumLengthRule(max_length=120), ExportMappingAllowedCodeRule(allowed=["weighted", "manual", "tiered"]), ExportMappingCodePrefixRule(prefix="OPS")],
    )


class ExportMappingAdjuster(Protocol):
    """One step of the export mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportMapping, value: float) -> float: ...


@dataclass
class CapExportMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExportMappingScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ExportMapping, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingExportMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExportMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedExportMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExportMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ExportMappingEngine:
    """Runs the export mapping steps in order and keeps a trace of each."""

    steps: list[ExportMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportMapping) -> float:
        current = item.adjusted_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_mapping_engine(flags: Registry) -> ExportMappingEngine:
    return ExportMappingEngine(
        steps=[CapExportMappingAdjuster(cap=32341.0), ExportMappingScoreOffsetAdjuster(weight=0.48), RoundingExportMappingAdjuster(step=1.0), FlaggedExportMappingAdjuster(flags=flags, flag="export-mapping-rolling", percent=-1.1), TieredExportMappingAdjuster(bounds=[4191.0, 5159.0, 8392.0, 9710.0], rates=[1.04, 0.99, 0.9, 1.1])],
        trace=[],
        floor=0.5,
        ceiling=45364.5,
    )


@dataclass
class ExportMappingView:
    """How screens and exports show a export mapping."""

    code: str
    title: str
    cost: str
    checksum_text: str
    ratio: str
    maximum: str
    score: str
    null_ratio: str
    segment: str
    accuracy: str
    weight: str
    status_label: str


def to_export_mapping_view(item: ExportMapping) -> ExportMappingView:
    return ExportMappingView(
        code=item.code,
        title=truncate(item.title, 120),
        cost=format(item.cost, ".2f"),
        checksum_text=item.checksum,
        ratio=format(item.ratio, ".2f"),
        maximum=format(item.maximum, ".2f"),
        score=format(item.score, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        segment=truncate(item.segment, 120),
        accuracy=format(item.accuracy, ".2f"),
        weight=format(item.weight, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_export_mapping_views(items: list[ExportMapping]) -> list[ExportMappingView]:
    views: list[ExportMappingView] = []
    for item in items:
        views.append(to_export_mapping_view(item))
    return views


def sum_export_mapping_view(view: ExportMappingView) -> float:
    parsed_cost = float(view.cost)
    parsed_ratio = float(view.ratio)
    parsed_maximum = float(view.maximum)
    return parsed_cost + parsed_ratio + parsed_maximum


def classify_export_mapping(score: float) -> str:
    """Names the band a export mapping score falls in."""
    if score < 48.5:
        return "high"
    if score < 87.4:
        return "watch"
    return "medium"


def export_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_export_segments_for_mapping(items: list[ExportSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_export_mappings_from_segment(items: list[ExportSegment]) -> list[ExportMapping]:
    out: list[ExportMapping] = []
    for item in items:
        derived = new_export_mapping(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def normalize_export_mapping(item: ExportMapping) -> str:
    return normalize_export_record_code(item.code)
