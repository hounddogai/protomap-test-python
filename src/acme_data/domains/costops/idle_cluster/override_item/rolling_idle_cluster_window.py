"""Rolling idle cluster windows: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingIdleClusterWindowStatus(StrEnum):
    """Where a rolling idle cluster window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingIdleClusterWindow:
    """The record of a rolling idle cluster window and its current status."""

    code: str
    name: str
    dataset_id: str
    batch_size: int
    owner_id: str
    status: RollingIdleClusterWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingIdleClusterWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingIdleClusterWindowStatus) -> bool:
        match self.status:
            case RollingIdleClusterWindowStatus.PLANNED:
                return next_ == RollingIdleClusterWindowStatus.COMPLETED
            case RollingIdleClusterWindowStatus.SCHEDULED:
                match next_:
                    case RollingIdleClusterWindowStatus.IN_PROGRESS | RollingIdleClusterWindowStatus.COMPLETED:
                        return True
                return False
            case RollingIdleClusterWindowStatus.IN_PROGRESS:
                match next_:
                    case RollingIdleClusterWindowStatus.COMPLETED | RollingIdleClusterWindowStatus.CANCELLED:
                        return True
                return False
            case RollingIdleClusterWindowStatus.COMPLETED:
                match next_:
                    case RollingIdleClusterWindowStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingIdleClusterWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling idle cluster window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling idle cluster window'} {self.code}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> RollingIdleClusterWindow:
        return RollingIdleClusterWindow(
            code=self.code,
            name=self.name,
            dataset_id=self.dataset_id,
            batch_size=self.batch_size,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_idle_cluster_window(code: str, name: str) -> RollingIdleClusterWindow:
    """Starts a rolling idle cluster window in status planned."""
    return RollingIdleClusterWindow(
        code=code,
        name=name,
        dataset_id="",
        batch_size=0,
        owner_id="",
        status=RollingIdleClusterWindowStatus.PLANNED,
    )


class RollingIdleClusterWindowRule(Protocol):
    """A rule a rolling idle cluster window must pass. Check returns its problems, or none."""

    def check(self, item: RollingIdleClusterWindow) -> list[str]: ...


@dataclass
class RollingIdleClusterWindowRequiredDatasetIdRule:
    message: str

    def check(self, item: RollingIdleClusterWindow) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIdleClusterWindowCodeLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterWindowNameLengthRule:
    max_length: int

    def check(self, item: RollingIdleClusterWindow) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingIdleClusterWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingIdleClusterWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingIdleClusterWindowRequiredNameRule:
    message: str

    def check(self, item: RollingIdleClusterWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingIdleClusterWindowValidator:
    """Runs every rule of a rolling idle cluster window."""

    rules: list[RollingIdleClusterWindowRule]

    def validate(self, item: RollingIdleClusterWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingIdleClusterWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingIdleClusterWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_idle_cluster_window_validator() -> RollingIdleClusterWindowValidator:
    return RollingIdleClusterWindowValidator(
        rules=[RollingIdleClusterWindowRequiredDatasetIdRule(message="rolling idle cluster window needs this field"), RollingIdleClusterWindowCodeLengthRule(max_length=80), RollingIdleClusterWindowNameLengthRule(max_length=32), RollingIdleClusterWindowCodePrefixRule(prefix="ACM"), RollingIdleClusterWindowRequiredNameRule(message="rolling idle cluster window needs a value")],
    )


@dataclass
class RollingIdleClusterWindowView:
    """How screens and exports show a rolling idle cluster window."""

    code_text: str
    name: str
    dataset_id: str
    batch_size: str
    owner_id_text: str
    status_label: str


def to_rolling_idle_cluster_window_view(item: RollingIdleClusterWindow) -> RollingIdleClusterWindowView:
    return RollingIdleClusterWindowView(
        code_text=item.code,
        name=truncate(item.name, 120),
        dataset_id=item.dataset_id,
        batch_size=str(item.batch_size),
        owner_id_text=truncate(item.owner_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_idle_cluster_window_views(
    items: list[RollingIdleClusterWindow],
) -> list[RollingIdleClusterWindowView]:
    views: list[RollingIdleClusterWindowView] = []
    for item in items:
        views.append(to_rolling_idle_cluster_window_view(item))
    return views


def sum_rolling_idle_cluster_window_view(view: RollingIdleClusterWindowView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


def rolling_idle_cluster_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.65
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_idle_cluster_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 88745.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 88745.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_rolling_idle_cluster_window(score: float) -> str:
    """Names the band a rolling idle cluster window score falls in."""
    if score < 27.3:
        return "minimal"
    if score < 29.3:
        return "ok"
    if score < 37.9:
        return "low"
    if score < 94.7:
        return "high"
    return "watch"
