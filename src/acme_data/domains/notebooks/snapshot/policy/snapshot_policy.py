"""Snapshot policies: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.preference.pending_snapshot_forecast import PendingSnapshotForecast
from acme_data.domains.notebooks.snapshot.preference.snapshot_preference import snapshot_preference_bucket
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize


class SnapshotPolicyStatus(StrEnum):
    """Where a snapshot policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SnapshotPolicy:
    """A snapshot policy as the snapshot team keeps it."""

    code: str
    title: str
    updated_at: int
    discount: float
    minimum: float
    row_count: int
    status: SnapshotPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SnapshotPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SnapshotPolicyStatus) -> bool:
        match self.status:
            case SnapshotPolicyStatus.DRAFT:
                return next_ == SnapshotPolicyStatus.CLOSED
            case SnapshotPolicyStatus.PENDING:
                match next_:
                    case SnapshotPolicyStatus.CLOSED:
                        return True
                return False
            case SnapshotPolicyStatus.ACTIVE:
                return next_ == SnapshotPolicyStatus.SUSPENDED or next_ == SnapshotPolicyStatus.CLOSED
            case SnapshotPolicyStatus.SUSPENDED:
                return next_ == SnapshotPolicyStatus.CLOSED
        return False

    def move_to(self, next_: SnapshotPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"snapshot policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.updated_at) - self.discount, 2)

    def copy(self) -> SnapshotPolicy:
        return SnapshotPolicy(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            discount=self.discount,
            minimum=self.minimum,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_snapshot_policy(code: str, title: str) -> SnapshotPolicy:
    """Starts a snapshot policy in status draft."""
    return SnapshotPolicy(
        code=code,
        title=title,
        updated_at=0,
        discount=0.0,
        minimum=0.0,
        row_count=0,
        status=SnapshotPolicyStatus.DRAFT,
    )


class SnapshotPolicyRule(Protocol):
    """A rule a snapshot policy must pass. Check returns its problems, or none."""

    def check(self, item: SnapshotPolicy) -> list[str]: ...


@dataclass
class SnapshotPolicyMinimumRangeRule:
    min: float
    max: float

    def check(self, item: SnapshotPolicy) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotPolicyCodeLengthRule:
    max_length: int

    def check(self, item: SnapshotPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SnapshotPolicyUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotPolicy) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SnapshotPolicyRowCountRangeRule:
    min: int
    max: int

    def check(self, item: SnapshotPolicy) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class SnapshotPolicyRequiredTitleRule:
    message: str

    def check(self, item: SnapshotPolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SnapshotPolicyCodePrefixRule:
    prefix: str

    def check(self, item: SnapshotPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SnapshotPolicyValidator:
    """Runs every rule of a snapshot policy."""

    rules: list[SnapshotPolicyRule]

    def validate(self, item: SnapshotPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SnapshotPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SnapshotPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_snapshot_policy_validator() -> SnapshotPolicyValidator:
    return SnapshotPolicyValidator(
        rules=[SnapshotPolicyMinimumRangeRule(min=6.2, max=4661.3), SnapshotPolicyCodeLengthRule(max_length=16), SnapshotPolicyUpdatedAtRangeRule(min=32, max=3600), SnapshotPolicyRowCountRangeRule(min=32, max=32), SnapshotPolicyRequiredTitleRule(message="snapshot policy needs an entry"), SnapshotPolicyCodePrefixRule(prefix="OPS")],
    )


@dataclass
class SnapshotPolicyView:
    """How screens and exports show a snapshot policy."""

    code_text: str
    title: str
    updated_at: str
    discount: str
    minimum: str
    row_count: str
    status_label: str


def to_snapshot_policy_view(item: SnapshotPolicy) -> SnapshotPolicyView:
    return SnapshotPolicyView(
        code_text=item.code,
        title=item.title,
        updated_at=str(item.updated_at),
        discount=format(item.discount, ".2f"),
        minimum=format(item.minimum, ".2f"),
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_snapshot_policy_views(items: list[SnapshotPolicy]) -> list[SnapshotPolicyView]:
    views: list[SnapshotPolicyView] = []
    for item in items:
        views.append(to_snapshot_policy_view(item))
    return views


def sum_snapshot_policy_view(view: SnapshotPolicyView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_discount = float(view.discount)
    parsed_minimum = float(view.minimum)
    return float(parsed_updated_at) + parsed_discount + parsed_minimum


def merge_snapshot_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_snapshot_policy_code(code: str) -> str:
    """Puts a snapshot policy code in its canonical SP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SP-"):
        return clean
    return f"SP-{clean.replace(' ', '-')}"


def summarize_pending_snapshot_forecasts_for_policy(items: list[PendingSnapshotForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_snapshot_policies_from_forecast(items: list[PendingSnapshotForecast]) -> list[SnapshotPolicy]:
    out: list[SnapshotPolicy] = []
    for item in items:
        derived = new_snapshot_policy(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def estimate_snapshot_policy(item: SnapshotPolicy) -> str:
    return snapshot_preference_bucket(item.effective_exposure())
