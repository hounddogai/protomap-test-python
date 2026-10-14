"""Feature view manifests: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.notice.feature_view_audit import classify_feature_view_audit
from acme_data.domains.mlops.feature_view.notice.feature_view_notice import FeatureViewNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewManifestStatus(StrEnum):
    """Where a feature view manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewManifest:
    """A feature view manifest. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    version: int
    rate: float
    status: FeatureViewManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewManifestStatus) -> bool:
        match self.status:
            case FeatureViewManifestStatus.PLANNED:
                match next_:
                    case FeatureViewManifestStatus.SCHEDULED:
                        return True
                return False
            case FeatureViewManifestStatus.SCHEDULED:
                return next_ == FeatureViewManifestStatus.COMPLETED or next_ == FeatureViewManifestStatus.CANCELLED
            case FeatureViewManifestStatus.IN_PROGRESS:
                return next_ == FeatureViewManifestStatus.COMPLETED or next_ == FeatureViewManifestStatus.CANCELLED
            case FeatureViewManifestStatus.COMPLETED:
                return next_ == FeatureViewManifestStatus.CANCELLED
        return False

    def move_to(self, next_: FeatureViewManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(float(self.version) - self.rate, 2)

    def copy(self) -> FeatureViewManifest:
        return FeatureViewManifest(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            version=self.version,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_manifest(code: str, label: str) -> FeatureViewManifest:
    """Starts a feature view manifest in status planned."""
    return FeatureViewManifest(
        code=code,
        label=label,
        contact_email="",
        version=0,
        rate=0.0,
        status=FeatureViewManifestStatus.PLANNED,
    )


class FeatureViewManifestRule(Protocol):
    """A rule a feature view manifest must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewManifest) -> list[str]: ...


@dataclass
class FeatureViewManifestRequiredLabelRule:
    message: str

    def check(self, item: FeatureViewManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewManifestCodeLengthRule:
    max_length: int

    def check(self, item: FeatureViewManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewManifestRateRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewManifest) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewManifestAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: FeatureViewManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is unknown"]
        return []


@dataclass
class FeatureViewManifestRequiredContactEmailRule:
    message: str

    def check(self, item: FeatureViewManifest) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewManifestValidator:
    """Runs every rule of a feature view manifest."""

    rules: list[FeatureViewManifestRule]

    def validate(self, item: FeatureViewManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_manifest_validator() -> FeatureViewManifestValidator:
    return FeatureViewManifestValidator(
        rules=[FeatureViewManifestRequiredLabelRule(message="feature view manifest needs an entry"), FeatureViewManifestCodeLengthRule(max_length=255), FeatureViewManifestRateRangeRule(min=10.0, max=3582.9), FeatureViewManifestAllowedContactEmailRule(allowed=["rolling", "seasonal"]), FeatureViewManifestRequiredContactEmailRule(message="feature view manifest needs a value")],
    )


@dataclass
class FeatureViewManifestReport:
    """Totals of feature view manifests by label."""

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


def build_feature_view_manifest_report(
    title: str,
    items: list[FeatureViewManifest],
    clock: Clock,
) -> FeatureViewManifestReport:
    groups: dict[str, list[FeatureViewManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return FeatureViewManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_feature_view_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_feature_view_notices_for_manifest(items: list[FeatureViewNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_feature_view_manifests_from_notice(items: list[FeatureViewNotice]) -> list[FeatureViewManifest]:
    out: list[FeatureViewManifest] = []
    for item in items:
        derived = new_feature_view_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_feature_view_manifest(item: FeatureViewManifest) -> str:
    return classify_feature_view_audit(item.adjusted_total())
