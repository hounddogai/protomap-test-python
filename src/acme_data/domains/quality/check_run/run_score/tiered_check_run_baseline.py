"""Tiered check run baselines: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCheckRunBaselineStatus(StrEnum):
    """Where a tiered check run baseline is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredCheckRunBaseline:
    """A tiered check run baseline. Its code is unique within a tenant."""

    code: str
    label: str
    batch_size: int
    model_id: str
    region: str
    partition: str
    status: TieredCheckRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCheckRunBaselineStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredCheckRunBaselineStatus) -> bool:
        match self.status:
            case TieredCheckRunBaselineStatus.NEW:
                return next_ == TieredCheckRunBaselineStatus.DONE
            case TieredCheckRunBaselineStatus.QUEUED:
                return next_ == TieredCheckRunBaselineStatus.DONE or next_ == TieredCheckRunBaselineStatus.FAILED
            case TieredCheckRunBaselineStatus.RUNNING:
                return next_ == TieredCheckRunBaselineStatus.FAILED
            case TieredCheckRunBaselineStatus.DONE:
                match next_:
                    case TieredCheckRunBaselineStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredCheckRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered check run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> TieredCheckRunBaseline:
        return TieredCheckRunBaseline(
            code=self.code,
            label=self.label,
            batch_size=self.batch_size,
            model_id=self.model_id,
            region=self.region,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_tiered_check_run_baseline(code: str, label: str) -> TieredCheckRunBaseline:
    """Starts a tiered check run baseline in status new."""
    return TieredCheckRunBaseline(
        code=code,
        label=label,
        batch_size=0,
        model_id="",
        region="",
        partition="",
        status=TieredCheckRunBaselineStatus.NEW,
    )


class TieredCheckRunBaselineRule(Protocol):
    """A rule a tiered check run baseline must pass. Check returns its problems, or none."""

    def check(self, item: TieredCheckRunBaseline) -> list[str]: ...


@dataclass
class TieredCheckRunBaselineLabelLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunBaselineRequiredCodeRule:
    message: str

    def check(self, item: TieredCheckRunBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunBaselineRequiredRegionRule:
    message: str

    def check(self, item: TieredCheckRunBaseline) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunBaselineRegionLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunBaseline) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunBaselineValidator:
    """Runs every rule of a tiered check run baseline."""

    rules: list[TieredCheckRunBaselineRule]

    def validate(self, item: TieredCheckRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCheckRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCheckRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_check_run_baseline_validator() -> TieredCheckRunBaselineValidator:
    return TieredCheckRunBaselineValidator(
        rules=[TieredCheckRunBaselineLabelLengthRule(max_length=3600), TieredCheckRunBaselineRequiredCodeRule(message="tiered check run baseline needs a value"), TieredCheckRunBaselineRequiredRegionRule(message="tiered check run baseline needs an entry"), TieredCheckRunBaselineRegionLengthRule(max_length=1000)],
    )


@dataclass
class TieredCheckRunBaselineReport:
    """Totals of tiered check run baselines by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_tiered_check_run_baseline_report(
    title: str,
    items: list[TieredCheckRunBaseline],
    clock: Clock,
) -> TieredCheckRunBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredCheckRunBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_check_run_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_tiered_check_run_baseline_code(code: str) -> str:
    """Puts a tiered check run baseline code in its canonical TCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCRB-"):
        return clean
    return f"TCRB-{clean.replace(' ', '-')}"


def tiered_check_run_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_check_run_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
