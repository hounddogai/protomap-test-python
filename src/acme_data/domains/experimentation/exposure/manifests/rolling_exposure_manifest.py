"""Rolling exposure manifests: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingExposureManifestStatus(StrEnum):
    """Where a rolling exposure manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingExposureManifest:
    """The record of a rolling exposure manifest and its current status."""

    code: str
    label: str
    summary: str
    owner_team: str
    updated_at: int
    dataset_id: str
    expires_at: int
    contact_email: str
    sample_rate: float
    status: RollingExposureManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExposureManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingExposureManifestStatus) -> bool:
        match self.status:
            case RollingExposureManifestStatus.PLANNED:
                match next_:
                    case RollingExposureManifestStatus.SCHEDULED | RollingExposureManifestStatus.CANCELLED:
                        return True
                return False
            case RollingExposureManifestStatus.SCHEDULED:
                match next_:
                    case RollingExposureManifestStatus.COMPLETED | RollingExposureManifestStatus.CANCELLED:
                        return True
                return False
            case RollingExposureManifestStatus.IN_PROGRESS:
                return next_ == RollingExposureManifestStatus.CANCELLED
            case RollingExposureManifestStatus.COMPLETED:
                return next_ == RollingExposureManifestStatus.CANCELLED
        return False

    def move_to(self, next_: RollingExposureManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling exposure manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'rolling exposure manifest'} {self.code}"

    def net_value(self) -> float:
        return round(float(self.expires_at) - float(self.updated_at), 2)

    def copy(self) -> RollingExposureManifest:
        return RollingExposureManifest(
            code=self.code,
            label=self.label,
            summary=self.summary,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            contact_email=self.contact_email,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_rolling_exposure_manifest(code: str, label: str) -> RollingExposureManifest:
    """Starts a rolling exposure manifest in status planned."""
    return RollingExposureManifest(
        code=code,
        label=label,
        summary="",
        owner_team="",
        updated_at=0,
        dataset_id="",
        expires_at=0,
        contact_email="",
        sample_rate=0.0,
        status=RollingExposureManifestStatus.PLANNED,
    )


class RollingExposureManifestRule(Protocol):
    """A rule a rolling exposure manifest must pass. Check returns its problems, or none."""

    def check(self, item: RollingExposureManifest) -> list[str]: ...


@dataclass
class RollingExposureManifestRequiredSummaryRule:
    message: str

    def check(self, item: RollingExposureManifest) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExposureManifestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RollingExposureManifest) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RollingExposureManifestAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: RollingExposureManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is blocked"]
        return []


@dataclass
class RollingExposureManifestValidator:
    """Runs every rule of a rolling exposure manifest."""

    rules: list[RollingExposureManifestRule]

    def validate(self, item: RollingExposureManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExposureManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExposureManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_exposure_manifest_validator() -> RollingExposureManifestValidator:
    return RollingExposureManifestValidator(
        rules=[RollingExposureManifestRequiredSummaryRule(message="rolling exposure manifest needs this field"), RollingExposureManifestUpdatedAtRangeRule(min=64, max=64), RollingExposureManifestAllowedOwnerTeamRule(allowed=["pending", "capped"])],
    )


@dataclass
class RollingExposureManifestReport:
    """Totals of rolling exposure manifests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_rolling_exposure_manifest_report(
    title: str,
    items: list[RollingExposureManifest],
    clock: Clock,
) -> RollingExposureManifestReport:
    groups: dict[str, list[RollingExposureManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingExposureManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return RollingExposureManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_exposure_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-exposure-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_exposure_manifest_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_rolling_exposure_manifest(score: float) -> str:
    """Names the band a rolling exposure manifest score falls in."""
    if score < 4.1:
        return "critical"
    if score < 10.2:
        return "medium"
    if score < 43.6:
        return "watch"
    return "minimal"


def merge_rolling_exposure_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
