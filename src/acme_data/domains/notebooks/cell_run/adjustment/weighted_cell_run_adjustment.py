"""Weighted cell run adjustments: the record, its validation rules, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.snapshot.record_item.adaptive_snapshot_record import AdaptiveSnapshotRecord
from acme_data.domains.notebooks.snapshot.record_item.snapshot_metric import snapshot_metric_weight
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedCellRunAdjustmentStatus(StrEnum):
    """Where a weighted cell run adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class WeightedCellRunAdjustment:
    """A weighted cell run adjustment as the cell run team keeps it."""

    code: str
    title: str
    name: str
    contact_email: str
    dataset_id: str
    weight: float
    sample_rate: float
    version: int
    status: WeightedCellRunAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCellRunAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: WeightedCellRunAdjustmentStatus) -> bool:
        match self.status:
            case WeightedCellRunAdjustmentStatus.OPEN:
                return next_ == WeightedCellRunAdjustmentStatus.RESOLVED
            case WeightedCellRunAdjustmentStatus.IN_REVIEW:
                return next_ == WeightedCellRunAdjustmentStatus.RESOLVED
            case WeightedCellRunAdjustmentStatus.RESOLVED:
                match next_:
                    case WeightedCellRunAdjustmentStatus.REOPENED | WeightedCellRunAdjustmentStatus.ARCHIVED:
                        return True
                return False
            case WeightedCellRunAdjustmentStatus.REOPENED:
                match next_:
                    case WeightedCellRunAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedCellRunAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted cell run adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(self.sample_rate * float(self.version), 2)

    def copy(self) -> WeightedCellRunAdjustment:
        return WeightedCellRunAdjustment(
            code=self.code,
            title=self.title,
            name=self.name,
            contact_email=self.contact_email,
            dataset_id=self.dataset_id,
            weight=self.weight,
            sample_rate=self.sample_rate,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_cell_run_adjustment(code: str, title: str) -> WeightedCellRunAdjustment:
    """Starts a weighted cell run adjustment in status open."""
    return WeightedCellRunAdjustment(
        code=code,
        title=title,
        name="",
        contact_email="",
        dataset_id="",
        weight=0.0,
        sample_rate=0.0,
        version=0,
        status=WeightedCellRunAdjustmentStatus.OPEN,
    )


class WeightedCellRunAdjustmentRule(Protocol):
    """A rule a weighted cell run adjustment must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCellRunAdjustment) -> list[str]: ...


@dataclass
class WeightedCellRunAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: WeightedCellRunAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunAdjustmentNameLengthRule:
    max_length: int

    def check(self, item: WeightedCellRunAdjustment) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCellRunAdjustmentSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCellRunAdjustment) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCellRunAdjustmentRequiredNameRule:
    message: str

    def check(self, item: WeightedCellRunAdjustment) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCellRunAdjustmentWeightRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCellRunAdjustment) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class WeightedCellRunAdjustmentValidator:
    """Runs every rule of a weighted cell run adjustment."""

    rules: list[WeightedCellRunAdjustmentRule]

    def validate(self, item: WeightedCellRunAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedCellRunAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCellRunAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_cell_run_adjustment_validator() -> WeightedCellRunAdjustmentValidator:
    return WeightedCellRunAdjustmentValidator(
        rules=[WeightedCellRunAdjustmentRequiredCodeRule(message="weighted cell run adjustment needs a value"), WeightedCellRunAdjustmentNameLengthRule(max_length=80), WeightedCellRunAdjustmentSampleRateRangeRule(min=3.9, max=4931.6), WeightedCellRunAdjustmentRequiredNameRule(message="weighted cell run adjustment needs an entry"), WeightedCellRunAdjustmentWeightRangeRule(min=3.9, max=1705.9)],
    )


@dataclass
class WeightedCellRunAdjustmentView:
    """How screens and exports show a weighted cell run adjustment."""

    code_text: str
    title_text: str
    name: str
    contact_email: str
    dataset_id: str
    weight: str
    sample_rate: str
    version: str
    status_label: str


def to_weighted_cell_run_adjustment_view(item: WeightedCellRunAdjustment) -> WeightedCellRunAdjustmentView:
    return WeightedCellRunAdjustmentView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        name=item.name,
        contact_email=truncate(item.contact_email, 80),
        dataset_id=item.dataset_id,
        weight=format(item.weight, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_cell_run_adjustment_views(
    items: list[WeightedCellRunAdjustment],
) -> list[WeightedCellRunAdjustmentView]:
    views: list[WeightedCellRunAdjustmentView] = []
    for item in items:
        views.append(to_weighted_cell_run_adjustment_view(item))
    return views


def sum_weighted_cell_run_adjustment_view(view: WeightedCellRunAdjustmentView) -> float:
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate)
    parsed_version = int(view.version)
    return parsed_weight + parsed_sample_rate + float(parsed_version)


def weighted_cell_run_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def weighted_cell_run_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_weighted_cell_run_adjustment_code(code: str) -> str:
    """Puts a weighted cell run adjustment code in its canonical WCRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCRA-"):
        return clean
    return f"WCRA-{clean.replace(' ', '-')}"


def probe_weighted_cell_run_adjustment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-cell-run-adjustment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_snapshot_records_for_adjustment(items: list[AdaptiveSnapshotRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_weighted_cell_run_adjustments_from_record(
    items: list[AdaptiveSnapshotRecord],
) -> list[WeightedCellRunAdjustment]:
    out: list[WeightedCellRunAdjustment] = []
    for item in items:
        derived = new_weighted_cell_run_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_weighted_cell_run_adjustment(item: WeightedCellRunAdjustment) -> float:
    return snapshot_metric_weight(1, True)
