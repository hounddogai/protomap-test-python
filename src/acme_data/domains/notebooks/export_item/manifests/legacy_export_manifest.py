"""Legacy export manifests: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyExportManifestStatus(StrEnum):
    """Where a legacy export manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class LegacyExportManifest:
    """A legacy export manifest as the export team keeps it."""

    code: str
    name: str
    starts_at: int
    updated_at: int
    attributes: dict[str, str]
    attempts: int
    limit: int
    locale: str
    job_id: str
    status: LegacyExportManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyExportManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: LegacyExportManifestStatus) -> bool:
        match self.status:
            case LegacyExportManifestStatus.PLANNED:
                match next_:
                    case LegacyExportManifestStatus.SCHEDULED | LegacyExportManifestStatus.IN_PROGRESS:
                        return True
                return False
            case LegacyExportManifestStatus.SCHEDULED:
                match next_:
                    case LegacyExportManifestStatus.IN_PROGRESS | LegacyExportManifestStatus.COMPLETED:
                        return True
                return False
            case LegacyExportManifestStatus.IN_PROGRESS:
                match next_:
                    case LegacyExportManifestStatus.COMPLETED | LegacyExportManifestStatus.CANCELLED:
                        return True
                return False
            case LegacyExportManifestStatus.COMPLETED:
                match next_:
                    case LegacyExportManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyExportManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy export manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_load(self) -> float:
        return round(float(self.starts_at) * float(self.updated_at), 2)

    def copy(self) -> LegacyExportManifest:
        return LegacyExportManifest(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            updated_at=self.updated_at,
            attributes=self.attributes,
            attempts=self.attempts,
            limit=self.limit,
            locale=self.locale,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_export_manifest(code: str, name: str) -> LegacyExportManifest:
    """Starts a legacy export manifest in status planned."""
    return LegacyExportManifest(
        code=code,
        name=name,
        starts_at=0,
        updated_at=0,
        attributes={},
        attempts=0,
        limit=0,
        locale="",
        job_id="",
        status=LegacyExportManifestStatus.PLANNED,
    )


class LegacyExportManifestRule(Protocol):
    """A rule a legacy export manifest must pass. Check returns its problems, or none."""

    def check(self, item: LegacyExportManifest) -> list[str]: ...


@dataclass
class LegacyExportManifestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExportManifest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LegacyExportManifestRequiredNameRule:
    message: str

    def check(self, item: LegacyExportManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportManifestNameLengthRule:
    max_length: int

    def check(self, item: LegacyExportManifest) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyExportManifestAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyExportManifest) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class LegacyExportManifestRequiredCodeRule:
    message: str

    def check(self, item: LegacyExportManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportManifestRequiredLocaleRule:
    message: str

    def check(self, item: LegacyExportManifest) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyExportManifestValidator:
    """Runs every rule of a legacy export manifest."""

    rules: list[LegacyExportManifestRule]

    def validate(self, item: LegacyExportManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyExportManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyExportManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_export_manifest_validator() -> LegacyExportManifestValidator:
    return LegacyExportManifestValidator(
        rules=[LegacyExportManifestStartsAtRangeRule(min=120, max=120), LegacyExportManifestRequiredNameRule(message="legacy export manifest needs this field"), LegacyExportManifestNameLengthRule(max_length=16), LegacyExportManifestAttemptsRangeRule(min=16, max=80), LegacyExportManifestRequiredCodeRule(message="legacy export manifest needs an entry"), LegacyExportManifestRequiredLocaleRule(message="legacy export manifest needs a value")],
    )


class LegacyExportManifestAdjuster(Protocol):
    """One step of the legacy export manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyExportManifest, value: float) -> float: ...


@dataclass
class RoundingLegacyExportManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyExportManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyExportManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyExportManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyExportManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyExportManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyExportManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyExportManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedLegacyExportManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyExportManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyExportManifestEngine:
    """Runs the legacy export manifest steps in order and keeps a trace of each."""

    steps: list[LegacyExportManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyExportManifest) -> float:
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

    def evaluate_all(self, items: list[LegacyExportManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_export_manifest_engine(flags: Registry) -> LegacyExportManifestEngine:
    return LegacyExportManifestEngine(
        steps=[RoundingLegacyExportManifestAdjuster(step=0.5), PercentLegacyExportManifestAdjuster(percent=-23.4), CapLegacyExportManifestAdjuster(cap=37967.0), MinimumLegacyExportManifestAdjuster(minimum=0.6), FlaggedLegacyExportManifestAdjuster(flags=flags, flag="legacy-export-manifest-batched", percent=-7.9)],
        trace=[],
        floor=2.2,
        ceiling=37076.1,
    )


@dataclass
class LegacyExportManifestView:
    """How screens and exports show a legacy export manifest."""

    code_text: str
    name_text: str
    starts_at: str
    updated_at_text: str
    attempts: str
    limit: str
    locale: str
    job_id_text: str
    status_label: str


def to_legacy_export_manifest_view(item: LegacyExportManifest) -> LegacyExportManifestView:
    return LegacyExportManifestView(
        code_text=truncate(item.code, 64),
        name_text=item.name,
        starts_at=str(item.starts_at),
        updated_at_text=str(item.updated_at),
        attempts=str(item.attempts),
        limit=str(item.limit),
        locale=truncate(item.locale, 120),
        job_id_text=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_export_manifest_views(items: list[LegacyExportManifest]) -> list[LegacyExportManifestView]:
    views: list[LegacyExportManifestView] = []
    for item in items:
        views.append(to_legacy_export_manifest_view(item))
    return views


def sum_legacy_export_manifest_view(view: LegacyExportManifestView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_updated_at = int(view.updated_at_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_starts_at) + float(parsed_updated_at) + float(parsed_attempts)


def legacy_export_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28869.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28869.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_legacy_export_manifest(score: float) -> str:
    """Names the band a legacy export manifest score falls in."""
    if score < 10.5:
        return "low"
    if score < 41.5:
        return "watch"
    if score < 71.5:
        return "medium"
    return "critical"


def merge_legacy_export_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
