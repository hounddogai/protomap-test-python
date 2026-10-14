"""Exposure groups: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.exposure_template.primary_exposure_snapshot import (
    PrimaryExposureSnapshot,
    normalize_primary_exposure_snapshot_code,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ExposureGroupStatus(StrEnum):
    """Where a exposure group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ExposureGroup:
    """One exposure group, with what the planners need to act on it."""

    code: str
    label: str
    reviewer: str
    dataset_id: str
    currency: str
    retries: int
    status: ExposureGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ExposureGroupStatus) -> bool:
        match self.status:
            case ExposureGroupStatus.NEW:
                match next_:
                    case ExposureGroupStatus.FAILED:
                        return True
                return False
            case ExposureGroupStatus.QUEUED:
                match next_:
                    case ExposureGroupStatus.RUNNING:
                        return True
                return False
            case ExposureGroupStatus.RUNNING:
                match next_:
                    case ExposureGroupStatus.DONE | ExposureGroupStatus.FAILED:
                        return True
                return False
            case ExposureGroupStatus.DONE:
                match next_:
                    case ExposureGroupStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> ExposureGroup:
        return ExposureGroup(
            code=self.code,
            label=self.label,
            reviewer=self.reviewer,
            dataset_id=self.dataset_id,
            currency=self.currency,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_exposure_group(code: str, label: str) -> ExposureGroup:
    """Starts a exposure group in status new."""
    return ExposureGroup(
        code=code,
        label=label,
        reviewer="",
        dataset_id="",
        currency="",
        retries=0,
        status=ExposureGroupStatus.NEW,
    )


class ExposureGroupRule(Protocol):
    """A rule a exposure group must pass. Check returns its problems, or none."""

    def check(self, item: ExposureGroup) -> list[str]: ...


@dataclass
class ExposureGroupCodePrefixRule:
    prefix: str

    def check(self, item: ExposureGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureGroupReviewerLengthRule:
    max_length: int

    def check(self, item: ExposureGroup) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureGroupRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ExposureGroup) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureGroupCodeLengthRule:
    max_length: int

    def check(self, item: ExposureGroup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureGroupRequiredLabelRule:
    message: str

    def check(self, item: ExposureGroup) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureGroupValidator:
    """Runs every rule of a exposure group."""

    rules: list[ExposureGroupRule]

    def validate(self, item: ExposureGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_group_validator() -> ExposureGroupValidator:
    return ExposureGroupValidator(
        rules=[ExposureGroupCodePrefixRule(prefix="ACM"), ExposureGroupReviewerLengthRule(max_length=16), ExposureGroupRetriesRangeRule(min=32, max=64), ExposureGroupCodeLengthRule(max_length=32), ExposureGroupRequiredLabelRule(message="exposure group needs a value")],
    )


class ExposureGroupStep(Protocol):
    """One step of the exposure group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureGroup, value: float) -> float: ...


@dataclass
class RoundingExposureGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentExposureGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapExposureGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ExposureGroupEngine:
    """Runs the exposure group steps in order and keeps a trace of each."""

    steps: list[ExposureGroupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureGroup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ExposureGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_group_engine() -> ExposureGroupEngine:
    return ExposureGroupEngine(
        steps=[RoundingExposureGroupAdjuster(step=5.0), PercentExposureGroupAdjuster(percent=18.3), CapExposureGroupAdjuster(cap=41171.0)],
        trace=[],
        floor=1.2,
        ceiling=92696.5,
    )


@dataclass
class ExposureGroupView:
    """How screens and exports show a exposure group."""

    code: str
    label: str
    reviewer: str
    dataset_id: str
    currency: str
    retries: str
    status_label: str


def to_exposure_group_view(item: ExposureGroup) -> ExposureGroupView:
    return ExposureGroupView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 64),
        reviewer=item.reviewer,
        dataset_id=truncate(item.dataset_id, 80),
        currency=truncate(item.currency, 40),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_group_views(items: list[ExposureGroup]) -> list[ExposureGroupView]:
    views: list[ExposureGroupView] = []
    for item in items:
        views.append(to_exposure_group_view(item))
    return views


def sum_exposure_group_view(view: ExposureGroupView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


def exposure_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_exposure_group_code(code: str) -> str:
    """Puts a exposure group code in its canonical EG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EG-"):
        return clean
    return f"EG-{clean.replace(' ', '-')}"


def summarize_primary_exposure_snapshots_for_group(items: list[PrimaryExposureSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_exposure_groups_from_snapshot(items: list[PrimaryExposureSnapshot]) -> list[ExposureGroup]:
    out: list[ExposureGroup] = []
    for item in items:
        derived = new_exposure_group(item.code + "-copy", item.label())
        out.append(derived)
    return out


def score_exposure_group(item: ExposureGroup) -> str:
    return normalize_primary_exposure_snapshot_code(item.code)
