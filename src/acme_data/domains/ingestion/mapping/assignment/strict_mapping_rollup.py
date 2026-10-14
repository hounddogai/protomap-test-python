"""Strict mapping rollups: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.cursor.digest.manual_cursor_digest import normalize_manual_cursor_digest_code
from acme_data.domains.ingestion.cursor.digest.primary_cursor_schedule import PrimaryCursorSchedule
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictMappingRollupStatus(StrEnum):
    """Where a strict mapping rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictMappingRollup:
    """One strict mapping rollup, with what the planners need to act on it."""

    code: str
    name: str
    amount: float
    minimum: float
    timezone: str
    null_ratio: float
    segment: str
    created_at: int
    threshold: float
    budget: float
    partition: str
    status: StrictMappingRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMappingRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictMappingRollupStatus) -> bool:
        match self.status:
            case StrictMappingRollupStatus.DRAFT:
                match next_:
                    case StrictMappingRollupStatus.PENDING | StrictMappingRollupStatus.CLOSED:
                        return True
                return False
            case StrictMappingRollupStatus.PENDING:
                match next_:
                    case StrictMappingRollupStatus.ACTIVE | StrictMappingRollupStatus.SUSPENDED:
                        return True
                return False
            case StrictMappingRollupStatus.ACTIVE:
                match next_:
                    case StrictMappingRollupStatus.SUSPENDED | StrictMappingRollupStatus.CLOSED:
                        return True
                return False
            case StrictMappingRollupStatus.SUSPENDED:
                return next_ == StrictMappingRollupStatus.CLOSED
        return False

    def move_to(self, next_: StrictMappingRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict mapping rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(self.amount + self.threshold, 2)

    def copy(self) -> StrictMappingRollup:
        return StrictMappingRollup(
            code=self.code,
            name=self.name,
            amount=self.amount,
            minimum=self.minimum,
            timezone=self.timezone,
            null_ratio=self.null_ratio,
            segment=self.segment,
            created_at=self.created_at,
            threshold=self.threshold,
            budget=self.budget,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_strict_mapping_rollup(code: str, name: str) -> StrictMappingRollup:
    """Starts a strict mapping rollup in status draft."""
    return StrictMappingRollup(
        code=code,
        name=name,
        amount=0.0,
        minimum=0.0,
        timezone="",
        null_ratio=0.0,
        segment="",
        created_at=0,
        threshold=0.0,
        budget=0.0,
        partition="",
        status=StrictMappingRollupStatus.DRAFT,
    )


class StrictMappingRollupRule(Protocol):
    """A rule a strict mapping rollup must pass. Check returns its problems, or none."""

    def check(self, item: StrictMappingRollup) -> list[str]: ...


@dataclass
class StrictMappingRollupRequiredTimezoneRule:
    message: str

    def check(self, item: StrictMappingRollup) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingRollupNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictMappingRollup) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMappingRollupCodeLengthRule:
    max_length: int

    def check(self, item: StrictMappingRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingRollupCodePrefixRule:
    prefix: str

    def check(self, item: StrictMappingRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMappingRollupRequiredNameRule:
    message: str

    def check(self, item: StrictMappingRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingRollupRequiredCodeRule:
    message: str

    def check(self, item: StrictMappingRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingRollupValidator:
    """Runs every rule of a strict mapping rollup."""

    rules: list[StrictMappingRollupRule]

    def validate(self, item: StrictMappingRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictMappingRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMappingRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_mapping_rollup_validator() -> StrictMappingRollupValidator:
    return StrictMappingRollupValidator(
        rules=[StrictMappingRollupRequiredTimezoneRule(message="strict mapping rollup needs an entry"), StrictMappingRollupNullRatioRangeRule(min=4.1, max=455.3), StrictMappingRollupCodeLengthRule(max_length=16), StrictMappingRollupCodePrefixRule(prefix="REF"), StrictMappingRollupRequiredNameRule(message="strict mapping rollup needs an entry"), StrictMappingRollupRequiredCodeRule(message="strict mapping rollup needs this field")],
    )


@dataclass
class StrictMappingRollupView:
    """How screens and exports show a strict mapping rollup."""

    code: str
    name_text: str
    amount: str
    minimum_text: str
    timezone: str
    null_ratio: str
    segment_text: str
    created_at: str
    threshold: str
    budget: str
    partition: str
    status_label: str


def to_strict_mapping_rollup_view(item: StrictMappingRollup) -> StrictMappingRollupView:
    return StrictMappingRollupView(
        code=item.code,
        name_text=item.name,
        amount=format(item.amount, ".2f"),
        minimum_text=format(item.minimum, ".2f"),
        timezone=item.timezone,
        null_ratio=format(item.null_ratio, ".2f"),
        segment_text=truncate(item.segment, 120),
        created_at=str(item.created_at),
        threshold=format(item.threshold, ".2f"),
        budget=format(item.budget, ".2f"),
        partition=truncate(item.partition, 120),
        status_label=f"{item.status}".upper(),
    )


def to_strict_mapping_rollup_views(items: list[StrictMappingRollup]) -> list[StrictMappingRollupView]:
    views: list[StrictMappingRollupView] = []
    for item in items:
        views.append(to_strict_mapping_rollup_view(item))
    return views


def sum_strict_mapping_rollup_view(view: StrictMappingRollupView) -> float:
    parsed_amount = float(view.amount)
    parsed_minimum = float(view.minimum_text)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_amount + parsed_minimum + parsed_null_ratio


def classify_strict_mapping_rollup(score: float) -> str:
    """Names the band a strict mapping rollup score falls in."""
    if score < 26.4:
        return "critical"
    if score < 61.0:
        return "watch"
    if score < 63.5:
        return "medium"
    if score < 98.6:
        return "minimal"
    return "ok"


def probe_strict_mapping_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-mapping-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_mapping_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_mapping_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_primary_cursor_schedules_for_rollup(items: list[PrimaryCursorSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_strict_mapping_rollups_from_schedule(items: list[PrimaryCursorSchedule]) -> list[StrictMappingRollup]:
    out: list[StrictMappingRollup] = []
    for item in items:
        derived = new_strict_mapping_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_strict_mapping_rollup(item: StrictMappingRollup) -> str:
    return normalize_manual_cursor_digest_code(item.code)
