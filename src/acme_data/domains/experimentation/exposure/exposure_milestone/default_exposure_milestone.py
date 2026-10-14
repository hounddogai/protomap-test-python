"""Default exposure milestones: the record, its validation rules, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.experiment.experiment_entry.experiment_baseline import (
    classify_experiment_baseline,
)
from acme_data.domains.experimentation.experiment.experiment_entry.manual_experiment_summary import (
    ManualExperimentSummary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultExposureMilestoneStatus(StrEnum):
    """Where a default exposure milestone is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultExposureMilestone:
    """The record of a default exposure milestone and its current status."""

    code: str
    label: str
    revision: int
    ratio: float
    category: str
    grace_days: int
    description: str
    external_ref: str
    freshness_hours: int
    owner_id: str
    timezone: str
    status: DefaultExposureMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExposureMilestoneStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultExposureMilestoneStatus) -> bool:
        match self.status:
            case DefaultExposureMilestoneStatus.NEW:
                match next_:
                    case DefaultExposureMilestoneStatus.RUNNING | DefaultExposureMilestoneStatus.DONE:
                        return True
                return False
            case DefaultExposureMilestoneStatus.QUEUED:
                return next_ == DefaultExposureMilestoneStatus.RUNNING or next_ == DefaultExposureMilestoneStatus.FAILED
            case DefaultExposureMilestoneStatus.RUNNING:
                return next_ == DefaultExposureMilestoneStatus.FAILED
            case DefaultExposureMilestoneStatus.DONE:
                return next_ == DefaultExposureMilestoneStatus.FAILED
        return False

    def move_to(self, next_: DefaultExposureMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default exposure milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.freshness_hours) + self.ratio, 2)

    def copy(self) -> DefaultExposureMilestone:
        return DefaultExposureMilestone(
            code=self.code,
            label=self.label,
            revision=self.revision,
            ratio=self.ratio,
            category=self.category,
            grace_days=self.grace_days,
            description=self.description,
            external_ref=self.external_ref,
            freshness_hours=self.freshness_hours,
            owner_id=self.owner_id,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_default_exposure_milestone(code: str, label: str) -> DefaultExposureMilestone:
    """Starts a default exposure milestone in status new."""
    return DefaultExposureMilestone(
        code=code,
        label=label,
        revision=0,
        ratio=0.0,
        category="",
        grace_days=0,
        description="",
        external_ref="",
        freshness_hours=0,
        owner_id="",
        timezone="",
        status=DefaultExposureMilestoneStatus.NEW,
    )


class DefaultExposureMilestoneRule(Protocol):
    """A rule a default exposure milestone must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExposureMilestone) -> list[str]: ...


@dataclass
class DefaultExposureMilestoneRequiredCodeRule:
    message: str

    def check(self, item: DefaultExposureMilestone) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExposureMilestoneCodePrefixRule:
    prefix: str

    def check(self, item: DefaultExposureMilestone) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultExposureMilestoneLabelLengthRule:
    max_length: int

    def check(self, item: DefaultExposureMilestone) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExposureMilestoneCategoryLengthRule:
    max_length: int

    def check(self, item: DefaultExposureMilestone) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExposureMilestoneRequiredDescriptionRule:
    message: str

    def check(self, item: DefaultExposureMilestone) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExposureMilestoneValidator:
    """Runs every rule of a default exposure milestone."""

    rules: list[DefaultExposureMilestoneRule]

    def validate(self, item: DefaultExposureMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultExposureMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExposureMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_exposure_milestone_validator() -> DefaultExposureMilestoneValidator:
    return DefaultExposureMilestoneValidator(
        rules=[DefaultExposureMilestoneRequiredCodeRule(message="default exposure milestone needs an entry"), DefaultExposureMilestoneCodePrefixRule(prefix="X"), DefaultExposureMilestoneLabelLengthRule(max_length=86400), DefaultExposureMilestoneCategoryLengthRule(max_length=86400), DefaultExposureMilestoneRequiredDescriptionRule(message="default exposure milestone needs an entry")],
    )


@dataclass
class DefaultExposureMilestoneView:
    """How screens and exports show a default exposure milestone."""

    code: str
    label: str
    revision_text: str
    ratio: str
    category: str
    grace_days: str
    description: str
    external_ref: str
    freshness_hours_text: str
    owner_id_text: str
    timezone: str
    status_label: str


def to_default_exposure_milestone_view(item: DefaultExposureMilestone) -> DefaultExposureMilestoneView:
    return DefaultExposureMilestoneView(
        code=item.code,
        label=item.label,
        revision_text=str(item.revision),
        ratio=format(item.ratio, ".2f"),
        category=item.category,
        grace_days=str(item.grace_days),
        description=item.description,
        external_ref=truncate(item.external_ref, 80),
        freshness_hours_text=str(item.freshness_hours),
        owner_id_text=item.owner_id,
        timezone=truncate(item.timezone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_default_exposure_milestone_views(
    items: list[DefaultExposureMilestone],
) -> list[DefaultExposureMilestoneView]:
    views: list[DefaultExposureMilestoneView] = []
    for item in items:
        views.append(to_default_exposure_milestone_view(item))
    return views


def sum_default_exposure_milestone_view(view: DefaultExposureMilestoneView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_ratio = float(view.ratio)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_revision) + parsed_ratio + float(parsed_grace_days)


@dataclass
class DefaultExposureMilestoneReport:
    """Totals of default exposure milestones by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_default_exposure_milestone_report(
    title: str,
    items: list[DefaultExposureMilestone],
    clock: Clock,
) -> DefaultExposureMilestoneReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return DefaultExposureMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_exposure_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.3
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_exposure_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def normalize_default_exposure_milestone_code(code: str) -> str:
    """Puts a default exposure milestone code in its canonical DEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DEM-"):
        return clean
    return f"DEM-{clean.replace(' ', '-')}"


def summarize_manual_experiment_summaries_for_milestone(items: list[ManualExperimentSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_default_exposure_milestones_from_summary(
    items: list[ManualExperimentSummary],
) -> list[DefaultExposureMilestone]:
    out: list[DefaultExposureMilestone] = []
    for item in items:
        derived = new_default_exposure_milestone(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_default_exposure_milestone(item: DefaultExposureMilestone) -> str:
    return classify_experiment_baseline(item.weighted_total())
