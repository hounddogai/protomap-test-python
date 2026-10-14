"""Snapshot bundles: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.capped_export_mapping.global_export_mapping import GlobalExportMapping
from acme_data.domains.notebooks.export_item.capped_export_mapping.seasonal_export_group import (
    classify_seasonal_export_group,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class SnapshotBundleStatus(StrEnum):
    """Where a snapshot bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SnapshotBundle:
    """A snapshot bundle as the snapshot team keeps it."""

    code: str
    name: str
    pinned: bool
    revision: int
    freshness_hours: int
    attempts: int
    accuracy: float
    phone: str
    partition: str
    status: SnapshotBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SnapshotBundleStatus) -> bool:
        match self.status:
            case SnapshotBundleStatus.OPEN:
                return next_ == SnapshotBundleStatus.REOPENED
            case SnapshotBundleStatus.IN_REVIEW:
                match next_:
                    case SnapshotBundleStatus.RESOLVED | SnapshotBundleStatus.ARCHIVED:
                        return True
                return False
            case SnapshotBundleStatus.RESOLVED:
                return next_ == SnapshotBundleStatus.REOPENED or next_ == SnapshotBundleStatus.ARCHIVED
            case SnapshotBundleStatus.REOPENED:
                match next_:
                    case SnapshotBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SnapshotBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'snapshot bundle'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.attempts) + float(self.freshness_hours), 2)

    def copy(self) -> SnapshotBundle:
        return SnapshotBundle(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            accuracy=self.accuracy,
            phone=self.phone,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_snapshot_bundle(code: str, name: str) -> SnapshotBundle:
    """Starts a snapshot bundle in status open."""
    return SnapshotBundle(
        code=code,
        name=name,
        pinned=False,
        revision=0,
        freshness_hours=0,
        attempts=0,
        accuracy=0.0,
        phone="",
        partition="",
        status=SnapshotBundleStatus.OPEN,
    )


class SnapshotBundleRule(Protocol):
    """A rule a snapshot bundle must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotBundle) -> list[str]: ...


@dataclass
class SnapshotBundleRequiredCodeRule:
    message: str

    def check(self, item: SnapshotBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotBundleRequiredNameRule:
    message: str

    def check(self, item: SnapshotBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotBundleCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotBundleCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotBundlePinnedGuardRule:
    limit: int

    def check(self, item: SnapshotBundle) -> list[str]:
        if item.pinned and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while pinned"]
        return []


@dataclass
class SnapshotBundleAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotBundle) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class SnapshotBundleValidator:
    """Runs every rule of a snapshot bundle."""

    rules: list[SnapshotBundleRule]

    def validate(self, item: SnapshotBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SnapshotBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_bundle_validator() -> SnapshotBundleValidator:
    return SnapshotBundleValidator(
        rules=[SnapshotBundleRequiredCodeRule(message="snapshot bundle needs this field"), SnapshotBundleRequiredNameRule(message="snapshot bundle needs this field"), SnapshotBundleCodePrefixRule(prefix="REF"), SnapshotBundleCodeLengthRule(max_length=1000), SnapshotBundlePinnedGuardRule(limit=64), SnapshotBundleAttemptsRangeRule(min=255, max=255)],
    )


class SnapshotBundleStep(Protocol):
    """One step of the snapshot bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SnapshotBundle, value: float) -> float: ...


@dataclass
class NameSnapshotBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: SnapshotBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumSnapshotBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SnapshotBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedSnapshotBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SnapshotBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSnapshotBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SnapshotBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SnapshotBundleAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: SnapshotBundle, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class CapSnapshotBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SnapshotBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SnapshotBundleEngine:
    """Runs the snapshot bundle steps in order and keeps a trace of each."""

    steps: list[SnapshotBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SnapshotBundle) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[SnapshotBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_snapshot_bundle_engine(flags: Registry) -> SnapshotBundleEngine:
    return SnapshotBundleEngine(
        steps=[NameSnapshotBundleAdjuster(factors={"central": 1.38, "retail": 1.18}), MinimumSnapshotBundleAdjuster(minimum=46.8), FlaggedSnapshotBundleAdjuster(flags=flags, flag="snapshot-bundle-batched", percent=-7.1), RoundingSnapshotBundleAdjuster(step=1.0), SnapshotBundleAttemptsOffsetAdjuster(weight=1.19), CapSnapshotBundleAdjuster(cap=16473.0)],
        trace=[],
        floor=0.6,
        ceiling=43557.2,
    )


@dataclass
class SnapshotBundleView:
    """How screens and exports show a snapshot bundle."""

    code: str
    name: str
    pinned: str
    revision_text: str
    freshness_hours: str
    attempts: str
    accuracy: str
    phone: str
    partition: str
    status_label: str


def to_snapshot_bundle_view(item: SnapshotBundle) -> SnapshotBundleView:
    return SnapshotBundleView(
        code=truncate(item.code, 40),
        name=item.name,
        pinned=f"{item.pinned}",
        revision_text=str(item.revision),
        freshness_hours=str(item.freshness_hours),
        attempts=str(item.attempts),
        accuracy=format(item.accuracy, ".2f"),
        phone=truncate(item.phone, 40),
        partition=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_bundle_views(items: list[SnapshotBundle]) -> list[SnapshotBundleView]:
    views: list[SnapshotBundleView] = []
    for item in items:
        views.append(to_snapshot_bundle_view(item))
    return views


def sum_snapshot_bundle_view(view: SnapshotBundleView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_attempts = int(view.attempts)
    return float(parsed_revision) + float(parsed_freshness_hours) + float(parsed_attempts)


def snapshot_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_snapshot_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_global_export_mappings_for_bundle(items: list[GlobalExportMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_snapshot_bundles_from_mapping(items: list[GlobalExportMapping]) -> list[SnapshotBundle]:
    out: list[SnapshotBundle] = []
    for item in items:
        derived = new_snapshot_bundle(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def plan_snapshot_bundle(item: SnapshotBundle) -> str:
    return classify_seasonal_export_group(item.projected_exposure())
