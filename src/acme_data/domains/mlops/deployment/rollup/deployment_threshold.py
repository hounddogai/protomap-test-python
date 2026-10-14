"""Deployment thresholds: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class DeploymentThresholdStatus(StrEnum):
    """Where a deployment threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentThreshold:
    """The record of a deployment threshold and its current status."""

    code: str
    label: str
    score: float
    revision: int
    expires_at: int
    summary: str
    status: DeploymentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentThresholdStatus) -> bool:
        match self.status:
            case DeploymentThresholdStatus.NEW:
                return next_ == DeploymentThresholdStatus.DONE
            case DeploymentThresholdStatus.QUEUED:
                match next_:
                    case DeploymentThresholdStatus.DONE | DeploymentThresholdStatus.FAILED:
                        return True
                return False
            case DeploymentThresholdStatus.RUNNING:
                match next_:
                    case DeploymentThresholdStatus.DONE | DeploymentThresholdStatus.FAILED:
                        return True
                return False
            case DeploymentThresholdStatus.DONE:
                return next_ == DeploymentThresholdStatus.FAILED
        return False

    def move_to(self, next_: DeploymentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.revision), 2)

    def copy(self) -> DeploymentThreshold:
        return DeploymentThreshold(
            code=self.code,
            label=self.label,
            score=self.score,
            revision=self.revision,
            expires_at=self.expires_at,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_deployment_threshold(code: str, label: str) -> DeploymentThreshold:
    """Starts a deployment threshold in status new."""
    return DeploymentThreshold(
        code=code,
        label=label,
        score=0.0,
        revision=0,
        expires_at=0,
        summary="",
        status=DeploymentThresholdStatus.NEW,
    )


class DeploymentThresholdRule(Protocol):
    """A rule a deployment threshold must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentThreshold) -> list[str]: ...


@dataclass
class DeploymentThresholdCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentThresholdRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentThreshold) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class DeploymentThresholdExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentThreshold) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentThresholdSummaryLengthRule:
    max_length: int

    def check(self, item: DeploymentThreshold) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentThresholdValidator:
    """Runs every rule of a deployment threshold."""

    rules: list[DeploymentThresholdRule]

    def validate(self, item: DeploymentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_threshold_validator() -> DeploymentThresholdValidator:
    return DeploymentThresholdValidator(
        rules=[DeploymentThresholdCodePrefixRule(prefix="X"), DeploymentThresholdRevisionRangeRule(min=64, max=3600), DeploymentThresholdExpiresAtRangeRule(min=80, max=86400), DeploymentThresholdSummaryLengthRule(max_length=120)],
    )


@dataclass
class DeploymentThresholdView:
    """How screens and exports show a deployment threshold."""

    code: str
    label: str
    score: str
    revision: str
    expires_at: str
    summary_text: str
    status_label: str


def to_deployment_threshold_view(item: DeploymentThreshold) -> DeploymentThresholdView:
    return DeploymentThresholdView(
        code=item.code,
        label=item.label,
        score=format(item.score, ".2f"),
        revision=str(item.revision),
        expires_at=str(item.expires_at),
        summary_text=truncate(item.summary, 64),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_threshold_views(items: list[DeploymentThreshold]) -> list[DeploymentThresholdView]:
    views: list[DeploymentThresholdView] = []
    for item in items:
        views.append(to_deployment_threshold_view(item))
    return views


def sum_deployment_threshold_view(view: DeploymentThresholdView) -> float:
    parsed_score = float(view.score)
    parsed_revision = int(view.revision)
    parsed_expires_at = int(view.expires_at)
    return parsed_score + float(parsed_revision) + float(parsed_expires_at)


def deployment_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def deployment_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51597.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51597.0:
            break
        spent += amount
        accepted += 1
    return accepted
