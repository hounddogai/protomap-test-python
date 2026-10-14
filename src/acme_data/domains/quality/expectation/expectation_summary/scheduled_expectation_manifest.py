"""Scheduled expectation manifests: the record, its validation rules, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize


class ScheduledExpectationManifestStatus(StrEnum):
    """Where a scheduled expectation manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledExpectationManifest:
    """The record of a scheduled expectation manifest and its current status."""

    code: str
    label: str
    budget: float
    visible: bool
    currency: str
    external_ref: str
    freshness_hours: int
    watermark: int
    locale: str
    category: str
    checksum: str
    status: ScheduledExpectationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledExpectationManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledExpectationManifestStatus) -> bool:
        match self.status:
            case ScheduledExpectationManifestStatus.NEW:
                return next_ == ScheduledExpectationManifestStatus.FAILED
            case ScheduledExpectationManifestStatus.QUEUED:
                return next_ == ScheduledExpectationManifestStatus.RUNNING or next_ == ScheduledExpectationManifestStatus.FAILED
            case ScheduledExpectationManifestStatus.RUNNING:
                match next_:
                    case ScheduledExpectationManifestStatus.DONE:
                        return True
                return False
            case ScheduledExpectationManifestStatus.DONE:
                return next_ == ScheduledExpectationManifestStatus.FAILED
        return False

    def move_to(self, next_: ScheduledExpectationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled expectation manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_load(self) -> float:
        return round(self.budget - float(self.watermark), 2)

    def copy(self) -> ScheduledExpectationManifest:
        return ScheduledExpectationManifest(
            code=self.code,
            label=self.label,
            budget=self.budget,
            visible=self.visible,
            currency=self.currency,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            locale=self.locale,
            category=self.category,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_expectation_manifest(code: str, label: str) -> ScheduledExpectationManifest:
    """Starts a scheduled expectation manifest in status new."""
    return ScheduledExpectationManifest(
        code=code,
        label=label,
        budget=0.0,
        visible=False,
        currency="",
        external_ref="",
        freshness_hours=0,
        watermark=0,
        locale="",
        category="",
        checksum="",
        status=ScheduledExpectationManifestStatus.NEW,
    )


class ScheduledExpectationManifestRule(Protocol):
    """A rule a scheduled expectation manifest must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledExpectationManifest) -> list[str]: ...


@dataclass
class ScheduledExpectationManifestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ScheduledExpectationManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class ScheduledExpectationManifestWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledExpectationManifest) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledExpectationManifestCurrencyLengthRule:
    max_length: int

    def check(self, item: ScheduledExpectationManifest) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledExpectationManifestVisibleGuardRule:
    limit: float

    def check(self, item: ScheduledExpectationManifest) -> list[str]:
        if item.visible and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while visible"]
        return []


@dataclass
class ScheduledExpectationManifestRequiredCodeRule:
    message: str

    def check(self, item: ScheduledExpectationManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExpectationManifestRequiredCurrencyRule:
    message: str

    def check(self, item: ScheduledExpectationManifest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledExpectationManifestValidator:
    """Runs every rule of a scheduled expectation manifest."""

    rules: list[ScheduledExpectationManifestRule]

    def validate(self, item: ScheduledExpectationManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledExpectationManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledExpectationManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_expectation_manifest_validator() -> ScheduledExpectationManifestValidator:
    return ScheduledExpectationManifestValidator(
        rules=[ScheduledExpectationManifestAllowedLabelRule(allowed=["rolling"]), ScheduledExpectationManifestWatermarkRangeRule(min=255, max=86400), ScheduledExpectationManifestCurrencyLengthRule(max_length=80), ScheduledExpectationManifestVisibleGuardRule(limit=1.2), ScheduledExpectationManifestRequiredCodeRule(message="scheduled expectation manifest needs an entry"), ScheduledExpectationManifestRequiredCurrencyRule(message="scheduled expectation manifest needs this field")],
    )


def scheduled_expectation_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def classify_scheduled_expectation_manifest(score: float) -> str:
    """Names the band a scheduled expectation manifest score falls in."""
    if score < 7.0:
        return "ok"
    if score < 98.6:
        return "critical"
    return "watch"


def scheduled_expectation_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 17631.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 17631.0:
            break
        spent += amount
        accepted += 1
    return accepted
