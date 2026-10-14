"""Adaptive profile preferences: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveProfilePreferenceStatus(StrEnum):
    """Where a adaptive profile preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveProfilePreference:
    """A adaptive profile preference. Its code is unique within a tenant."""

    code: str
    label: str
    pinned: bool
    region: str
    contact_email: str
    created_at: int
    summary: str
    priority: int
    updated_at: int
    phone: str
    status: AdaptiveProfilePreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveProfilePreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveProfilePreferenceStatus) -> bool:
        match self.status:
            case AdaptiveProfilePreferenceStatus.CREATED:
                return next_ == AdaptiveProfilePreferenceStatus.VALIDATED or next_ == AdaptiveProfilePreferenceStatus.PUBLISHED
            case AdaptiveProfilePreferenceStatus.VALIDATED:
                return next_ == AdaptiveProfilePreferenceStatus.RETIRED
            case AdaptiveProfilePreferenceStatus.PUBLISHED:
                match next_:
                    case AdaptiveProfilePreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveProfilePreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive profile preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'adaptive profile preference'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.created_at) * float(self.updated_at), 2)

    def copy(self) -> AdaptiveProfilePreference:
        return AdaptiveProfilePreference(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            region=self.region,
            contact_email=self.contact_email,
            created_at=self.created_at,
            summary=self.summary,
            priority=self.priority,
            updated_at=self.updated_at,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_adaptive_profile_preference(code: str, label: str) -> AdaptiveProfilePreference:
    """Starts a adaptive profile preference in status created."""
    return AdaptiveProfilePreference(
        code=code,
        label=label,
        pinned=False,
        region="",
        contact_email="",
        created_at=0,
        summary="",
        priority=0,
        updated_at=0,
        phone="",
        status=AdaptiveProfilePreferenceStatus.CREATED,
    )


class AdaptiveProfilePreferenceRule(Protocol):
    """A rule a adaptive profile preference must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveProfilePreference) -> list[str]: ...


@dataclass
class AdaptiveProfilePreferenceRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveProfilePreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfilePreferenceCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveProfilePreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveProfilePreferenceRequiredLabelRule:
    message: str

    def check(self, item: AdaptiveProfilePreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveProfilePreferenceLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveProfilePreference) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveProfilePreferenceValidator:
    """Runs every rule of a adaptive profile preference."""

    rules: list[AdaptiveProfilePreferenceRule]

    def validate(self, item: AdaptiveProfilePreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveProfilePreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveProfilePreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_profile_preference_validator() -> AdaptiveProfilePreferenceValidator:
    return AdaptiveProfilePreferenceValidator(
        rules=[AdaptiveProfilePreferenceRequiredCodeRule(message="adaptive profile preference needs this field"), AdaptiveProfilePreferenceCodePrefixRule(prefix="X"), AdaptiveProfilePreferenceRequiredLabelRule(message="adaptive profile preference needs this field"), AdaptiveProfilePreferenceLabelLengthRule(max_length=3600)],
    )


@dataclass
class AdaptiveProfilePreferenceView:
    """How screens and exports show a adaptive profile preference."""

    code: str
    label: str
    pinned: str
    region: str
    contact_email: str
    created_at_text: str
    summary: str
    priority_text: str
    updated_at: str
    phone_text: str
    status_label: str


def to_adaptive_profile_preference_view(item: AdaptiveProfilePreference) -> AdaptiveProfilePreferenceView:
    return AdaptiveProfilePreferenceView(
        code=item.code,
        label=item.label,
        pinned=f"{item.pinned}",
        region=item.region,
        contact_email=truncate(item.contact_email, 64),
        created_at_text=str(item.created_at),
        summary=truncate(item.summary, 40),
        priority_text=str(item.priority),
        updated_at=str(item.updated_at),
        phone_text=truncate(item.phone, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_profile_preference_views(
    items: list[AdaptiveProfilePreference],
) -> list[AdaptiveProfilePreferenceView]:
    views: list[AdaptiveProfilePreferenceView] = []
    for item in items:
        views.append(to_adaptive_profile_preference_view(item))
    return views


def sum_adaptive_profile_preference_view(view: AdaptiveProfilePreferenceView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_priority = int(view.priority_text)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_created_at) + float(parsed_priority) + float(parsed_updated_at)


@dataclass
class AdaptiveProfilePreferenceReport:
    """Totals of adaptive profile preferences by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_adaptive_profile_preference_report(
    title: str,
    items: list[AdaptiveProfilePreference],
    clock: Clock,
) -> AdaptiveProfilePreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveProfilePreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def adaptive_profile_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98788.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98788.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_profile_preference(score: float) -> str:
    """Names the band a adaptive profile preference score falls in."""
    if score < 12.6:
        return "medium"
    if score < 72.0:
        return "ok"
    if score < 95.8:
        return "critical"
    return "elevated"


def adaptive_profile_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def adaptive_profile_preference_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
