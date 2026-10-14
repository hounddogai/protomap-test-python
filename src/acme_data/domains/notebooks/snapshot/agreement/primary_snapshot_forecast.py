"""Primary snapshot forecasts: the record, its validation rules, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimarySnapshotForecastStatus(StrEnum):
    """Where a primary snapshot forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimarySnapshotForecast:
    """A primary snapshot forecast as the snapshot team keeps it."""

    code: str
    title: str
    model_id: str
    ends_at: int
    updated_at: int
    score: float
    revision: int
    status: PrimarySnapshotForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySnapshotForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimarySnapshotForecastStatus) -> bool:
        match self.status:
            case PrimarySnapshotForecastStatus.DRAFT:
                return next_ == PrimarySnapshotForecastStatus.SUSPENDED or next_ == PrimarySnapshotForecastStatus.CLOSED
            case PrimarySnapshotForecastStatus.PENDING:
                match next_:
                    case PrimarySnapshotForecastStatus.CLOSED:
                        return True
                return False
            case PrimarySnapshotForecastStatus.ACTIVE:
                return next_ == PrimarySnapshotForecastStatus.SUSPENDED or next_ == PrimarySnapshotForecastStatus.CLOSED
            case PrimarySnapshotForecastStatus.SUSPENDED:
                match next_:
                    case PrimarySnapshotForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySnapshotForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary snapshot forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'primary snapshot forecast'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.score * float(self.ends_at), 2)

    def copy(self) -> PrimarySnapshotForecast:
        return PrimarySnapshotForecast(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            ends_at=self.ends_at,
            updated_at=self.updated_at,
            score=self.score,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_snapshot_forecast(code: str, title: str) -> PrimarySnapshotForecast:
    """Starts a primary snapshot forecast in status draft."""
    return PrimarySnapshotForecast(
        code=code,
        title=title,
        model_id="",
        ends_at=0,
        updated_at=0,
        score=0.0,
        revision=0,
        status=PrimarySnapshotForecastStatus.DRAFT,
    )


class PrimarySnapshotForecastRule(Protocol):
    """A rule a primary snapshot forecast must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySnapshotForecast) -> list[str]: ...


@dataclass
class PrimarySnapshotForecastTitleLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotForecastScoreRangeRule:
    min: float
    max: float

    def check(self, item: PrimarySnapshotForecast) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySnapshotForecastAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimarySnapshotForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class PrimarySnapshotForecastCodePrefixRule:
    prefix: str

    def check(self, item: PrimarySnapshotForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimarySnapshotForecastRequiredModelIdRule:
    message: str

    def check(self, item: PrimarySnapshotForecast) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotForecastModelIdLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotForecast) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotForecastValidator:
    """Runs every rule of a primary snapshot forecast."""

    rules: list[PrimarySnapshotForecastRule]

    def validate(self, item: PrimarySnapshotForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySnapshotForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySnapshotForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_snapshot_forecast_validator() -> PrimarySnapshotForecastValidator:
    return PrimarySnapshotForecastValidator(
        rules=[PrimarySnapshotForecastTitleLengthRule(max_length=120), PrimarySnapshotForecastScoreRangeRule(min=3.8, max=3254.0), PrimarySnapshotForecastAllowedCodeRule(allowed=["legacy"]), PrimarySnapshotForecastCodePrefixRule(prefix="ACM"), PrimarySnapshotForecastRequiredModelIdRule(message="primary snapshot forecast needs a value"), PrimarySnapshotForecastModelIdLengthRule(max_length=16)],
    )


@dataclass
class PrimarySnapshotForecastReport:
    """Totals of primary snapshot forecasts by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_primary_snapshot_forecast_report(
    title: str,
    items: list[PrimarySnapshotForecast],
    clock: Clock,
) -> PrimarySnapshotForecastReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_load()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySnapshotForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_snapshot_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_snapshot_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 81063.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 81063.0:
            break
        spent += amount
        accepted += 1
    return accepted
