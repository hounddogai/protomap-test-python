"""Batched chargeback manifests: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedChargebackManifestStatus(StrEnum):
    """Where a batched chargeback manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedChargebackManifest:
    """The record of a batched chargeback manifest and its current status."""

    code: str
    label: str
    accuracy: float
    schema_version: int
    timezone: str
    notes: str
    ends_at: int
    duration_minutes: int
    sequence: int
    locale: str
    category: str
    status: BatchedChargebackManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedChargebackManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedChargebackManifestStatus) -> bool:
        match self.status:
            case BatchedChargebackManifestStatus.REQUESTED:
                match next_:
                    case BatchedChargebackManifestStatus.GRANTED | BatchedChargebackManifestStatus.EXPIRED:
                        return True
                return False
            case BatchedChargebackManifestStatus.GRANTED:
                match next_:
                    case BatchedChargebackManifestStatus.EXPIRED:
                        return True
                return False
            case BatchedChargebackManifestStatus.REVOKED:
                match next_:
                    case BatchedChargebackManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedChargebackManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched chargeback manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.duration_minutes) + float(self.schema_version), 2)

    def copy(self) -> BatchedChargebackManifest:
        return BatchedChargebackManifest(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            timezone=self.timezone,
            notes=self.notes,
            ends_at=self.ends_at,
            duration_minutes=self.duration_minutes,
            sequence=self.sequence,
            locale=self.locale,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_batched_chargeback_manifest(code: str, label: str) -> BatchedChargebackManifest:
    """Starts a batched chargeback manifest in status requested."""
    return BatchedChargebackManifest(
        code=code,
        label=label,
        accuracy=0.0,
        schema_version=0,
        timezone="",
        notes="",
        ends_at=0,
        duration_minutes=0,
        sequence=0,
        locale="",
        category="",
        status=BatchedChargebackManifestStatus.REQUESTED,
    )


class BatchedChargebackManifestRule(Protocol):
    """A rule a batched chargeback manifest must pass. Check returns its problems, or none."""

    def check(self, item: BatchedChargebackManifest) -> list[str]: ...


@dataclass
class BatchedChargebackManifestAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: BatchedChargebackManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is stale"]
        return []


@dataclass
class BatchedChargebackManifestCodePrefixRule:
    prefix: str

    def check(self, item: BatchedChargebackManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedChargebackManifestTimezoneLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackManifest) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackManifestCodeLengthRule:
    max_length: int

    def check(self, item: BatchedChargebackManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedChargebackManifestRequiredCodeRule:
    message: str

    def check(self, item: BatchedChargebackManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedChargebackManifestValidator:
    """Runs every rule of a batched chargeback manifest."""

    rules: list[BatchedChargebackManifestRule]

    def validate(self, item: BatchedChargebackManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedChargebackManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedChargebackManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_chargeback_manifest_validator() -> BatchedChargebackManifestValidator:
    return BatchedChargebackManifestValidator(
        rules=[BatchedChargebackManifestAllowedTimezoneRule(allowed=["rolling"]), BatchedChargebackManifestCodePrefixRule(prefix="ACM"), BatchedChargebackManifestTimezoneLengthRule(max_length=1000), BatchedChargebackManifestCodeLengthRule(max_length=64), BatchedChargebackManifestRequiredCodeRule(message="batched chargeback manifest needs an entry")],
    )


@dataclass
class BatchedChargebackManifestView:
    """How screens and exports show a batched chargeback manifest."""

    code_text: str
    label_text: str
    accuracy_text: str
    schema_version: str
    timezone: str
    notes: str
    ends_at: str
    duration_minutes: str
    sequence: str
    locale_text: str
    category: str
    status_label: str


def to_batched_chargeback_manifest_view(item: BatchedChargebackManifest) -> BatchedChargebackManifestView:
    return BatchedChargebackManifestView(
        code_text=truncate(item.code, 120),
        label_text=item.label,
        accuracy_text=format(item.accuracy, ".2f"),
        schema_version=str(item.schema_version),
        timezone=item.timezone,
        notes=item.notes,
        ends_at=str(item.ends_at),
        duration_minutes=str(item.duration_minutes),
        sequence=str(item.sequence),
        locale_text=item.locale,
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_batched_chargeback_manifest_views(
    items: list[BatchedChargebackManifest],
) -> list[BatchedChargebackManifestView]:
    views: list[BatchedChargebackManifestView] = []
    for item in items:
        views.append(to_batched_chargeback_manifest_view(item))
    return views


def sum_batched_chargeback_manifest_view(view: BatchedChargebackManifestView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_schema_version = int(view.schema_version)
    parsed_ends_at = int(view.ends_at)
    return parsed_accuracy + float(parsed_schema_version) + float(parsed_ends_at)


@dataclass
class BatchedChargebackManifestReport:
    """Totals of batched chargeback manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_batched_chargeback_manifest_report(
    title: str,
    items: list[BatchedChargebackManifest],
    clock: Clock,
) -> BatchedChargebackManifestReport:
    groups: dict[str, list[BatchedChargebackManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedChargebackManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return BatchedChargebackManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_batched_chargeback_manifest(score: float) -> str:
    """Names the band a batched chargeback manifest score falls in."""
    if score < 22.6:
        return "elevated"
    if score < 48.9:
        return "critical"
    if score < 88.5:
        return "low"
    if score < 92.2:
        return "minimal"
    return "high"


def merge_batched_chargeback_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_batched_chargeback_manifest_code(code: str) -> str:
    """Puts a batched chargeback manifest code in its canonical BCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCM-"):
        return clean
    return f"BCM-{clean.replace(' ', '-')}"
