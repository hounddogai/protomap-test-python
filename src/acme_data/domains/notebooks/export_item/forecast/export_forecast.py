"""Export forecasts: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.milestone.pending_snapshot_proposal import PendingSnapshotProposal
from acme_data.domains.notebooks.snapshot.milestone.weighted_snapshot_milestone import (
    normalize_weighted_snapshot_milestone_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class ExportForecastStatus(StrEnum):
    """Where a export forecast is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExportForecast:
    """A export forecast. Its code is unique within a tenant."""

    code: str
    name: str
    pinned: bool
    attributes: dict[str, str]
    bytes_scanned: int
    retries: int
    segment: str
    discount: float
    expires_at: int
    title: str
    status: ExportForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportForecastStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExportForecastStatus) -> bool:
        match self.status:
            case ExportForecastStatus.PROPOSED:
                return next_ == ExportForecastStatus.REJECTED
            case ExportForecastStatus.APPROVED:
                match next_:
                    case ExportForecastStatus.REJECTED:
                        return True
                return False
            case ExportForecastStatus.REJECTED:
                return next_ == ExportForecastStatus.WITHDRAWN
        return False

    def move_to(self, next_: ExportForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(self.discount - float(self.expires_at), 2)

    def copy(self) -> ExportForecast:
        return ExportForecast(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            retries=self.retries,
            segment=self.segment,
            discount=self.discount,
            expires_at=self.expires_at,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_export_forecast(code: str, name: str) -> ExportForecast:
    """Starts a export forecast in status proposed."""
    return ExportForecast(
        code=code,
        name=name,
        pinned=False,
        attributes={},
        bytes_scanned=0,
        retries=0,
        segment="",
        discount=0.0,
        expires_at=0,
        title="",
        status=ExportForecastStatus.PROPOSED,
    )


class ExportForecastRule(Protocol):
    """A rule a export forecast must pass. Check returns its problems, or none."""

    def check(self, item: ExportForecast) -> list[str]: ...


@dataclass
class ExportForecastPinnedGuardRule:
    limit: int

    def check(self, item: ExportForecast) -> list[str]:
        if item.pinned and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while pinned"]
        return []


@dataclass
class ExportForecastRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ExportForecast) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportForecastRequiredSegmentRule:
    message: str

    def check(self, item: ExportForecast) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportForecastExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExportForecast) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class ExportForecastValidator:
    """Runs every rule of a export forecast."""

    rules: list[ExportForecastRule]

    def validate(self, item: ExportForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_forecast_validator() -> ExportForecastValidator:
    return ExportForecastValidator(
        rules=[ExportForecastPinnedGuardRule(limit=32), ExportForecastRetriesRangeRule(min=64, max=86400), ExportForecastRequiredSegmentRule(message="export forecast needs an entry"), ExportForecastExpiresAtRangeRule(min=80, max=86400)],
    )


@dataclass
class ExportForecastView:
    """How screens and exports show a export forecast."""

    code: str
    name: str
    pinned: str
    bytes_scanned: str
    retries: str
    segment_text: str
    discount_text: str
    expires_at: str
    title: str
    status_label: str


def to_export_forecast_view(item: ExportForecast) -> ExportForecastView:
    return ExportForecastView(
        code=item.code,
        name=item.name,
        pinned=f"{item.pinned}",
        bytes_scanned=str(item.bytes_scanned),
        retries=str(item.retries),
        segment_text=truncate(item.segment, 40),
        discount_text=format(item.discount, ".2f"),
        expires_at=str(item.expires_at),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_export_forecast_views(items: list[ExportForecast]) -> list[ExportForecastView]:
    views: list[ExportForecastView] = []
    for item in items:
        views.append(to_export_forecast_view(item))
    return views


def sum_export_forecast_view(view: ExportForecastView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount_text)
    return float(parsed_bytes_scanned) + float(parsed_retries) + parsed_discount


def normalize_export_forecast_code(code: str) -> str:
    """Puts a export forecast code in its canonical EF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EF-"):
        return clean
    return f"EF-{clean.replace(' ', '-')}"


def merge_export_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_snapshot_proposals_for_forecast(items: list[PendingSnapshotProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_export_forecasts_from_proposal(items: list[PendingSnapshotProposal]) -> list[ExportForecast]:
    out: list[ExportForecast] = []
    for item in items:
        derived = new_export_forecast(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def compute_export_forecast(item: ExportForecast) -> str:
    return normalize_weighted_snapshot_milestone_code(item.code)
