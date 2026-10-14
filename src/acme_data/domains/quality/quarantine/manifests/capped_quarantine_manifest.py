"""Capped quarantine manifests: the record, its validation rules, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_request.batched_quarantine_request import (
    BatchedQuarantineRequest,
)
from acme_data.domains.quality.quarantine.quarantine_request.quarantine_budget import quarantine_budget_bucket
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedQuarantineManifestStatus(StrEnum):
    """Where a capped quarantine manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedQuarantineManifest:
    """The record of a capped quarantine manifest and its current status."""

    code: str
    label: str
    capacity: int
    owner_team: str
    title: str
    limit: int
    locale: str
    tags: list[str]
    grace_days: int
    status: CappedQuarantineManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedQuarantineManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedQuarantineManifestStatus) -> bool:
        match self.status:
            case CappedQuarantineManifestStatus.CREATED:
                return next_ == CappedQuarantineManifestStatus.RETIRED
            case CappedQuarantineManifestStatus.VALIDATED:
                return next_ == CappedQuarantineManifestStatus.PUBLISHED
            case CappedQuarantineManifestStatus.PUBLISHED:
                return next_ == CappedQuarantineManifestStatus.RETIRED
        return False

    def move_to(self, next_: CappedQuarantineManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped quarantine manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(float(self.grace_days) * float(self.limit), 2)

    def copy(self) -> CappedQuarantineManifest:
        return CappedQuarantineManifest(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            owner_team=self.owner_team,
            title=self.title,
            limit=self.limit,
            locale=self.locale,
            tags=self.tags,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_capped_quarantine_manifest(code: str, label: str) -> CappedQuarantineManifest:
    """Starts a capped quarantine manifest in status created."""
    return CappedQuarantineManifest(
        code=code,
        label=label,
        capacity=0,
        owner_team="",
        title="",
        limit=0,
        locale="",
        tags=[],
        grace_days=0,
        status=CappedQuarantineManifestStatus.CREATED,
    )


class CappedQuarantineManifestRule(Protocol):
    """A rule a capped quarantine manifest must pass. Check returns its problems, or none."""

    def check(self, item: CappedQuarantineManifest) -> list[str]: ...


@dataclass
class CappedQuarantineManifestTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: CappedQuarantineManifest) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class CappedQuarantineManifestLabelLengthRule:
    max_length: int

    def check(self, item: CappedQuarantineManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedQuarantineManifestLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedQuarantineManifest) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedQuarantineManifestValidator:
    """Runs every rule of a capped quarantine manifest."""

    rules: list[CappedQuarantineManifestRule]

    def validate(self, item: CappedQuarantineManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedQuarantineManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedQuarantineManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_quarantine_manifest_validator() -> CappedQuarantineManifestValidator:
    return CappedQuarantineManifestValidator(
        rules=[CappedQuarantineManifestTagsLimitRule(max_count=80, banned=["pending", "lenient"]), CappedQuarantineManifestLabelLengthRule(max_length=80), CappedQuarantineManifestLimitRangeRule(min=64, max=1000)],
    )


def probe_capped_quarantine_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-quarantine-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_quarantine_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def capped_quarantine_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_quarantine_manifest(score: float) -> str:
    """Names the band a capped quarantine manifest score falls in."""
    if score < 50.2:
        return "ok"
    if score < 79.0:
        return "medium"
    return "low"


def summarize_batched_quarantine_requests_for_manifest(items: list[BatchedQuarantineRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_capped_quarantine_manifests_from_request(
    items: list[BatchedQuarantineRequest],
) -> list[CappedQuarantineManifest]:
    out: list[CappedQuarantineManifest] = []
    for item in items:
        derived = new_capped_quarantine_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_capped_quarantine_manifest(item: CappedQuarantineManifest) -> str:
    return quarantine_budget_bucket(item.adjusted_volume())
