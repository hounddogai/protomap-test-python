"""Pending notebook adjustments: the record, its validation rules, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_bundle.lenient_notebook_window import LenientNotebookWindow
from acme_data.domains.notebooks.notebook.notebook_bundle.notebook_schedule import notebook_schedule_weight
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PendingNotebookAdjustmentStatus(StrEnum):
    """Where a pending notebook adjustment is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingNotebookAdjustment:
    """A pending notebook adjustment as the notebook team keeps it."""

    code: str
    title: str
    feature_name: str
    ends_at: int
    country: str
    expires_at: int
    batch_size: int
    maximum: float
    grace_days: int
    weight: float
    duration_minutes: int
    status: PendingNotebookAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingNotebookAdjustmentStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingNotebookAdjustmentStatus) -> bool:
        match self.status:
            case PendingNotebookAdjustmentStatus.OPEN:
                return next_ == PendingNotebookAdjustmentStatus.REOPENED
            case PendingNotebookAdjustmentStatus.IN_REVIEW:
                return next_ == PendingNotebookAdjustmentStatus.RESOLVED
            case PendingNotebookAdjustmentStatus.RESOLVED:
                return next_ == PendingNotebookAdjustmentStatus.REOPENED
            case PendingNotebookAdjustmentStatus.REOPENED:
                match next_:
                    case PendingNotebookAdjustmentStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingNotebookAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending notebook adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_total(self) -> float:
        return round(float(self.grace_days) + float(self.expires_at), 2)

    def copy(self) -> PendingNotebookAdjustment:
        return PendingNotebookAdjustment(
            code=self.code,
            title=self.title,
            feature_name=self.feature_name,
            ends_at=self.ends_at,
            country=self.country,
            expires_at=self.expires_at,
            batch_size=self.batch_size,
            maximum=self.maximum,
            grace_days=self.grace_days,
            weight=self.weight,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_notebook_adjustment(code: str, title: str) -> PendingNotebookAdjustment:
    """Starts a pending notebook adjustment in status open."""
    return PendingNotebookAdjustment(
        code=code,
        title=title,
        feature_name="",
        ends_at=0,
        country="",
        expires_at=0,
        batch_size=0,
        maximum=0.0,
        grace_days=0,
        weight=0.0,
        duration_minutes=0,
        status=PendingNotebookAdjustmentStatus.OPEN,
    )


class PendingNotebookAdjustmentRule(Protocol):
    """A rule a pending notebook adjustment must pass. Check returns its problems, or none."""

    def check(self, item: PendingNotebookAdjustment) -> list[str]: ...


@dataclass
class PendingNotebookAdjustmentRequiredFeatureNameRule:
    message: str

    def check(self, item: PendingNotebookAdjustment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingNotebookAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: PendingNotebookAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingNotebookAdjustmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: PendingNotebookAdjustment) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingNotebookAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: PendingNotebookAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingNotebookAdjustmentExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: PendingNotebookAdjustment) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingNotebookAdjustmentValidator:
    """Runs every rule of a pending notebook adjustment."""

    rules: list[PendingNotebookAdjustmentRule]

    def validate(self, item: PendingNotebookAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingNotebookAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingNotebookAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_notebook_adjustment_validator() -> PendingNotebookAdjustmentValidator:
    return PendingNotebookAdjustmentValidator(
        rules=[PendingNotebookAdjustmentRequiredFeatureNameRule(message="pending notebook adjustment needs an entry"), PendingNotebookAdjustmentCodePrefixRule(prefix="X"), PendingNotebookAdjustmentMaximumRangeRule(min=4.3, max=4259.0), PendingNotebookAdjustmentCodeLengthRule(max_length=3600), PendingNotebookAdjustmentExpiresAtRangeRule(min=120, max=1000)],
    )


class PendingNotebookAdjustmentAdjuster(Protocol):
    """One step of the pending notebook adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingNotebookAdjustment, value: float) -> float: ...


@dataclass
class PercentPendingNotebookAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingNotebookAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumPendingNotebookAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingNotebookAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryPendingNotebookAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: PendingNotebookAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingNotebookAdjustmentEngine:
    """Runs the pending notebook adjustment steps in order and keeps a trace of each."""

    steps: list[PendingNotebookAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingNotebookAdjustment) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingNotebookAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_notebook_adjustment_engine() -> PendingNotebookAdjustmentEngine:
    return PendingNotebookAdjustmentEngine(
        steps=[PercentPendingNotebookAdjustmentAdjuster(percent=-18.5), MinimumPendingNotebookAdjustmentAdjuster(minimum=2.9), CountryPendingNotebookAdjustmentAdjuster(factors={"east": 0.72, "retail": 1.27, "west": 0.94})],
        trace=[],
        floor=3.0,
        ceiling=43331.6,
    )


@dataclass
class PendingNotebookAdjustmentView:
    """How screens and exports show a pending notebook adjustment."""

    code: str
    title: str
    feature_name_text: str
    ends_at_text: str
    country: str
    expires_at: str
    batch_size: str
    maximum: str
    grace_days: str
    weight: str
    duration_minutes: str
    status_label: str


def to_pending_notebook_adjustment_view(item: PendingNotebookAdjustment) -> PendingNotebookAdjustmentView:
    return PendingNotebookAdjustmentView(
        code=item.code,
        title=truncate(item.title, 40),
        feature_name_text=item.feature_name,
        ends_at_text=str(item.ends_at),
        country=truncate(item.country, 40),
        expires_at=str(item.expires_at),
        batch_size=str(item.batch_size),
        maximum=format(item.maximum, ".2f"),
        grace_days=str(item.grace_days),
        weight=format(item.weight, ".2f"),
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_pending_notebook_adjustment_views(
    items: list[PendingNotebookAdjustment],
) -> list[PendingNotebookAdjustmentView]:
    views: list[PendingNotebookAdjustmentView] = []
    for item in items:
        views.append(to_pending_notebook_adjustment_view(item))
    return views


def sum_pending_notebook_adjustment_view(view: PendingNotebookAdjustmentView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_expires_at = int(view.expires_at)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_ends_at) + float(parsed_expires_at) + float(parsed_batch_size)


def normalize_pending_notebook_adjustment_code(code: str) -> str:
    """Puts a pending notebook adjustment code in its canonical PNA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PNA-"):
        return clean
    return f"PNA-{clean.replace(' ', '-')}"


def pending_notebook_adjustment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def pending_notebook_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_pending_notebook_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_lenient_notebook_windows_for_adjustment(items: list[LenientNotebookWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_pending_notebook_adjustments_from_window(
    items: list[LenientNotebookWindow],
) -> list[PendingNotebookAdjustment]:
    out: list[PendingNotebookAdjustment] = []
    for item in items:
        derived = new_pending_notebook_adjustment(item.code + "-next", item.label())
        out.append(derived)
    return out


def compute_pending_notebook_adjustment(item: PendingNotebookAdjustment) -> float:
    return notebook_schedule_weight(1, True)
