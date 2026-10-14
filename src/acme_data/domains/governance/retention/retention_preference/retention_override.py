"""Retention overrides: the record, its validation rules, views, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.retention_batch.capped_retention_score import (
    capped_retention_score_weight,
)
from acme_data.domains.governance.retention.retention_batch.pending_retention_batch import PendingRetentionBatch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RetentionOverrideStatus(StrEnum):
    """Where a retention override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RetentionOverride:
    """One retention override, with what the planners need to act on it."""

    code: str
    name: str
    cost: float
    country: str
    priority: int
    title: str
    status: RetentionOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RetentionOverrideStatus) -> bool:
        match self.status:
            case RetentionOverrideStatus.IDLE:
                return next_ == RetentionOverrideStatus.DRAINING
            case RetentionOverrideStatus.WARMING:
                match next_:
                    case RetentionOverrideStatus.READY | RetentionOverrideStatus.STOPPED:
                        return True
                return False
            case RetentionOverrideStatus.READY:
                match next_:
                    case RetentionOverrideStatus.DRAINING:
                        return True
                return False
            case RetentionOverrideStatus.DRAINING:
                return next_ == RetentionOverrideStatus.STOPPED
        return False

    def move_to(self, next_: RetentionOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'retention override'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.cost * float(self.priority), 2)

    def copy(self) -> RetentionOverride:
        return RetentionOverride(
            code=self.code,
            name=self.name,
            cost=self.cost,
            country=self.country,
            priority=self.priority,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_retention_override(code: str, name: str) -> RetentionOverride:
    """Starts a retention override in status idle."""
    return RetentionOverride(
        code=code,
        name=name,
        cost=0.0,
        country="",
        priority=0,
        title="",
        status=RetentionOverrideStatus.IDLE,
    )


class RetentionOverrideRule(Protocol):
    """A rule a retention override must pass. Check returns its problems, or none."""

    def check(self, item: RetentionOverride) -> list[str]: ...


@dataclass
class RetentionOverrideCountryLengthRule:
    max_length: int

    def check(self, item: RetentionOverride) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionOverrideRequiredNameRule:
    message: str

    def check(self, item: RetentionOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionOverrideTitleLengthRule:
    max_length: int

    def check(self, item: RetentionOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionOverrideCodeLengthRule:
    max_length: int

    def check(self, item: RetentionOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionOverrideRequiredCodeRule:
    message: str

    def check(self, item: RetentionOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionOverrideValidator:
    """Runs every rule of a retention override."""

    rules: list[RetentionOverrideRule]

    def validate(self, item: RetentionOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RetentionOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_override_validator() -> RetentionOverrideValidator:
    return RetentionOverrideValidator(
        rules=[RetentionOverrideCountryLengthRule(max_length=1000), RetentionOverrideRequiredNameRule(message="retention override needs a value"), RetentionOverrideTitleLengthRule(max_length=16), RetentionOverrideCodeLengthRule(max_length=86400), RetentionOverrideRequiredCodeRule(message="retention override needs an entry")],
    )


@dataclass
class RetentionOverrideView:
    """How screens and exports show a retention override."""

    code: str
    name: str
    cost_text: str
    country_text: str
    priority: str
    title: str
    status_label: str


def to_retention_override_view(item: RetentionOverride) -> RetentionOverrideView:
    return RetentionOverrideView(
        code=item.code,
        name=item.name,
        cost_text=format(item.cost, ".2f"),
        country_text=item.country,
        priority=str(item.priority),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_retention_override_views(items: list[RetentionOverride]) -> list[RetentionOverrideView]:
    views: list[RetentionOverrideView] = []
    for item in items:
        views.append(to_retention_override_view(item))
    return views


def sum_retention_override_view(view: RetentionOverrideView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_priority = int(view.priority)
    return parsed_cost + float(parsed_priority)


@dataclass
class RetentionOverrideReport:
    """Totals of retention overrides by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_retention_override_report(
    title: str,
    items: list[RetentionOverride],
    clock: Clock,
) -> RetentionOverrideReport:
    groups: dict[str, list[RetentionOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RetentionOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return RetentionOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def retention_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_retention_override(score: float) -> str:
    """Names the band a retention override score falls in."""
    if score < 9.8:
        return "medium"
    if score < 62.8:
        return "minimal"
    if score < 93.6:
        return "elevated"
    return "critical"


def probe_retention_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("retention-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_retention_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_retention_batches_for_override(items: list[PendingRetentionBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_value()
    return totals


def derive_retention_overrides_from_batch(items: list[PendingRetentionBatch]) -> list[RetentionOverride]:
    out: list[RetentionOverride] = []
    for item in items:
        derived = new_retention_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_retention_override_extra(item: RetentionOverride) -> float:
    return capped_retention_score_weight(4, True)
