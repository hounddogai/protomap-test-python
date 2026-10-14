"""Fallback connector thresholds: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.connector_metric.lenient_connector_metric import LenientConnectorMetric
from acme_data.domains.ingestion.connector.connector_metric.scheduled_connector_claim import (
    normalize_scheduled_connector_claim_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackConnectorThresholdStatus(StrEnum):
    """Where a fallback connector threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackConnectorThreshold:
    """A fallback connector threshold. Its code is unique within a tenant."""

    code: str
    title: str
    discount: float
    source: str
    created_at: int
    status: FallbackConnectorThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConnectorThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackConnectorThresholdStatus) -> bool:
        match self.status:
            case FallbackConnectorThresholdStatus.PROPOSED:
                return next_ == FallbackConnectorThresholdStatus.APPROVED or next_ == FallbackConnectorThresholdStatus.REJECTED
            case FallbackConnectorThresholdStatus.APPROVED:
                match next_:
                    case FallbackConnectorThresholdStatus.REJECTED | FallbackConnectorThresholdStatus.WITHDRAWN:
                        return True
                return False
            case FallbackConnectorThresholdStatus.REJECTED:
                match next_:
                    case FallbackConnectorThresholdStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackConnectorThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback connector threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_load(self) -> float:
        return round(self.discount * float(self.created_at), 2)

    def copy(self) -> FallbackConnectorThreshold:
        return FallbackConnectorThreshold(
            code=self.code,
            title=self.title,
            discount=self.discount,
            source=self.source,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_fallback_connector_threshold(code: str, title: str) -> FallbackConnectorThreshold:
    """Starts a fallback connector threshold in status proposed."""
    return FallbackConnectorThreshold(
        code=code,
        title=title,
        discount=0.0,
        source="",
        created_at=0,
        status=FallbackConnectorThresholdStatus.PROPOSED,
    )


class FallbackConnectorThresholdRule(Protocol):
    """A rule a fallback connector threshold must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConnectorThreshold) -> list[str]: ...


@dataclass
class FallbackConnectorThresholdCodeLengthRule:
    max_length: int

    def check(self, item: FallbackConnectorThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConnectorThresholdAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FallbackConnectorThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class FallbackConnectorThresholdCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: FallbackConnectorThreshold) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class FallbackConnectorThresholdValidator:
    """Runs every rule of a fallback connector threshold."""

    rules: list[FallbackConnectorThresholdRule]

    def validate(self, item: FallbackConnectorThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackConnectorThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConnectorThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_connector_threshold_validator() -> FallbackConnectorThresholdValidator:
    return FallbackConnectorThresholdValidator(
        rules=[FallbackConnectorThresholdCodeLengthRule(max_length=86400), FallbackConnectorThresholdAllowedCodeRule(allowed=["primary", "manual"]), FallbackConnectorThresholdCreatedAtRangeRule(min=80, max=86400)],
    )


@dataclass
class FallbackConnectorThresholdView:
    """How screens and exports show a fallback connector threshold."""

    code_text: str
    title: str
    discount: str
    source: str
    created_at_text: str
    status_label: str


def to_fallback_connector_threshold_view(item: FallbackConnectorThreshold) -> FallbackConnectorThresholdView:
    return FallbackConnectorThresholdView(
        code_text=item.code,
        title=item.title,
        discount=format(item.discount, ".2f"),
        source=truncate(item.source, 80),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_connector_threshold_views(
    items: list[FallbackConnectorThreshold],
) -> list[FallbackConnectorThresholdView]:
    views: list[FallbackConnectorThresholdView] = []
    for item in items:
        views.append(to_fallback_connector_threshold_view(item))
    return views


def sum_fallback_connector_threshold_view(view: FallbackConnectorThresholdView) -> float:
    parsed_discount = float(view.discount)
    parsed_created_at = int(view.created_at_text)
    return parsed_discount + float(parsed_created_at)


@dataclass
class FallbackConnectorThresholdReport:
    """Totals of fallback connector thresholds by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_fallback_connector_threshold_report(
    title: str,
    items: list[FallbackConnectorThreshold],
    clock: Clock,
) -> FallbackConnectorThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return FallbackConnectorThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def fallback_connector_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_fallback_connector_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_lenient_connector_metrics_for_threshold(items: list[LenientConnectorMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_fallback_connector_thresholds_from_metric(
    items: list[LenientConnectorMetric],
) -> list[FallbackConnectorThreshold]:
    out: list[FallbackConnectorThreshold] = []
    for item in items:
        derived = new_fallback_connector_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_fallback_connector_threshold(item: FallbackConnectorThreshold) -> str:
    return normalize_scheduled_connector_claim_code(item.code)
