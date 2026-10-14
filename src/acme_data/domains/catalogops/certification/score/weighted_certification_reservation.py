"""Weighted certification reservations: the record, its validation rules, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.window.batched_steward_tier import (
    BatchedStewardTier,
    batched_steward_tier_bucket,
)
from acme_data.domains.catalogops.tag_policy.preference.tag_policy_preference import (
    TagPolicyPreference,
    normalize_tag_policy_preference_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class WeightedCertificationReservationStatus(StrEnum):
    """Where a weighted certification reservation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WeightedCertificationReservation:
    """A weighted certification reservation. Its code is unique within a tenant."""

    code: str
    label: str
    segment: str
    external_ref: str
    threshold: float
    status: WeightedCertificationReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCertificationReservationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WeightedCertificationReservationStatus) -> bool:
        match self.status:
            case WeightedCertificationReservationStatus.NEW:
                return next_ == WeightedCertificationReservationStatus.RUNNING
            case WeightedCertificationReservationStatus.QUEUED:
                match next_:
                    case WeightedCertificationReservationStatus.FAILED:
                        return True
                return False
            case WeightedCertificationReservationStatus.RUNNING:
                return next_ == WeightedCertificationReservationStatus.DONE or next_ == WeightedCertificationReservationStatus.FAILED
            case WeightedCertificationReservationStatus.DONE:
                return next_ == WeightedCertificationReservationStatus.FAILED
        return False

    def move_to(self, next_: WeightedCertificationReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted certification reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted certification reservation'} {self.code}"

    def measured_value(self) -> float:
        return self.threshold

    def copy(self) -> WeightedCertificationReservation:
        return WeightedCertificationReservation(
            code=self.code,
            label=self.label,
            segment=self.segment,
            external_ref=self.external_ref,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_weighted_certification_reservation(code: str, label: str) -> WeightedCertificationReservation:
    """Starts a weighted certification reservation in status new."""
    return WeightedCertificationReservation(
        code=code,
        label=label,
        segment="",
        external_ref="",
        threshold=0.0,
        status=WeightedCertificationReservationStatus.NEW,
    )


class WeightedCertificationReservationRule(Protocol):
    """A rule a weighted certification reservation must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCertificationReservation) -> list[str]: ...


@dataclass
class WeightedCertificationReservationExternalRefLengthRule:
    max_length: int

    def check(self, item: WeightedCertificationReservation) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCertificationReservationLabelLengthRule:
    max_length: int

    def check(self, item: WeightedCertificationReservation) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCertificationReservationThresholdRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCertificationReservation) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class WeightedCertificationReservationValidator:
    """Runs every rule of a weighted certification reservation."""

    rules: list[WeightedCertificationReservationRule]

    def validate(self, item: WeightedCertificationReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCertificationReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCertificationReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_certification_reservation_validator() -> WeightedCertificationReservationValidator:
    return WeightedCertificationReservationValidator(
        rules=[WeightedCertificationReservationExternalRefLengthRule(max_length=255), WeightedCertificationReservationLabelLengthRule(max_length=3600), WeightedCertificationReservationThresholdRangeRule(min=5.2, max=1094.4)],
    )


@dataclass
class WeightedCertificationReservationView:
    """How screens and exports show a weighted certification reservation."""

    code: str
    label_text: str
    segment: str
    external_ref_text: str
    threshold: str
    status_label: str


def to_weighted_certification_reservation_view(
    item: WeightedCertificationReservation,
) -> WeightedCertificationReservationView:
    return WeightedCertificationReservationView(
        code=truncate(item.code, 40),
        label_text=item.label,
        segment=item.segment,
        external_ref_text=item.external_ref,
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_certification_reservation_views(
    items: list[WeightedCertificationReservation],
) -> list[WeightedCertificationReservationView]:
    views: list[WeightedCertificationReservationView] = []
    for item in items:
        views.append(to_weighted_certification_reservation_view(item))
    return views


def sum_weighted_certification_reservation_view(view: WeightedCertificationReservationView) -> float:
    parsed_threshold = float(view.threshold)
    return parsed_threshold


@dataclass
class WeightedCertificationReservationReport:
    """Totals of weighted certification reservations by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_weighted_certification_reservation_report(
    title: str,
    items: list[WeightedCertificationReservation],
    clock: Clock,
) -> WeightedCertificationReservationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return WeightedCertificationReservationReport(
        title=title,
        totals=totals,
        counts=counts,
        generated_at=clock.now(),
    )


def merge_weighted_certification_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_weighted_certification_reservation_code(code: str) -> str:
    """Puts a weighted certification reservation code in its canonical WCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCR-"):
        return clean
    return f"WCR-{clean.replace(' ', '-')}"


def summarize_batched_steward_tiers_for_reservation(items: list[BatchedStewardTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_weighted_certification_reservations_from_tier(
    items: list[BatchedStewardTier],
) -> list[WeightedCertificationReservation]:
    out: list[WeightedCertificationReservation] = []
    for item in items:
        derived = new_weighted_certification_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_weighted_certification_reservation(item: WeightedCertificationReservation) -> str:
    return batched_steward_tier_bucket(item.measured_value())


def summarize_tag_policy_preferences_for_reservation(items: list[TagPolicyPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_weighted_certification_reservations_from_preference(
    items: list[TagPolicyPreference],
) -> list[WeightedCertificationReservation]:
    out: list[WeightedCertificationReservation] = []
    for item in items:
        derived = new_weighted_certification_reservation(item.code + "-next", item.label())
        out.append(derived)
    return out


def settle_weighted_certification_reservation(item: WeightedCertificationReservation) -> str:
    return normalize_tag_policy_preference_code(item.code)
