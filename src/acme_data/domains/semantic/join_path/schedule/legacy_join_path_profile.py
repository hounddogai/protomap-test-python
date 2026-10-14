"""Legacy join path profiles: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.override_item.view_forecast import ViewForecast
from acme_data.domains.semantic.view.override_item.view_override import view_override_weight
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class LegacyJoinPathProfileStatus(StrEnum):
    """Where a legacy join path profile is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyJoinPathProfile:
    """One legacy join path profile, with what the planners need to act on it."""

    code: str
    name: str
    partition: str
    notes: str
    priority: int
    row_count: int
    rate: float
    status: LegacyJoinPathProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyJoinPathProfileStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyJoinPathProfileStatus) -> bool:
        match self.status:
            case LegacyJoinPathProfileStatus.OPEN:
                match next_:
                    case LegacyJoinPathProfileStatus.IN_REVIEW | LegacyJoinPathProfileStatus.RESOLVED:
                        return True
                return False
            case LegacyJoinPathProfileStatus.IN_REVIEW:
                match next_:
                    case LegacyJoinPathProfileStatus.RESOLVED | LegacyJoinPathProfileStatus.REOPENED:
                        return True
                return False
            case LegacyJoinPathProfileStatus.RESOLVED:
                return next_ == LegacyJoinPathProfileStatus.ARCHIVED
            case LegacyJoinPathProfileStatus.REOPENED:
                return next_ == LegacyJoinPathProfileStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyJoinPathProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy join path profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'legacy join path profile'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.priority) + self.rate, 2)

    def copy(self) -> LegacyJoinPathProfile:
        return LegacyJoinPathProfile(
            code=self.code,
            name=self.name,
            partition=self.partition,
            notes=self.notes,
            priority=self.priority,
            row_count=self.row_count,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_join_path_profile(code: str, name: str) -> LegacyJoinPathProfile:
    """Starts a legacy join path profile in status open."""
    return LegacyJoinPathProfile(
        code=code,
        name=name,
        partition="",
        notes="",
        priority=0,
        row_count=0,
        rate=0.0,
        status=LegacyJoinPathProfileStatus.OPEN,
    )


class LegacyJoinPathProfileRule(Protocol):
    """A rule a legacy join path profile must pass. Check returns its problems, or none."""

    def check(self, item: LegacyJoinPathProfile) -> list[str]: ...


@dataclass
class LegacyJoinPathProfileCodeLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathProfilePartitionLengthRule:
    max_length: int

    def check(self, item: LegacyJoinPathProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyJoinPathProfilePriorityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyJoinPathProfile) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyJoinPathProfileValidator:
    """Runs every rule of a legacy join path profile."""

    rules: list[LegacyJoinPathProfileRule]

    def validate(self, item: LegacyJoinPathProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyJoinPathProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyJoinPathProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_join_path_profile_validator() -> LegacyJoinPathProfileValidator:
    return LegacyJoinPathProfileValidator(
        rules=[LegacyJoinPathProfileCodeLengthRule(max_length=255), LegacyJoinPathProfilePartitionLengthRule(max_length=3600), LegacyJoinPathProfilePriorityRangeRule(min=16, max=255)],
    )


class LegacyJoinPathProfileFactor(Protocol):
    """One step of the legacy join path profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyJoinPathProfile, value: float) -> float: ...


@dataclass
class FlaggedLegacyJoinPathProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyJoinPathProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentLegacyJoinPathProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyJoinPathProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyJoinPathProfileAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyJoinPathProfile, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyJoinPathProfileEngine:
    """Runs the legacy join path profile steps in order and keeps a trace of each."""

    steps: list[LegacyJoinPathProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyJoinPathProfile) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[LegacyJoinPathProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_join_path_profile_engine(flags: Registry) -> LegacyJoinPathProfileEngine:
    return LegacyJoinPathProfileEngine(
        steps=[FlaggedLegacyJoinPathProfileAdjuster(flags=flags, flag="legacy-join-path-profile-global", percent=-3.4), PercentLegacyJoinPathProfileAdjuster(percent=2.0), CapLegacyJoinPathProfileAdjuster(cap=37522.0)],
        trace=[],
        floor=1.5,
        ceiling=26891.2,
    )


@dataclass
class LegacyJoinPathProfileView:
    """How screens and exports show a legacy join path profile."""

    code_text: str
    name: str
    partition: str
    notes: str
    priority: str
    row_count: str
    rate_text: str
    status_label: str


def to_legacy_join_path_profile_view(item: LegacyJoinPathProfile) -> LegacyJoinPathProfileView:
    return LegacyJoinPathProfileView(
        code_text=item.code,
        name=item.name,
        partition=item.partition,
        notes=item.notes,
        priority=str(item.priority),
        row_count=str(item.row_count),
        rate_text=format(item.rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_join_path_profile_views(items: list[LegacyJoinPathProfile]) -> list[LegacyJoinPathProfileView]:
    views: list[LegacyJoinPathProfileView] = []
    for item in items:
        views.append(to_legacy_join_path_profile_view(item))
    return views


def sum_legacy_join_path_profile_view(view: LegacyJoinPathProfileView) -> float:
    parsed_priority = int(view.priority)
    parsed_row_count = int(view.row_count)
    parsed_rate = float(view.rate_text)
    return float(parsed_priority) + float(parsed_row_count) + parsed_rate


def legacy_join_path_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def legacy_join_path_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61061.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61061.0:
            break
        spent += amount
        accepted += 1
    return accepted


def legacy_join_path_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_join_path_profile(score: float) -> str:
    """Names the band a legacy join path profile score falls in."""
    if score < 28.2:
        return "high"
    if score < 30.4:
        return "elevated"
    if score < 46.2:
        return "watch"
    return "minimal"


def summarize_view_forecasts_for_profile(items: list[ViewForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_join_path_profiles_from_forecast(items: list[ViewForecast]) -> list[LegacyJoinPathProfile]:
    out: list[LegacyJoinPathProfile] = []
    for item in items:
        derived = new_legacy_join_path_profile(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_legacy_join_path_profile(item: LegacyJoinPathProfile) -> float:
    return view_override_weight(6, True)
