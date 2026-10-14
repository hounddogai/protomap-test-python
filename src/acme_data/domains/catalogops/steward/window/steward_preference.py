"""Steward preferences: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StewardPreferenceStatus(StrEnum):
    """Where a steward preference is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StewardPreference:
    """A steward preference. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    feature_name: str
    channel: str
    summary: str
    weight: float
    description: str
    status: StewardPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardPreferenceStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StewardPreferenceStatus) -> bool:
        match self.status:
            case StewardPreferenceStatus.PLANNED:
                return next_ == StewardPreferenceStatus.SCHEDULED
            case StewardPreferenceStatus.SCHEDULED:
                return next_ == StewardPreferenceStatus.IN_PROGRESS or next_ == StewardPreferenceStatus.CANCELLED
            case StewardPreferenceStatus.IN_PROGRESS:
                return next_ == StewardPreferenceStatus.COMPLETED or next_ == StewardPreferenceStatus.CANCELLED
            case StewardPreferenceStatus.COMPLETED:
                return next_ == StewardPreferenceStatus.CANCELLED
        return False

    def move_to(self, next_: StewardPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.row_count) - self.weight, 2)

    def copy(self) -> StewardPreference:
        return StewardPreference(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            feature_name=self.feature_name,
            channel=self.channel,
            summary=self.summary,
            weight=self.weight,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_steward_preference(code: str, label: str) -> StewardPreference:
    """Starts a steward preference in status planned."""
    return StewardPreference(
        code=code,
        label=label,
        row_count=0,
        feature_name="",
        channel="",
        summary="",
        weight=0.0,
        description="",
        status=StewardPreferenceStatus.PLANNED,
    )


class StewardPreferenceRule(Protocol):
    """A rule a steward preference must pass. Check returns its problems, or none."""

    def check(self, item: StewardPreference) -> list[str]: ...


@dataclass
class StewardPreferenceFeatureNameLengthRule:
    max_length: int

    def check(self, item: StewardPreference) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardPreferenceRequiredLabelRule:
    message: str

    def check(self, item: StewardPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardPreferenceRowCountRangeRule:
    min: int
    max: int

    def check(self, item: StewardPreference) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class StewardPreferenceLabelLengthRule:
    max_length: int

    def check(self, item: StewardPreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardPreferenceRequiredCodeRule:
    message: str

    def check(self, item: StewardPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: StewardPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardPreferenceValidator:
    """Runs every rule of a steward preference."""

    rules: list[StewardPreferenceRule]

    def validate(self, item: StewardPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_preference_validator() -> StewardPreferenceValidator:
    return StewardPreferenceValidator(
        rules=[StewardPreferenceFeatureNameLengthRule(max_length=120), StewardPreferenceRequiredLabelRule(message="steward preference needs an entry"), StewardPreferenceRowCountRangeRule(min=16, max=86400), StewardPreferenceLabelLengthRule(max_length=80), StewardPreferenceRequiredCodeRule(message="steward preference needs an entry"), StewardPreferenceCodeLengthRule(max_length=86400)],
    )


@dataclass
class StewardPreferenceView:
    """How screens and exports show a steward preference."""

    code_text: str
    label: str
    row_count_text: str
    feature_name: str
    channel: str
    summary_text: str
    weight: str
    description_text: str
    status_label: str


def to_steward_preference_view(item: StewardPreference) -> StewardPreferenceView:
    return StewardPreferenceView(
        code_text=item.code,
        label=truncate(item.label, 120),
        row_count_text=str(item.row_count),
        feature_name=item.feature_name,
        channel=truncate(item.channel, 64),
        summary_text=truncate(item.summary, 80),
        weight=format(item.weight, ".2f"),
        description_text=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_steward_preference_views(items: list[StewardPreference]) -> list[StewardPreferenceView]:
    views: list[StewardPreferenceView] = []
    for item in items:
        views.append(to_steward_preference_view(item))
    return views


def sum_steward_preference_view(view: StewardPreferenceView) -> float:
    parsed_row_count = int(view.row_count_text)
    parsed_weight = float(view.weight)
    return float(parsed_row_count) + parsed_weight


@dataclass
class StewardPreferenceReport:
    """Totals of steward preferences by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_steward_preference_report(
    title: str,
    items: list[StewardPreference],
    clock: Clock,
) -> StewardPreferenceReport:
    groups: dict[str, list[StewardPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StewardPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return StewardPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_steward_preference_code(code: str) -> str:
    """Puts a steward preference code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def probe_steward_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("steward-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_steward_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
