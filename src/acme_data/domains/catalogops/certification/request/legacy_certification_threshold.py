"""Legacy certification thresholds: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class LegacyCertificationThresholdStatus(StrEnum):
    """Where a legacy certification threshold is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyCertificationThreshold:
    """The record of a legacy certification threshold and its current status."""

    code: str
    title: str
    cost: float
    window_days: int
    schema_version: int
    ends_at: int
    tags: list[str]
    revision: int
    freshness_hours: int
    null_ratio: float
    status: LegacyCertificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCertificationThresholdStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyCertificationThresholdStatus) -> bool:
        match self.status:
            case LegacyCertificationThresholdStatus.CREATED:
                match next_:
                    case LegacyCertificationThresholdStatus.PUBLISHED:
                        return True
                return False
            case LegacyCertificationThresholdStatus.VALIDATED:
                match next_:
                    case LegacyCertificationThresholdStatus.RETIRED:
                        return True
                return False
            case LegacyCertificationThresholdStatus.PUBLISHED:
                return next_ == LegacyCertificationThresholdStatus.RETIRED
        return False

    def move_to(self, next_: LegacyCertificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy certification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_volume(self) -> float:
        return round(float(self.schema_version) - float(self.revision), 2)

    def copy(self) -> LegacyCertificationThreshold:
        return LegacyCertificationThreshold(
            code=self.code,
            title=self.title,
            cost=self.cost,
            window_days=self.window_days,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            tags=self.tags,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_certification_threshold(code: str, title: str) -> LegacyCertificationThreshold:
    """Starts a legacy certification threshold in status created."""
    return LegacyCertificationThreshold(
        code=code,
        title=title,
        cost=0.0,
        window_days=0,
        schema_version=0,
        ends_at=0,
        tags=[],
        revision=0,
        freshness_hours=0,
        null_ratio=0.0,
        status=LegacyCertificationThresholdStatus.CREATED,
    )


class LegacyCertificationThresholdRule(Protocol):
    """A rule a legacy certification threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCertificationThreshold) -> list[str]: ...


@dataclass
class LegacyCertificationThresholdTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyCertificationThreshold) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyCertificationThresholdEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCertificationThreshold) -> list[str]:
        value = item.ends_at
        if value < self.min or value > self.max:
            return [f"ends at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCertificationThresholdRequiredCodeRule:
    message: str

    def check(self, item: LegacyCertificationThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationThresholdCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCertificationThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCertificationThresholdCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationThresholdValidator:
    """Runs every rule of a legacy certification threshold."""

    rules: list[LegacyCertificationThresholdRule]

    def validate(self, item: LegacyCertificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCertificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCertificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_certification_threshold_validator() -> LegacyCertificationThresholdValidator:
    return LegacyCertificationThresholdValidator(
        rules=[LegacyCertificationThresholdTagsLimitRule(max_count=64, banned=[]), LegacyCertificationThresholdEndsAtRangeRule(min=32, max=120), LegacyCertificationThresholdRequiredCodeRule(message="legacy certification threshold needs this field"), LegacyCertificationThresholdCodePrefixRule(prefix="Q"), LegacyCertificationThresholdCodeLengthRule(max_length=1000)],
    )


@dataclass
class LegacyCertificationThresholdView:
    """How screens and exports show a legacy certification threshold."""

    code: str
    title_text: str
    cost: str
    window_days: str
    schema_version: str
    ends_at: str
    revision_text: str
    freshness_hours: str
    null_ratio_text: str
    status_label: str


def to_legacy_certification_threshold_view(item: LegacyCertificationThreshold) -> LegacyCertificationThresholdView:
    return LegacyCertificationThresholdView(
        code=item.code,
        title_text=truncate(item.title, 80),
        cost=format(item.cost, ".2f"),
        window_days=str(item.window_days),
        schema_version=str(item.schema_version),
        ends_at=str(item.ends_at),
        revision_text=str(item.revision),
        freshness_hours=str(item.freshness_hours),
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_certification_threshold_views(
    items: list[LegacyCertificationThreshold],
) -> list[LegacyCertificationThresholdView]:
    views: list[LegacyCertificationThresholdView] = []
    for item in items:
        views.append(to_legacy_certification_threshold_view(item))
    return views


def sum_legacy_certification_threshold_view(view: LegacyCertificationThresholdView) -> float:
    parsed_cost = float(view.cost)
    parsed_window_days = int(view.window_days)
    parsed_schema_version = int(view.schema_version)
    return parsed_cost + float(parsed_window_days) + float(parsed_schema_version)


def legacy_certification_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97673.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97673.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_certification_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def merge_legacy_certification_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_certification_threshold_code(code: str) -> str:
    """Puts a legacy certification threshold code in its canonical LCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCT-"):
        return clean
    return f"LCT-{clean.replace(' ', '-')}"
