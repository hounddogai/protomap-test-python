"""Capped training run thresholds: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedTrainingRunThresholdStatus(StrEnum):
    """Where a capped training run threshold is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CappedTrainingRunThreshold:
    """One capped training run threshold, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    external_ref: str
    budget: float
    timezone: str
    notes: str
    status: CappedTrainingRunThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedTrainingRunThresholdStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CappedTrainingRunThresholdStatus) -> bool:
        match self.status:
            case CappedTrainingRunThresholdStatus.OPEN:
                return next_ == CappedTrainingRunThresholdStatus.REOPENED or next_ == CappedTrainingRunThresholdStatus.ARCHIVED
            case CappedTrainingRunThresholdStatus.IN_REVIEW:
                return next_ == CappedTrainingRunThresholdStatus.RESOLVED or next_ == CappedTrainingRunThresholdStatus.ARCHIVED
            case CappedTrainingRunThresholdStatus.RESOLVED:
                return next_ == CappedTrainingRunThresholdStatus.REOPENED or next_ == CappedTrainingRunThresholdStatus.ARCHIVED
            case CappedTrainingRunThresholdStatus.REOPENED:
                match next_:
                    case CappedTrainingRunThresholdStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedTrainingRunThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped training run threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.budget

    def copy(self) -> CappedTrainingRunThreshold:
        return CappedTrainingRunThreshold(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            external_ref=self.external_ref,
            budget=self.budget,
            timezone=self.timezone,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_training_run_threshold(code: str, label: str) -> CappedTrainingRunThreshold:
    """Starts a capped training run threshold in status open."""
    return CappedTrainingRunThreshold(
        code=code,
        label=label,
        job_id="",
        external_ref="",
        budget=0.0,
        timezone="",
        notes="",
        status=CappedTrainingRunThresholdStatus.OPEN,
    )


class CappedTrainingRunThresholdRule(Protocol):
    """A rule a capped training run threshold must pass. Check returns its problems, or none."""

    def check(self, item: CappedTrainingRunThreshold) -> list[str]: ...


@dataclass
class CappedTrainingRunThresholdRequiredCodeRule:
    message: str

    def check(self, item: CappedTrainingRunThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTrainingRunThresholdRequiredLabelRule:
    message: str

    def check(self, item: CappedTrainingRunThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTrainingRunThresholdRequiredJobIdRule:
    message: str

    def check(self, item: CappedTrainingRunThreshold) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedTrainingRunThresholdLabelLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunThresholdExternalRefLengthRule:
    max_length: int

    def check(self, item: CappedTrainingRunThreshold) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedTrainingRunThresholdValidator:
    """Runs every rule of a capped training run threshold."""

    rules: list[CappedTrainingRunThresholdRule]

    def validate(self, item: CappedTrainingRunThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedTrainingRunThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedTrainingRunThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_training_run_threshold_validator() -> CappedTrainingRunThresholdValidator:
    return CappedTrainingRunThresholdValidator(
        rules=[CappedTrainingRunThresholdRequiredCodeRule(message="capped training run threshold needs a value"), CappedTrainingRunThresholdRequiredLabelRule(message="capped training run threshold needs a value"), CappedTrainingRunThresholdRequiredJobIdRule(message="capped training run threshold needs an entry"), CappedTrainingRunThresholdLabelLengthRule(max_length=16), CappedTrainingRunThresholdExternalRefLengthRule(max_length=16)],
    )


@dataclass
class CappedTrainingRunThresholdView:
    """How screens and exports show a capped training run threshold."""

    code: str
    label_text: str
    job_id_text: str
    external_ref: str
    budget: str
    timezone: str
    notes: str
    status_label: str


def to_capped_training_run_threshold_view(item: CappedTrainingRunThreshold) -> CappedTrainingRunThresholdView:
    return CappedTrainingRunThresholdView(
        code=truncate(item.code, 120),
        label_text=item.label,
        job_id_text=item.job_id,
        external_ref=truncate(item.external_ref, 120),
        budget=format(item.budget, ".2f"),
        timezone=item.timezone,
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_capped_training_run_threshold_views(
    items: list[CappedTrainingRunThreshold],
) -> list[CappedTrainingRunThresholdView]:
    views: list[CappedTrainingRunThresholdView] = []
    for item in items:
        views.append(to_capped_training_run_threshold_view(item))
    return views


def sum_capped_training_run_threshold_view(view: CappedTrainingRunThresholdView) -> float:
    parsed_budget = float(view.budget)
    return parsed_budget


@dataclass
class CappedTrainingRunThresholdReport:
    """Totals of capped training run thresholds by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_capped_training_run_threshold_report(
    title: str,
    items: list[CappedTrainingRunThreshold],
    clock: Clock,
) -> CappedTrainingRunThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return CappedTrainingRunThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_capped_training_run_threshold_code(code: str) -> str:
    """Puts a capped training run threshold code in its canonical CTRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CTRT-"):
        return clean
    return f"CTRT-{clean.replace(' ', '-')}"


def capped_training_run_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.95
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
