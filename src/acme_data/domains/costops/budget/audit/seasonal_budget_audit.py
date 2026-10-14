"""Seasonal budget audits: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class SeasonalBudgetAuditStatus(StrEnum):
    """Where a seasonal budget audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalBudgetAudit:
    """One seasonal budget audit, with what the planners need to act on it."""

    code: str
    label: str
    row_count: int
    feature_name: str
    created_at: int
    threshold: float
    channel: str
    source: str
    status: SeasonalBudgetAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalBudgetAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalBudgetAuditStatus) -> bool:
        match self.status:
            case SeasonalBudgetAuditStatus.CREATED:
                return next_ == SeasonalBudgetAuditStatus.VALIDATED
            case SeasonalBudgetAuditStatus.VALIDATED:
                return next_ == SeasonalBudgetAuditStatus.PUBLISHED or next_ == SeasonalBudgetAuditStatus.RETIRED
            case SeasonalBudgetAuditStatus.PUBLISHED:
                match next_:
                    case SeasonalBudgetAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalBudgetAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal budget audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def effective_volume(self) -> float:
        return round(float(self.row_count) + self.threshold, 2)

    def copy(self) -> SeasonalBudgetAudit:
        return SeasonalBudgetAudit(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            feature_name=self.feature_name,
            created_at=self.created_at,
            threshold=self.threshold,
            channel=self.channel,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_seasonal_budget_audit(code: str, label: str) -> SeasonalBudgetAudit:
    """Starts a seasonal budget audit in status created."""
    return SeasonalBudgetAudit(
        code=code,
        label=label,
        row_count=0,
        feature_name="",
        created_at=0,
        threshold=0.0,
        channel="",
        source="",
        status=SeasonalBudgetAuditStatus.CREATED,
    )


class SeasonalBudgetAuditRule(Protocol):
    """A rule a seasonal budget audit must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalBudgetAudit) -> list[str]: ...


@dataclass
class SeasonalBudgetAuditRequiredCodeRule:
    message: str

    def check(self, item: SeasonalBudgetAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetAuditRequiredLabelRule:
    message: str

    def check(self, item: SeasonalBudgetAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalBudgetAuditCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalBudgetAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalBudgetAuditCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalBudgetAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalBudgetAuditThresholdRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalBudgetAudit) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class SeasonalBudgetAuditValidator:
    """Runs every rule of a seasonal budget audit."""

    rules: list[SeasonalBudgetAuditRule]

    def validate(self, item: SeasonalBudgetAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalBudgetAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalBudgetAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_budget_audit_validator() -> SeasonalBudgetAuditValidator:
    return SeasonalBudgetAuditValidator(
        rules=[SeasonalBudgetAuditRequiredCodeRule(message="seasonal budget audit needs an entry"), SeasonalBudgetAuditRequiredLabelRule(message="seasonal budget audit needs an entry"), SeasonalBudgetAuditCodePrefixRule(prefix="REF"), SeasonalBudgetAuditCodeLengthRule(max_length=86400), SeasonalBudgetAuditThresholdRangeRule(min=6.2, max=2854.8)],
    )


@dataclass
class SeasonalBudgetAuditView:
    """How screens and exports show a seasonal budget audit."""

    code_text: str
    label: str
    row_count: str
    feature_name_text: str
    created_at: str
    threshold: str
    channel: str
    source_text: str
    status_label: str


def to_seasonal_budget_audit_view(item: SeasonalBudgetAudit) -> SeasonalBudgetAuditView:
    return SeasonalBudgetAuditView(
        code_text=item.code,
        label=item.label,
        row_count=str(item.row_count),
        feature_name_text=item.feature_name,
        created_at=str(item.created_at),
        threshold=format(item.threshold, ".2f"),
        channel=item.channel,
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_budget_audit_views(items: list[SeasonalBudgetAudit]) -> list[SeasonalBudgetAuditView]:
    views: list[SeasonalBudgetAuditView] = []
    for item in items:
        views.append(to_seasonal_budget_audit_view(item))
    return views


def sum_seasonal_budget_audit_view(view: SeasonalBudgetAuditView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_created_at = int(view.created_at)
    parsed_threshold = float(view.threshold)
    return float(parsed_row_count) + float(parsed_created_at) + parsed_threshold


def probe_seasonal_budget_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-budget-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_seasonal_budget_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
