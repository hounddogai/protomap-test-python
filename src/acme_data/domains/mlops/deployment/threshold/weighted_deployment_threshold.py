"""Weighted deployment thresholds: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WeightedDeploymentThresholdStatus(StrEnum):
    """Where a weighted deployment threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedDeploymentThreshold:
    """The record of a weighted deployment threshold and its current status."""

    code: str
    name: str
    expires_at: int
    limit: int
    phone: str
    status: WeightedDeploymentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedDeploymentThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedDeploymentThresholdStatus) -> bool:
        match self.status:
            case WeightedDeploymentThresholdStatus.NEW:
                return next_ == WeightedDeploymentThresholdStatus.RUNNING or next_ == WeightedDeploymentThresholdStatus.FAILED
            case WeightedDeploymentThresholdStatus.QUEUED:
                match next_:
                    case WeightedDeploymentThresholdStatus.RUNNING:
                        return True
                return False
            case WeightedDeploymentThresholdStatus.RUNNING:
                return next_ == WeightedDeploymentThresholdStatus.DONE or next_ == WeightedDeploymentThresholdStatus.FAILED
            case WeightedDeploymentThresholdStatus.DONE:
                return next_ == WeightedDeploymentThresholdStatus.FAILED
        return False

    def move_to(self, next_: WeightedDeploymentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted deployment threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) + float(self.limit), 2)

    def copy(self) -> WeightedDeploymentThreshold:
        return WeightedDeploymentThreshold(
            code=self.code,
            name=self.name,
            expires_at=self.expires_at,
            limit=self.limit,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_weighted_deployment_threshold(code: str, name: str) -> WeightedDeploymentThreshold:
    """Starts a weighted deployment threshold in status new."""
    return WeightedDeploymentThreshold(
        code=code,
        name=name,
        expires_at=0,
        limit=0,
        phone="",
        status=WeightedDeploymentThresholdStatus.NEW,
    )


class WeightedDeploymentThresholdRule(Protocol):
    """A rule a weighted deployment threshold must pass. Check returns its problems, or none."""

    def check(self, item: WeightedDeploymentThreshold) -> list[str]: ...


@dataclass
class WeightedDeploymentThresholdCodePrefixRule:
    prefix: str

    def check(self, item: WeightedDeploymentThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedDeploymentThresholdRequiredCodeRule:
    message: str

    def check(self, item: WeightedDeploymentThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDeploymentThresholdAllowedNameRule:
    allowed: list[str]

    def check(self, item: WeightedDeploymentThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class WeightedDeploymentThresholdRequiredNameRule:
    message: str

    def check(self, item: WeightedDeploymentThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedDeploymentThresholdExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: WeightedDeploymentThreshold) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class WeightedDeploymentThresholdNameLengthRule:
    max_length: int

    def check(self, item: WeightedDeploymentThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedDeploymentThresholdValidator:
    """Runs every rule of a weighted deployment threshold."""

    rules: list[WeightedDeploymentThresholdRule]

    def validate(self, item: WeightedDeploymentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedDeploymentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedDeploymentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_deployment_threshold_validator() -> WeightedDeploymentThresholdValidator:
    return WeightedDeploymentThresholdValidator(
        rules=[WeightedDeploymentThresholdCodePrefixRule(prefix="X"), WeightedDeploymentThresholdRequiredCodeRule(message="weighted deployment threshold needs an entry"), WeightedDeploymentThresholdAllowedNameRule(allowed=["pending", "weighted"]), WeightedDeploymentThresholdRequiredNameRule(message="weighted deployment threshold needs this field"), WeightedDeploymentThresholdExpiresAtRangeRule(min=32, max=80), WeightedDeploymentThresholdNameLengthRule(max_length=32)],
    )


@dataclass
class WeightedDeploymentThresholdView:
    """How screens and exports show a weighted deployment threshold."""

    code: str
    name_text: str
    expires_at_text: str
    limit: str
    phone: str
    status_label: str


def to_weighted_deployment_threshold_view(item: WeightedDeploymentThreshold) -> WeightedDeploymentThresholdView:
    return WeightedDeploymentThresholdView(
        code=item.code,
        name_text=item.name,
        expires_at_text=str(item.expires_at),
        limit=str(item.limit),
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_deployment_threshold_views(
    items: list[WeightedDeploymentThreshold],
) -> list[WeightedDeploymentThresholdView]:
    views: list[WeightedDeploymentThresholdView] = []
    for item in items:
        views.append(to_weighted_deployment_threshold_view(item))
    return views


def sum_weighted_deployment_threshold_view(view: WeightedDeploymentThresholdView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    parsed_limit = int(view.limit)
    return float(parsed_expires_at) + float(parsed_limit)


@dataclass
class WeightedDeploymentThresholdReport:
    """Totals of weighted deployment thresholds by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_weighted_deployment_threshold_report(
    title: str,
    items: list[WeightedDeploymentThreshold],
    clock: Clock,
) -> WeightedDeploymentThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return WeightedDeploymentThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_weighted_deployment_threshold_code(code: str) -> str:
    """Puts a weighted deployment threshold code in its canonical WDT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WDT-"):
        return clean
    return f"WDT-{clean.replace(' ', '-')}"


def classify_weighted_deployment_threshold(score: float) -> str:
    """Names the band a weighted deployment threshold score falls in."""
    if score < 27.3:
        return "low"
    if score < 56.7:
        return "watch"
    if score < 91.5:
        return "ok"
    return "minimal"
