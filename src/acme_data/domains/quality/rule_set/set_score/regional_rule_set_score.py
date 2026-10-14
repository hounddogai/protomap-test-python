"""Regional rule set scores: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalRuleSetScoreStatus(StrEnum):
    """Where a regional rule set score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalRuleSetScore:
    """One regional rule set score, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    category: str
    sequence: int
    notes: str
    updated_at: int
    bytes_scanned: int
    status: RegionalRuleSetScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalRuleSetScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalRuleSetScoreStatus) -> bool:
        match self.status:
            case RegionalRuleSetScoreStatus.PLANNED:
                match next_:
                    case RegionalRuleSetScoreStatus.CANCELLED:
                        return True
                return False
            case RegionalRuleSetScoreStatus.SCHEDULED:
                match next_:
                    case RegionalRuleSetScoreStatus.IN_PROGRESS | RegionalRuleSetScoreStatus.CANCELLED:
                        return True
                return False
            case RegionalRuleSetScoreStatus.IN_PROGRESS:
                match next_:
                    case RegionalRuleSetScoreStatus.COMPLETED:
                        return True
                return False
            case RegionalRuleSetScoreStatus.COMPLETED:
                match next_:
                    case RegionalRuleSetScoreStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalRuleSetScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional rule set score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{'regional rule set score'} {self.code}"

    def adjusted_load(self) -> float:
        return round(float(self.updated_at) + float(self.version), 2)

    def copy(self) -> RegionalRuleSetScore:
        return RegionalRuleSetScore(
            code=self.code,
            name=self.name,
            version=self.version,
            category=self.category,
            sequence=self.sequence,
            notes=self.notes,
            updated_at=self.updated_at,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_regional_rule_set_score(code: str, name: str) -> RegionalRuleSetScore:
    """Starts a regional rule set score in status planned."""
    return RegionalRuleSetScore(
        code=code,
        name=name,
        version=0,
        category="",
        sequence=0,
        notes="",
        updated_at=0,
        bytes_scanned=0,
        status=RegionalRuleSetScoreStatus.PLANNED,
    )


class RegionalRuleSetScoreRule(Protocol):
    """A rule a regional rule set score must pass. Check returns its problems, or none."""

    def check(self, item: RegionalRuleSetScore) -> list[str]: ...


@dataclass
class RegionalRuleSetScoreVersionRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRuleSetScore) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class RegionalRuleSetScoreUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalRuleSetScore) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RegionalRuleSetScoreCodePrefixRule:
    prefix: str

    def check(self, item: RegionalRuleSetScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalRuleSetScoreCategoryLengthRule:
    max_length: int

    def check(self, item: RegionalRuleSetScore) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalRuleSetScoreRequiredNotesRule:
    message: str

    def check(self, item: RegionalRuleSetScore) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalRuleSetScoreValidator:
    """Runs every rule of a regional rule set score."""

    rules: list[RegionalRuleSetScoreRule]

    def validate(self, item: RegionalRuleSetScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalRuleSetScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalRuleSetScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_rule_set_score_validator() -> RegionalRuleSetScoreValidator:
    return RegionalRuleSetScoreValidator(
        rules=[RegionalRuleSetScoreVersionRangeRule(min=255, max=86400), RegionalRuleSetScoreUpdatedAtRangeRule(min=120, max=1000), RegionalRuleSetScoreCodePrefixRule(prefix="Q"), RegionalRuleSetScoreCategoryLengthRule(max_length=64), RegionalRuleSetScoreRequiredNotesRule(message="regional rule set score needs this field")],
    )


@dataclass
class RegionalRuleSetScoreView:
    """How screens and exports show a regional rule set score."""

    code_text: str
    name_text: str
    version: str
    category_text: str
    sequence: str
    notes: str
    updated_at: str
    bytes_scanned_text: str
    status_label: str


def to_regional_rule_set_score_view(item: RegionalRuleSetScore) -> RegionalRuleSetScoreView:
    return RegionalRuleSetScoreView(
        code_text=item.code,
        name_text=item.name,
        version=str(item.version),
        category_text=item.category,
        sequence=str(item.sequence),
        notes=truncate(item.notes, 40),
        updated_at=str(item.updated_at),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_regional_rule_set_score_views(items: list[RegionalRuleSetScore]) -> list[RegionalRuleSetScoreView]:
    views: list[RegionalRuleSetScoreView] = []
    for item in items:
        views.append(to_regional_rule_set_score_view(item))
    return views


def sum_regional_rule_set_score_view(view: RegionalRuleSetScoreView) -> float:
    parsed_version = int(view.version)
    parsed_sequence = int(view.sequence)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_version) + float(parsed_sequence) + float(parsed_updated_at)


def probe_regional_rule_set_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-rule-set-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_regional_rule_set_score(score: float) -> str:
    """Names the band a regional rule set score score falls in."""
    if score < 2.8:
        return "critical"
    if score < 42.7:
        return "low"
    if score < 99.9:
        return "elevated"
    return "minimal"
