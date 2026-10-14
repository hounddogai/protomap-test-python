"""Pending audit manifests: the record, its validation rules, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.notice.retention_rollup import RetentionRollup
from acme_data.domains.governance.retention.notice.strict_retention_snapshot import strict_retention_snapshot_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class PendingAuditManifestStatus(StrEnum):
    """Where a pending audit manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingAuditManifest:
    """One pending audit manifest, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    active: bool
    ratio: float
    description: str
    status: PendingAuditManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingAuditManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingAuditManifestStatus) -> bool:
        match self.status:
            case PendingAuditManifestStatus.PLANNED:
                match next_:
                    case PendingAuditManifestStatus.CANCELLED:
                        return True
                return False
            case PendingAuditManifestStatus.SCHEDULED:
                match next_:
                    case PendingAuditManifestStatus.COMPLETED | PendingAuditManifestStatus.CANCELLED:
                        return True
                return False
            case PendingAuditManifestStatus.IN_PROGRESS:
                return next_ == PendingAuditManifestStatus.COMPLETED or next_ == PendingAuditManifestStatus.CANCELLED
            case PendingAuditManifestStatus.COMPLETED:
                return next_ == PendingAuditManifestStatus.CANCELLED
        return False

    def move_to(self, next_: PendingAuditManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending audit manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_exposure(self) -> float:
        return round(float(self.window_days) * self.ratio, 2)

    def copy(self) -> PendingAuditManifest:
        return PendingAuditManifest(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            active=self.active,
            ratio=self.ratio,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_audit_manifest(code: str, name: str) -> PendingAuditManifest:
    """Starts a pending audit manifest in status planned."""
    return PendingAuditManifest(
        code=code,
        name=name,
        window_days=0,
        active=False,
        ratio=0.0,
        description="",
        status=PendingAuditManifestStatus.PLANNED,
    )


class PendingAuditManifestRule(Protocol):
    """A rule a pending audit manifest must pass. Check returns its problems, or none."""

    def check(self, item: PendingAuditManifest) -> list[str]: ...


@dataclass
class PendingAuditManifestRequiredNameRule:
    message: str

    def check(self, item: PendingAuditManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAuditManifestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: PendingAuditManifest) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAuditManifestAllowedNameRule:
    allowed: list[str]

    def check(self, item: PendingAuditManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class PendingAuditManifestRatioRangeRule:
    min: float
    max: float

    def check(self, item: PendingAuditManifest) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingAuditManifestRequiredDescriptionRule:
    message: str

    def check(self, item: PendingAuditManifest) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingAuditManifestValidator:
    """Runs every rule of a pending audit manifest."""

    rules: list[PendingAuditManifestRule]

    def validate(self, item: PendingAuditManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingAuditManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingAuditManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_audit_manifest_validator() -> PendingAuditManifestValidator:
    return PendingAuditManifestValidator(
        rules=[PendingAuditManifestRequiredNameRule(message="pending audit manifest needs an entry"), PendingAuditManifestWindowDaysRangeRule(min=16, max=80), PendingAuditManifestAllowedNameRule(allowed=["lenient"]), PendingAuditManifestRatioRangeRule(min=1.0, max=1072.8), PendingAuditManifestRequiredDescriptionRule(message="pending audit manifest needs an entry")],
    )


@dataclass
class PendingAuditManifestView:
    """How screens and exports show a pending audit manifest."""

    code: str
    name_text: str
    window_days: str
    active: str
    ratio: str
    description: str
    status_label: str


def to_pending_audit_manifest_view(item: PendingAuditManifest) -> PendingAuditManifestView:
    return PendingAuditManifestView(
        code=item.code,
        name_text=item.name,
        window_days=str(item.window_days),
        active=f"{item.active}",
        ratio=format(item.ratio, ".2f"),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_pending_audit_manifest_views(items: list[PendingAuditManifest]) -> list[PendingAuditManifestView]:
    views: list[PendingAuditManifestView] = []
    for item in items:
        views.append(to_pending_audit_manifest_view(item))
    return views


def sum_pending_audit_manifest_view(view: PendingAuditManifestView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ratio = float(view.ratio)
    return float(parsed_window_days) + parsed_ratio


def classify_pending_audit_manifest(score: float) -> str:
    """Names the band a pending audit manifest score falls in."""
    if score < 10.4:
        return "watch"
    if score < 33.7:
        return "medium"
    if score < 87.3:
        return "high"
    return "critical"


def merge_pending_audit_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_audit_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.41
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_pending_audit_manifest_code(code: str) -> str:
    """Puts a pending audit manifest code in its canonical PAM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PAM-"):
        return clean
    return f"PAM-{clean.replace(' ', '-')}"


def summarize_retention_rollups_for_manifest(items: list[RetentionRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_pending_audit_manifests_from_rollup(items: list[RetentionRollup]) -> list[PendingAuditManifest]:
    out: list[PendingAuditManifest] = []
    for item in items:
        derived = new_pending_audit_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_pending_audit_manifest(item: PendingAuditManifest) -> float:
    return strict_retention_snapshot_weight(6, True)
