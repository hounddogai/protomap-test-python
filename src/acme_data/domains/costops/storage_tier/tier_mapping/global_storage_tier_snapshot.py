"""Global storage tier snapshots: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class GlobalStorageTierSnapshotStatus(StrEnum):
    """Where a global storage tier snapshot is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalStorageTierSnapshot:
    """A global storage tier snapshot. Its code is unique within a tenant."""

    code: str
    name: str
    region: str
    limit: int
    locale: str
    schema_version: int
    reviewer: str
    rate: float
    archived: bool
    category: str
    status: GlobalStorageTierSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalStorageTierSnapshotStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalStorageTierSnapshotStatus) -> bool:
        match self.status:
            case GlobalStorageTierSnapshotStatus.OPEN:
                match next_:
                    case GlobalStorageTierSnapshotStatus.RESOLVED | GlobalStorageTierSnapshotStatus.REOPENED:
                        return True
                return False
            case GlobalStorageTierSnapshotStatus.IN_REVIEW:
                return next_ == GlobalStorageTierSnapshotStatus.REOPENED or next_ == GlobalStorageTierSnapshotStatus.ARCHIVED
            case GlobalStorageTierSnapshotStatus.RESOLVED:
                return next_ == GlobalStorageTierSnapshotStatus.ARCHIVED
            case GlobalStorageTierSnapshotStatus.REOPENED:
                match next_:
                    case GlobalStorageTierSnapshotStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalStorageTierSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global storage tier snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_total(self) -> float:
        return round(self.rate * float(self.schema_version), 2)

    def copy(self) -> GlobalStorageTierSnapshot:
        return GlobalStorageTierSnapshot(
            code=self.code,
            name=self.name,
            region=self.region,
            limit=self.limit,
            locale=self.locale,
            schema_version=self.schema_version,
            reviewer=self.reviewer,
            rate=self.rate,
            archived=self.archived,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_storage_tier_snapshot(code: str, name: str) -> GlobalStorageTierSnapshot:
    """Starts a global storage tier snapshot in status open."""
    return GlobalStorageTierSnapshot(
        code=code,
        name=name,
        region="",
        limit=0,
        locale="",
        schema_version=0,
        reviewer="",
        rate=0.0,
        archived=False,
        category="",
        status=GlobalStorageTierSnapshotStatus.OPEN,
    )


class GlobalStorageTierSnapshotRule(Protocol):
    """A rule a global storage tier snapshot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalStorageTierSnapshot) -> list[str]: ...


@dataclass
class GlobalStorageTierSnapshotLocaleLengthRule:
    max_length: int

    def check(self, item: GlobalStorageTierSnapshot) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalStorageTierSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: GlobalStorageTierSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class GlobalStorageTierSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: GlobalStorageTierSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalStorageTierSnapshotValidator:
    """Runs every rule of a global storage tier snapshot."""

    rules: list[GlobalStorageTierSnapshotRule]

    def validate(self, item: GlobalStorageTierSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalStorageTierSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalStorageTierSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_storage_tier_snapshot_validator() -> GlobalStorageTierSnapshotValidator:
    return GlobalStorageTierSnapshotValidator(
        rules=[GlobalStorageTierSnapshotLocaleLengthRule(max_length=32), GlobalStorageTierSnapshotAllowedCodeRule(allowed=["pending", "rolling", "weighted"]), GlobalStorageTierSnapshotCodePrefixRule(prefix="Q")],
    )


@dataclass
class GlobalStorageTierSnapshotView:
    """How screens and exports show a global storage tier snapshot."""

    code: str
    name_text: str
    region: str
    limit: str
    locale: str
    schema_version_text: str
    reviewer: str
    rate: str
    archived_text: str
    category: str
    status_label: str


def to_global_storage_tier_snapshot_view(item: GlobalStorageTierSnapshot) -> GlobalStorageTierSnapshotView:
    return GlobalStorageTierSnapshotView(
        code=truncate(item.code, 40),
        name_text=item.name,
        region=truncate(item.region, 120),
        limit=str(item.limit),
        locale=truncate(item.locale, 120),
        schema_version_text=str(item.schema_version),
        reviewer=item.reviewer,
        rate=format(item.rate, ".2f"),
        archived_text=f"{item.archived}",
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_global_storage_tier_snapshot_views(
    items: list[GlobalStorageTierSnapshot],
) -> list[GlobalStorageTierSnapshotView]:
    views: list[GlobalStorageTierSnapshotView] = []
    for item in items:
        views.append(to_global_storage_tier_snapshot_view(item))
    return views


def sum_global_storage_tier_snapshot_view(view: GlobalStorageTierSnapshotView) -> float:
    parsed_limit = int(view.limit)
    parsed_schema_version = int(view.schema_version_text)
    parsed_rate = float(view.rate)
    return float(parsed_limit) + float(parsed_schema_version) + parsed_rate


def global_storage_tier_snapshot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_global_storage_tier_snapshot(score: float) -> str:
    """Names the band a global storage tier snapshot score falls in."""
    if score < 34.8:
        return "watch"
    if score < 55.5:
        return "minimal"
    if score < 76.4:
        return "low"
    return "medium"


def global_storage_tier_snapshot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1996.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1996.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_storage_tier_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
