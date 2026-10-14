"""Shadow groups: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.variance.rollback_threshold import (
    RollbackThreshold,
    rollback_threshold_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class ShadowGroupStatus(StrEnum):
    """Where a shadow group is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ShadowGroup:
    """A shadow group. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    grace_days: int
    created_at: int
    capacity: int
    locale: str
    status: ShadowGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowGroupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ShadowGroupStatus) -> bool:
        match self.status:
            case ShadowGroupStatus.NEW:
                return next_ == ShadowGroupStatus.FAILED
            case ShadowGroupStatus.QUEUED:
                match next_:
                    case ShadowGroupStatus.RUNNING | ShadowGroupStatus.FAILED:
                        return True
                return False
            case ShadowGroupStatus.RUNNING:
                return next_ == ShadowGroupStatus.DONE or next_ == ShadowGroupStatus.FAILED
            case ShadowGroupStatus.DONE:
                return next_ == ShadowGroupStatus.FAILED
        return False

    def move_to(self, next_: ShadowGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_value(self) -> float:
        return round(float(self.created_at) + float(self.grace_days), 2)

    def copy(self) -> ShadowGroup:
        return ShadowGroup(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            grace_days=self.grace_days,
            created_at=self.created_at,
            capacity=self.capacity,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_shadow_group(code: str, label: str) -> ShadowGroup:
    """Starts a shadow group in status new."""
    return ShadowGroup(
        code=code,
        label=label,
        job_id="",
        grace_days=0,
        created_at=0,
        capacity=0,
        locale="",
        status=ShadowGroupStatus.NEW,
    )


class ShadowGroupRule(Protocol):
    """A rule a shadow group must pass. Check returns its problems, or none."""

    def check(self, item: ShadowGroup) -> list[str]: ...


@dataclass
class ShadowGroupRequiredJobIdRule:
    message: str

    def check(self, item: ShadowGroup) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowGroupRequiredCodeRule:
    message: str

    def check(self, item: ShadowGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowGroupLocaleLengthRule:
    max_length: int

    def check(self, item: ShadowGroup) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowGroupRequiredLocaleRule:
    message: str

    def check(self, item: ShadowGroup) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowGroupValidator:
    """Runs every rule of a shadow group."""

    rules: list[ShadowGroupRule]

    def validate(self, item: ShadowGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_group_validator() -> ShadowGroupValidator:
    return ShadowGroupValidator(
        rules=[ShadowGroupRequiredJobIdRule(message="shadow group needs an entry"), ShadowGroupRequiredCodeRule(message="shadow group needs a value"), ShadowGroupLocaleLengthRule(max_length=16), ShadowGroupRequiredLocaleRule(message="shadow group needs an entry")],
    )


class ShadowGroupModifier(Protocol):
    """One step of the shadow group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowGroup, value: float) -> float: ...


@dataclass
class RoundingShadowGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ShadowGroupGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: ShadowGroup, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class PercentShadowGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowGroupEngine:
    """Runs the shadow group steps in order and keeps a trace of each."""

    steps: list[ShadowGroupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ShadowGroup) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ShadowGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_shadow_group_engine() -> ShadowGroupEngine:
    return ShadowGroupEngine(
        steps=[RoundingShadowGroupAdjuster(step=0.25), ShadowGroupGraceDaysOffsetAdjuster(weight=0.71), PercentShadowGroupAdjuster(percent=-4.0)],
        trace=[],
        floor=0.3,
        ceiling=6078.9,
    )


@dataclass
class ShadowGroupView:
    """How screens and exports show a shadow group."""

    code: str
    label: str
    job_id: str
    grace_days: str
    created_at_text: str
    capacity: str
    locale: str
    status_label: str


def to_shadow_group_view(item: ShadowGroup) -> ShadowGroupView:
    return ShadowGroupView(
        code=item.code,
        label=truncate(item.label, 80),
        job_id=item.job_id,
        grace_days=str(item.grace_days),
        created_at_text=str(item.created_at),
        capacity=str(item.capacity),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_group_views(items: list[ShadowGroup]) -> list[ShadowGroupView]:
    views: list[ShadowGroupView] = []
    for item in items:
        views.append(to_shadow_group_view(item))
    return views


def sum_shadow_group_view(view: ShadowGroupView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_created_at = int(view.created_at_text)
    parsed_capacity = int(view.capacity)
    return float(parsed_grace_days) + float(parsed_created_at) + float(parsed_capacity)


def merge_shadow_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def shadow_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def shadow_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rollback_thresholds_for_group(items: list[RollbackThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_shadow_groups_from_threshold(items: list[RollbackThreshold]) -> list[ShadowGroup]:
    out: list[ShadowGroup] = []
    for item in items:
        derived = new_shadow_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_shadow_group(item: ShadowGroup) -> str:
    return rollback_threshold_bucket(item.weighted_value())
