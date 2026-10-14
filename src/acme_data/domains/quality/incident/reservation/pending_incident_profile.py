"""Pending incident profiles: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.cycle.rule_set_cycle import RuleSetCycle
from acme_data.domains.quality.rule_set.cycle.rule_set_manifest import rule_set_manifest_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingIncidentProfileStatus(StrEnum):
    """Where a pending incident profile is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PendingIncidentProfile:
    """A pending incident profile. Its code is unique within a tenant."""

    code: str
    name: str
    null_ratio: float
    starts_at: int
    grace_days: int
    ends_at: int
    pinned: bool
    partition: str
    unit: str
    version: int
    margin: float
    status: PendingIncidentProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingIncidentProfileStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PendingIncidentProfileStatus) -> bool:
        match self.status:
            case PendingIncidentProfileStatus.PROPOSED:
                match next_:
                    case PendingIncidentProfileStatus.APPROVED | PendingIncidentProfileStatus.REJECTED:
                        return True
                return False
            case PendingIncidentProfileStatus.APPROVED:
                return next_ == PendingIncidentProfileStatus.WITHDRAWN
            case PendingIncidentProfileStatus.REJECTED:
                return next_ == PendingIncidentProfileStatus.WITHDRAWN
        return False

    def move_to(self, next_: PendingIncidentProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending incident profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(float(self.version) + float(self.starts_at), 2)

    def copy(self) -> PendingIncidentProfile:
        return PendingIncidentProfile(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            starts_at=self.starts_at,
            grace_days=self.grace_days,
            ends_at=self.ends_at,
            pinned=self.pinned,
            partition=self.partition,
            unit=self.unit,
            version=self.version,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_incident_profile(code: str, name: str) -> PendingIncidentProfile:
    """Starts a pending incident profile in status proposed."""
    return PendingIncidentProfile(
        code=code,
        name=name,
        null_ratio=0.0,
        starts_at=0,
        grace_days=0,
        ends_at=0,
        pinned=False,
        partition="",
        unit="",
        version=0,
        margin=0.0,
        status=PendingIncidentProfileStatus.PROPOSED,
    )


class PendingIncidentProfileRule(Protocol):
    """A rule a pending incident profile must pass. Check returns its problems, or none."""

    def check(self, item: PendingIncidentProfile) -> list[str]: ...


@dataclass
class PendingIncidentProfilePartitionLengthRule:
    max_length: int

    def check(self, item: PendingIncidentProfile) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentProfileRequiredUnitRule:
    message: str

    def check(self, item: PendingIncidentProfile) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingIncidentProfileCodePrefixRule:
    prefix: str

    def check(self, item: PendingIncidentProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingIncidentProfileEndsAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingIncidentProfile) -> list[str]:
        value = item.ends_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ends at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ends at {value} is above {self.max}")
        return problems


@dataclass
class PendingIncidentProfileNameLengthRule:
    max_length: int

    def check(self, item: PendingIncidentProfile) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingIncidentProfilePinnedGuardRule:
    limit: float

    def check(self, item: PendingIncidentProfile) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PendingIncidentProfileValidator:
    """Runs every rule of a pending incident profile."""

    rules: list[PendingIncidentProfileRule]

    def validate(self, item: PendingIncidentProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingIncidentProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingIncidentProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_incident_profile_validator() -> PendingIncidentProfileValidator:
    return PendingIncidentProfileValidator(
        rules=[PendingIncidentProfilePartitionLengthRule(max_length=16), PendingIncidentProfileRequiredUnitRule(message="pending incident profile needs an entry"), PendingIncidentProfileCodePrefixRule(prefix="Q"), PendingIncidentProfileEndsAtRangeRule(min=255, max=3600), PendingIncidentProfileNameLengthRule(max_length=86400), PendingIncidentProfilePinnedGuardRule(limit=7.6)],
    )


@dataclass
class PendingIncidentProfileReport:
    """Totals of pending incident profiles by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_pending_incident_profile_report(
    title: str,
    items: list[PendingIncidentProfile],
    clock: Clock,
) -> PendingIncidentProfileReport:
    groups: dict[str, list[PendingIncidentProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingIncidentProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return PendingIncidentProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def pending_incident_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_pending_incident_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-incident-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rule_set_cycles_for_profile(items: list[RuleSetCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_incident_profiles_from_cycle(items: list[RuleSetCycle]) -> list[PendingIncidentProfile]:
    out: list[PendingIncidentProfile] = []
    for item in items:
        derived = new_pending_incident_profile(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_pending_incident_profile(item: PendingIncidentProfile) -> str:
    return rule_set_manifest_bucket(item.weighted_load())
