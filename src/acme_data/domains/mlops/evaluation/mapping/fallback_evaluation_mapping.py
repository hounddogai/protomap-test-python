"""Fallback evaluation mappings: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.tier.legacy_shadow_tier import LegacyShadowTier
from acme_data.domains.mlops.shadow.tier.shadow_tier import shadow_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FallbackEvaluationMappingStatus(StrEnum):
    """Where a fallback evaluation mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class FallbackEvaluationMapping:
    """A fallback evaluation mapping as the evaluation team keeps it."""

    code: str
    title: str
    drift: float
    dataset_id: str
    version: int
    batch_size: int
    starts_at: int
    status: FallbackEvaluationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackEvaluationMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackEvaluationMappingStatus) -> bool:
        match self.status:
            case FallbackEvaluationMappingStatus.CREATED:
                match next_:
                    case FallbackEvaluationMappingStatus.PUBLISHED | FallbackEvaluationMappingStatus.RETIRED:
                        return True
                return False
            case FallbackEvaluationMappingStatus.VALIDATED:
                return next_ == FallbackEvaluationMappingStatus.PUBLISHED or next_ == FallbackEvaluationMappingStatus.RETIRED
            case FallbackEvaluationMappingStatus.PUBLISHED:
                return next_ == FallbackEvaluationMappingStatus.RETIRED
        return False

    def move_to(self, next_: FallbackEvaluationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback evaluation mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.version) + float(self.batch_size), 2)

    def copy(self) -> FallbackEvaluationMapping:
        return FallbackEvaluationMapping(
            code=self.code,
            title=self.title,
            drift=self.drift,
            dataset_id=self.dataset_id,
            version=self.version,
            batch_size=self.batch_size,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_fallback_evaluation_mapping(code: str, title: str) -> FallbackEvaluationMapping:
    """Starts a fallback evaluation mapping in status created."""
    return FallbackEvaluationMapping(
        code=code,
        title=title,
        drift=0.0,
        dataset_id="",
        version=0,
        batch_size=0,
        starts_at=0,
        status=FallbackEvaluationMappingStatus.CREATED,
    )


class FallbackEvaluationMappingRule(Protocol):
    """A rule a fallback evaluation mapping must pass. Check returns its problems, or none."""

    def check(self, item: FallbackEvaluationMapping) -> list[str]: ...


@dataclass
class FallbackEvaluationMappingCodePrefixRule:
    prefix: str

    def check(self, item: FallbackEvaluationMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackEvaluationMappingRequiredDatasetIdRule:
    message: str

    def check(self, item: FallbackEvaluationMapping) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackEvaluationMappingDriftRangeRule:
    min: float
    max: float

    def check(self, item: FallbackEvaluationMapping) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackEvaluationMappingValidator:
    """Runs every rule of a fallback evaluation mapping."""

    rules: list[FallbackEvaluationMappingRule]

    def validate(self, item: FallbackEvaluationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackEvaluationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackEvaluationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_evaluation_mapping_validator() -> FallbackEvaluationMappingValidator:
    return FallbackEvaluationMappingValidator(
        rules=[FallbackEvaluationMappingCodePrefixRule(prefix="Q"), FallbackEvaluationMappingRequiredDatasetIdRule(message="fallback evaluation mapping needs this field"), FallbackEvaluationMappingDriftRangeRule(min=2.4, max=2826.3)],
    )


@dataclass
class FallbackEvaluationMappingReport:
    """Totals of fallback evaluation mappings by title."""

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


def build_fallback_evaluation_mapping_report(
    title: str,
    items: list[FallbackEvaluationMapping],
    clock: Clock,
) -> FallbackEvaluationMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return FallbackEvaluationMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_evaluation_mapping_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_fallback_evaluation_mapping_code(code: str) -> str:
    """Puts a fallback evaluation mapping code in its canonical FEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FEM-"):
        return clean
    return f"FEM-{clean.replace(' ', '-')}"


def summarize_legacy_shadow_tiers_for_mapping(items: list[LegacyShadowTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_fallback_evaluation_mappings_from_tier(items: list[LegacyShadowTier]) -> list[FallbackEvaluationMapping]:
    out: list[FallbackEvaluationMapping] = []
    for item in items:
        derived = new_fallback_evaluation_mapping(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def split_fallback_evaluation_mapping(item: FallbackEvaluationMapping) -> float:
    return shadow_tier_weight(1, True)
