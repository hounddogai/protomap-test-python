"""Audit baselines: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.milestone.access_request_audit import AccessRequestAudit
from acme_data.domains.governance.access_request.milestone.access_request_milestone import (
    access_request_milestone_bucket,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AuditBaselineStatus(StrEnum):
    """Where a audit baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class AuditBaseline:
    """The record of a audit baseline and its current status."""

    code: str
    name: str
    approved: bool
    weight: float
    created_at: int
    tags: list[str]
    status: AuditBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: AuditBaselineStatus) -> bool:
        match self.status:
            case AuditBaselineStatus.PROPOSED:
                match next_:
                    case AuditBaselineStatus.APPROVED | AuditBaselineStatus.WITHDRAWN:
                        return True
                return False
            case AuditBaselineStatus.APPROVED:
                return next_ == AuditBaselineStatus.REJECTED or next_ == AuditBaselineStatus.WITHDRAWN
            case AuditBaselineStatus.REJECTED:
                return next_ == AuditBaselineStatus.WITHDRAWN
        return False

    def move_to(self, next_: AuditBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.weight + float(self.created_at), 2)

    def copy(self) -> AuditBaseline:
        return AuditBaseline(
            code=self.code,
            name=self.name,
            approved=self.approved,
            weight=self.weight,
            created_at=self.created_at,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_baseline(code: str, name: str) -> AuditBaseline:
    """Starts a audit baseline in status proposed."""
    return AuditBaseline(
        code=code,
        name=name,
        approved=False,
        weight=0.0,
        created_at=0,
        tags=[],
        status=AuditBaselineStatus.PROPOSED,
    )


class AuditBaselineRule(Protocol):
    """A rule a audit baseline must pass. Check returns its problems, or none."""

    def check(self, item: AuditBaseline) -> list[str]: ...


@dataclass
class AuditBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: AuditBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class AuditBaselineCodeLengthRule:
    max_length: int

    def check(self, item: AuditBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditBaselineCodePrefixRule:
    prefix: str

    def check(self, item: AuditBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditBaselineValidator:
    """Runs every rule of a audit baseline."""

    rules: list[AuditBaselineRule]

    def validate(self, item: AuditBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_baseline_validator() -> AuditBaselineValidator:
    return AuditBaselineValidator(
        rules=[AuditBaselineTagsLimitRule(max_count=64, banned=["strict", "tiered"]), AuditBaselineCodeLengthRule(max_length=86400), AuditBaselineCodePrefixRule(prefix="REF")],
    )


class AuditBaselineAdjuster(Protocol):
    """One step of the audit baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditBaseline, value: float) -> float: ...


@dataclass
class FlaggedAuditBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditBaselineWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: AuditBaseline, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentAuditBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AuditBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredAuditBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AuditBaselineEngine:
    """Runs the audit baseline steps in order and keeps a trace of each."""

    steps: list[AuditBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AuditBaseline) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[AuditBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_audit_baseline_engine(flags: Registry) -> AuditBaselineEngine:
    return AuditBaselineEngine(
        steps=[FlaggedAuditBaselineAdjuster(flags=flags, flag="audit-baseline-legacy", percent=-0.7), AuditBaselineWeightOffsetAdjuster(weight=0.21), PercentAuditBaselineAdjuster(percent=-3.2), TieredAuditBaselineAdjuster(bounds=[1042.0, 7751.0], rates=[0.97, 0.92])],
        trace=[],
        floor=3.2,
        ceiling=58468.6,
    )


@dataclass
class AuditBaselineView:
    """How screens and exports show a audit baseline."""

    code: str
    name: str
    approved: str
    weight_text: str
    created_at_text: str
    status_label: str


def to_audit_baseline_view(item: AuditBaseline) -> AuditBaselineView:
    return AuditBaselineView(
        code=item.code,
        name=truncate(item.name, 64),
        approved=f"{item.approved}",
        weight_text=format(item.weight, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_audit_baseline_views(items: list[AuditBaseline]) -> list[AuditBaselineView]:
    views: list[AuditBaselineView] = []
    for item in items:
        views.append(to_audit_baseline_view(item))
    return views


def sum_audit_baseline_view(view: AuditBaselineView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_created_at = int(view.created_at_text)
    return parsed_weight + float(parsed_created_at)


def merge_audit_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_audit_baseline(score: float) -> str:
    """Names the band a audit baseline score falls in."""
    if score < 17.0:
        return "elevated"
    if score < 89.9:
        return "medium"
    return "watch"


def probe_audit_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_access_request_audits_for_baseline(items: list[AccessRequestAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_audit_baselines_from_audit(items: list[AccessRequestAudit]) -> list[AuditBaseline]:
    out: list[AuditBaseline] = []
    for item in items:
        derived = new_audit_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_audit_baseline(item: AuditBaseline) -> str:
    return access_request_milestone_bucket(item.effective_value())
