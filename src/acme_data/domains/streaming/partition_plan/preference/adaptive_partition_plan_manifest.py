"""Adaptive partition plan manifests: the record, its validation rules, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.rule.dead_letter_assignment import (
    DeadLetterAssignment,
    dead_letter_assignment_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class AdaptivePartitionPlanManifestStatus(StrEnum):
    """Where a adaptive partition plan manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptivePartitionPlanManifest:
    """A adaptive partition plan manifest as the partition plan team keeps it."""

    code: str
    title: str
    notes: str
    null_ratio: float
    schema_version: int
    capacity: int
    status: AdaptivePartitionPlanManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptivePartitionPlanManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptivePartitionPlanManifestStatus) -> bool:
        match self.status:
            case AdaptivePartitionPlanManifestStatus.OPEN:
                return next_ == AdaptivePartitionPlanManifestStatus.RESOLVED or next_ == AdaptivePartitionPlanManifestStatus.ARCHIVED
            case AdaptivePartitionPlanManifestStatus.IN_REVIEW:
                match next_:
                    case AdaptivePartitionPlanManifestStatus.RESOLVED:
                        return True
                return False
            case AdaptivePartitionPlanManifestStatus.RESOLVED:
                match next_:
                    case AdaptivePartitionPlanManifestStatus.ARCHIVED:
                        return True
                return False
            case AdaptivePartitionPlanManifestStatus.REOPENED:
                match next_:
                    case AdaptivePartitionPlanManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptivePartitionPlanManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive partition plan manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'adaptive partition plan manifest'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.capacity) + float(self.schema_version), 2)

    def copy(self) -> AdaptivePartitionPlanManifest:
        return AdaptivePartitionPlanManifest(
            code=self.code,
            title=self.title,
            notes=self.notes,
            null_ratio=self.null_ratio,
            schema_version=self.schema_version,
            capacity=self.capacity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_partition_plan_manifest(code: str, title: str) -> AdaptivePartitionPlanManifest:
    """Starts a adaptive partition plan manifest in status open."""
    return AdaptivePartitionPlanManifest(
        code=code,
        title=title,
        notes="",
        null_ratio=0.0,
        schema_version=0,
        capacity=0,
        status=AdaptivePartitionPlanManifestStatus.OPEN,
    )


class AdaptivePartitionPlanManifestRule(Protocol):
    """A rule a adaptive partition plan manifest must pass. Check returns its problems, or none."""

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]: ...


@dataclass
class AdaptivePartitionPlanManifestNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptivePartitionPlanManifestNotesLengthRule:
    max_length: int

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePartitionPlanManifestTitleLengthRule:
    max_length: int

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptivePartitionPlanManifestRequiredCodeRule:
    message: str

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptivePartitionPlanManifestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptivePartitionPlanManifestAllowedNotesRule:
    allowed: list[str]

    def check(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is missing"]
        return []


@dataclass
class AdaptivePartitionPlanManifestValidator:
    """Runs every rule of a adaptive partition plan manifest."""

    rules: list[AdaptivePartitionPlanManifestRule]

    def validate(self, item: AdaptivePartitionPlanManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptivePartitionPlanManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptivePartitionPlanManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_partition_plan_manifest_validator() -> AdaptivePartitionPlanManifestValidator:
    return AdaptivePartitionPlanManifestValidator(
        rules=[AdaptivePartitionPlanManifestNullRatioRangeRule(min=6.7, max=3475.0), AdaptivePartitionPlanManifestNotesLengthRule(max_length=16), AdaptivePartitionPlanManifestTitleLengthRule(max_length=3600), AdaptivePartitionPlanManifestRequiredCodeRule(message="adaptive partition plan manifest needs a value"), AdaptivePartitionPlanManifestCodePrefixRule(prefix="REF"), AdaptivePartitionPlanManifestAllowedNotesRule(allowed=["seasonal"])],
    )


class AdaptivePartitionPlanManifestModifier(Protocol):
    """One step of the adaptive partition plan manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptivePartitionPlanManifest, value: float) -> float: ...


@dataclass
class CapAdaptivePartitionPlanManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptivePartitionPlanManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptivePartitionPlanManifestNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: AdaptivePartitionPlanManifest, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumAdaptivePartitionPlanManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptivePartitionPlanManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentAdaptivePartitionPlanManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptivePartitionPlanManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAdaptivePartitionPlanManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptivePartitionPlanManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptivePartitionPlanManifestEngine:
    """Runs the adaptive partition plan manifest steps in order and keeps a trace of each."""

    steps: list[AdaptivePartitionPlanManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptivePartitionPlanManifest) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[AdaptivePartitionPlanManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_partition_plan_manifest_engine() -> AdaptivePartitionPlanManifestEngine:
    return AdaptivePartitionPlanManifestEngine(
        steps=[CapAdaptivePartitionPlanManifestAdjuster(cap=1256.0), AdaptivePartitionPlanManifestNullRatioOffsetAdjuster(weight=0.81), MinimumAdaptivePartitionPlanManifestAdjuster(minimum=13.3), PercentAdaptivePartitionPlanManifestAdjuster(percent=22.5), TieredAdaptivePartitionPlanManifestAdjuster(bounds=[1046.0, 1809.0, 3822.0, 5879.0], rates=[1.12, 0.95, 1.13, 0.84])],
        trace=[],
        floor=3.7,
        ceiling=89683.0,
    )


@dataclass
class AdaptivePartitionPlanManifestView:
    """How screens and exports show a adaptive partition plan manifest."""

    code: str
    title_text: str
    notes: str
    null_ratio_text: str
    schema_version: str
    capacity: str
    status_label: str


def to_adaptive_partition_plan_manifest_view(
    item: AdaptivePartitionPlanManifest,
) -> AdaptivePartitionPlanManifestView:
    return AdaptivePartitionPlanManifestView(
        code=item.code,
        title_text=item.title,
        notes=item.notes,
        null_ratio_text=format(item.null_ratio, ".2f"),
        schema_version=str(item.schema_version),
        capacity=str(item.capacity),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_partition_plan_manifest_views(
    items: list[AdaptivePartitionPlanManifest],
) -> list[AdaptivePartitionPlanManifestView]:
    views: list[AdaptivePartitionPlanManifestView] = []
    for item in items:
        views.append(to_adaptive_partition_plan_manifest_view(item))
    return views


def sum_adaptive_partition_plan_manifest_view(view: AdaptivePartitionPlanManifestView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_schema_version = int(view.schema_version)
    parsed_capacity = int(view.capacity)
    return parsed_null_ratio + float(parsed_schema_version) + float(parsed_capacity)


def normalize_adaptive_partition_plan_manifest_code(code: str) -> str:
    """Puts a adaptive partition plan manifest code in its canonical APPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("APPM-"):
        return clean
    return f"APPM-{clean.replace(' ', '-')}"


def adaptive_partition_plan_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_adaptive_partition_plan_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_partition_plan_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42129.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42129.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_dead_letter_assignments_for_manifest(items: list[DeadLetterAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_adaptive_partition_plan_manifests_from_assignment(
    items: list[DeadLetterAssignment],
) -> list[AdaptivePartitionPlanManifest]:
    out: list[AdaptivePartitionPlanManifest] = []
    for item in items:
        derived = new_adaptive_partition_plan_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def classify_adaptive_partition_plan_manifest(item: AdaptivePartitionPlanManifest) -> float:
    return dead_letter_assignment_weight(9, True)
