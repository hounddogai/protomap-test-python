"""Capped audit digests: the record, its validation rules, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.milestone.capped_consent_slot import capped_consent_slot_bucket
from acme_data.domains.governance.consent.milestone.seasonal_consent_milestone import SeasonalConsentMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedAuditDigestStatus(StrEnum):
    """Where a capped audit digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedAuditDigest:
    """A capped audit digest as the audit team keeps it."""

    code: str
    name: str
    active: bool
    updated_at: int
    description: str
    bytes_scanned: int
    capacity: int
    created_at: int
    column: str
    status: CappedAuditDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedAuditDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedAuditDigestStatus) -> bool:
        match self.status:
            case CappedAuditDigestStatus.OPEN:
                return next_ == CappedAuditDigestStatus.RESOLVED
            case CappedAuditDigestStatus.IN_REVIEW:
                match next_:
                    case CappedAuditDigestStatus.ARCHIVED:
                        return True
                return False
            case CappedAuditDigestStatus.RESOLVED:
                match next_:
                    case CappedAuditDigestStatus.REOPENED | CappedAuditDigestStatus.ARCHIVED:
                        return True
                return False
            case CappedAuditDigestStatus.REOPENED:
                match next_:
                    case CappedAuditDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedAuditDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped audit digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.updated_at) + float(self.capacity), 2)

    def copy(self) -> CappedAuditDigest:
        return CappedAuditDigest(
            code=self.code,
            name=self.name,
            active=self.active,
            updated_at=self.updated_at,
            description=self.description,
            bytes_scanned=self.bytes_scanned,
            capacity=self.capacity,
            created_at=self.created_at,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_audit_digest(code: str, name: str) -> CappedAuditDigest:
    """Starts a capped audit digest in status open."""
    return CappedAuditDigest(
        code=code,
        name=name,
        active=False,
        updated_at=0,
        description="",
        bytes_scanned=0,
        capacity=0,
        created_at=0,
        column="",
        status=CappedAuditDigestStatus.OPEN,
    )


class CappedAuditDigestRule(Protocol):
    """A rule a capped audit digest must pass. Check returns its problems, or none."""

    def check(self, item: CappedAuditDigest) -> list[str]: ...


@dataclass
class CappedAuditDigestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedAuditDigest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAuditDigestCodePrefixRule:
    prefix: str

    def check(self, item: CappedAuditDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedAuditDigestDescriptionLengthRule:
    max_length: int

    def check(self, item: CappedAuditDigest) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditDigestCodeLengthRule:
    max_length: int

    def check(self, item: CappedAuditDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedAuditDigestCapacityRangeRule:
    min: int
    max: int

    def check(self, item: CappedAuditDigest) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class CappedAuditDigestCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedAuditDigest) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedAuditDigestValidator:
    """Runs every rule of a capped audit digest."""

    rules: list[CappedAuditDigestRule]

    def validate(self, item: CappedAuditDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedAuditDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedAuditDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_audit_digest_validator() -> CappedAuditDigestValidator:
    return CappedAuditDigestValidator(
        rules=[CappedAuditDigestUpdatedAtRangeRule(min=16, max=255), CappedAuditDigestCodePrefixRule(prefix="Q"), CappedAuditDigestDescriptionLengthRule(max_length=32), CappedAuditDigestCodeLengthRule(max_length=3600), CappedAuditDigestCapacityRangeRule(min=64, max=3600), CappedAuditDigestCreatedAtRangeRule(min=16, max=80)],
    )


@dataclass
class CappedAuditDigestReport:
    """Totals of capped audit digests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_audit_digest_report(
    title: str,
    items: list[CappedAuditDigest],
    clock: Clock,
) -> CappedAuditDigestReport:
    groups: dict[str, list[CappedAuditDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedAuditDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return CappedAuditDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_audit_digest_code(code: str) -> str:
    """Puts a capped audit digest code in its canonical CAD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CAD-"):
        return clean
    return f"CAD-{clean.replace(' ', '-')}"


def capped_audit_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_consent_milestones_for_digest(items: list[SeasonalConsentMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_capped_audit_digests_from_milestone(items: list[SeasonalConsentMilestone]) -> list[CappedAuditDigest]:
    out: list[CappedAuditDigest] = []
    for item in items:
        derived = new_capped_audit_digest(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_capped_audit_digest(item: CappedAuditDigest) -> str:
    return capped_consent_slot_bucket(item.projected_volume())
