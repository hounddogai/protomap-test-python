"""Rolling check run baselines: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingCheckRunBaselineStatus(StrEnum):
    """Where a rolling check run baseline is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingCheckRunBaseline:
    """A rolling check run baseline. Its code is unique within a tenant."""

    code: str
    name: str
    capacity: int
    amount: float
    reviewer: str
    country: str
    score: float
    floor_value: float
    retries: int
    region: str
    status: RollingCheckRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCheckRunBaselineStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingCheckRunBaselineStatus) -> bool:
        match self.status:
            case RollingCheckRunBaselineStatus.PLANNED:
                match next_:
                    case RollingCheckRunBaselineStatus.CANCELLED:
                        return True
                return False
            case RollingCheckRunBaselineStatus.SCHEDULED:
                match next_:
                    case RollingCheckRunBaselineStatus.COMPLETED:
                        return True
                return False
            case RollingCheckRunBaselineStatus.IN_PROGRESS:
                match next_:
                    case RollingCheckRunBaselineStatus.CANCELLED:
                        return True
                return False
            case RollingCheckRunBaselineStatus.COMPLETED:
                return next_ == RollingCheckRunBaselineStatus.CANCELLED
        return False

    def move_to(self, next_: RollingCheckRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling check run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_total(self) -> float:
        return round(self.score + float(self.retries), 2)

    def copy(self) -> RollingCheckRunBaseline:
        return RollingCheckRunBaseline(
            code=self.code,
            name=self.name,
            capacity=self.capacity,
            amount=self.amount,
            reviewer=self.reviewer,
            country=self.country,
            score=self.score,
            floor_value=self.floor_value,
            retries=self.retries,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_rolling_check_run_baseline(code: str, name: str) -> RollingCheckRunBaseline:
    """Starts a rolling check run baseline in status planned."""
    return RollingCheckRunBaseline(
        code=code,
        name=name,
        capacity=0,
        amount=0.0,
        reviewer="",
        country="",
        score=0.0,
        floor_value=0.0,
        retries=0,
        region="",
        status=RollingCheckRunBaselineStatus.PLANNED,
    )


class RollingCheckRunBaselineRule(Protocol):
    """A rule a rolling check run baseline must pass. Check returns its problems, or none."""

    def check(self, item: RollingCheckRunBaseline) -> list[str]: ...


@dataclass
class RollingCheckRunBaselineCodePrefixRule:
    prefix: str

    def check(self, item: RollingCheckRunBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingCheckRunBaselineAmountRangeRule:
    min: float
    max: float

    def check(self, item: RollingCheckRunBaseline) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class RollingCheckRunBaselineCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingCheckRunBaseline) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class RollingCheckRunBaselineReviewerLengthRule:
    max_length: int

    def check(self, item: RollingCheckRunBaseline) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingCheckRunBaselineValidator:
    """Runs every rule of a rolling check run baseline."""

    rules: list[RollingCheckRunBaselineRule]

    def validate(self, item: RollingCheckRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingCheckRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingCheckRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_check_run_baseline_validator() -> RollingCheckRunBaselineValidator:
    return RollingCheckRunBaselineValidator(
        rules=[RollingCheckRunBaselineCodePrefixRule(prefix="ACM"), RollingCheckRunBaselineAmountRangeRule(min=5.8, max=4884.3), RollingCheckRunBaselineCapacityRangeRule(min=1000, max=3600), RollingCheckRunBaselineReviewerLengthRule(max_length=80)],
    )


@dataclass
class RollingCheckRunBaselineView:
    """How screens and exports show a rolling check run baseline."""

    code: str
    name_text: str
    capacity: str
    amount: str
    reviewer: str
    country: str
    score: str
    floor_value: str
    retries: str
    region: str
    status_label: str


def to_rolling_check_run_baseline_view(item: RollingCheckRunBaseline) -> RollingCheckRunBaselineView:
    return RollingCheckRunBaselineView(
        code=item.code,
        name_text=truncate(item.name, 120),
        capacity=str(item.capacity),
        amount=format(item.amount, ".2f"),
        reviewer=item.reviewer,
        country=item.country,
        score=format(item.score, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        retries=str(item.retries),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_check_run_baseline_views(items: list[RollingCheckRunBaseline]) -> list[RollingCheckRunBaselineView]:
    views: list[RollingCheckRunBaselineView] = []
    for item in items:
        views.append(to_rolling_check_run_baseline_view(item))
    return views


def sum_rolling_check_run_baseline_view(view: RollingCheckRunBaselineView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_amount = float(view.amount)
    parsed_score = float(view.score)
    return float(parsed_capacity) + parsed_amount + parsed_score


@dataclass
class RollingCheckRunBaselineReport:
    """Totals of rolling check run baselines by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_rolling_check_run_baseline_report(
    title: str,
    items: list[RollingCheckRunBaseline],
    clock: Clock,
) -> RollingCheckRunBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingCheckRunBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_check_run_baseline_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_rolling_check_run_baseline_code(code: str) -> str:
    """Puts a rolling check run baseline code in its canonical RCRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCRB-"):
        return clean
    return f"RCRB-{clean.replace(' ', '-')}"


def probe_rolling_check_run_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-check-run-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_check_run_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
