"""Scheduled storage tier preferences: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ScheduledStorageTierPreferenceStatus(StrEnum):
    """Where a scheduled storage tier preference is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledStorageTierPreference:
    """A scheduled storage tier preference as the storage tier team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    tags: list[str]
    updated_at: int
    description: str
    rate: float
    sample_rate: float
    status: ScheduledStorageTierPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStorageTierPreferenceStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledStorageTierPreferenceStatus) -> bool:
        match self.status:
            case ScheduledStorageTierPreferenceStatus.NEW:
                match next_:
                    case ScheduledStorageTierPreferenceStatus.QUEUED | ScheduledStorageTierPreferenceStatus.RUNNING:
                        return True
                return False
            case ScheduledStorageTierPreferenceStatus.QUEUED:
                return next_ == ScheduledStorageTierPreferenceStatus.FAILED
            case ScheduledStorageTierPreferenceStatus.RUNNING:
                match next_:
                    case ScheduledStorageTierPreferenceStatus.DONE:
                        return True
                return False
            case ScheduledStorageTierPreferenceStatus.DONE:
                match next_:
                    case ScheduledStorageTierPreferenceStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledStorageTierPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled storage tier preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.updated_at) + self.sample_rate, 2)

    def copy(self) -> ScheduledStorageTierPreference:
        return ScheduledStorageTierPreference(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            tags=self.tags,
            updated_at=self.updated_at,
            description=self.description,
            rate=self.rate,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_storage_tier_preference(code: str, label: str) -> ScheduledStorageTierPreference:
    """Starts a scheduled storage tier preference in status new."""
    return ScheduledStorageTierPreference(
        code=code,
        label=label,
        attributes={},
        tags=[],
        updated_at=0,
        description="",
        rate=0.0,
        sample_rate=0.0,
        status=ScheduledStorageTierPreferenceStatus.NEW,
    )


class ScheduledStorageTierPreferenceRule(Protocol):
    """A rule a scheduled storage tier preference must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStorageTierPreference) -> list[str]: ...


@dataclass
class ScheduledStorageTierPreferenceCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledStorageTierPreference) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledStorageTierPreferenceAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledStorageTierPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class ScheduledStorageTierPreferenceSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledStorageTierPreference) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledStorageTierPreferenceRequiredDescriptionRule:
    message: str

    def check(self, item: ScheduledStorageTierPreference) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierPreferenceRequiredLabelRule:
    message: str

    def check(self, item: ScheduledStorageTierPreference) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStorageTierPreferenceValidator:
    """Runs every rule of a scheduled storage tier preference."""

    rules: list[ScheduledStorageTierPreferenceRule]

    def validate(self, item: ScheduledStorageTierPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledStorageTierPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStorageTierPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_storage_tier_preference_validator() -> ScheduledStorageTierPreferenceValidator:
    return ScheduledStorageTierPreferenceValidator(
        rules=[ScheduledStorageTierPreferenceCodeLengthRule(max_length=86400), ScheduledStorageTierPreferenceAllowedCodeRule(allowed=["primary", "lenient"]), ScheduledStorageTierPreferenceSampleRateRangeRule(min=1.0, max=4889.8), ScheduledStorageTierPreferenceRequiredDescriptionRule(message="scheduled storage tier preference needs this field"), ScheduledStorageTierPreferenceRequiredLabelRule(message="scheduled storage tier preference needs a value")],
    )


@dataclass
class ScheduledStorageTierPreferenceView:
    """How screens and exports show a scheduled storage tier preference."""

    code: str
    label: str
    updated_at: str
    description: str
    rate_text: str
    sample_rate: str
    status_label: str


def to_scheduled_storage_tier_preference_view(
    item: ScheduledStorageTierPreference,
) -> ScheduledStorageTierPreferenceView:
    return ScheduledStorageTierPreferenceView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 80),
        updated_at=str(item.updated_at),
        description=truncate(item.description, 120),
        rate_text=format(item.rate, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_storage_tier_preference_views(
    items: list[ScheduledStorageTierPreference],
) -> list[ScheduledStorageTierPreferenceView]:
    views: list[ScheduledStorageTierPreferenceView] = []
    for item in items:
        views.append(to_scheduled_storage_tier_preference_view(item))
    return views


def sum_scheduled_storage_tier_preference_view(view: ScheduledStorageTierPreferenceView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_rate = float(view.rate_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_updated_at) + parsed_rate + parsed_sample_rate


@dataclass
class ScheduledStorageTierPreferenceReport:
    """Totals of scheduled storage tier preferences by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_scheduled_storage_tier_preference_report(
    title: str,
    items: list[ScheduledStorageTierPreference],
    clock: Clock,
) -> ScheduledStorageTierPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return ScheduledStorageTierPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_scheduled_storage_tier_preference(score: float) -> str:
    """Names the band a scheduled storage tier preference score falls in."""
    if score < 54.6:
        return "elevated"
    if score < 62.0:
        return "minimal"
    return "high"


def scheduled_storage_tier_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_scheduled_storage_tier_preference_code(code: str) -> str:
    """Puts a scheduled storage tier preference code in its canonical SSTP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSTP-"):
        return clean
    return f"SSTP-{clean.replace(' ', '-')}"


def probe_scheduled_storage_tier_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-storage-tier-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls
