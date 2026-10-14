"""Primary rollback baselines: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class PrimaryRollbackBaselineStatus(StrEnum):
    """Where a primary rollback baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryRollbackBaseline:
    """The record of a primary rollback baseline and its current status."""

    code: str
    label: str
    bytes_scanned: int
    owner_team: str
    row_count: int
    archived: bool
    margin: float
    accuracy: float
    status: PrimaryRollbackBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRollbackBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRollbackBaselineStatus) -> bool:
        match self.status:
            case PrimaryRollbackBaselineStatus.REQUESTED:
                return next_ == PrimaryRollbackBaselineStatus.GRANTED or next_ == PrimaryRollbackBaselineStatus.EXPIRED
            case PrimaryRollbackBaselineStatus.GRANTED:
                return next_ == PrimaryRollbackBaselineStatus.REVOKED
            case PrimaryRollbackBaselineStatus.REVOKED:
                return next_ == PrimaryRollbackBaselineStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryRollbackBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rollback baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.row_count) * self.accuracy, 2)

    def copy(self) -> PrimaryRollbackBaseline:
        return PrimaryRollbackBaseline(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            row_count=self.row_count,
            archived=self.archived,
            margin=self.margin,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_rollback_baseline(code: str, label: str) -> PrimaryRollbackBaseline:
    """Starts a primary rollback baseline in status requested."""
    return PrimaryRollbackBaseline(
        code=code,
        label=label,
        bytes_scanned=0,
        owner_team="",
        row_count=0,
        archived=False,
        margin=0.0,
        accuracy=0.0,
        status=PrimaryRollbackBaselineStatus.REQUESTED,
    )


class PrimaryRollbackBaselineRule(Protocol):
    """A rule a primary rollback baseline must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRollbackBaseline) -> list[str]: ...


@dataclass
class PrimaryRollbackBaselineCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackBaselineAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryRollbackBaseline) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRollbackBaselineArchivedGuardRule:
    limit: int

    def check(self, item: PrimaryRollbackBaseline) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class PrimaryRollbackBaselineRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRollbackBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRollbackBaselineRowCountRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRollbackBaseline) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRollbackBaselineValidator:
    """Runs every rule of a primary rollback baseline."""

    rules: list[PrimaryRollbackBaselineRule]

    def validate(self, item: PrimaryRollbackBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryRollbackBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRollbackBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rollback_baseline_validator() -> PrimaryRollbackBaselineValidator:
    return PrimaryRollbackBaselineValidator(
        rules=[PrimaryRollbackBaselineCodeLengthRule(max_length=86400), PrimaryRollbackBaselineAccuracyRangeRule(min=9.8, max=1976.2), PrimaryRollbackBaselineArchivedGuardRule(limit=80), PrimaryRollbackBaselineRequiredCodeRule(message="primary rollback baseline needs a value"), PrimaryRollbackBaselineRowCountRangeRule(min=120, max=3600)],
    )


class PrimaryRollbackBaselineFactor(Protocol):
    """One step of the primary rollback baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRollbackBaseline, value: float) -> float: ...


@dataclass
class PercentPrimaryRollbackBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryRollbackBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryRollbackBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryRollbackBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapPrimaryRollbackBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryRollbackBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingPrimaryRollbackBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRollbackBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryRollbackBaselineEngine:
    """Runs the primary rollback baseline steps in order and keeps a trace of each."""

    steps: list[PrimaryRollbackBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryRollbackBaseline) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRollbackBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_rollback_baseline_engine() -> PrimaryRollbackBaselineEngine:
    return PrimaryRollbackBaselineEngine(
        steps=[PercentPrimaryRollbackBaselineAdjuster(percent=-21.0), TieredPrimaryRollbackBaselineAdjuster(bounds=[4285.0, 4415.0, 5628.0, 9084.0], rates=[1.19, 0.83, 1.08, 1.02]), CapPrimaryRollbackBaselineAdjuster(cap=23883.0), RoundingPrimaryRollbackBaselineAdjuster(step=0.25)],
        trace=[],
        floor=1.9,
        ceiling=46811.7,
    )


@dataclass
class PrimaryRollbackBaselineView:
    """How screens and exports show a primary rollback baseline."""

    code_text: str
    label: str
    bytes_scanned: str
    owner_team_text: str
    row_count: str
    archived: str
    margin: str
    accuracy: str
    status_label: str


def to_primary_rollback_baseline_view(item: PrimaryRollbackBaseline) -> PrimaryRollbackBaselineView:
    return PrimaryRollbackBaselineView(
        code_text=item.code,
        label=truncate(item.label, 80),
        bytes_scanned=str(item.bytes_scanned),
        owner_team_text=truncate(item.owner_team, 40),
        row_count=str(item.row_count),
        archived=f"{item.archived}",
        margin=format(item.margin, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_primary_rollback_baseline_views(items: list[PrimaryRollbackBaseline]) -> list[PrimaryRollbackBaselineView]:
    views: list[PrimaryRollbackBaselineView] = []
    for item in items:
        views.append(to_primary_rollback_baseline_view(item))
    return views


def sum_primary_rollback_baseline_view(view: PrimaryRollbackBaselineView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_row_count = int(view.row_count)
    parsed_margin = float(view.margin)
    return float(parsed_bytes_scanned) + float(parsed_row_count) + parsed_margin


def classify_primary_rollback_baseline(score: float) -> str:
    """Names the band a primary rollback baseline score falls in."""
    if score < 19.6:
        return "watch"
    if score < 34.5:
        return "elevated"
    if score < 52.2:
        return "critical"
    return "medium"


def merge_primary_rollback_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
