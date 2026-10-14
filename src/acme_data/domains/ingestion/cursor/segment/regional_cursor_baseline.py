"""Regional cursor baselines: the record, its validation rules, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class RegionalCursorBaselineStatus(StrEnum):
    """Where a regional cursor baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalCursorBaseline:
    """One regional cursor baseline, with what the planners need to act on it."""

    code: str
    title: str
    budget: float
    segment: str
    label: str
    grace_days: int
    dataset_id: str
    region: str
    model_id: str
    tags: list[str]
    status: RegionalCursorBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCursorBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalCursorBaselineStatus) -> bool:
        match self.status:
            case RegionalCursorBaselineStatus.PLANNED:
                return next_ == RegionalCursorBaselineStatus.IN_PROGRESS or next_ == RegionalCursorBaselineStatus.CANCELLED
            case RegionalCursorBaselineStatus.SCHEDULED:
                return next_ == RegionalCursorBaselineStatus.IN_PROGRESS or next_ == RegionalCursorBaselineStatus.COMPLETED
            case RegionalCursorBaselineStatus.IN_PROGRESS:
                match next_:
                    case RegionalCursorBaselineStatus.COMPLETED | RegionalCursorBaselineStatus.CANCELLED:
                        return True
                return False
            case RegionalCursorBaselineStatus.COMPLETED:
                match next_:
                    case RegionalCursorBaselineStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCursorBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional cursor baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional cursor baseline'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.budget - float(self.grace_days), 2)

    def copy(self) -> RegionalCursorBaseline:
        return RegionalCursorBaseline(
            code=self.code,
            title=self.title,
            budget=self.budget,
            segment=self.segment,
            label=self.label,
            grace_days=self.grace_days,
            dataset_id=self.dataset_id,
            region=self.region,
            model_id=self.model_id,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_cursor_baseline(code: str, title: str) -> RegionalCursorBaseline:
    """Starts a regional cursor baseline in status planned."""
    return RegionalCursorBaseline(
        code=code,
        title=title,
        budget=0.0,
        segment="",
        label="",
        grace_days=0,
        dataset_id="",
        region="",
        model_id="",
        tags=[],
        status=RegionalCursorBaselineStatus.PLANNED,
    )


class RegionalCursorBaselineRule(Protocol):
    """A rule a regional cursor baseline must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCursorBaseline) -> list[str]: ...


@dataclass
class RegionalCursorBaselineTitleLengthRule:
    max_length: int

    def check(self, item: RegionalCursorBaseline) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCursorBaselineSegmentLengthRule:
    max_length: int

    def check(self, item: RegionalCursorBaseline) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCursorBaselineRequiredSegmentRule:
    message: str

    def check(self, item: RegionalCursorBaseline) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCursorBaselineRequiredTitleRule:
    message: str

    def check(self, item: RegionalCursorBaseline) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCursorBaselineAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalCursorBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class RegionalCursorBaselineCodeLengthRule:
    max_length: int

    def check(self, item: RegionalCursorBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCursorBaselineValidator:
    """Runs every rule of a regional cursor baseline."""

    rules: list[RegionalCursorBaselineRule]

    def validate(self, item: RegionalCursorBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCursorBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCursorBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_cursor_baseline_validator() -> RegionalCursorBaselineValidator:
    return RegionalCursorBaselineValidator(
        rules=[RegionalCursorBaselineTitleLengthRule(max_length=80), RegionalCursorBaselineSegmentLengthRule(max_length=86400), RegionalCursorBaselineRequiredSegmentRule(message="regional cursor baseline needs a value"), RegionalCursorBaselineRequiredTitleRule(message="regional cursor baseline needs this field"), RegionalCursorBaselineAllowedLabelRule(allowed=["capped"]), RegionalCursorBaselineCodeLengthRule(max_length=1000)],
    )


@dataclass
class RegionalCursorBaselineView:
    """How screens and exports show a regional cursor baseline."""

    code_text: str
    title: str
    budget: str
    segment: str
    label: str
    grace_days: str
    dataset_id_text: str
    region: str
    model_id: str
    status_label: str


def to_regional_cursor_baseline_view(item: RegionalCursorBaseline) -> RegionalCursorBaselineView:
    return RegionalCursorBaselineView(
        code_text=truncate(item.code, 64),
        title=truncate(item.title, 80),
        budget=format(item.budget, ".2f"),
        segment=item.segment,
        label=truncate(item.label, 64),
        grace_days=str(item.grace_days),
        dataset_id_text=item.dataset_id,
        region=item.region,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_regional_cursor_baseline_views(items: list[RegionalCursorBaseline]) -> list[RegionalCursorBaselineView]:
    views: list[RegionalCursorBaselineView] = []
    for item in items:
        views.append(to_regional_cursor_baseline_view(item))
    return views


def sum_regional_cursor_baseline_view(view: RegionalCursorBaselineView) -> float:
    parsed_budget = float(view.budget)
    parsed_grace_days = int(view.grace_days)
    return parsed_budget + float(parsed_grace_days)


def normalize_regional_cursor_baseline_code(code: str) -> str:
    """Puts a regional cursor baseline code in its canonical RCB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCB-"):
        return clean
    return f"RCB-{clean.replace(' ', '-')}"


def regional_cursor_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60
