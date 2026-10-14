"""Storage tier audits: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StorageTierAuditStatus(StrEnum):
    """Where a storage tier audit is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class StorageTierAudit:
    """A storage tier audit as the storage tier team keeps it."""

    code: str
    title: str
    feature_name: str
    margin: float
    ratio: float
    checksum: str
    ceiling: float
    status: StorageTierAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StorageTierAuditStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: StorageTierAuditStatus) -> bool:
        match self.status:
            case StorageTierAuditStatus.PLANNED:
                match next_:
                    case StorageTierAuditStatus.IN_PROGRESS | StorageTierAuditStatus.CANCELLED:
                        return True
                return False
            case StorageTierAuditStatus.SCHEDULED:
                return next_ == StorageTierAuditStatus.IN_PROGRESS
            case StorageTierAuditStatus.IN_PROGRESS:
                match next_:
                    case StorageTierAuditStatus.COMPLETED | StorageTierAuditStatus.CANCELLED:
                        return True
                return False
            case StorageTierAuditStatus.COMPLETED:
                return next_ == StorageTierAuditStatus.CANCELLED
        return False

    def move_to(self, next_: StorageTierAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"storage tier audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_exposure(self) -> float:
        return round(self.ceiling + self.ratio, 2)

    def copy(self) -> StorageTierAudit:
        return StorageTierAudit(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            margin=self.margin,
            ratio=self.ratio,
            checksum=self.checksum,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_storage_tier_audit(code: str, title: str) -> StorageTierAudit:
    """Starts a storage tier audit in status planned."""
    return StorageTierAudit(
        code=code,
        title=title,
        feature_name="",
        margin=0.0,
        ratio=0.0,
        checksum="",
        ceiling=0.0,
        status=StorageTierAuditStatus.PLANNED,
    )


class StorageTierAuditRule(Protocol):
    """A rule a storage tier audit must pass. Check returns its problems, or none."""

    def check(self, item: StorageTierAudit) -> list[str]: ...


@dataclass
class StorageTierAuditCeilingRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierAudit) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class StorageTierAuditMarginRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierAudit) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StorageTierAuditCodePrefixRule:
    prefix: str

    def check(self, item: StorageTierAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StorageTierAuditFeatureNameLengthRule:
    max_length: int

    def check(self, item: StorageTierAudit) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StorageTierAuditRatioRangeRule:
    min: float
    max: float

    def check(self, item: StorageTierAudit) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class StorageTierAuditValidator:
    """Runs every rule of a storage tier audit."""

    rules: list[StorageTierAuditRule]

    def validate(self, item: StorageTierAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StorageTierAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StorageTierAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_storage_tier_audit_validator() -> StorageTierAuditValidator:
    return StorageTierAuditValidator(
        rules=[StorageTierAuditCeilingRangeRule(min=7.9, max=2081.9), StorageTierAuditMarginRangeRule(min=6.4, max=1986.1), StorageTierAuditCodePrefixRule(prefix="ACM"), StorageTierAuditFeatureNameLengthRule(max_length=255), StorageTierAuditRatioRangeRule(min=7.5, max=4736.8)],
    )


@dataclass
class StorageTierAuditReport:
    """Totals of storage tier audits by title."""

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


def build_storage_tier_audit_report(
    title: str,
    items: list[StorageTierAudit],
    clock: Clock,
) -> StorageTierAuditReport:
    groups: dict[str, list[StorageTierAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StorageTierAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return StorageTierAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_storage_tier_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_storage_tier_audit(score: float) -> str:
    """Names the band a storage tier audit score falls in."""
    if score < 31.5:
        return "critical"
    if score < 33.2:
        return "medium"
    if score < 66.0:
        return "high"
    if score < 73.1:
        return "elevated"
    return "minimal"


def storage_tier_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
