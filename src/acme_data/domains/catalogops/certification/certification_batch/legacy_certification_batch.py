"""Legacy certification batches: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.override_item.regional_classification_milestone import (
    RegionalClassificationMilestone,
)
from acme_data.domains.catalogops.classification.override_item.rolling_classification_proposal import (
    normalize_rolling_classification_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyCertificationBatchStatus(StrEnum):
    """Where a legacy certification batch is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LegacyCertificationBatch:
    """The record of a legacy certification batch and its current status."""

    code: str
    name: str
    region: str
    weight: float
    active: bool
    status: LegacyCertificationBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCertificationBatchStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LegacyCertificationBatchStatus) -> bool:
        match self.status:
            case LegacyCertificationBatchStatus.PROPOSED:
                return next_ == LegacyCertificationBatchStatus.APPROVED or next_ == LegacyCertificationBatchStatus.REJECTED
            case LegacyCertificationBatchStatus.APPROVED:
                return next_ == LegacyCertificationBatchStatus.REJECTED or next_ == LegacyCertificationBatchStatus.WITHDRAWN
            case LegacyCertificationBatchStatus.REJECTED:
                return next_ == LegacyCertificationBatchStatus.WITHDRAWN
        return False

    def move_to(self, next_: LegacyCertificationBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy certification batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return self.weight

    def copy(self) -> LegacyCertificationBatch:
        return LegacyCertificationBatch(
            code=self.code,
            name=self.name,
            region=self.region,
            weight=self.weight,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_certification_batch(code: str, name: str) -> LegacyCertificationBatch:
    """Starts a legacy certification batch in status proposed."""
    return LegacyCertificationBatch(
        code=code,
        name=name,
        region="",
        weight=0.0,
        active=False,
        status=LegacyCertificationBatchStatus.PROPOSED,
    )


class LegacyCertificationBatchRule(Protocol):
    """A rule a legacy certification batch must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCertificationBatch) -> list[str]: ...


@dataclass
class LegacyCertificationBatchActiveGuardRule:
    limit: float

    def check(self, item: LegacyCertificationBatch) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class LegacyCertificationBatchNameLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationBatchCodeLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationBatchWeightRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCertificationBatch) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class LegacyCertificationBatchRequiredCodeRule:
    message: str

    def check(self, item: LegacyCertificationBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationBatchRegionLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationBatch) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationBatchValidator:
    """Runs every rule of a legacy certification batch."""

    rules: list[LegacyCertificationBatchRule]

    def validate(self, item: LegacyCertificationBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCertificationBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCertificationBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_certification_batch_validator() -> LegacyCertificationBatchValidator:
    return LegacyCertificationBatchValidator(
        rules=[LegacyCertificationBatchActiveGuardRule(limit=9.3), LegacyCertificationBatchNameLengthRule(max_length=120), LegacyCertificationBatchCodeLengthRule(max_length=32), LegacyCertificationBatchWeightRangeRule(min=0.7, max=1173.0), LegacyCertificationBatchRequiredCodeRule(message="legacy certification batch needs this field"), LegacyCertificationBatchRegionLengthRule(max_length=64)],
    )


@dataclass
class LegacyCertificationBatchReport:
    """Totals of legacy certification batches by region."""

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


def build_legacy_certification_batch_report(
    title: str,
    items: list[LegacyCertificationBatch],
    clock: Clock,
) -> LegacyCertificationBatchReport:
    groups: dict[str, list[LegacyCertificationBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyCertificationBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyCertificationBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_legacy_certification_batch(score: float) -> str:
    """Names the band a legacy certification batch score falls in."""
    if score < 2.5:
        return "elevated"
    if score < 36.9:
        return "minimal"
    if score < 53.0:
        return "critical"
    if score < 79.5:
        return "ok"
    return "high"


def probe_legacy_certification_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-certification-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_certification_batch_code(code: str) -> str:
    """Puts a legacy certification batch code in its canonical LCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCB-"):
        return clean
    return f"LCB-{clean.replace(' ', '-')}"


def summarize_regional_classification_milestones_for_batch(
    items: list[RegionalClassificationMilestone],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_legacy_certification_batches_from_milestone(
    items: list[RegionalClassificationMilestone],
) -> list[LegacyCertificationBatch]:
    out: list[LegacyCertificationBatch] = []
    for item in items:
        derived = new_legacy_certification_batch(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_legacy_certification_batch(item: LegacyCertificationBatch) -> str:
    return normalize_rolling_classification_proposal_code(item.code)
