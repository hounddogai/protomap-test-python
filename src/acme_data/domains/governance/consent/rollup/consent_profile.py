"""Consent profiles: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentProfileStatus(StrEnum):
    """Where a consent profile is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentProfile:
    """A consent profile. Its code is unique within a tenant."""

    code: str
    name: str
    cost: float
    title: str
    category: str
    duration_minutes: int
    status: ConsentProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentProfileStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentProfileStatus) -> bool:
        match self.status:
            case ConsentProfileStatus.PLANNED:
                return next_ == ConsentProfileStatus.SCHEDULED
            case ConsentProfileStatus.SCHEDULED:
                return next_ == ConsentProfileStatus.COMPLETED
            case ConsentProfileStatus.IN_PROGRESS:
                match next_:
                    case ConsentProfileStatus.CANCELLED:
                        return True
                return False
            case ConsentProfileStatus.COMPLETED:
                match next_:
                    case ConsentProfileStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'consent profile'} {self.code}"

    def projected_exposure(self) -> float:
        return round(float(self.duration_minutes) - self.cost, 2)

    def copy(self) -> ConsentProfile:
        return ConsentProfile(
            code=self.code,
            name=self.name,
            cost=self.cost,
            title=self.title,
            category=self.category,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_consent_profile(code: str, name: str) -> ConsentProfile:
    """Starts a consent profile in status planned."""
    return ConsentProfile(
        code=code,
        name=name,
        cost=0.0,
        title="",
        category="",
        duration_minutes=0,
        status=ConsentProfileStatus.PLANNED,
    )


class ConsentProfileRule(Protocol):
    """A rule a consent profile must pass. Check returns its problems, or none."""

    def check(self, item: ConsentProfile) -> list[str]: ...


@dataclass
class ConsentProfileCategoryLengthRule:
    max_length: int

    def check(self, item: ConsentProfile) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentProfileCodeLengthRule:
    max_length: int

    def check(self, item: ConsentProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentProfileAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: ConsentProfile) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is unknown"]
        return []


@dataclass
class ConsentProfileRequiredNameRule:
    message: str

    def check(self, item: ConsentProfile) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentProfileRequiredCategoryRule:
    message: str

    def check(self, item: ConsentProfile) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentProfileValidator:
    """Runs every rule of a consent profile."""

    rules: list[ConsentProfileRule]

    def validate(self, item: ConsentProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_profile_validator() -> ConsentProfileValidator:
    return ConsentProfileValidator(
        rules=[ConsentProfileCategoryLengthRule(max_length=32), ConsentProfileCodeLengthRule(max_length=1000), ConsentProfileAllowedCategoryRule(allowed=["rolling", "pending"]), ConsentProfileRequiredNameRule(message="consent profile needs an entry"), ConsentProfileRequiredCategoryRule(message="consent profile needs a value")],
    )


@dataclass
class ConsentProfileView:
    """How screens and exports show a consent profile."""

    code: str
    name: str
    cost: str
    title_text: str
    category: str
    duration_minutes: str
    status_label: str


def to_consent_profile_view(item: ConsentProfile) -> ConsentProfileView:
    return ConsentProfileView(
        code=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        title_text=item.title,
        category=item.category,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_consent_profile_views(items: list[ConsentProfile]) -> list[ConsentProfileView]:
    views: list[ConsentProfileView] = []
    for item in items:
        views.append(to_consent_profile_view(item))
    return views


def sum_consent_profile_view(view: ConsentProfileView) -> float:
    parsed_cost = float(view.cost)
    parsed_duration_minutes = int(view.duration_minutes)
    return parsed_cost + float(parsed_duration_minutes)


@dataclass
class ConsentProfileReport:
    """Totals of consent profiles by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_consent_profile_report(title: str, items: list[ConsentProfile], clock: Clock) -> ConsentProfileReport:
    groups: dict[str, list[ConsentProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return ConsentProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_consent_profile(score: float) -> str:
    """Names the band a consent profile score falls in."""
    if score < 34.7:
        return "elevated"
    if score < 55.5:
        return "watch"
    if score < 62.5:
        return "high"
    if score < 95.0:
        return "critical"
    return "medium"


def consent_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_consent_profile_code(code: str) -> str:
    """Puts a consent profile code in its canonical CP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CP-"):
        return clean
    return f"CP-{clean.replace(' ', '-')}"
