"""Capped experiment manifests: the record, its validation rules, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.summary.analysis_baseline import classify_analysis_baseline
from acme_data.domains.experimentation.analysis.summary.analysis_rule import AnalysisRule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedExperimentManifestStatus(StrEnum):
    """Where a capped experiment manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedExperimentManifest:
    """One capped experiment manifest, with what the planners need to act on it."""

    code: str
    title: str
    contact_email: str
    expires_at: int
    score: float
    bytes_scanned: int
    freshness_hours: int
    active: bool
    status: CappedExperimentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExperimentManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedExperimentManifestStatus) -> bool:
        match self.status:
            case CappedExperimentManifestStatus.OPEN:
                return next_ == CappedExperimentManifestStatus.IN_REVIEW
            case CappedExperimentManifestStatus.IN_REVIEW:
                match next_:
                    case CappedExperimentManifestStatus.RESOLVED:
                        return True
                return False
            case CappedExperimentManifestStatus.RESOLVED:
                match next_:
                    case CappedExperimentManifestStatus.REOPENED | CappedExperimentManifestStatus.ARCHIVED:
                        return True
                return False
            case CappedExperimentManifestStatus.REOPENED:
                return next_ == CappedExperimentManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: CappedExperimentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped experiment manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.score, 2)

    def copy(self) -> CappedExperimentManifest:
        return CappedExperimentManifest(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            score=self.score,
            bytes_scanned=self.bytes_scanned,
            freshness_hours=self.freshness_hours,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_capped_experiment_manifest(code: str, title: str) -> CappedExperimentManifest:
    """Starts a capped experiment manifest in status open."""
    return CappedExperimentManifest(
        code=code,
        title=title,
        contact_email="",
        expires_at=0,
        score=0.0,
        bytes_scanned=0,
        freshness_hours=0,
        active=False,
        status=CappedExperimentManifestStatus.OPEN,
    )


class CappedExperimentManifestRule(Protocol):
    """A rule a capped experiment manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedExperimentManifest) -> list[str]: ...


@dataclass
class CappedExperimentManifestRequiredCodeRule:
    message: str

    def check(self, item: CappedExperimentManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentManifestCodeLengthRule:
    max_length: int

    def check(self, item: CappedExperimentManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedExperimentManifestCodePrefixRule:
    prefix: str

    def check(self, item: CappedExperimentManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedExperimentManifestFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CappedExperimentManifest) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class CappedExperimentManifestValidator:
    """Runs every rule of a capped experiment manifest."""

    rules: list[CappedExperimentManifestRule]

    def validate(self, item: CappedExperimentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedExperimentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExperimentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_experiment_manifest_validator() -> CappedExperimentManifestValidator:
    return CappedExperimentManifestValidator(
        rules=[CappedExperimentManifestRequiredCodeRule(message="capped experiment manifest needs this field"), CappedExperimentManifestCodeLengthRule(max_length=80), CappedExperimentManifestCodePrefixRule(prefix="ACM"), CappedExperimentManifestFreshnessHoursRangeRule(min=32, max=120)],
    )


class CappedExperimentManifestStep(Protocol):
    """One step of the capped experiment manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExperimentManifest, value: float) -> float: ...


@dataclass
class CapCappedExperimentManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedExperimentManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCappedExperimentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedExperimentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedExperimentManifestFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: CappedExperimentManifest, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentCappedExperimentManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedExperimentManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedExperimentManifestEngine:
    """Runs the capped experiment manifest steps in order and keeps a trace of each."""

    steps: list[CappedExperimentManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedExperimentManifest) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[CappedExperimentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_experiment_manifest_engine() -> CappedExperimentManifestEngine:
    return CappedExperimentManifestEngine(
        steps=[CapCappedExperimentManifestAdjuster(cap=3699.0), RoundingCappedExperimentManifestAdjuster(step=1.0), CappedExperimentManifestFreshnessHoursOffsetAdjuster(weight=0.3), PercentCappedExperimentManifestAdjuster(percent=-6.0)],
        trace=[],
        floor=0.8,
        ceiling=53532.4,
    )


@dataclass
class CappedExperimentManifestReport:
    """Totals of capped experiment manifests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_capped_experiment_manifest_report(
    title: str,
    items: list[CappedExperimentManifest],
    clock: Clock,
) -> CappedExperimentManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CappedExperimentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_capped_experiment_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_capped_experiment_manifest_code(code: str) -> str:
    """Puts a capped experiment manifest code in its canonical CEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CEM-"):
        return clean
    return f"CEM-{clean.replace(' ', '-')}"


def summarize_analysis_rules_for_manifest(items: list[AnalysisRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_capped_experiment_manifests_from_rule(items: list[AnalysisRule]) -> list[CappedExperimentManifest]:
    out: list[CappedExperimentManifest] = []
    for item in items:
        derived = new_capped_experiment_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_capped_experiment_manifest(item: CappedExperimentManifest) -> str:
    return classify_analysis_baseline(item.projected_exposure())
