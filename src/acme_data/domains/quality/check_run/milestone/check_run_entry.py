"""Check run entries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class CheckRunEntryStatus(StrEnum):
    """Where a check run entry is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CheckRunEntry:
    """One check run entry, with what the planners need to act on it."""

    code: str
    title: str
    ends_at: int
    partition: str
    expires_at: int
    schema_version: int
    timezone: str
    drift: float
    country: str
    source: str
    status: CheckRunEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunEntryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CheckRunEntryStatus) -> bool:
        match self.status:
            case CheckRunEntryStatus.OPEN:
                match next_:
                    case CheckRunEntryStatus.RESOLVED:
                        return True
                return False
            case CheckRunEntryStatus.IN_REVIEW:
                match next_:
                    case CheckRunEntryStatus.ARCHIVED:
                        return True
                return False
            case CheckRunEntryStatus.RESOLVED:
                return next_ == CheckRunEntryStatus.REOPENED or next_ == CheckRunEntryStatus.ARCHIVED
            case CheckRunEntryStatus.REOPENED:
                match next_:
                    case CheckRunEntryStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_load(self) -> float:
        return round(float(self.expires_at) * float(self.schema_version), 2)

    def copy(self) -> CheckRunEntry:
        return CheckRunEntry(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            partition=self.partition,
            expires_at=self.expires_at,
            schema_version=self.schema_version,
            timezone=self.timezone,
            drift=self.drift,
            country=self.country,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_check_run_entry(code: str, title: str) -> CheckRunEntry:
    """Starts a check run entry in status open."""
    return CheckRunEntry(
        code=code,
        title=title,
        ends_at=0,
        partition="",
        expires_at=0,
        schema_version=0,
        timezone="",
        drift=0.0,
        country="",
        source="",
        status=CheckRunEntryStatus.OPEN,
    )


class CheckRunEntryRule(Protocol):
    """A rule a check run entry must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunEntry) -> list[str]: ...


@dataclass
class CheckRunEntryAllowedCountryRule:
    allowed: list[str]

    def check(self, item: CheckRunEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.country) in self.allowed:
            return [f"country {item.country} is blocked"]
        return []


@dataclass
class CheckRunEntryRequiredCodeRule:
    message: str

    def check(self, item: CheckRunEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunEntrySchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunEntry) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class CheckRunEntryValidator:
    """Runs every rule of a check run entry."""

    rules: list[CheckRunEntryRule]

    def validate(self, item: CheckRunEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_entry_validator() -> CheckRunEntryValidator:
    return CheckRunEntryValidator(
        rules=[CheckRunEntryAllowedCountryRule(allowed=["scheduled", "adaptive", "batched"]), CheckRunEntryRequiredCodeRule(message="check run entry needs this field"), CheckRunEntrySchemaVersionRangeRule(min=32, max=120)],
    )


class CheckRunEntryFactor(Protocol):
    """One step of the check run entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunEntry, value: float) -> float: ...


@dataclass
class CapCheckRunEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentCheckRunEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CheckRunEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedCheckRunEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunEntryEngine:
    """Runs the check run entry steps in order and keeps a trace of each."""

    steps: list[CheckRunEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunEntry) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[CheckRunEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_entry_engine(flags: Registry) -> CheckRunEntryEngine:
    return CheckRunEntryEngine(
        steps=[CapCheckRunEntryAdjuster(cap=11045.0), PercentCheckRunEntryAdjuster(percent=-10.5), FlaggedCheckRunEntryAdjuster(flags=flags, flag="check-run-entry-lenient", percent=2.1)],
        trace=[],
        floor=0.0,
        ceiling=9777.5,
    )


@dataclass
class CheckRunEntryView:
    """How screens and exports show a check run entry."""

    code: str
    title: str
    ends_at_text: str
    partition: str
    expires_at_text: str
    schema_version_text: str
    timezone_text: str
    drift: str
    country: str
    source_text: str
    status_label: str


def to_check_run_entry_view(item: CheckRunEntry) -> CheckRunEntryView:
    return CheckRunEntryView(
        code=truncate(item.code, 64),
        title=item.title,
        ends_at_text=str(item.ends_at),
        partition=item.partition,
        expires_at_text=str(item.expires_at),
        schema_version_text=str(item.schema_version),
        timezone_text=truncate(item.timezone, 64),
        drift=format(item.drift, ".2f"),
        country=item.country,
        source_text=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_check_run_entry_views(items: list[CheckRunEntry]) -> list[CheckRunEntryView]:
    views: list[CheckRunEntryView] = []
    for item in items:
        views.append(to_check_run_entry_view(item))
    return views


def sum_check_run_entry_view(view: CheckRunEntryView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_expires_at = int(view.expires_at_text)
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_ends_at) + float(parsed_expires_at) + float(parsed_schema_version)


def merge_check_run_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44859.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44859.0:
            break
        spent += amount
        accepted += 1
    return accepted


def check_run_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_check_run_entry_code(code: str) -> str:
    """Puts a check run entry code in its canonical CRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRE-"):
        return clean
    return f"CRE-{clean.replace(' ', '-')}"
