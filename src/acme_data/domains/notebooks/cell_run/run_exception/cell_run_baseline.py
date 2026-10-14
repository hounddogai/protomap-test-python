"""Cell run baselines: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class CellRunBaselineStatus(StrEnum):
    """Where a cell run baseline is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class CellRunBaseline:
    """A cell run baseline as the cell run team keeps it."""

    code: str
    title: str
    channel: str
    attempts: int
    limit: int
    maximum: float
    column: str
    expires_at: int
    version: int
    status: CellRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunBaselineStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: CellRunBaselineStatus) -> bool:
        match self.status:
            case CellRunBaselineStatus.PROPOSED:
                return next_ == CellRunBaselineStatus.REJECTED
            case CellRunBaselineStatus.APPROVED:
                match next_:
                    case CellRunBaselineStatus.WITHDRAWN:
                        return True
                return False
            case CellRunBaselineStatus.REJECTED:
                return next_ == CellRunBaselineStatus.WITHDRAWN
        return False

    def move_to(self, next_: CellRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_value(self) -> float:
        return round(float(self.version) - float(self.attempts), 2)

    def copy(self) -> CellRunBaseline:
        return CellRunBaseline(
            code=self.code,
            title=self.title,
            channel=self.channel,
            attempts=self.attempts,
            limit=self.limit,
            maximum=self.maximum,
            column=self.column,
            expires_at=self.expires_at,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_cell_run_baseline(code: str, title: str) -> CellRunBaseline:
    """Starts a cell run baseline in status proposed."""
    return CellRunBaseline(
        code=code,
        title=title,
        channel="",
        attempts=0,
        limit=0,
        maximum=0.0,
        column="",
        expires_at=0,
        version=0,
        status=CellRunBaselineStatus.PROPOSED,
    )


class CellRunBaselineRule(Protocol):
    """A rule a cell run baseline must pass. Check returns its problems, or none."""

    def check(self, item: CellRunBaseline) -> list[str]: ...


@dataclass
class CellRunBaselineTitleLengthRule:
    max_length: int

    def check(self, item: CellRunBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunBaselineLimitRangeRule:
    min: int
    max: int

    def check(self, item: CellRunBaseline) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunBaselineChannelLengthRule:
    max_length: int

    def check(self, item: CellRunBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunBaselineValidator:
    """Runs every rule of a cell run baseline."""

    rules: list[CellRunBaselineRule]

    def validate(self, item: CellRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_baseline_validator() -> CellRunBaselineValidator:
    return CellRunBaselineValidator(
        rules=[CellRunBaselineTitleLengthRule(max_length=255), CellRunBaselineLimitRangeRule(min=120, max=255), CellRunBaselineChannelLengthRule(max_length=120)],
    )


@dataclass
class CellRunBaselineView:
    """How screens and exports show a cell run baseline."""

    code: str
    title_text: str
    channel: str
    attempts: str
    limit: str
    maximum_text: str
    column_text: str
    expires_at: str
    version: str
    status_label: str


def to_cell_run_baseline_view(item: CellRunBaseline) -> CellRunBaselineView:
    return CellRunBaselineView(
        code=truncate(item.code, 40),
        title_text=truncate(item.title, 40),
        channel=item.channel,
        attempts=str(item.attempts),
        limit=str(item.limit),
        maximum_text=format(item.maximum, ".2f"),
        column_text=truncate(item.column, 120),
        expires_at=str(item.expires_at),
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_baseline_views(items: list[CellRunBaseline]) -> list[CellRunBaselineView]:
    views: list[CellRunBaselineView] = []
    for item in items:
        views.append(to_cell_run_baseline_view(item))
    return views


def sum_cell_run_baseline_view(view: CellRunBaselineView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_limit = int(view.limit)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_attempts) + float(parsed_limit) + parsed_maximum


def normalize_cell_run_baseline_code(code: str) -> str:
    """Puts a cell run baseline code in its canonical CRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRB-"):
        return clean
    return f"CRB-{clean.replace(' ', '-')}"


def classify_cell_run_baseline(score: float) -> str:
    """Names the band a cell run baseline score falls in."""
    if score < 19.4:
        return "high"
    if score < 71.8:
        return "elevated"
    if score < 83.8:
        return "ok"
    if score < 86.2:
        return "critical"
    return "watch"
